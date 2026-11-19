"""Shared live and historical causal semantics, time-origin contract, and feature adapter.

No network calls, model training, or disk writes occur on import.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .decoding import (
    TIME_ORIGIN_MATCH_RELATIVE,
    TIME_ORIGIN_SERVER_ABSOLUTE,
    VALID_TIME_ORIGINS,
    BinaryDecodeError,
    ClockContext,
    ControllerUpgradesSpec,
    ItemCatalog,
    PlayerInventoryState,
    PlayerLifeState,
    TimingSemanticsSpec,
    decode_connected_state,
    decode_game_state,
    decode_uint_array,
    parse_optional_bool,
    parse_optional_float,
    parse_optional_int,
)

LIVE_TEAM_SIDES: dict[int, str] = {2: "team_a", 3: "team_b"}
CORE_STAT_FIELDS: tuple[str, ...] = ("souls", "kills", "deaths", "assists")
INVENTORY_TIERS: tuple[int, ...] = (1, 2, 3, 4)

# Source 2 Citadel EGameState values observed in match 139660720 & live 139677582:
# 6 = PreGameWait, 7 = GameInProgress, 8 = PostGame, 11 (0x0b) = MatchEnded/Shutdown.
GAME_STATE_PREGAME = 6
GAME_STATE_IN_PROGRESS = 7
GAME_STATE_POSTGAME = 8

FORBIDDEN_FEATURE_COLUMNS: frozenset[str] = frozenset({
    "match_id",
    "team_a_win",
    "winning_team",
    "start_time_utc",
    "duration_s",
    "split",
    "partition",
    "retrieved_at_utc",
})


@dataclass(frozen=True)
class SourceTimeOriginSpec:
    """Explicit time-origin contract separating historical normalized ticks from live server ticks."""

    time_origin: str
    source_kind: str
    tick_rate: float = 64.0
    notes: str = ""

    def __post_init__(self) -> None:
        if self.time_origin not in VALID_TIME_ORIGINS:
            raise ValueError(f"Unsupported time_origin {self.time_origin!r}")
        if self.tick_rate <= 0:
            raise ValueError(f"tick_rate must be positive, got {self.tick_rate}")


HISTORICAL_TIME_ORIGIN = SourceTimeOriginSpec(
    time_origin=TIME_ORIGIN_MATCH_RELATIVE,
    source_kind="hosted_demo_sql",
    notes="Hosted /v1/matches/demo/query normalizes tick=0 to game_start_time; engine timestamps remain absolute.",
)
LIVE_TIME_ORIGIN = SourceTimeOriginSpec(
    time_origin=TIME_ORIGIN_SERVER_ABSOLUTE,
    source_kind="live_sse_stream",
    notes="Live /v1/matches/demo/live/query emits raw absolute server ticks; elapsed = engine_time - game_start_time.",
)


def build_clock_context(
    rules: Mapping[str, Any],
    tick: int,
    *,
    tick_rate: float = 64.0,
    time_origin: str = TIME_ORIGIN_MATCH_RELATIVE,
) -> tuple[ClockContext, int] | None:
    """Construct a causal ``ClockContext`` from a ``CCitadelGameRulesProxy`` row and target tick."""
    if time_origin not in VALID_TIME_ORIGINS:
        raise ValueError(f"Unsupported time_origin {time_origin!r}")
    game_start = parse_optional_float(rules.get("game_start_time"))
    if game_start is None:
        return None
    paused = bool(parse_optional_bool(rules.get("paused")) or parse_optional_bool(rules.get("server_paused")))
    pause_start = parse_optional_int(rules.get("pause_start_tick")) or 0
    total_paused = parse_optional_int(rules.get("total_paused_ticks")) or 0
    clock_sec = parse_optional_float(rules.get("clock_seconds"))
    rules_tick = parse_optional_int(rules.get("tick"))
    if rules_tick is None:
        return None
    try:
        game_state = decode_game_state(rules.get("game_state"))
    except BinaryDecodeError:
        game_state = None

    effective_tick = tick
    if paused and pause_start > 0:
        if time_origin == TIME_ORIGIN_MATCH_RELATIVE:
            start_ticks = round(game_start * tick_rate)
            rel_pause = pause_start - start_ticks if pause_start >= start_ticks else pause_start
            if rel_pause > 0:
                effective_tick = min(tick, rel_pause)
        else:
            effective_tick = min(tick, pause_start)

    if time_origin == TIME_ORIGIN_MATCH_RELATIVE:
        elapsed = (effective_tick - total_paused) / tick_rate
    else:
        elapsed = (effective_tick - total_paused) / tick_rate - game_start

    ctx = ClockContext(
        tick=tick,
        tick_rate=tick_rate,
        elapsed_seconds=round(elapsed, 6),
        game_start_time=game_start,
        total_paused_ticks=total_paused,
        paused=paused,
        pause_start_tick=pause_start,
        clock_seconds=clock_sec,
        time_origin=time_origin,
        game_state=game_state,
    )
    return ctx, tick - rules_tick


def is_causal_in_progress_clock(
    clock: ClockContext,
    *,
    duration_s: int | None = None,
    require_in_progress_game_state: bool = True,
) -> bool:
    """Determine causally whether a snapshot tick is in-progress and within an optional duration window.

    When ``clock.game_state`` is present, ``game_state >= 8`` (post-game/ended) is excluded
    causally and ``game_state < 7`` (pre-game) is excluded when ``require_in_progress_game_state=True``.
    In offline dataset mode, ``duration_s`` (e.g. integer-floored ``metadata.duration_s``) MUST also
    be enforced strictly as ``elapsed_seconds < float(duration_s)`` even when ``game_state == 7``
    so post-duration rows like ``1214.078 >= 1214`` never fail ``training.load_dataset()`` checks.
    Live callers pass ``duration_s=None`` and rely purely on causal ``game_state``.
    """
    if clock.elapsed_seconds is None or clock.elapsed_seconds < 0.0:
        return False
    if duration_s is not None and clock.elapsed_seconds >= float(duration_s):
        return False
    if clock.game_state is not None:
        if clock.game_state >= GAME_STATE_POSTGAME:
            return False
        if require_in_progress_game_state and clock.game_state != GAME_STATE_IN_PROGRESS:
            return False
        return True
    return True


def build_verified_life_semantics_spec(
    *,
    source_reference: str = "139660720+139624763+139653302+139677582_paused_adjusted_proof",
    allow_controller_alive_fallback: bool = False,
) -> TimingSemanticsSpec:
    """Return the empirically verified paused-adjusted ``TimingSemanticsSpec``.

    Post-pause death/respawn edges align within 0.046875s using
    ``paused_adjusted_server_time`` (proven 28/28 across 139624763 and 139653302).
    Because active pauses only observed alive players in empirical replays,
    ``fail_closed_dead_while_paused=True`` keeps dead or active-timer states
    fail-closed (``alive=None, respawn_remaining_s=None``) while ``clock.paused`` is True.
    """
    return TimingSemanticsSpec(
        verified=True,
        source_reference=source_reference,
        alive_life_states=frozenset({0}),
        dead_life_states=frozenset({2}),
        respawn_time_basis="paused_adjusted_server_time",
        allow_positive_controller_health_as_alive=False,
        allow_controller_alive_fallback=bool(allow_controller_alive_fallback),
        require_unpaused=False,
        fail_closed_dead_while_paused=True,
    )


def build_unpaused_life_semantics_spec(
    *,
    source_reference: str = "139660720+139677582_unpaused_proof",
    allow_controller_alive_fallback: bool = False,
) -> TimingSemanticsSpec:
    """Return a fail-closed unpaused TimingSemanticsSpec verified on 139660720 and live 139677582.

    Refuses paused ticks (``require_unpaused=True``) until a paused replay probe verifies
    ``m_flRespawnTime`` and ``m_nPauseStartTick`` behavior across pauses.
    """
    return TimingSemanticsSpec(
        verified=True,
        source_reference=source_reference,
        alive_life_states=frozenset({0}),
        dead_life_states=frozenset({2}),
        respawn_time_basis="paused_adjusted_server_time",
        allow_positive_controller_health_as_alive=False,
        allow_controller_alive_fallback=bool(allow_controller_alive_fallback),
        require_unpaused=True,
    )


def build_connected_upgrades_spec(
    *,
    source_reference: str = "139660720_m_vecUpgrades_connected_proof_2895_of_2895",
) -> ControllerUpgradesSpec:
    """Return ControllerUpgradesSpec for ``m_vecUpgrades`` guarded by ``m_iConnected == 0``."""
    return ControllerUpgradesSpec(
        verified=True,
        source_reference=source_reference,
        element_width=8,
        schema_is_blob=False,
        require_connected=True,
        allow_unknown_ids=False,
        slot_positions_verified=False,
    )


class CausalFeatureAdapter:
    """Shared causal feature & normalized player assembler for historical and live snapshots."""

    @staticmethod
    def normalize_player(
        *,
        slot: int,
        entity_index: int,
        team: int,
        hero_id: int,
        core_vals: Mapping[str, int],
        raw_gold: int | None,
        unspent_verified: int | None,
        unspent_avail: str,
        ctrl_alive_raw: bool | None,
        connected_state: int | None,
        controller_stale: bool,
        raw_upgrade_count: int | None,
        raw_controller_upgrades_count: int | None,
        pawn_linked: bool,
        pawn_entity_index: int | None,
        pawn_link_strategy: str,
        pawn_observer_suspect: bool,
        life: PlayerLifeState,
        inventory: PlayerInventoryState,
    ) -> dict[str, Any]:
        """Produce one normalized player dict compatible with core_items.py and model.py."""
        return {
            "slot": slot,
            "entity_index": entity_index,
            "team": team,
            "side": LIVE_TEAM_SIDES[team],
            "hero_id": hero_id,
            "souls": core_vals["souls"],
            "kills": core_vals["kills"],
            "deaths": core_vals["deaths"],
            "assists": core_vals["assists"],
            "alive": life.alive,
            "respawn_remaining_s": life.respawn_remaining_s,
            "connected_state": connected_state,
            "controller_stale": controller_stale,
            "controller_gold_raw": raw_gold,
            "controller_alive_raw": ctrl_alive_raw,
            "unspent_souls": unspent_verified,
            "unspent_souls_availability": unspent_avail,
            "raw_upgrade_count": raw_upgrade_count,
            "raw_controller_upgrades_count": raw_controller_upgrades_count,
            "pawn_linked": pawn_linked,
            "pawn_entity_index": pawn_entity_index,
            "pawn_link_strategy": pawn_link_strategy,
            "pawn_observer_suspect": pawn_observer_suspect,
            "life": life.to_dict(),
            "inventory": inventory.to_dict(),
        }

    @staticmethod
    def compute_features(
        players: Sequence[Mapping[str, Any]],
        clock: ClockContext,
        *,
        earlier_snapshot: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compute all 80 causal allowlisted features + non-feature diagnostics without fabricating nulls."""
        row: dict[str, Any] = {
            "elapsed_seconds": clock.elapsed_seconds,
            "is_paused": int(clock.paused),
        }
        earlier_by_slot = (
            {p["slot"]: p for p in earlier_snapshot["players"]}
            if earlier_snapshot is not None
            else {}
        )
        interval = (
            (clock.elapsed_seconds - earlier_snapshot["observed_seconds"])
            if earlier_snapshot is not None and clock.elapsed_seconds is not None
            else None
        )

        for team_id, side in LIVE_TEAM_SIDES.items():
            roster = sorted(
                (p for p in players if p["team"] == team_id),
                key=lambda p: (-p["souls"], p["slot"]),
            )
            for col in CORE_STAT_FIELDS:
                row[f"{side}_{col}"] = sum(p[col] for p in roster)
            total_souls = row[f"{side}_souls"]
            row[f"{side}_soul_spread"] = roster[0]["souls"] - roster[-1]["souls"]

            for rank, player in enumerate(roster, 1):
                prefix = f"{side}_rank_{rank}"
                row[f"{prefix}_souls"] = player["souls"]
                row[f"{prefix}_soul_share"] = round(player["souls"] / total_souls, 8) if total_souls else None
                prev = earlier_by_slot.get(player["slot"])
                if prev and interval and interval > 0 and prev["team"] == player["team"]:
                    row[f"{prefix}_soul_growth_per_minute"] = round(
                        (player["souls"] - prev["souls"]) * 60.0 / interval, 6
                    )
                else:
                    row[f"{prefix}_soul_growth_per_minute"] = None

            unspent_vals = [p["unspent_souls"] for p in roster if p["unspent_souls"] is not None]
            row[f"{side}_unspent_souls_known_count"] = len(unspent_vals)
            row[f"{side}_unspent_souls"] = sum(unspent_vals) if len(unspent_vals) == 6 else None

            life_known = [p for p in roster if p["life"]["alive"] is not None]
            row[f"{side}_alive_known_count"] = len(life_known)
            if len(life_known) == 6:
                alive_players = [p for p in roster if p["life"]["alive"] is True]
                dead_players = [p for p in roster if p["life"]["alive"] is False]
                row[f"{side}_alive_count"] = len(alive_players)
                row[f"{side}_dead_count"] = len(dead_players)
                row[f"{side}_dead_unavailable_souls"] = sum(p["souls"] for p in dead_players)
                dead_timers = [p["life"]["respawn_remaining_s"] for p in dead_players]
                if all(t is not None for t in dead_timers):
                    row[f"{side}_respawn_total_s"] = round(sum(float(t) for t in dead_timers), 3)
                else:
                    row[f"{side}_respawn_total_s"] = None
            else:
                row[f"{side}_alive_count"] = None
                row[f"{side}_dead_count"] = None
                row[f"{side}_dead_unavailable_souls"] = None
                row[f"{side}_respawn_total_s"] = None

            inv_verified = [p for p in roster if p["inventory"]["availability"] == "verified"]
            row[f"{side}_inventory_known_count"] = len(inv_verified)
            if len(inv_verified) == 6:
                counts = [p["inventory"]["owned_item_count"] for p in roster]
                values = [p["inventory"]["owned_item_value"] for p in roster]
                tier_dicts = [p["inventory"].get("tier_counts") for p in roster]
                row[f"{side}_owned_item_count"] = sum(counts) if all(c is not None for c in counts) else None
                row[f"{side}_owned_item_value"] = sum(values) if all(v is not None for v in values) else None
                if all(isinstance(td, Mapping) for td in tier_dicts):
                    for tier in INVENTORY_TIERS:
                        row[f"{side}_owned_tier_{tier}_count"] = sum(
                            int(td.get(tier, td.get(str(tier), 0)) or 0) for td in tier_dicts
                        )
                else:
                    for tier in INVENTORY_TIERS:
                        row[f"{side}_owned_tier_{tier}_count"] = None
            else:
                row[f"{side}_owned_item_count"] = None
                row[f"{side}_owned_item_value"] = None
                for tier in INVENTORY_TIERS:
                    row[f"{side}_owned_tier_{tier}_count"] = None

        for col in CORE_STAT_FIELDS:
            row[f"{col}_difference"] = row[f"team_a_{col}"] - row[f"team_b_{col}"]

        diff_pairs = (
            ("alive_count_difference", "team_a_alive_count", "team_b_alive_count"),
            ("respawn_total_s_difference", "team_a_respawn_total_s", "team_b_respawn_total_s"),
            ("dead_unavailable_souls_difference", "team_a_dead_unavailable_souls", "team_b_dead_unavailable_souls"),
            ("owned_item_count_difference", "team_a_owned_item_count", "team_b_owned_item_count"),
            ("owned_item_value_difference", "team_a_owned_item_value", "team_b_owned_item_value"),
            ("unspent_souls_difference", "team_a_unspent_souls", "team_b_unspent_souls"),
        )
        for diff_key, a_key, b_key in diff_pairs:
            a_val = row[a_key]
            b_val = row[b_key]
            row[diff_key] = (a_val - b_val) if (a_val is not None and b_val is not None) else None

        a_t3 = row["team_a_owned_tier_3_count"]
        a_t4 = row["team_a_owned_tier_4_count"]
        b_t3 = row["team_b_owned_tier_3_count"]
        b_t4 = row["team_b_owned_tier_4_count"]
        if None not in (a_t3, a_t4, b_t3, b_t4):
            row["owned_tier_3_plus_difference"] = (a_t3 + a_t4) - (b_t3 + b_t4)
        else:
            row["owned_tier_3_plus_difference"] = None

        assert FORBIDDEN_FEATURE_COLUMNS.isdisjoint(row.keys())
        return row

    @staticmethod
    def evaluate_players_freshness(
        players: Sequence[Mapping[str, Any]],
        clock: ClockContext | None = None,
    ) -> dict[str, Any]:
        """Evaluate canonical frame quality without dropping disconnected players or altering model allowlist.

        ``m_PlayerDataGlobal`` freezes while ``m_iConnected != 0`` (including souls, KDA, and gold).
        Frames with any disconnected controller remain in raw telemetry with all 12 players kept,
        but are flagged ``causal_core_fresh=False`` and ``invalid_reasons=['mandatory_core_stale']``
        so live inference and training datasets reject/exclude stale frames identically.
        """
        disconnected_slots = sorted(
            int(p["slot"])
            for p in players
            if p.get("slot") is not None
            and (
                bool(p.get("controller_stale"))
                or (p.get("connected_state") is not None and int(p["connected_state"]) != 0)
            )
        )
        invalid_reasons: list[str] = []
        if disconnected_slots:
            invalid_reasons.append("mandatory_core_stale")
        if clock is not None and clock.game_state is not None and clock.game_state >= GAME_STATE_POSTGAME:
            invalid_reasons.append("postgame_state")
        causal_core_fresh = len(disconnected_slots) == 0
        return {
            "core_structurally_complete": len(players) == 12,
            "causal_core_fresh": causal_core_fresh,
            "core_complete": causal_core_fresh,
            "valid_for_ml": len(invalid_reasons) == 0,
            "invalid_reasons": invalid_reasons,
            "disconnected_slots": disconnected_slots,
            "disconnected_controller_count": len(disconnected_slots),
        }

    @classmethod
    def evaluate_sample_validity(cls, sample: Mapping[str, Any]) -> dict[str, Any]:
        """Apply the canonical frame validity check to a reconstructed snapshot dict."""
        players = sample.get("players") or ()
        freshness = cls.evaluate_players_freshness(players)
        cov = sample.get("feature_coverage") if isinstance(sample.get("feature_coverage"), Mapping) else {}
        reasons = list(freshness["invalid_reasons"])
        for extra in cov.get("invalid_reasons") or ():
            if extra not in reasons:
                reasons.append(str(extra))
        if cov.get("causal_core_fresh") is False and "mandatory_core_stale" not in reasons:
            reasons.append("mandatory_core_stale")
        gs = sample.get("game_state") if sample.get("game_state") is not None else cov.get("game_state")
        if gs is not None and int(gs) >= GAME_STATE_POSTGAME and "postgame_state" not in reasons:
            reasons.append("postgame_state")
        return {
            "causal_core_fresh": ("mandatory_core_stale" not in reasons) and freshness["causal_core_fresh"],
            "valid_for_ml": len(reasons) == 0 and freshness["core_structurally_complete"],
            "invalid_reasons": reasons,
            "disconnected_slots": freshness["disconnected_slots"],
        }

    @staticmethod
    def _time_band_for_seconds(observed_seconds: float | None) -> str:
        if observed_seconds is None:
            return "unknown"
        t = float(observed_seconds)
        if t < 540.0:
            return "0-9"
        if t < 900.0:
            return "9-15"
        if t < 1200.0:
            return "15-20"
        if t < 1800.0:
            return "20-30"
        return "30+"

    @classmethod
    def filter_valid_training_samples(
        cls,
        samples: Sequence[Mapping[str, Any]],
    ) -> dict[str, Any]:
        """Exclude invalid frames (e.g. ``mandatory_core_stale``) deterministically & label-independently.

        Retains an auditable raw proof trace with counts and time coverage per exclusion reason
        without dropping disconnected players inside raw telemetry snapshots.
        """
        valid_samples: list[dict[str, Any]] = []
        excluded_trace: list[dict[str, Any]] = []
        excluded_counts_by_reason: Counter[str] = Counter()
        excluded_seconds_by_reason: dict[str, float] = {}
        excluded_bands_by_reason: dict[str, set[str]] = {}

        prev_obs: float | None = None
        for idx, sample in enumerate(samples):
            validity = cls.evaluate_sample_validity(sample)
            obs_val = parse_optional_float(sample.get("observed_seconds"))
            dt = 0.0
            if obs_val is not None:
                raw_step = parse_optional_float(sample.get("seconds_since_previous_sample"))
                if raw_step is not None and raw_step >= 0.0:
                    dt = raw_step
                elif prev_obs is not None and obs_val >= prev_obs:
                    dt = obs_val - prev_obs
                prev_obs = obs_val

            if validity["valid_for_ml"]:
                valid_samples.append(dict(sample))
                continue

            reasons = validity["invalid_reasons"] or ["invalid_sample"]
            band = cls._time_band_for_seconds(obs_val)
            for reason in reasons:
                excluded_counts_by_reason[reason] += 1
                excluded_seconds_by_reason[reason] = round(
                    excluded_seconds_by_reason.get(reason, 0.0) + dt,
                    4,
                )
                excluded_bands_by_reason.setdefault(reason, set()).add(band)

            excluded_trace.append({
                "raw_index": idx,
                "tick": sample.get("tick"),
                "observed_seconds": obs_val,
                "reasons": list(reasons),
                "disconnected_slots": list(validity["disconnected_slots"]),
            })

        total = len(samples)
        valid_count = len(valid_samples)
        excluded_count = total - valid_count
        time_coverage_by_reason = {
            reason: {
                "excluded_frame_count": int(excluded_counts_by_reason[reason]),
                "excluded_frame_fraction": round(excluded_counts_by_reason[reason] / total, 6) if total else 0.0,
                "excluded_seconds_approx": excluded_seconds_by_reason.get(reason, 0.0),
                "time_bands": sorted(excluded_bands_by_reason.get(reason, ())),
            }
            for reason in sorted(excluded_counts_by_reason)
        }
        return {
            "valid_samples": valid_samples,
            "raw_sample_count": total,
            "valid_sample_count": valid_count,
            "excluded_sample_count": excluded_count,
            "excluded_counts_by_reason": dict(sorted(excluded_counts_by_reason.items())),
            "excluded_time_coverage_by_reason": time_coverage_by_reason,
            "excluded_frames_trace": excluded_trace,
        }


