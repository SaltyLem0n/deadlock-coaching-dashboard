"""Isolated, causal tower reconstruction adapter for late-join live streams.

Preserves legacy verified-only fields (``lost_counts = None``,
``completeness_verified = False``) in ``LiveObjectiveTracker`` while providing
an explicitly labelled, provenance-tracked inferred view for coaching context.

Key invariants:
  - Distinguishes ``observed_standing``, ``observed_destroyed``,
    ``inferred_destroyed_before_join``, and ``unknown``.
  - Enforces a validated initialization barrier before applying missing-at-join
    inference so loading streams never mark absent towers destroyed.
  - Validates initialization entity completeness (team, lane, health, life_state)
    and partial table delivery: entities with unknown/missing health or life_state
    are tracked as incomplete and withhold affected inferred counts rather than
    being treated as destroyed; missing/invalid team or lane fails closed.
  - Requires verified ``game_mode == 1`` (Normal 3-lane mode: API lanes 1, 4, 6).
    Non-Normal modes (e.g., Street Brawl ``game_mode == 4``) fail closed to
    ``unknown``.
  - Applies strict standing filtering (``m_lifeState == 0 and m_iHealth > 0``);
    entities emitted dead in the initial keyframe are classified as
    ``observed_dead_at_join`` rather than standing.
  - Reconciles individual Base Guardian statues (max 6 per side, 2 per lane)
    into paired ``base_lost`` lane-group units (max 3 per side, matching
    ``bulk/features.py`` ``BarrackBossLane{L}``): 1 missing statue in a lane
    does NOT increment ``base_lost``.
  - Keeps pre-join destruction timestamps explicitly ``None`` (unknown), storing
    only ``destroyed_before_seconds_bound``; never fabricates ``0`` or join time.
  - Strictly causal history lookup: queries before the first recorded tick or
    older than the retained history window return a dedicated unavailable/unknown
    state without reading current/future entities or destruction records.
  - Downgrades inferred totals to ``unknown`` on unexpected later first
    appearance, inventory overflow, delete-without-death ambiguity, or
    unsupported game mode.
  - Keeps Shrines and Patron Stage 1 explicitly ``unknown`` / unavailable.
"""

from __future__ import annotations

from bisect import bisect_right
import copy
from typing import Any, Iterable, Mapping

RULE_VERSION = "missing-at-join-normal-3lane-v1"
NORMAL_GAME_MODE = 1
EXPECTED_API_LANES: tuple[int, ...] = (1, 4, 6)
API_LANE_TO_META_LANE: dict[int, str] = {1: "1", 4: "3", 6: "4"}
TEAM_NUM_TO_SIDE: dict[int, str] = {2: "team_a", 3: "team_b"}
DELTA_TYPE_ORDER: dict[str, int] = {"create": 0, "update": 1, "delete": 2}
EXPECTED_PER_LANE: dict[str, int] = {"t1": 1, "t2": 1, "barrack": 2}
RECONSTRUCTED_KINDS: tuple[str, ...] = ("t1", "t2", "barrack")