def verify_cached_replay_semantics(
    tables: Mapping[str, Sequence[Mapping[str, Any]]],
    metadata_match: Mapping[str, Any],
    catalog: ItemCatalog,
    *,
    tick_rate: float = 64.0,
    time_origin: str = TIME_ORIGIN_MATCH_RELATIVE,
) -> dict[str, Any]:
    """Audit clock origin, life/respawn alignment, m_vecUpgrades vs connected_state, and m_iGold deltas."""
    clock_rows = list(tables.get("clock") or ())
    ctrl_rows = list(tables.get("controller") or ())
    pawn_rows = list(tables.get("pawn") or ())

    # 1. Clock & pause summary.
    paused_rows = [
        r for r in clock_rows
        if parse_optional_bool(r.get("paused"))
        or parse_optional_bool(r.get("server_paused"))
        or (parse_optional_int(r.get("total_paused_ticks")) or 0) > 0
    ]
    game_states_seen = sorted({
        gs for r in clock_rows
        if (gs := decode_game_state(r.get("game_state"))) is not None
    })
    first_clock = clock_rows[0] if clock_rows else {}
    last_clock = clock_rows[-1] if clock_rows else {}
    last_ctx_pair = (
        build_clock_context(last_clock, int(last_clock["tick"]), tick_rate=tick_rate, time_origin=time_origin)
        if last_clock and parse_optional_int(last_clock.get("tick")) is not None
        else None
    )

    # 2. Build causal tick replay across clock, pawn, controller for exact alignment checks.
    delta_order = {"delete": 0, "leave": 0, "create": 1, "update": 2}
    events: list[tuple[int, int, int, int, str, Mapping[str, Any]]] = []
    for idx, row in enumerate(clock_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 0, 0, idx, "clock", row))
    for idx, row in enumerate(pawn_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 1, delta_order.get(str(row.get("delta_type") or "update").lower(), 2), idx, "pawn", row))
    for idx, row in enumerate(ctrl_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 2, delta_order.get(str(row.get("delta_type") or "update").lower(), 2), idx, "controller", row))
    events.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

    pawns_state: dict[int, dict[str, Any]] = {}
    ctrls_state: dict[int, dict[str, Any]] = {}
    latest_clock: dict[str, Any] | None = None

    life_counts = Counter()
    life_lag_samples: list[dict[str, Any]] = []
    gold_counts = Counter()
    last_inv_by_ent: dict[int, tuple[tuple[int, ...], int, int]] = {}

    for tick, _sp, _dp, _idx, kind, row in events:
        if kind == "clock":
            latest_clock = {**(latest_clock or {}), **{k: v for k, v in row.items() if v is not None}, "tick": tick}
            continue
        if kind == "pawn":
            eidx = parse_optional_int(row.get("entity_index"))
            if eidx is not None:
                if str(row.get("delta_type") or "").lower() in ("delete", "leave"):
                    pawns_state.pop(eidx, None)
                else:
                    pawns_state.setdefault(eidx, {}).update({k: v for k, v in row.items() if v is not None})
            continue

        eidx = parse_optional_int(row.get("entity_index"))
        if eidx is None:
            continue
        if str(row.get("delta_type") or "").lower() in ("delete", "leave"):
            ctrls_state.pop(eidx, None)
            continue
        ctrl = ctrls_state.setdefault(eidx, {})
        ctrl.update({k: v for k, v in row.items() if v is not None})

        team = parse_optional_int(ctrl.get("team"))
        if team not in LIVE_TEAM_SIDES:
            continue

        conn_val = decode_connected_state(ctrl.get("connected_state"))
        is_connected = conn_val is None or conn_val == 0
        hero_pawn_raw = parse_optional_int(ctrl.get("hero_pawn_handle"))
        pawn = pawns_state.get(hero_pawn_raw & 0x3FFF) if hero_pawn_raw is not None else None
        if pawn is not None and latest_clock is not None:
            ctx_pair = build_clock_context(latest_clock, tick, tick_rate=tick_rate, time_origin=time_origin)
            ctx = ctx_pair[0] if ctx_pair else None
            if ctx is not None and is_causal_in_progress_clock(ctx):
                ca = parse_optional_bool(ctrl.get("controller_alive_raw"))
                pl = parse_optional_int(pawn.get("pawn_life_state"))
                if ca is not None and pl is not None:
                    life_counts["compared_rows"] += 1
                    if not is_connected:
                        life_counts["disconnected_rows"] += 1
                        if (ca is False and pl == 0) or (ca is True and pl == 2):
                            life_counts["disconnected_controller_stale_mismatches"] += 1
                    elif (ca is True and pl == 0) or (ca is False and pl == 2):
                        life_counts["connected_exact_matches"] += 1
                    else:
                        life_counts["connected_lag_mismatches"] += 1
                        if len(life_lag_samples) < 5:
                            life_lag_samples.append({
                                "tick": tick,
                                "hero_id": ctrl.get("hero_id"),
                                "controller_alive_raw": ca,
                                "pawn_life_state": pl,
                                "controller_respawn_time": ctrl.get("controller_respawn_time"),
                                "pawn_respawn_time": pawn.get("pawn_respawn_time"),
                            })

        # Inventory + m_iGold delta checks (while connected).
        raw_up = ctrl.get("controller_upgrades_raw")
        souls_val = parse_optional_int(ctrl.get("souls"))
        gold_val = parse_optional_int(ctrl.get("controller_gold_raw"))
        if is_connected and raw_up is not None and souls_val is not None and gold_val is not None:
            decoded_up = decode_uint_array(raw_up, element_width=8)
            if decoded_up.is_decoded and decoded_up.values is not None:
                ids = tuple(x for x in decoded_up.values if x is not None)
                known = [catalog.get(i) for i in ids]
                if all(d is not None and d.is_shop_item and d.cost is not None for d in known):
                    cat_val = sum(int(d.cost) for d in known if d is not None and d.cost is not None)
                    spent = souls_val - gold_val
                    prev = last_inv_by_ent.get(eidx)
                    if prev is not None and ids != prev[0]:
                        gold_counts["inventory_changes"] += 1
                        if (spent - prev[1]) == (cat_val - prev[2]):
                            gold_counts["delta_spent_equals_catalog_cost"] += 1
                        else:
                            gold_counts["delta_spent_differs_from_catalog_cost"] += 1
                    last_inv_by_ent[eidx] = (ids, spent, cat_val)

    # 3. Metadata alignment: death times and connected vs disconnected inventory ownership.
    duration_s = parse_optional_int(metadata_match.get("duration_s"))
    death_diffs: list[float] = []
    inv_connected_total = 0
    inv_connected_exact = 0
    inv_disconnected_total = 0
    inv_disconnected_exact = 0

    for p in metadata_match.get("players") or ():
        hero_id = parse_optional_int(p.get("hero_id"))
        if hero_id is None:
            continue
        rs = [r for r in ctrl_rows if parse_optional_int(r.get("hero_id")) == hero_id and parse_optional_int(r.get("team")) in LIVE_TEAM_SIDES]
        items = [
            it for it in (p.get("items") or ())
            if (cat := catalog.get(int(it["item_id"]))) is not None and cat.is_shop_item
        ]
        event_times = [it["game_time_s"] for it in items] + [it["sold_time_s"] for it in items if it.get("sold_time_s")]
        for r in rs:
            tick = parse_optional_int(r.get("tick"))
            if tick is None:
                continue
            t = tick / tick_rate
            if duration_s is not None and t >= duration_s:
                continue
            if any(abs(t - et) < 2.0 for et in event_times):
                continue
            dec = decode_uint_array(r.get("controller_upgrades_raw"), element_width=8)
            if not dec.is_decoded or dec.values is None:
                continue
            actual = {x for x in dec.values if x is not None}
            expected = {
                int(it["item_id"]) for it in items
                if it["game_time_s"] <= t and (not it.get("sold_time_s") or it["sold_time_s"] > t)
            }
            conn_val = decode_connected_state(r.get("connected_state"))
            if conn_val is None or conn_val == 0:
                inv_connected_total += 1
                inv_connected_exact += int(actual == expected)
            else:
                inv_disconnected_total += 1
                inv_disconnected_exact += int(actual == expected)

        prev_d = 0
        death_details = p.get("death_details") or ()
        for r in rs:
            d = parse_optional_int(r.get("deaths"))
            tick = parse_optional_int(r.get("tick"))
            if d is None or tick is None:
                continue
            if d > prev_d and prev_d < len(death_details):
                meta_t = death_details[prev_d].get("game_time_s")
                if isinstance(meta_t, (int, float)):
                    death_diffs.append(round((tick / tick_rate) - float(meta_t), 3))
            prev_d = d

    return {
        "match_id": metadata_match.get("match_id"),
        "time_origin": time_origin,
        "clock_summary": {
            "first_tick": first_clock.get("tick"),
            "last_tick": last_clock.get("tick"),
            "game_start_time": first_clock.get("game_start_time"),
            "game_states_seen": game_states_seen,
            "paused_rows_count": len(paused_rows),
            "last_clock_elapsed_s": last_ctx_pair[0].elapsed_seconds if last_ctx_pair else None,
            "last_clock_game_state": last_ctx_pair[0].game_state if last_ctx_pair else None,
        },
        "death_clock_alignment": {
            "events": len(death_diffs),
            "within_one_second": sum(1 for diff in death_diffs if abs(diff) < 1.0),
            "max_abs_diff_s": max((abs(diff) for diff in death_diffs), default=None),
        },
        "life_state_alignment": {
            **dict(life_counts),
            "lag_samples": life_lag_samples,
        },
        "inventory_m_vecUpgrades_alignment": {
            "connected_stable_rows": inv_connected_total,
            "connected_exact_matches": inv_connected_exact,
            "disconnected_stable_rows": inv_disconnected_total,
            "disconnected_exact_matches": inv_disconnected_exact,
        },
        "gold_delta_evidence": dict(gold_counts),
    }


def build_semantics_status_report(
    *,
    historical_proof: Mapping[str, Any] | None = None,
    live_proof: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize verified vs unresolved semantics gates honestly (never forces training verification)."""
    return {
        "schema_version": "live-v2-semantics-audit-draft-1",
        "ready_for_500_training": False,
        "verified_facts": {
            "time_origin_contract": {
                "historical_hosted_sql": TIME_ORIGIN_MATCH_RELATIVE,
                "live_sse": TIME_ORIGIN_SERVER_ABSOLUTE,
                "causal_game_state_active": GAME_STATE_IN_PROGRESS,
                "causal_game_state_postgame_min": GAME_STATE_POSTGAME,
                "dataset_window_rule": "observed_seconds < metadata.duration_s (filter-only, never a feature)",
            },
            "death_respawn_paused_adjusted": {
                "pawn_alive_state": 0,
                "pawn_dead_state": 2,
                "respawn_time_basis": "paused_adjusted_server_time",
                "post_pause_alignment_proof": "28/28 post-pause death edges within 0.046875s (139624763 + 139653302)",
                "active_pause_dead_policy": "fail_closed_alive_and_respawn_none_while_paused_unless_alive",
                "controller_lag_note": "m_bAlive lags pawn m_lifeState by ~3-4 ticks on transitions and freezes if connected_state != 0",
            },
            "controller_m_vecUpgrades_connected": {
                "encoding": "List(Binary) 8-byte LE uint64 shop upgrade IDs",
                "connected_state_required": 0,
                "connected_proof": "2895/2895 connected checks match metadata (139660720)",
                "disconnected_behavior": "connected_state != 0 -> unknown/unavailable (stales until reconnect)",
                "item_entity_ownership_proof": "2989/2989 via m_nSubclassID + m_hOwnerEntity + pawn m_vecAbilities (exact numbered slots unavailable)",
                "slot_positions_available": False,
            },
        },
        "unresolved_gates": [
            "Dead-during-active-pause timer behavior remains unproven (keep alive=None, respawn_remaining_s=None when dead during pause).",
            "Unspent souls verification: verify m_PlayerDataGlobal__m_iGold against ItemPurchaseNotificationEvent/ItemAcquiredEvent including Golden Goose Egg and patch client_version.",
            "Live SSE >=90s concurrent probe on <=16 streams (avoiding 118-table GET HTTP 431) capturing death->respawn and item transitions.",
            "20-match completed ranked pilot reconstruction & review before 500-match expansion or verified_semantics.json publish.",
        ],
        "historical_proof_summary": dict(historical_proof) if historical_proof is not None else None,
        "live_proof_summary": dict(live_proof) if live_proof is not None else None,
    }


SEMANTICS_MANIFEST_SCHEMA_VERSION = "live-v2-semantics-1"
REQUIRED_TRAINING_GROUPS: tuple[str, ...] = (
    "time",
    "economy_kda_core",
    "death_respawn",
    "inventory_unspent",
)


def compute_file_sha256(path: str | Path) -> str:
    """Compute hex SHA-256 of an existing file without buffering multi-GB blobs in memory."""
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class SemanticsStatusContract:
    """Runtime feature-gate contract resolved from a draft or published semantics manifest."""

    schema_version: str
    status: str
    verified_for_training: bool
    life_verified: bool
    respawn_time_basis: str
    fail_closed_dead_while_paused: bool
    connected_inventory_verified: bool
    require_connected_inventory: bool
    gold_is_verified_unspent: bool
    patch_version: int | None
    catalog_sha256: str | None
    source_path: str | None = None
    unresolved_reasons: tuple[str, ...] = ()

    def to_timing_spec(
        self,
        *,
        allow_controller_alive_fallback: bool = True,
    ) -> TimingSemanticsSpec:
        if not self.life_verified:
            return TimingSemanticsSpec(
                verified=False,
                source_reference=self.source_path or "unverified",
            )
        return build_verified_life_semantics_spec(
            source_reference=f"{self.schema_version}:patch_{self.patch_version or 'unknown'}",
            allow_controller_alive_fallback=allow_controller_alive_fallback,
        )

    def to_upgrades_spec(self) -> ControllerUpgradesSpec:
        if not self.connected_inventory_verified:
            return ControllerUpgradesSpec(
                verified=False,
                source_reference=self.source_path or "unverified",
                require_connected=True,
                slot_positions_verified=False,
            )
        return ControllerUpgradesSpec(
            verified=True,
            source_reference=f"{self.schema_version}:m_vecUpgrades_connected",
            element_width=8,
            schema_is_blob=False,
            require_connected=self.require_connected_inventory,
            allow_unknown_ids=False,
            slot_positions_verified=False,
        )


def _catalog_sha_entry(root: Path, rel_or_abs: str) -> dict[str, Any]:
    p = Path(rel_or_abs)
    full = p if p.is_absolute() else (root / p)
    if not full.is_file():
        return {"path": str(rel_or_abs), "exists": False, "sha256": None, "bytes": 0}
    return {
        "path": str(rel_or_abs).replace("\\", "/"),
        "exists": True,
        "sha256": compute_file_sha256(full),
        "bytes": int(full.stat().st_size),
    }


def _resolve_existing_file(root: Path, rel_or_cwd: str | Path) -> tuple[Path, str]:
    """Resolve an input artifact path relative to either ``root`` or current working directory."""
    p = Path(rel_or_cwd)
    if p.is_absolute():
        full = p
    elif (root / p).is_file():
        full = root / p
    elif p.is_file():
        full = p
    else:
        full = root / p
    try:
        rel_str = str(full.resolve().relative_to(root.resolve())).replace("\\", "/")
    except ValueError:
        rel_str = str(p).replace("\\", "/")
    return full, rel_str


def build_semantics_draft_manifest(
    live_v2_root: str | Path,
    *,
    patch_version: int = 6861,
    catalog_relpath: str = "audit/item_catalog.json",
    raw_items_relpath: str = "catalog/items.json",
    proof_paths: Mapping[str, str] | None = None,
    gold_proof: Mapping[str, Any] | None = None,
    pilot_review_receipt: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an auditable ``live-v2-semantics-1`` status manifest with live SHA-256 file hashes.

    Sets ``inventory_unspent.verified=False`` and ``gold_is_verified_unspent=False`` unless real
    verified ``gold_proof`` evidence AND an accepted ``pilot_review_receipt`` are supplied.
    """
    root = Path(live_v2_root)
    preferred_live = "audit/live-transition-139698672-1795017797/causal-proof.json"
    legacy_live = "audit/live_probe_139677582_2026-11-18T151446408690+0000.json"
    default_live = preferred_live if (root / preferred_live).is_file() or not (root / legacy_live).is_file() else legacy_live
    default_proofs = {
        "replay_unpaused": "audit/coordinator-replay-semantics-proof.json",
        "replay_paused": "audit/coordinator-paused-timing-proof.json",
        "item_entity_ownership": "audit/coordinator-item-entity-ownership-proof.json",
        "live_probe": default_live,
        "live_item_union_constraint": "audit/coordinator-live-item-union-probe.json",
    }
    if proof_paths:
        default_proofs.update(proof_paths)

    proof_records = {
        name: _catalog_sha_entry(root, rel_path)
        for name, rel_path in default_proofs.items()
    }
    catalog_entry = _catalog_sha_entry(root, catalog_relpath)
    items_entry = _catalog_sha_entry(root, raw_items_relpath)

    gold_verified = bool(
        gold_proof
        and gold_proof.get("verified") is True
        and isinstance(gold_proof.get("proof_path"), str)
        and (_resolve_existing_file(root, str(gold_proof["proof_path"]))[0].is_file())
    )
    pilot_reviewed = bool(
        pilot_review_receipt
        and (
            pilot_review_receipt.get("approved_for_verified_semantics") is True
            or pilot_review_receipt.get("approved_for_cohort_expansion") is True
            or pilot_review_receipt.get("approved_for_500_collection") is True
        )
        and isinstance(pilot_review_receipt.get("receipt_path"), str)
        and (_resolve_existing_file(root, str(pilot_review_receipt["receipt_path"]))[0].is_file())
    )
    full_inventory_unspent_verified = bool(gold_verified and pilot_reviewed)

    gold_summary = (
        (
            f"Direct unspent currency m_iGold verified via ItemPurchaseNotificationEvent "
            f"({gold_proof.get('purchase_events_checked')} matched purchases, "
            f"{gold_proof.get('sale_events_checked', 0)} sale events; ItemAcquiredEvent empty; "
            f"disconnected players marked unavailable/stale)."
        )
        if gold_verified
        else "Unspent gold m_iGold awaits purchase/sale event proof verification and pilot20 review."
    )

    now_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return {
        "schema_version": SEMANTICS_MANIFEST_SCHEMA_VERSION,
        "status": "verified" if full_inventory_unspent_verified else "draft_pending_gold_and_pilot_review",
        "verified_at_utc": now_utc if full_inventory_unspent_verified else None,
        "draft_generated_at_utc": now_utc,
        "synthetic_fixture": False,
        "ready_for_training": full_inventory_unspent_verified,
        "patch_contract": {
            "source_patch_version": int(patch_version),
            "catalog_source": catalog_entry,
            "raw_items_source": items_entry,
            "patch_matching_policy": (
                "Record each match's metadata version_info/client_version explicitly; "
                "never fabricate source_patch_version=6861 when a different or unknown patch is seen."
            ),
        },
        "time_origin_contract": {
            "historical_hosted_sql": TIME_ORIGIN_MATCH_RELATIVE,
            "live_sse": TIME_ORIGIN_SERVER_ABSOLUTE,
            "causal_game_state_active": GAME_STATE_IN_PROGRESS,
            "causal_game_state_postgame_min": GAME_STATE_POSTGAME,
            "dataset_window_rule": "observed_seconds < metadata.duration_s (filter-only; integer-floored duration_s e.g. 1214 in match 139660720; never a feature)",
            "pause_freeze_rule": "When clock.paused and pause_start_tick > 0, clock freezes at min(tick, pause_start_tick) minus total_paused_ticks (never wall countdown).",
        },
        "live_constraints": {
            "max_concurrent_streams": 16,
            "live_118_table_union_all_blocked": True,
            "live_union_probe_error": "HTTP 431 Request Header Fields Too Large (~30KB GET query rejected on server)",
            "default_live_streams": ["clock", "controller", "pawn"],
        },
        "proof_artifacts": proof_records,
        "groups": {
            "time": {
                "verified": bool(proof_records["replay_unpaused"]["exists"]),
                "verification_status": "verified",
                "source_reference": "139660720+139624763+139653302+139677582",
                "empirical_proof": {
                    "proof_summary": (
                        "Historical SQL ticks are match_relative starting at game_start_time; live SSE ticks "
                        "are server_absolute. Post-pause clock aligns across 28/28 death edges within 0.046875s "
                        "using paused_adjusted_server_time. Integer-floored metadata.duration_s applied offline only as filter."
                    ),
                    "verified_fields": [
                        "tick",
                        "game_start_time",
                        "total_paused_ticks",
                        "paused",
                        "pause_start_tick",
                        "clock_seconds",
                        "game_state",
                    ],
                },
            },
            "economy_kda_core": {
                "verified": bool(proof_records["replay_unpaused"]["exists"]),
                "verification_status": "verified",
                "source_reference": "139660720+139677582",
                "empirical_proof": {
                    "proof_summary": (
                        "Core stats m_iGoldNetWorth, m_iPlayerKills, m_iDeaths, m_iPlayerAssists, m_iLevel, "
                        "m_iLastHits, m_iDenies verified against match metadata; player team/slot alignment verified across all 12 players."
                    ),
                    "verified_fields": [
                        "souls",
                        "kills",
                        "deaths",
                        "assists",
                        "level",
                        "last_hits",
                        "denies",
                        "team",
                        "slot",
                        "hero_id",
                    ],
                },
            },
            "death_respawn": {
                "verified": bool(
                    proof_records["replay_unpaused"]["exists"]
                    and proof_records["replay_paused"]["exists"]
                ),
                "verification_status": "verified",
                "verification_scope": "post_pause_verified_fail_closed_dead_during_active_pause",
                "source_reference": "139660720+139624763+139653302+139698672",
                "clock_basis": "paused_adjusted_server_time",
                "life_state_mapping": {"0": "alive", "2": "dead"},
                "active_pause_dead_fail_closed": True,
                "empirical_proof": {
                    "proof_summary": (
                        "Unpaused 139660720 + concurrent 95s live 139698672 (60 causal frames, 6 deaths, 7 respawns, "
                        "5 completed pairs max abs error 0.067125s, no active pause in live capture) proved pawn m_lifeState "
                        "(0=alive, 2=dead) and paused_adjusted_server_time. Paused replays 139624763+139653302 proved 28/28 "
                        "post-pause death edges within 0.046875s. Active-pause dead timers remain fail-closed."
                    ),
                    "verified_fields": [
                        "pawn_life_state",
                        "pawn_respawn_time",
                        "pawn_death_time",
                        "controller_respawn_time",
                        "controller_alive_raw",
                    ],
                },
            },
            "inventory_unspent": {
                "verified": full_inventory_unspent_verified,
                "verification_status": (
                    "verified"
                    if full_inventory_unspent_verified
                    else "connected_inventory_verified_unspent_gold_candidate_pending"
                ),
                "source_reference": "139660720_item_and_gold_purchase_event_proof",
                "connected_inventory_verified": bool(proof_records["replay_unpaused"]["exists"]),
                "item_entity_ownership_proof_verified": bool(proof_records["item_entity_ownership"]["exists"]),
                "gold_is_verified_unspent": gold_verified,
                "slot_positions_available": False,
                "inventory_encoding": {
                    "primary_connected": {
                        "field": "m_vecUpgrades",
                        "encoding": "List(Binary) 8-byte little-endian uint64 item_id",
                        "require_connected_state": 0,
                        "disconnected_policy": "connected_state != 0 marks controller core stats (mandatory_core_stale) and inventory unknown/unavailable",
                    },
                    "historical_entity_ownership_fallback": {
                        "fields": ["m_nSubclassID", "m_hOwnerEntity", "pawn.m_vecAbilities"],
                        "verified_count": "2989/2989 (matches metadata including disconnected Hero 60)",
                        "live_sse_warning": "118-table GET UNION ALL hits HTTP 431; do not query all 118 tables over live GET",
                    },
                    "unspent_souls_candidate": {
                        "field": "m_PlayerDataGlobal__m_iGold",
                        "status": "verified" if gold_verified else "candidate_raw_unverified",
                        "blocked_until_verified": not gold_verified,
                    },
                },
                "empirical_proof": {
                    "proof_summary": (
                        "Connected m_vecUpgrades matched 2895/2895 checks when connected_state == 0 and 12 live 139698672 "
                        "inventory edges; historical item-entity ownership matched 2989/2989 including disconnected Hero 60; "
                        f"exact numbered slots remain unavailable; {gold_summary}"
                    ),
                    "verified_fields": (
                        ["m_vecUpgrades", "m_iConnected", "m_nSubclassID", "m_hOwnerEntity", "m_PlayerDataGlobal__m_iGold"]
                        if gold_verified
                        else ["m_vecUpgrades", "m_iConnected", "m_nSubclassID", "m_hOwnerEntity"]
                    ),
                    "pending_fields": [] if gold_verified else ["m_PlayerDataGlobal__m_iGold"],
                },
            },
        },
        "gold_proof_record": dict(gold_proof) if gold_proof is not None else None,
        "pilot_review_receipt": dict(pilot_review_receipt) if pilot_review_receipt is not None else None,
    }


def load_semantics_contract(
    manifest_or_path: str | Path | Mapping[str, Any] | None = None,
) -> SemanticsStatusContract:
    """Resolve safe runtime semantics flags from a draft or published semantics manifest."""
    if manifest_or_path is None:
        return SemanticsStatusContract(
            schema_version="default_conservative",
            status="no_manifest_conservative_verified_subsets",
            verified_for_training=False,
            life_verified=True,
            respawn_time_basis="paused_adjusted_server_time",
            fail_closed_dead_while_paused=True,
            connected_inventory_verified=True,
            require_connected_inventory=True,
            gold_is_verified_unspent=False,
            patch_version=None,
            catalog_sha256=None,
            source_path=None,
            unresolved_reasons=("No published verified_semantics.json supplied; m_iGold kept blocked",),
        )

    source_path: str | None = None
    if isinstance(manifest_or_path, (str, Path)):
        p = Path(manifest_or_path)
        source_path = str(p)
        payload = json.loads(p.read_text(encoding="utf-8"))
    else:
        payload = dict(manifest_or_path)

    groups = payload.get("groups") or {}
    death_grp = groups.get("death_respawn") or {}
    inv_grp = groups.get("inventory_unspent") or {}
    patch_ctr = payload.get("patch_contract") or {}
    catalog_src = patch_ctr.get("catalog_source") or {}

    life_ok = bool(
        death_grp.get("verified") is True
        and death_grp.get("clock_basis") == "paused_adjusted_server_time"
    )
    conn_inv_ok = bool(
        inv_grp.get("connected_inventory_verified") is True or inv_grp.get("verified") is True
    )
    gold_ok = bool(
        payload.get("schema_version") == SEMANTICS_MANIFEST_SCHEMA_VERSION
        and payload.get("synthetic_fixture") is False
        and isinstance(payload.get("verified_at_utc"), str)
        and bool(payload.get("verified_at_utc"))
        and inv_grp.get("verified") is True
        and inv_grp.get("gold_is_verified_unspent") is True
    )
    all_groups_ok = all(
        bool((groups.get(g) or {}).get("verified") is True)
        for g in REQUIRED_TRAINING_GROUPS
    )
    reasons: list[str] = []
    if not gold_ok:
        reasons.append("inventory_unspent / m_iGold is not verified for training")
    if not all_groups_ok:
        reasons.append("Not all required semantics groups are verified")

    return SemanticsStatusContract(
        schema_version=str(payload.get("schema_version") or "unknown"),
        status=str(payload.get("status") or "unknown"),
        verified_for_training=bool(all_groups_ok and gold_ok),
        life_verified=life_ok,
        respawn_time_basis=str(death_grp.get("clock_basis") or "paused_adjusted_server_time"),
        fail_closed_dead_while_paused=bool(death_grp.get("active_pause_dead_fail_closed", True)),
        connected_inventory_verified=conn_inv_ok,
        require_connected_inventory=True,
        gold_is_verified_unspent=gold_ok,
        patch_version=parse_optional_int(patch_ctr.get("source_patch_version")),
        catalog_sha256=catalog_src.get("sha256") if isinstance(catalog_src, Mapping) else None,
        source_path=source_path,
        unresolved_reasons=tuple(reasons),
    )


def evaluate_semantics_publish_readiness(
    live_v2_root: str | Path,
    manifest: Mapping[str, Any],
) -> tuple[bool, list[str]]:
    """Fail-closed publish guard verifying real proof files, SHA-256 hashes, catalog hash, and pilot review."""
    root = Path(live_v2_root)
    errors: list[str] = []

    if manifest.get("schema_version") != SEMANTICS_MANIFEST_SCHEMA_VERSION:
        errors.append(f"schema_version must equal {SEMANTICS_MANIFEST_SCHEMA_VERSION!r}")
    if manifest.get("synthetic_fixture") is not False:
        errors.append("synthetic_fixture must be False")
    if not manifest.get("verified_at_utc"):
        errors.append("verified_at_utc is missing")

    # 1. Verify catalog hash.
    patch_ctr = manifest.get("patch_contract") or {}
    cat_src = patch_ctr.get("catalog_source") or {}
    cat_path_str = cat_src.get("path")
    cat_sha = cat_src.get("sha256")
    if not cat_path_str or not cat_sha:
        errors.append("patch_contract.catalog_source path and sha256 are required")
    else:
        cat_full = root / str(cat_path_str)
        if not cat_full.is_file():
            errors.append(f"Catalog file missing: {cat_path_str}")
        elif compute_file_sha256(cat_full) != cat_sha:
            errors.append(f"Catalog SHA-256 mismatch for {cat_path_str}")

    # 2. Verify all proof_artifacts exist and match SHA-256.
    proof_artifacts = manifest.get("proof_artifacts") or {}
    for key in ("replay_unpaused", "replay_paused", "item_entity_ownership", "live_probe"):
        rec = proof_artifacts.get(key)
        if not isinstance(rec, Mapping) or not rec.get("path") or not rec.get("sha256"):
            errors.append(f"proof_artifacts.{key} path and sha256 are required")
            continue
        full = root / str(rec["path"])
        if not full.is_file():
            errors.append(f"Proof artifact missing on disk: {rec['path']}")
        elif compute_file_sha256(full) != rec["sha256"]:
            errors.append(f"Proof artifact SHA-256 mismatch: {rec['path']}")

    # 3. Verify gold proof file + verified counts (never bare boolean).
    gold_rec = manifest.get("gold_proof_record")
    if not isinstance(gold_rec, Mapping) or gold_rec.get("verified") is not True:
        errors.append("gold_proof_record with verified=True and real proof metrics is required")
    else:
        gp = gold_rec.get("proof_path")
        gsha = gold_rec.get("proof_sha256")
        if not gp or not gsha:
            errors.append("gold_proof_record requires proof_path and proof_sha256")
        else:
            full, _ = _resolve_existing_file(root, str(gp))
            if not full.is_file():
                errors.append(f"Gold proof file missing: {gp}")
            elif compute_file_sha256(full) != gsha:
                errors.append(f"Gold proof SHA-256 mismatch: {gp}")
        checked = parse_optional_int(gold_rec.get("purchase_events_checked")) or 0
        if checked <= 0:
            errors.append("gold_proof_record.purchase_events_checked must be > 0")

    # 4. Verify pilot20 review receipt file + SHA-256 + pilot metrics.
    pilot_rec = manifest.get("pilot_review_receipt")
    pilot_approved = isinstance(pilot_rec, Mapping) and (
        pilot_rec.get("approved_for_verified_semantics") is True
        or pilot_rec.get("approved_for_cohort_expansion") is True
        or pilot_rec.get("approved_for_500_collection") is True
    )
    if not pilot_approved:
        errors.append("pilot_review_receipt with explicit approval and >= 20 evaluated matches is required")
    else:
        assert isinstance(pilot_rec, Mapping)
        rp = pilot_rec.get("receipt_path")
        rsha = pilot_rec.get("receipt_sha256")
        if not rp or not rsha:
            errors.append("pilot_review_receipt requires receipt_path and receipt_sha256")
        else:
            full, _ = _resolve_existing_file(root, str(rp))
            if not full.is_file():
                errors.append(f"Pilot review receipt missing: {rp}")
            elif compute_file_sha256(full) != rsha:
                errors.append(f"Pilot review receipt SHA-256 mismatch: {rp}")
        evaluated = parse_optional_int(pilot_rec.get("pilot_matches_evaluated")) or 0
        if evaluated < 20:
            errors.append("pilot_review_receipt.pilot_matches_evaluated must be >= 20")

    # 5. Verify all 4 groups pass training manifest requirements.
    groups = manifest.get("groups") or {}
    for gname in REQUIRED_TRAINING_GROUPS:
        grp = groups.get(gname)
        if not isinstance(grp, Mapping) or grp.get("verified") is not True:
            errors.append(f"groups.{gname}.verified must be True")
            continue
        emp = grp.get("empirical_proof")
        if not isinstance(emp, Mapping) or not emp.get("proof_summary") or not emp.get("verified_fields"):
            errors.append(f"groups.{gname}.empirical_proof must include proof_summary and verified_fields")

    inv_grp = groups.get("inventory_unspent") or {}
    if inv_grp.get("gold_is_verified_unspent") is not True:
        errors.append("groups.inventory_unspent.gold_is_verified_unspent must be True")

    return (len(errors) == 0, errors)


def publish_verified_semantics(
    live_v2_root: str | Path,
    *,
    gold_proof_path: str | Path,
    pilot_review_receipt_path: str | Path,
    output_path: str | Path | None = None,
    patch_version: int = 6861,
    proof_paths: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Validate on-disk proofs & pilot review receipt before publishing canonical ``audit/verified_semantics.json``."""
    root = Path(live_v2_root)
    gp_full, gp_rel = _resolve_existing_file(root, gold_proof_path)
    if not gp_full.is_file():
        raise ValueError(f"Cannot publish verified_semantics.json: gold proof file not found at {gp_full}")
    gold_payload = json.loads(gp_full.read_text(encoding="utf-8"))
    gold_payload_norm = {
        **gold_payload,
        "proof_path": gp_rel,
        "proof_sha256": compute_file_sha256(gp_full),
    }

    pr_full, pr_rel = _resolve_existing_file(root, pilot_review_receipt_path)
    if not pr_full.is_file():
        raise ValueError(f"Cannot publish verified_semantics.json: pilot review receipt not found at {pr_full}")
    pilot_payload = json.loads(pr_full.read_text(encoding="utf-8"))
    pilot_payload_norm = {
        **pilot_payload,
        "receipt_path": pr_rel,
        "receipt_sha256": compute_file_sha256(pr_full),
    }

    manifest = build_semantics_draft_manifest(
        root,
        patch_version=patch_version,
        proof_paths=proof_paths,
        gold_proof=gold_payload_norm,
        pilot_review_receipt=pilot_payload_norm,
    )
    ok, errors = evaluate_semantics_publish_readiness(root, manifest)
    if not ok:
        raise ValueError("Refusing to publish verified_semantics.json: " + "; ".join(errors))

    dest = Path(output_path) if output_path is not None else (root / "audit" / "verified_semantics.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(manifest, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return {"published": True, "output_path": str(dest), "manifest": manifest}