def decode_game_mode(raw: Any) -> int | None:
    """Decode ``m_pGameRules__m_eGameMode`` from integer or little-endian hex string."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        # Hosted Arrow Binary enum values arrive as 4- or 8-byte little-endian hex strings
        # (e.g. "0100000000000000"), which are also all-digits — decode hex first!
        if len(text) >= 4 and len(text) % 2 == 0:
            try:
                raw_bytes = bytes.fromhex(text)
                if raw_bytes:
                    return int.from_bytes(raw_bytes, "little")
            except ValueError:
                pass
        if text.isdigit():
            return int(text)
        try:
            raw_bytes = bytes.fromhex(text)
            if raw_bytes:
                return int.from_bytes(raw_bytes, "little")
        except ValueError:
            return None
    return None


def _is_standing(ent: Mapping[str, Any]) -> bool:
    hp = ent.get("health")
    ls = ent.get("life_state")
    if hp is None or ls is None:
        return False
    return int(ls) == 0 and int(hp) > 0


def _is_dead(ent: Mapping[str, Any]) -> bool:
    hp = ent.get("health")
    ls = ent.get("life_state")
    return (hp is not None and int(hp) <= 0) or (ls is not None and int(ls) != 0)


def _is_incomplete_vitals(ent: Mapping[str, Any]) -> bool:
    """True when an observed entity is neither confirmed standing nor confirmed dead."""
    return not _is_standing(ent) and not _is_dead(ent)


class TowerReconstructionAdapter:
    """Causal, generation-isolated tower reconstruction with explicit provenance."""

    def __init__(self, *, max_history: int = 2000) -> None:
        self._max_history = max(2, int(max_history))
        self.stream_generation: int = 0
        self.game_mode: int | None = None
        self._subscribed_kinds: set[str] = set(RECONSTRUCTED_KINDS)
        self._reset_generation_state()

    def _reset_generation_state(self) -> None:
        self._entities: dict[tuple[str, int], dict[str, Any]] = {}
        self._tombstones: dict[tuple[str, int], int] = {}
        self._last_entity_event: dict[tuple[str, int], tuple[int, int]] = {}
        self._initial_tick: int | None = None
        self._initial_observed_seconds: float | None = None
        self._barrier_validated: bool = False
        self._barrier_tick: int | None = None
        self._initial_keys: set[tuple[str, int]] = set()
        self._initial_dead_keys: set[tuple[str, int]] = set()
        self._initial_standing_by_slot: dict[tuple[str, str, int], set[int]] = {}
        self._initial_incomplete_slots: dict[tuple[str, str, int], list[str]] = {}
        self._partial_delivery_kinds: set[str] = set()
        self._confirmed_destroyed_keys: dict[tuple[str, int], dict[str, Any]] = {}
        self._delete_without_death: list[dict[str, Any]] = []
        self._later_first_appearances: list[dict[str, Any]] = []
        self._inventory_contradictions: list[str] = []
        self._history_ticks: list[int] = []
        self._history_states: list[dict[str, Any]] = []
        self._history_pruned: bool = False

    def set_subscribed_kinds(self, kinds: Iterable[str]) -> None:
        """Declare which objective table kinds are actually subscribed in the active stream."""
        self._subscribed_kinds = {str(k) for k in kinds if str(k) in RECONSTRUCTED_KINDS}
        if self._barrier_validated:
            self._validate_initial_inventory()
        if self._history_ticks:
            self._record_snapshot(self._history_ticks[-1], self._history_states[-1].get("observed_seconds"))

    def set_game_mode(self, raw_game_mode: Any, *, at_tick: int | None = None) -> int | None:
        """Update verified game mode from ``CCitadelGameRulesProxy``."""
        decoded = decode_game_mode(raw_game_mode)
        if decoded is not None:
            self.game_mode = decoded
            if self._history_ticks:
                snap_tick = self._history_ticks[-1]
                if at_tick is not None and int(at_tick) > snap_tick:
                    snap_tick = int(at_tick)
                self._record_snapshot(snap_tick, self._history_states[-1].get("observed_seconds"))
        return self.game_mode

    def reset_on_reconnect(self) -> None:
        """Increment generation and discard prior generation's barrier & entities."""
        self.stream_generation += 1
        self._reset_generation_state()

    def finalize_initialization_barrier(self, at_tick: int | None = None, observed_seconds: float | None = None) -> bool:
        """Explicitly validate the initial keyframe barrier once initial tick loading completes."""
        if self._barrier_validated:
            return True
        if self._initial_tick is None or not self._initial_keys:
            return False
        if at_tick is not None and int(at_tick) < self._initial_tick:
            return False
        self._barrier_validated = True
        self._barrier_tick = int(at_tick) if at_tick is not None else self._initial_tick
        if self._initial_observed_seconds is None and observed_seconds is not None:
            self._initial_observed_seconds = float(observed_seconds)
        self._validate_initial_inventory()
        self._record_snapshot(self._barrier_tick, observed_seconds if observed_seconds is not None else self._initial_observed_seconds)
        return True

    def _validate_initial_inventory(self) -> None:
        self._initial_standing_by_slot.clear()
        self._initial_dead_keys.clear()
        self._initial_incomplete_slots.clear()
        self._partial_delivery_kinds.clear()
        self._inventory_contradictions.clear()

        initial_kind_counts: dict[str, int] = {k: 0 for k in RECONSTRUCTED_KINDS}
        initial_standing_kind_counts: dict[str, int] = {k: 0 for k in RECONSTRUCTED_KINDS}

        for key in sorted(self._initial_keys):
            kind, eidx = key
            if kind not in RECONSTRUCTED_KINDS:
                continue
            ent = self._entities.get(key)
            if not ent:
                continue
            initial_kind_counts[kind] += 1
            raw_team = ent.get("team")
            side = TEAM_NUM_TO_SIDE.get(raw_team)
            lane = ent.get("lane")
            if side is None:
                self._inventory_contradictions.append(
                    f"Initial {kind} entity {eidx} has missing/invalid team {raw_team!r}."
                )
                continue
            if lane not in EXPECTED_API_LANES:
                self._inventory_contradictions.append(
                    f"Unexpected/missing API lane {lane!r} for initial {kind} entity {eidx} on {side}."
                )
                continue
            if _is_standing(ent):
                self._initial_standing_by_slot.setdefault((side, kind, int(lane)), set()).add(eidx)
                initial_standing_kind_counts[kind] += 1
            elif _is_dead(ent):
                self._initial_dead_keys.add(key)
            else:
                missing_fields = [
                    name
                    for name, key_name in (("m_iHealth", "health"), ("m_lifeState", "life_state"))
                    if ent.get(key_name) is None
                ]
                reason = f"Initial {kind} entity {eidx} missing {', '.join(missing_fields) or 'vitals'}"
                self._initial_incomplete_slots.setdefault((side, kind, int(lane)), []).append(reason)

        for (side, kind, lane), ids in self._initial_standing_by_slot.items():
            expected = EXPECTED_PER_LANE[kind]
            if len(ids) > expected:
                self._inventory_contradictions.append(
                    f"Observed {len(ids)} standing {kind} entities in {side} lane {lane} (expected <= {expected})."
                )

        # Partial table delivery checks:
        # 1. If none of the three reconstructed tower tables delivered ANY initial entity (e.g. only t3 arrived),
        #    the initial snapshot cannot support missing-at-join across lane towers.
        if sum(initial_kind_counts.values()) == 0:
            self._inventory_contradictions.append(
                "Partial table delivery: zero Guardian/Walker/Base Guardian entities observed in initial keyframe."
            )
        else:
            # 2. Inner tower tables cannot be completely absent map-wide while an outer tier is standing.
            if initial_standing_kind_counts["t1"] > 0 and initial_kind_counts["t2"] == 0:
                self._partial_delivery_kinds.add("t2")
            if (initial_standing_kind_counts["t1"] > 0 or initial_standing_kind_counts["t2"] > 0) and initial_kind_counts["barrack"] == 0:
                self._partial_delivery_kinds.add("barrack")

    def apply_row(
        self,
        row: Mapping[str, Any],
        *,
        observed_seconds: float | None = None,
    ) -> bool:
        """Apply one causal objective row (same ordering & tombstone rules as LiveObjectiveTracker)."""
        kind = str(row.get("kind") or "")
        eidx_raw = row.get("entity_index")
        tick_raw = row.get("tick")
        if kind not in ("t1", "t2", "barrack", "t3") or eidx_raw is None or tick_raw is None:
            return False

        tick = int(tick_raw)
        eidx = int(eidx_raw)
        dt = str(row.get("delta_type") or "")
        order = DELTA_TYPE_ORDER.get(dt, 1)
        key = (kind, eidx)

        # Tombstone guard
        if key in self._tombstones:
            tomb_tick = self._tombstones[key]
            if dt != "create" or tick <= tomb_tick:
                return False
            del self._tombstones[key]
            self._last_entity_event.pop(key, None)

        # Per-entity monotonicity & same-tick ordering (create < update < delete)
        prev_ev = self._last_entity_event.get(key)
        if prev_ev is not None:
            prev_tick, prev_order = prev_ev
            if tick < prev_tick or (tick == prev_tick and order < prev_order):
                return False

        # Auto-validate initialization barrier once a strictly newer tick arrives after initial keyframe
        if self._initial_tick is None:
            self._initial_tick = tick
            if observed_seconds is not None:
                self._initial_observed_seconds = float(observed_seconds)
        elif not self._barrier_validated and tick > self._initial_tick and self._initial_keys:
            self._barrier_validated = True
            self._barrier_tick = tick
            if self._initial_observed_seconds is None and observed_seconds is not None:
                self._initial_observed_seconds = float(observed_seconds)
            self._validate_initial_inventory()

        prev = self._entities.get(key)
        was_standing = bool(prev is not None and _is_standing(prev))

        if dt == "delete":
            # Delete without prior hp<=0 or life_state!=0 is NOT confirmed destruction!
            if key not in self._confirmed_destroyed_keys and key not in self._initial_dead_keys:
                self._delete_without_death.append({
                    "kind": kind,
                    "entity_index": eidx,
                    "side": TEAM_NUM_TO_SIDE.get(prev.get("team")) if prev else None,
                    "lane": prev.get("lane") if prev else None,
                    "tick": tick,
                    "observed_seconds": observed_seconds,
                })
            self._entities.pop(key, None)
            self._tombstones[key] = tick
            self._last_entity_event[key] = (tick, DELTA_TYPE_ORDER["delete"])
        else:
            if dt == "create" and prev is not None and (
                (row.get("m_iTeamNum") is not None and prev.get("team") != int(row["m_iTeamNum"]))
                or (row.get("m_iLane") is not None and prev.get("lane") != int(row["m_iLane"]))
            ):
                prev = None
                was_standing = False

            merged = dict(prev) if prev is not None else {"kind": kind, "entity_index": eidx}
            merged["last_tick"] = tick
            if row.get("m_iTeamNum") is not None and not isinstance(row.get("m_iTeamNum"), bool):
                merged["team"] = int(row["m_iTeamNum"])
            if row.get("m_iHealth") is not None and not isinstance(row.get("m_iHealth"), bool):
                merged["health"] = int(row["m_iHealth"])
            if row.get("m_iMaxHealth") is not None and not isinstance(row.get("m_iMaxHealth"), bool):
                merged["max_health"] = int(row["m_iMaxHealth"])
            if row.get("m_lifeState") is not None and not isinstance(row.get("m_lifeState"), bool):
                merged["life_state"] = int(row["m_lifeState"])
            if row.get("m_iLane") is not None and not isinstance(row.get("m_iLane"), bool):
                merged["lane"] = int(row["m_iLane"])

            self._entities[key] = merged
            self._last_entity_event[key] = (tick, order)

            # Track initial keyframe membership vs unexpected later first appearance
            if not self._barrier_validated and tick == self._initial_tick:
                self._initial_keys.add(key)
            elif self._barrier_validated and kind in RECONSTRUCTED_KINDS and key not in self._initial_keys:
                # A previously absent tower appeared AFTER the initialization barrier!
                if not any(x["kind"] == kind and x["entity_index"] == eidx for x in self._later_first_appearances):
                    self._later_first_appearances.append({
                        "kind": kind,
                        "entity_index": eidx,
                        "side": TEAM_NUM_TO_SIDE.get(merged.get("team")),
                        "lane": merged.get("lane"),
                        "tick": tick,
                        "observed_seconds": observed_seconds,
                    })

            if was_standing and _is_dead(merged) and key not in self._confirmed_destroyed_keys:
                self._confirmed_destroyed_keys[key] = {
                    "kind": kind,
                    "entity_index": eidx,
                    "side": TEAM_NUM_TO_SIDE.get(merged.get("team")),
                    "lane": merged.get("lane"),
                    "tick": tick,
                    "observed_seconds": observed_seconds,
                    "stream_generation": self.stream_generation,
                }

        self._record_snapshot(tick, observed_seconds)
        return True

    def _build_unavailable_state(
        self,
        *,
        requested_tick: int | None,
        provenance: str,
        reason: str,
    ) -> dict[str, Any]:
        """Pure causal unavailable payload: NEVER reads current/future entity or death state."""
        empty_counts = {
            "team_a": {"guardians": None, "walkers": None, "base_guardian_statues": None, "patron_entity": None},
            "team_b": {"guardians": None, "walkers": None, "base_guardian_statues": None, "patron_entity": None},
        }
        per_lane_empty: dict[str, dict[str, dict[str, Any]]] = {"team_a": {}, "team_b": {}}
        for side in ("team_a", "team_b"):
            for kind in RECONSTRUCTED_KINDS:
                per_lane_empty[side][kind] = {
                    f"lane_{api_lane}": {
                        "api_lane": api_lane,
                        "meta_lane": API_LANE_TO_META_LANE[api_lane],
                        "state": "unknown",
                        "standing_now": None,
                        "standing_at_join": None,
                        "inferred_lost_before_join": None,
                        "observed_destroyed_after_join": None,
                        "destroyed_time_s": None,
                        "destroyed_before_seconds_bound": None,
                        "unexplained_delete": False,
                        "incomplete_observation": False,
                    }
                    for api_lane in EXPECTED_API_LANES
                }
        return {
            "rule_version": RULE_VERSION,
            "stream_generation": self.stream_generation,
            "requested_tick": int(requested_tick) if requested_tick is not None else None,
            "observed_tick": None,
            "observed_seconds": None,
            "initialization_barrier_validated": False,
            "initialization_barrier_tick": None,
            "join_observed_seconds_bound": None,
            "game_mode": self.game_mode,
            "game_mode_verified_normal": self.game_mode == NORMAL_GAME_MODE,
            "verification_state": "unknown",
            "provenance": provenance,
            "blocker_reason": reason,
            "completeness_verified": False,
            "ml_ready": False,
            "contradiction_detected": False,
            "later_first_appearances": [],
            "delete_without_death_count": 0,
            "inventory_contradictions": [],
            "incomplete_slots": [],
            "partial_delivery_kinds": [],
            "observation_only": {
                "observed_standing": copy.deepcopy(empty_counts),
                "observed_destroyed_in_session": copy.deepcopy(empty_counts),
            },
            "inferred_view": None,
            "per_lane": per_lane_empty,
            "unavailable_structures": {
                "shrines": "unknown (not observed in 4-table objective stream)",
                "patron_phase": "unknown (CNPC_Boss_Tier3 death occurs at Core destruction, not Patron Stage 1)",
            },
        }

    def _build_state(self, tick: int | None, observed_seconds: float | None) -> dict[str, Any]:
        # 1. Always compute observation-only counts (never inferred)
        obs_standing = {
            "team_a": {"guardians": 0, "walkers": 0, "base_guardian_statues": 0, "patron_entity": 0},
            "team_b": {"guardians": 0, "walkers": 0, "base_guardian_statues": 0, "patron_entity": 0},
        }
        standing_by_slot: dict[tuple[str, str, int], int] = {}
        dead_at_join_by_slot: dict[tuple[str, str, int], int] = {}
        runtime_incomplete_slots: dict[tuple[str, str, int], list[str]] = {
            k: list(v) for k, v in self._initial_incomplete_slots.items()
        }
        runtime_contradictions = list(self._inventory_contradictions)

        for (kind, eidx), ent in self._entities.items():
            raw_team = ent.get("team")
            side = TEAM_NUM_TO_SIDE.get(raw_team)
            lane = ent.get("lane")
            if side is None:
                if kind in RECONSTRUCTED_KINDS:
                    runtime_contradictions.append(
                        f"Runtime {kind} entity {eidx} has missing/invalid team {raw_team!r}."
                    )
                continue
            if kind in RECONSTRUCTED_KINDS and lane not in EXPECTED_API_LANES:
                runtime_contradictions.append(
                    f"Runtime {kind} entity {eidx} on {side} has unexpected/missing API lane {lane!r}."
                )
                continue

            if _is_standing(ent):
                if kind == "t1":
                    obs_standing[side]["guardians"] += 1
                elif kind == "t2":
                    obs_standing[side]["walkers"] += 1
                elif kind == "barrack":
                    obs_standing[side]["base_guardian_statues"] += 1
                elif kind == "t3":
                    obs_standing[side]["patron_entity"] += 1
                if kind in RECONSTRUCTED_KINDS and lane in EXPECTED_API_LANES:
                    slot_key = (side, kind, int(lane))
                    standing_by_slot[slot_key] = standing_by_slot.get(slot_key, 0) + 1
            elif _is_incomplete_vitals(ent) and kind in RECONSTRUCTED_KINDS and lane in EXPECTED_API_LANES:
                slot_key = (side, kind, int(lane))
                runtime_incomplete_slots.setdefault(slot_key, []).append(
                    f"Entity {eidx} missing health or life_state at tick {tick}."
                )
            elif (kind, eidx) in self._initial_dead_keys and kind in RECONSTRUCTED_KINDS and lane in EXPECTED_API_LANES:
                slot_key = (side, kind, int(lane))
                dead_at_join_by_slot[slot_key] = dead_at_join_by_slot.get(slot_key, 0) + 1

        obs_destroyed_in_session = {
            "team_a": {"guardians": 0, "walkers": 0, "base_guardian_statues": 0, "patron_entity": 0},
            "team_b": {"guardians": 0, "walkers": 0, "base_guardian_statues": 0, "patron_entity": 0},
        }
        obs_dest_by_slot: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
        for d in self._confirmed_destroyed_keys.values():
            side = d.get("side")
            kind = d.get("kind")
            if side not in ("team_a", "team_b"):
                continue
            if kind == "t1":
                obs_destroyed_in_session[side]["guardians"] += 1
            elif kind == "t2":
                obs_destroyed_in_session[side]["walkers"] += 1
            elif kind == "barrack":
                obs_destroyed_in_session[side]["base_guardian_statues"] += 1
            elif kind == "t3":
                obs_destroyed_in_session[side]["patron_entity"] += 1
            if kind in RECONSTRUCTED_KINDS and d.get("lane") in EXPECTED_API_LANES:
                obs_dest_by_slot.setdefault((side, kind, int(d["lane"])), []).append(dict(d))

        for (side, kind, lane), cnt in standing_by_slot.items():
            if cnt > EXPECTED_PER_LANE[kind]:
                runtime_contradictions.append(
                    f"Runtime standing count {cnt} exceeds expected {EXPECTED_PER_LANE[kind]} for {side} {kind} lane {lane}."
                )

        # Determine whether missing-at-join inference is conditionally supported
        inference_allowed = True
        provenance = "missing_at_join_assumption"
        verification_state = "inferred_conditional"
        blocker_reason: str | None = None

        if not self._barrier_validated:
            inference_allowed = False
            provenance = "awaiting_initialization_barrier"
            verification_state = "unknown"
            blocker_reason = "Waiting for initial keyframe tick batch to complete before inferring absent towers."
        elif self.game_mode is None:
            inference_allowed = False
            provenance = "game_mode_unverified"
            verification_state = "unknown"
            blocker_reason = "Game mode (m_eGameMode) is not verified; 3-lane Normal inventory cannot be assumed."
        elif self.game_mode != NORMAL_GAME_MODE:
            inference_allowed = False
            provenance = "unsupported_game_mode"
            verification_state = "unknown"
            blocker_reason = f"Game mode {self.game_mode} is not Normal 3-lane mode ({NORMAL_GAME_MODE}); missing-at-join disabled."
        elif self._later_first_appearances:
            inference_allowed = False
            provenance = "contradicted_by_later_appearance"
            verification_state = "unknown"
            blocker_reason = "A previously absent tower entity first appeared after the initialization barrier; initial completeness contradicted."
        elif runtime_contradictions:
            inference_allowed = False
            provenance = "inventory_contradiction"
            verification_state = "unknown"
            blocker_reason = runtime_contradictions[0]

        delete_without_death_slots = {
            (d.get("side"), d.get("kind"), d.get("lane"))
            for d in self._delete_without_death
            if d.get("side") and d.get("kind") in RECONSTRUCTED_KINDS and d.get("lane") in EXPECTED_API_LANES
        }
        blocked_kinds = (set(RECONSTRUCTED_KINDS) - self._subscribed_kinds) | self._partial_delivery_kinds

        per_lane_status: dict[str, dict[str, dict[str, Any]]] = {"team_a": {}, "team_b": {}}
        inferred_totals: dict[str, dict[str, Any]] | None = None
        any_withheld_slot = False
        any_known_inferred_total = False

        if inference_allowed:
            inferred_totals = {}
            for side in ("team_a", "team_b"):
                t1_pre = t1_obs = t1_stand = t1_unk = 0
                t2_pre = t2_obs = t2_stand = t2_unk = 0
                barrack_statue_pre = barrack_statue_obs = barrack_statue_stand = barrack_statue_unk = 0
                base_groups_lost: int | None = 0
                base_groups_unknown = 0

                for kind in RECONSTRUCTED_KINDS:
                    per_lane_status[side][kind] = {}
                    expected = EXPECTED_PER_LANE[kind]
                    kind_blocked = kind in blocked_kinds
                    for api_lane in EXPECTED_API_LANES:
                        slot_key = (side, kind, api_lane)
                        meta_lane = API_LANE_TO_META_LANE[api_lane]
                        init_standing = len(self._initial_standing_by_slot.get(slot_key, set()))
                        cur_standing = standing_by_slot.get(slot_key, 0)
                        post_dests = obs_dest_by_slot.get(slot_key, [])
                        obs_post_cnt = len(post_dests)
                        has_unexplained_del = slot_key in delete_without_death_slots
                        has_incomplete = slot_key in runtime_incomplete_slots

                        if kind_blocked or has_unexplained_del or has_incomplete:
                            slot_state = "unknown"
                            inferred_pre = None
                            destroyed_time_s = None
                            bound_s = None
                            any_withheld_slot = True
                        else:
                            # Entities missing (or already dead) at join = expected - init_standing
                            missing_at_join = max(0, expected - init_standing)
                            inferred_pre = missing_at_join
                            if cur_standing == expected:
                                slot_state = "observed_standing"
                                destroyed_time_s = None
                                bound_s = None
                            elif cur_standing == 0 and obs_post_cnt > 0 and missing_at_join == 0:
                                slot_state = "observed_destroyed"
                                latest_d = max(post_dests, key=lambda x: x["tick"])
                                destroyed_time_s = latest_d.get("observed_seconds")
                                bound_s = None
                            elif cur_standing == 0 and obs_post_cnt == 0 and missing_at_join == expected:
                                slot_state = "inferred_destroyed_before_join"
                                destroyed_time_s = None  # NEVER fabricate join time or 0
                                bound_s = self._initial_observed_seconds
                            elif cur_standing == 0 and (missing_at_join + obs_post_cnt >= expected):
                                # Mix: e.g. 1 barrack statue missing before join + 1 observed destroyed after join
                                slot_state = "observed_destroyed"
                                latest_d = max(post_dests, key=lambda x: x["tick"])
                                destroyed_time_s = latest_d.get("observed_seconds")
                                bound_s = None
                            elif kind == "barrack" and cur_standing == 1:
                                # 1 statue still standing -> lane BarrackBoss group is NOT lost yet!
                                slot_state = "observed_standing_partial_statues"
                                destroyed_time_s = None
                                bound_s = self._initial_observed_seconds if missing_at_join > 0 else None
                            else:
                                slot_state = "unknown"
                                inferred_pre = None
                                destroyed_time_s = None
                                bound_s = None
                                any_withheld_slot = True

                        per_lane_status[side][kind][f"lane_{api_lane}"] = {
                            "api_lane": api_lane,
                            "meta_lane": meta_lane,
                            "state": slot_state,
                            "standing_now": cur_standing,
                            "standing_at_join": init_standing if not (kind_blocked or has_incomplete) else None,
                            "inferred_lost_before_join": inferred_pre,
                            "observed_destroyed_after_join": obs_post_cnt,
                            "destroyed_time_s": destroyed_time_s,
                            "destroyed_before_seconds_bound": bound_s,
                            "unexplained_delete": has_unexplained_del,
                            "incomplete_observation": has_incomplete,
                        }

                        if kind == "t1":
                            if inferred_pre is None:
                                t1_unk += 1
                            else:
                                t1_pre += inferred_pre
                                t1_obs += obs_post_cnt
                                t1_stand += cur_standing
                        elif kind == "t2":
                            if inferred_pre is None:
                                t2_unk += 1
                            else:
                                t2_pre += inferred_pre
                                t2_obs += obs_post_cnt
                                t2_stand += cur_standing
                        elif kind == "barrack":
                            if inferred_pre is None:
                                barrack_statue_unk += expected
                                base_groups_unknown += 1
                            else:
                                barrack_statue_pre += inferred_pre
                                barrack_statue_obs += obs_post_cnt
                                barrack_statue_stand += cur_standing
                                # Paired base_lost increments ONLY when BOTH statues in the lane are gone (cur_standing == 0)
                                if cur_standing == 0 and base_groups_lost is not None:
                                    base_groups_lost += 1

                if base_groups_unknown > 0:
                    base_groups_lost = None

                g_lost = (t1_pre + t1_obs) if t1_unk == 0 else None
                w_lost = (t2_pre + t2_obs) if t2_unk == 0 else None
                if g_lost is not None or w_lost is not None or base_groups_lost is not None:
                    any_known_inferred_total = True

                inferred_totals[side] = {
                    "guardian_lost": g_lost,
                    "guardian_breakdown": {
                        "observed_standing": t1_stand,
                        "inferred_destroyed_before_join": t1_pre if t1_unk == 0 else None,
                        "observed_destroyed_after_join": t1_obs,
                        "unknown_lanes": t1_unk,
                    },
                    "walker_lost": w_lost,
                    "walker_breakdown": {
                        "observed_standing": t2_stand,
                        "inferred_destroyed_before_join": t2_pre if t2_unk == 0 else None,
                        "observed_destroyed_after_join": t2_obs,
                        "unknown_lanes": t2_unk,
                    },
                    "base_lost_paired": base_groups_lost,
                    "base_guardian_statues_lost": (barrack_statue_pre + barrack_statue_obs) if barrack_statue_unk == 0 else None,
                    "base_breakdown": {
                        "standing_statues": barrack_statue_stand,
                        "inferred_statues_before_join": barrack_statue_pre if barrack_statue_unk == 0 else None,
                        "observed_statues_after_join": barrack_statue_obs,
                        "unknown_lanes": base_groups_unknown,
                        "unit_note": "base_lost_paired counts full 2-statue lane clears (0-3), matching bulk/features.py BarrackBossLane{L}.",
                    },
                    "shrine_lost": None,
                    "patron_stage1_lost": None,
                }

            if any_withheld_slot:
                if not any_known_inferred_total:
                    verification_state = "unknown"
                    provenance = "incomplete_or_partial_inventory"
                    blocker_reason = "All reconstructed tower classes had incomplete entity vitals, unexplained deletes, or partial table delivery."
                    inferred_totals = None
                else:
                    verification_state = "inferred_partial"
                    provenance = "missing_at_join_partial_incomplete"
                    blocker_reason = "One or more tower slots had incomplete health/life_state, unexplained deletes, or partial table delivery; affected inferred counts are withheld as unknown."
        else:
            for side in ("team_a", "team_b"):
                for kind in RECONSTRUCTED_KINDS:
                    per_lane_status[side][kind] = {
                        f"lane_{api_lane}": {
                            "api_lane": api_lane,
                            "meta_lane": API_LANE_TO_META_LANE[api_lane],
                            "state": "observed_standing" if standing_by_slot.get((side, kind, api_lane), 0) > 0 else "unknown",
                            "standing_now": standing_by_slot.get((side, kind, api_lane), 0),
                            "standing_at_join": None,
                            "inferred_lost_before_join": None,
                            "observed_destroyed_after_join": len(obs_dest_by_slot.get((side, kind, api_lane), [])),
                            "destroyed_time_s": None,
                            "destroyed_before_seconds_bound": None,
                            "unexplained_delete": (side, kind, api_lane) in delete_without_death_slots,
                            "incomplete_observation": (side, kind, api_lane) in runtime_incomplete_slots,
                        }
                        for api_lane in EXPECTED_API_LANES
                    }

        incomplete_slot_list = [
            {"side": s, "kind": k, "api_lane": l, "reasons": list(rs)}
            for (s, k, l), rs in sorted(runtime_incomplete_slots.items())
        ]

        return {
            "rule_version": RULE_VERSION,
            "stream_generation": self.stream_generation,
            "requested_tick": int(tick) if tick is not None else None,
            "observed_tick": tick,
            "observed_seconds": observed_seconds,
            "initialization_barrier_validated": self._barrier_validated,
            "initialization_barrier_tick": self._barrier_tick,
            "join_observed_seconds_bound": self._initial_observed_seconds,
            "game_mode": self.game_mode,
            "game_mode_verified_normal": self.game_mode == NORMAL_GAME_MODE,
            "verification_state": verification_state,
            "provenance": provenance,
            "blocker_reason": blocker_reason,
            "completeness_verified": False,  # ALWAYS False under assumption-based reconstruction
            "ml_ready": False,  # Never unlocks frozen additive HGB (Shrines/Patron/cadence remain gated)
            "contradiction_detected": bool(self._later_first_appearances or runtime_contradictions),
            "later_first_appearances": copy.deepcopy(self._later_first_appearances),
            "delete_without_death_count": len(self._delete_without_death),
            "inventory_contradictions": list(runtime_contradictions),
            "incomplete_slots": incomplete_slot_list,
            "partial_delivery_kinds": sorted(blocked_kinds),
            "observation_only": {
                "observed_standing": obs_standing,
                "observed_destroyed_in_session": obs_destroyed_in_session,
            },
            "inferred_view": inferred_totals,
            "per_lane": per_lane_status,
            "unavailable_structures": {
                "shrines": "unknown (not observed in 4-table objective stream)",
                "patron_phase": "unknown (CNPC_Boss_Tier3 death occurs at Core destruction, not Patron Stage 1)",
            },
        }

    def _record_snapshot(self, tick: int, observed_seconds: float | None) -> None:
        snap = self._build_state(int(tick), observed_seconds)
        if self._history_ticks and int(tick) == self._history_ticks[-1]:
            self._history_states[-1] = snap
        elif not self._history_ticks or int(tick) > self._history_ticks[-1]:
            self._history_ticks.append(int(tick))
            self._history_states.append(snap)
            if len(self._history_ticks) > self._max_history:
                self._history_ticks.pop(0)
                self._history_states.pop(0)
                self._history_pruned = True
        else:
            # Older valid distinct-entity row; update latest snapshot without leaking backward
            self._history_states[-1] = snap

    def reconstruct_at_tick(self, target_tick: int | None = None) -> dict[str, Any]:
        """Return causal reconstruction state at or before ``target_tick``."""
        if not self._history_ticks:
            return self._build_unavailable_state(
                requested_tick=target_tick,
                provenance="awaiting_observations",
                reason="No objective observations have been recorded yet.",
            )
        if target_tick is None:
            return copy.deepcopy(self._history_states[-1])
        req = int(target_tick)
        idx = bisect_right(self._history_ticks, req) - 1
        if idx < 0:
            if self._history_pruned:
                return self._build_unavailable_state(
                    requested_tick=req,
                    provenance="history_pruned_before_tick",
                    reason=(
                        f"Requested tick {req} predates retained history window "
                        f"(earliest retained tick {self._history_ticks[0]})."
                    ),
                )
            return self._build_unavailable_state(
                requested_tick=req,
                provenance="no_history_at_tick",
                reason=(
                    f"Requested tick {req} predates first objective observation "
                    f"(tick {self._history_ticks[0]})."
                ),
            )
        out = copy.deepcopy(self._history_states[idx])
        out["requested_tick"] = req
        return out
