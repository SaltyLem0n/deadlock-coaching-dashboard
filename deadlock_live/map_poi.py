"""Shared, single-owner Map Opportunities tracker for Mid Boss, Unstable Rifts, and Sinner's Sacrifice.

Architecture & honesty invariants:
  - Single backend owner inside ``MatchRunner``; both ``/`` and ``/coaching`` read the
    exact same ``map_opportunities`` payload from ``/api/state``.
  - Strictly causal history lookup: entity and GameRules snapshots are indexed by
    tick and observed match time and queried at or before the displayed playbook
    clock so a leading POI stream never leaks future entities into an earlier clock.
  - Independent POI stream health & freshness contract: failed, reconnecting,
    quiet/stalled (>20s wall-clock), or lagging (>75s causal watermark lag) POI
    streams mark retained observations stale and suppress active playbook cues even
    when the core player feed remains healthy.
  - Strict separation of data provenance:
      * ``observed_live``: directly verified in live SSE entity or GameRules rows
        (e.g. ``CNPC_MidBoss``, ``CCitadelItemKothSpawner``, ``CNPC_Neutral_SinnersSacrifice``,
        ``CCitadelGameRulesProxy`` Mid Boss kill / Rejuvenator counters).
      * ``schedule_estimate``: derived from documented, versioned Deadlock patch rules
        (explicitly labelled as an estimate / window, NEVER shown as confirmed active).
      * ``unknown``: honest unknown state when late-join / missing defeat history /
        unverified feed prevents knowing availability; expired estimates stay unknown.
      * ``stale_observed``: frozen last-seen snapshot when match is paused, stale,
        stopped, or the POI stream itself is unavailable/quiet/lagging.
      * ``unsupported``: table missing from current hosted schema (isolated per POI so
        one unsupported POI never disables other POIs or core objective tracking).
  - Unstable Rift opening countdowns are computed ONLY from a verified live spawn
    transition (new ``create`` strictly after stream initialization or post-delete
    respawn in the same generation), never from late-join or reconnect discovery time.
  - NEVER enters ML feature vectors, NEVER alters win probabilities, and NEVER changes
    the primary play card. Conditional coaching cues only highlight existing playbook
    cards when the coach chooses to inspect them.
"""

from __future__ import annotations

from bisect import bisect_right
import copy
import math
import time
from typing import Any, Mapping

POI_RULES_VERSION = "deadlock-poi-rules-2026-11-25"

# Dated game-rule citations verified 2026-11-25 against deadlock.wiki (parsed patch histories)
POI_RULES_SOURCES: dict[str, dict[str, Any]] = {
    "mid_boss": {
        "source_url": "https://deadlock.wiki/wiki/Midboss",
        "wiki_revid": 241717,
        "accessed_date": "2026-11-25",
        "key_patches": [
            "2026-05-22: Mid Boss now starts spawned at 0:00; respawn timer changed from 6m/5m/4m to 7m (1st kill), 6m (2nd kill), 5m (3rd+ kill).",
            "2026-10-30: Base HP 15,600 (+234/min); roars at 25% HP; drops 3 Rejuvenator crystals.",
        ],
    },
    "unstable_rifts": {
        "source_url": "https://deadlock.wiki/wiki/Unstable_Rift",
        "wiki_revid": 157733,
        "accessed_date": "2026-11-25",
        "key_patches": [
            "2026-06-30 / 2026-07-09: Variable spawn window — first visual teaser at 10:00–12:00 (11:00 +/- 1m), +60s global announce & minimap reveal, +20s opens, despawns 60s later if unclaimed; subsequent rifts every 6:00–8:00 (7:00 +/- 1m) on a random side-lane bridge.",
            "2026-09-16: Comeback capture-rate and resistance scaling added for trailing teams; bridge fighting reveals participants.",
        ],
    },
    "sinners_sacrifice": {
        "source_url": "https://deadlock.wiki/wiki/Sinner%27s_Sacrifice",
        "wiki_revid": 210915,
        "accessed_date": "2026-11-25",
        "key_patches": [
            "2025-03-16 / 2025-11-21: Initial spawn 8:00; 5:00 respawn ONLY after the entire site (all machines AND all Haunts in hybrid camps) is cleared; melee-only.",
            "2026-09-29: 15 machines across 11 sites (6 solo, 2 hybrid 1+2 Haunts, 2 hybrid 2+1 Haunt, 1 triple-machine site); base 125 souls + scaling, 4 permanent buffs on jackpot.",
        ],
    },
}

# Verified timing constants (seconds of match clock)
MID_BOSS_INITIAL_SPAWN_S: float = 0.0
MID_BOSS_RESPAWN_SEQUENCE_S: tuple[float, ...] = (420.0, 360.0, 300.0)
MID_BOSS_ROAR_HP_FRAC: float = 0.25

UNSTABLE_RIFT_FIRST_MIN_S: float = 600.0   # 10:00
UNSTABLE_RIFT_FIRST_MAX_S: float = 720.0   # 12:00
UNSTABLE_RIFT_RESPAWN_MIN_S: float = 360.0 # 6:00
UNSTABLE_RIFT_RESPAWN_MAX_S: float = 480.0 # 8:00
UNSTABLE_RIFT_ANNOUNCE_DELAY_S: float = 60.0
UNSTABLE_RIFT_OPEN_AFTER_ANNOUNCE_S: float = 20.0
UNSTABLE_RIFT_DESPAWN_S: float = 60.0

SINNERS_INITIAL_SPAWN_S: float = 480.0     # 8:00
SINNERS_RESPAWN_S: float = 300.0           # 5:00 after full site / hybrid camp clear
SINNERS_TOTAL_MACHINES: int = 15
SINNERS_TOTAL_SITES: int = 11

DEFAULT_MAX_POI_LAG_SECONDS: float = 75.0    # Matches LiveObjectiveTracker 60s keyframe + 15s margin
DEFAULT_MAX_POI_QUIET_SECONDS: float = 20.0  # Matches player/objective 20s quiet staleness bound
DEFAULT_TICK_RATE: float = 64.0
INITIAL_SPAWN_GRACE_TICKS: int = 320         # ~5s at 64Hz: absorbs multi-table join/reconnect keyframe bursts

POI_KINDS: tuple[str, ...] = ("midboss", "sinners", "koth_spawner", "koth_cashin")
DELTA_TYPE_ORDER: dict[str, int] = {"create": 0, "update": 1, "delete": 2}

# Cell/world coordinate conversion constants (Source 2 cell grid = 1024 units/cell; center ~ cell 64)
CELL_SIZE_UNITS: float = 1024.0
SITE_CLUSTER_RADIUS_UNITS: float = 950.0


def _fmt_mmss(seconds: float | None) -> str | None:
    if seconds is None or isinstance(seconds, bool) or not math.isfinite(float(seconds)):
        return None
    total = max(0, int(round(float(seconds))))
    return f"{total // 60}:{total % 60:02d}"


def _world_xy(ent: Mapping[str, Any]) -> tuple[float, float] | None:
    cx = ent.get("cell_x")
    cy = ent.get("cell_y")
    if cx is None or cy is None:
        return None
    vx = float(ent.get("vec_x") or 0.0)
    vy = float(ent.get("vec_y") or 0.0)
    return (float(cx) * CELL_SIZE_UNITS + vx, float(cy) * CELL_SIZE_UNITS + vy)


def _side_bridge_label(ent: Mapping[str, Any]) -> str:
    cx = ent.get("cell_x")
    if cx is None:
        return "Side-lane bridge"
    if int(cx) > 64:
        return "East side-lane bridge"
    if int(cx) < 64:
        return "West side-lane bridge"
    return "Side-lane bridge"


def _map_quadrant_label(xy: tuple[float, float] | None, *, team_a_name: str, team_b_name: str) -> str:
    if xy is None:
        return "Map jungle site"
    wx, wy = xy
    center = 64.0 * CELL_SIZE_UNITS
    ew = "East" if wx >= center else "West"
    # Verified from live probe 143068859: Team A (Hidden King) base ~ cellY 48, Team B (Archmother) base ~ cellY 78
    if wy < 60.0 * CELL_SIZE_UNITS:
        ns = f"{team_a_name} side"
    elif wy > 68.0 * CELL_SIZE_UNITS:
        ns = f"{team_b_name} side"
    else:
        ns = "Mid jungle"
    return f"{ns} · {ew}"


def mid_boss_respawn_duration(kill_number: int) -> float:
    """Return documented Mid Boss respawn duration (seconds) after the Nth kill (1-indexed)."""
    if kill_number <= 1:
        return MID_BOSS_RESPAWN_SEQUENCE_S[0]
    if kill_number == 2:
        return MID_BOSS_RESPAWN_SEQUENCE_S[1]
    return MID_BOSS_RESPAWN_SEQUENCE_S[2]


def _cluster_sinners_sites(
    machines: list[dict[str, Any]],
    *,
    team_a_name: str,
    team_b_name: str,
) -> list[dict[str, Any]]:
    """Cluster standing Sinner's Sacrifice machine entities into map sites."""
    clusters: list[dict[str, Any]] = []
    for m in sorted(machines, key=lambda e: int(e["entity_index"])):
        xy = _world_xy(m)
        placed = False
        if xy is not None:
            for cl in clusters:
                cxy = cl["centroid_xy"]
                if cxy is None:
                    continue
                dist = math.hypot(xy[0] - cxy[0], xy[1] - cxy[1])
                if dist <= SITE_CLUSTER_RADIUS_UNITS:
                    cl["entities"].append(m)
                    n = len(cl["entities"])
                    cl["centroid_xy"] = (
                        (cxy[0] * (n - 1) + xy[0]) / n,
                        (cxy[1] * (n - 1) + xy[1]) / n,
                    )
                    placed = True
                    break
        if not placed:
            clusters.append({"centroid_xy": xy, "entities": [m]})

    sites: list[dict[str, Any]] = []
    for idx, cl in enumerate(clusters, 1):
        ents = cl["entities"]
        label = _map_quadrant_label(cl["centroid_xy"], team_a_name=team_a_name, team_b_name=team_b_name)
        count = len(ents)
        sites.append({
            "site_id": f"sinners_site_{idx}",
            "location": label,
            "standing_machines": count,
            "multi_machine_site": count > 1,
            "hybrid_camp_caveat": "Hybrid camps also require all accompanying Haunts cleared before the 5:00 respawn starts.",
            "entity_indices": [int(e["entity_index"]) for e in ents],
            "damaged_any": any(
                e.get("health") is not None and e.get("max_health") is not None and int(e["health"]) < int(e["max_health"])
                for e in ents
            ),
        })
    return sites


class MapPoiTracker:
    """Shared, causal, single-owner tracker for Mid Boss, Unstable Rifts, and Sinner's Sacrifice."""

    def __init__(
        self,
        *,
        max_history: int = 2000,
        max_lag_seconds: float = DEFAULT_MAX_POI_LAG_SECONDS,
        max_quiet_seconds: float = DEFAULT_MAX_POI_QUIET_SECONDS,
    ) -> None:
        self._max_history = max(4, int(max_history))
        self.max_lag_seconds = float(max_lag_seconds)
        self.max_quiet_seconds = float(max_quiet_seconds)
        self.stream_generation: int = 0
        self.supported_tables: dict[str, bool] = {
            "midboss": False,
            "sinners": False,
            "koth_spawner": False,
            "koth_cashin": False,
        }
        self.schema_checked: bool = False
        self.stream_connected: bool = False
        self.stream_reconnecting: bool = False
        self.stream_unavailable_reason: str | None = None
        self._reset_session_state()

    def _reset_session_state(self) -> None:
        self._entities: dict[tuple[str, int], dict[str, Any]] = {}
        self._tombstones: dict[tuple[str, int], int] = {}
        self._last_event: dict[tuple[str, int], tuple[int, int]] = {}
        self.events_received: int = 0
        self.last_event_tick: int | None = None
        self.last_received_at_utc: str | None = None
        self.last_received_mono: float | None = None
        self.source_watermark_tick: int | None = None
        self.source_watermark_seconds: float | None = None
        self.first_poi_observed_seconds: float | None = None

        # Per-generation initialization barrier for verified live spawn transitions
        self._initial_stream_tick: int | None = None
        self._stream_initialized: bool = False
        self._pre_reconnect_max_tick: int | None = None
        self._current_gen_poi_events: int = 0
        self._current_gen_last_poi_mono: float | None = None
        self._current_gen_poi_watermark_tick: int | None = None
        self._current_gen_poi_watermark_seconds: float | None = None

        # GameRules verified scalar fields (updated from clock stream)
        self.gamerules_midboss_kill_count: int | None = None
        self.gamerules_next_midboss_spawn_raw: float | None = None
        self.gamerules_amber_rejuv_count: int | None = None
        self.gamerules_sapphire_rejuv_count: int | None = None
        self.gamerules_koth_scoring_team: int | None = None
        self.gamerules_koth_cashin_started: float | None = None
        self.gamerules_koth_give_up: float | None = None

        # Confirmed in-session transitions (strictly match-clock timestamped)
        self.midboss_last_defeat_s: float | None = None
        self.midboss_in_session_defeats: int = 0
        self.midboss_defeat_kill_number: int | None = None

        self.rift_last_spawner_seen_s: float | None = None
        self.rift_last_spawner_location: str | None = None
        self.rift_last_cleared_s: float | None = None
        self.rift_instances_seen: list[dict[str, Any]] = []

        self.sinners_cleared_in_session: int = 0
        self.sinners_last_machine_clear_s: float | None = None
        self.sinners_last_clear_location: str | None = None

        # Bounded causal snapshot histories (keyed by tick and observed_seconds)
        self._entity_history_ticks: list[int] = []
        self._entity_history: list[dict[str, Any]] = []
        self._entity_history_pruned: bool = False

        self._gr_history_ticks: list[int] = []
        self._gr_history: list[dict[str, Any]] = []
        self._gr_history_pruned: bool = False

    def configure_schema_support(self, supported_tables: Mapping[str, bool] | None) -> None:
        self.schema_checked = True
        if not isinstance(supported_tables, Mapping):
            return
        for key in self.supported_tables:
            self.supported_tables[key] = bool(supported_tables.get(key, False))

    def mark_connected(self) -> None:
        self.stream_connected = True
        self.stream_reconnecting = False
        self.stream_unavailable_reason = None

    def mark_reconnecting(self, reason: str = "Objective/POI stream reconnecting.") -> None:
        self.stream_connected = False
        self.stream_reconnecting = True
        self.stream_unavailable_reason = str(reason)

    def mark_unavailable(self, reason: str) -> None:
        self.stream_connected = False
        self.stream_reconnecting = False
        self.stream_unavailable_reason = str(reason)

    def reset_on_reconnect(self) -> None:
        """Reset live entity tracking, watermarks, and spawn-origin barrier cleanly on reconnect."""
        if self.last_event_tick is not None:
            self._pre_reconnect_max_tick = max(self._pre_reconnect_max_tick or 0, self.last_event_tick)
        self.stream_generation += 1
        self._entities.clear()
        self._tombstones.clear()
        self._last_event.clear()
        self.last_event_tick = None
        self._initial_stream_tick = None
        self._stream_initialized = False
        self._current_gen_poi_events = 0
        self._current_gen_last_poi_mono = None
        self._current_gen_poi_watermark_tick = None
        self._current_gen_poi_watermark_seconds = None
        self.source_watermark_tick = None
        self.source_watermark_seconds = None
        self.last_received_mono = None

    def _advance_stream_barrier(self, tick: int) -> None:
        if self._initial_stream_tick is None:
            self._initial_stream_tick = int(tick)
        elif int(tick) > self._initial_stream_tick:
            self._stream_initialized = True

    def record_progress_tick(
        self,
        tick: int,
        *,
        observed_seconds: float | None = None,
        received_at_utc: str | None = None,
        received_mono: float | None = None,
    ) -> None:
        """Advance shared 4th-stream watermark from any accepted objective/POI row."""
        t = int(tick)
        self._advance_stream_barrier(t)
        if self.source_watermark_tick is None or t >= self.source_watermark_tick:
            self.source_watermark_tick = t
        if observed_seconds is not None and not isinstance(observed_seconds, bool) and math.isfinite(float(observed_seconds)):
            obs = float(observed_seconds)
            if self.source_watermark_seconds is None or obs >= self.source_watermark_seconds:
                self.source_watermark_seconds = obs
        self.last_received_at_utc = received_at_utc or self.last_received_at_utc
        self.last_received_mono = time.monotonic() if received_mono is None else float(received_mono)

    def _record_entity_snapshot(
        self,
        *,
        tick: int,
        observed_seconds: float | None,
        received_mono: float,
        received_at_utc: str | None,
    ) -> None:
        snap = {
            "tick": int(tick),
            "observed_seconds": float(observed_seconds) if observed_seconds is not None else None,
            "stream_generation": self.stream_generation,
            "entities": copy.deepcopy(self._entities),
            "events_received": self.events_received,
            "midboss_last_defeat_s": self.midboss_last_defeat_s,
            "midboss_in_session_defeats": self.midboss_in_session_defeats,
            "midboss_defeat_kill_number": self.midboss_defeat_kill_number,
            "rift_last_spawner_seen_s": self.rift_last_spawner_seen_s,
            "rift_last_spawner_location": self.rift_last_spawner_location,
            "rift_last_cleared_s": self.rift_last_cleared_s,
            "sinners_cleared_in_session": self.sinners_cleared_in_session,
            "sinners_last_machine_clear_s": self.sinners_last_machine_clear_s,
            "sinners_last_clear_location": self.sinners_last_clear_location,
            "received_mono": received_mono,
            "received_at_utc": received_at_utc,
        }
        t = int(tick)
        if self._entity_history_ticks and t == self._entity_history_ticks[-1]:
            self._entity_history[-1] = snap
        elif not self._entity_history_ticks or t > self._entity_history_ticks[-1]:
            self._entity_history_ticks.append(t)
            self._entity_history.append(snap)
            if len(self._entity_history_ticks) > self._max_history:
                self._entity_history_ticks.pop(0)
                self._entity_history.pop(0)
                self._entity_history_pruned = True
        else:
            # Older valid distinct-entity row; update latest snapshot without leaking backward
            self._entity_history[-1] = snap

    def _record_gamerules_snapshot(
        self,
        *,
        tick: int | None,
        observed_seconds: float | None,
        received_mono: float,
    ) -> None:
        snap = {
            "tick": int(tick) if tick is not None else None,
            "observed_seconds": float(observed_seconds) if observed_seconds is not None else None,
            "midboss_kill_count": self.gamerules_midboss_kill_count,
            "next_midboss_spawn_raw": self.gamerules_next_midboss_spawn_raw,
            "amber_rejuv_count": self.gamerules_amber_rejuv_count,
            "sapphire_rejuv_count": self.gamerules_sapphire_rejuv_count,
            "koth_scoring_team": self.gamerules_koth_scoring_team,
            "koth_cashin_started": self.gamerules_koth_cashin_started,
            "koth_give_up": self.gamerules_koth_give_up,
            "midboss_last_defeat_s": self.midboss_last_defeat_s,
            "midboss_defeat_kill_number": self.midboss_defeat_kill_number,
            "received_mono": received_mono,
        }
        if tick is None:
            # Synthetic direct call without tick: synthesize monotonic sentinel from observed_seconds or index
            synth_tick = int(round(float(observed_seconds) * DEFAULT_TICK_RATE)) if observed_seconds is not None else (
                (self._gr_history_ticks[-1] + 1) if self._gr_history_ticks else 0
            )
            snap["tick"] = synth_tick
            t = synth_tick
        else:
            t = int(tick)

        if self._gr_history_ticks and t == self._gr_history_ticks[-1]:
            self._gr_history[-1] = snap
        elif not self._gr_history_ticks or t > self._gr_history_ticks[-1]:
            self._gr_history_ticks.append(t)
            self._gr_history.append(snap)
            if len(self._gr_history_ticks) > self._max_history:
                self._gr_history_ticks.pop(0)
                self._gr_history.pop(0)
                self._gr_history_pruned = True
        else:
            self._gr_history[-1] = snap

    def apply_gamerules(
        self,
        row: Mapping[str, Any],
        *,
        observed_seconds: float | None = None,
        tick: int | None = None,
        received_mono: float | None = None,
    ) -> None:
        """Ingest schema-verified POI scalar fields from CCitadelGameRulesProxy."""
        if not isinstance(row, Mapping):
            return
        raw_tick = tick if tick is not None else row.get("tick")
        parsed_tick = int(raw_tick) if isinstance(raw_tick, int) and not isinstance(raw_tick, bool) else None
        obs_s = (
            float(observed_seconds)
            if observed_seconds is not None and not isinstance(observed_seconds, bool) and math.isfinite(float(observed_seconds))
            else None
        )

        changed = False
        mb_kills = row.get("midboss_kill_count", row.get("m_pGameRules__m_iMidbossKillCount"))
        if isinstance(mb_kills, int) and not isinstance(mb_kills, bool) and mb_kills >= 0:
            prev_kills = self.gamerules_midboss_kill_count
            self.gamerules_midboss_kill_count = mb_kills
            changed = True
            # If kill count increments while watching live, record exact observed match clock defeat
            if prev_kills is not None and mb_kills > prev_kills and obs_s is not None:
                self.midboss_last_defeat_s = obs_s
                self.midboss_defeat_kill_number = mb_kills

        next_mb = row.get("next_midboss_spawn_time", row.get("m_pGameRules__m_tNextMidBossSpawnTime"))
        if isinstance(next_mb, (int, float)) and not isinstance(next_mb, bool) and math.isfinite(float(next_mb)):
            self.gamerules_next_midboss_spawn_raw = float(next_mb)
            changed = True

        for attr, keys in (
            ("gamerules_amber_rejuv_count", ("amber_rejuv_count", "m_pGameRules__m_iAmberRejuvCount")),
            ("gamerules_sapphire_rejuv_count", ("sapphire_rejuv_count", "m_pGameRules__m_iSapphireRejuvCount")),
            ("gamerules_koth_scoring_team", ("koth_scoring_team", "m_pGameRules__m_nKothScoringTeam")),
        ):
            for k in keys:
                v = row.get(k)
                if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                    setattr(self, attr, v)
                    changed = True
                    break

        for attr, keys in (
            ("gamerules_koth_cashin_started", ("koth_cashin_started", "m_pGameRules__m_timeKothCashInStarted")),
            ("gamerules_koth_give_up", ("koth_give_up", "m_pGameRules__m_timeKothGiveUp")),
        ):
            for k in keys:
                v = row.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                    setattr(self, attr, float(v))
                    changed = True
                    break

        if changed:
            now_m = time.monotonic() if received_mono is None else float(received_mono)
            self._record_gamerules_snapshot(tick=parsed_tick, observed_seconds=obs_s, received_mono=now_m)

    def apply_row(
        self,
        row: Mapping[str, Any],
        *,
        observed_seconds: float | None = None,
        received_at_utc: str | None = None,
        received_mono: float | None = None,
        stream_generation: int | None = None,
    ) -> bool:
        """Apply one decoded POI SSE row with generation, tombstone, same-tick, and causal history guards."""
        if stream_generation is not None and int(stream_generation) != self.stream_generation:
            return False
        kind = str(row.get("kind") or "")
        eidx_raw = row.get("entity_index")
        tick_raw = row.get("tick")
        if kind not in POI_KINDS or eidx_raw is None or tick_raw is None:
            return False

        tick = int(tick_raw)
        if self._pre_reconnect_max_tick is not None and tick < self._pre_reconnect_max_tick:
            return False
        eidx = int(eidx_raw)
        dt = str(row.get("delta_type") or "")
        order = DELTA_TYPE_ORDER.get(dt, 1)
        key = (kind, eidx)
        obs_s = (
            float(observed_seconds)
            if observed_seconds is not None and not isinstance(observed_seconds, bool) and math.isfinite(float(observed_seconds))
            else None
        )
        now_m = time.monotonic() if received_mono is None else float(received_mono)

        self.events_received += 1
        self._current_gen_poi_events += 1
        self._current_gen_last_poi_mono = now_m
        self.stream_connected = True
        self.stream_reconnecting = False
        self.stream_unavailable_reason = None
        self.last_received_at_utc = received_at_utc
        self.last_received_mono = now_m
        self._advance_stream_barrier(tick)
        if self.source_watermark_tick is None or tick >= self.source_watermark_tick:
            self.source_watermark_tick = tick
        if self._current_gen_poi_watermark_tick is None or tick >= self._current_gen_poi_watermark_tick:
            self._current_gen_poi_watermark_tick = tick
        if obs_s is not None and (self.source_watermark_seconds is None or obs_s >= self.source_watermark_seconds):
            self.source_watermark_seconds = obs_s
        if obs_s is not None and (self._current_gen_poi_watermark_seconds is None or obs_s >= self._current_gen_poi_watermark_seconds):
            self._current_gen_poi_watermark_seconds = obs_s
        if self.first_poi_observed_seconds is None and obs_s is not None:
            self.first_poi_observed_seconds = obs_s

        reincarnated_after_delete = False
        if key in self._tombstones:
            if dt != "create" or tick <= self._tombstones[key]:
                return False
            del self._tombstones[key]
            self._last_event.pop(key, None)
            reincarnated_after_delete = True

        prev_ev = self._last_event.get(key)
        if prev_ev is not None:
            prev_tick, prev_order = prev_ev
            if tick < prev_tick or (tick == prev_tick and order < prev_order):
                return False

        prev = self._entities.get(key)
        was_standing = bool(
            prev is not None
            and prev.get("health") is not None
            and prev.get("life_state") is not None
            and int(prev["life_state"]) == 0
            and int(prev["health"]) > 0
        )

        if dt == "delete":
            if kind in ("koth_spawner", "koth_cashin") and prev is not None and obs_s is not None:
                self.rift_last_cleared_s = obs_s
            self._entities.pop(key, None)
            self._tombstones[key] = tick
            self._last_event[key] = (tick, DELTA_TYPE_ORDER["delete"])
        else:
            is_new_entity = prev is None
            merged = dict(prev) if prev is not None else {"kind": kind, "entity_index": eidx}
            merged["last_tick"] = tick
            if obs_s is not None:
                merged.setdefault("first_seen_seconds", obs_s)
                merged["last_seen_seconds"] = obs_s

            # Determine spawn-origin verification ONLY on initial creation of a new entity;
            # periodic 60s 'create' keyframes for an already-tracked entity preserve existing provenance!
            # Require either a post-delete reincarnation in the same generation OR a new create strictly
            # past the initial multi-table join/reconnect burst grace window (INITIAL_SPAWN_GRACE_TICKS).
            if is_new_entity:
                verified_new_spawn = bool(
                    dt == "create"
                    and obs_s is not None
                    and self._stream_initialized
                    and self._initial_stream_tick is not None
                    and tick >= self._initial_stream_tick + INITIAL_SPAWN_GRACE_TICKS
                ) or bool(
                    reincarnated_after_delete and obs_s is not None
                )
                merged["spawn_origin_verified"] = verified_new_spawn
                merged["verified_spawn_seconds"] = obs_s if verified_new_spawn else None

            field_map = (
                ("team", "m_iTeamNum", int),
                ("health", "m_iHealth", int),
                ("max_health", "m_iMaxHealth", int),
                ("life_state", "m_lifeState", int),
                ("cell_x", "CBodyComponent__m_cellX", int),
                ("cell_y", "CBodyComponent__m_cellY", int),
                ("vec_x", "CBodyComponent__m_vecX", float),
                ("vec_y", "CBodyComponent__m_vecY", float),
            )
            for dst, src, caster in field_map:
                val = row.get(src)
                if val is not None and not isinstance(val, bool):
                    merged[dst] = caster(val)

            self._entities[key] = merged
            self._last_event[key] = (tick, order)

            is_dead_now = (
                (merged.get("health") is not None and int(merged["health"]) <= 0)
                or (merged.get("life_state") is not None and int(merged["life_state"]) != 0)
            )
            if kind == "midboss" and was_standing and is_dead_now:
                self.midboss_in_session_defeats += 1
                if obs_s is not None:
                    self.midboss_last_defeat_s = obs_s
                if self.gamerules_midboss_kill_count is not None and self.gamerules_midboss_kill_count > 0:
                    self.midboss_defeat_kill_number = self.gamerules_midboss_kill_count
                elif self.first_poi_observed_seconds is not None and self.first_poi_observed_seconds <= 120.0:
                    self.midboss_defeat_kill_number = self.midboss_in_session_defeats
                else:
                    self.midboss_defeat_kill_number = None
            elif kind == "sinners" and was_standing and is_dead_now:
                self.sinners_cleared_in_session += 1
                if obs_s is not None:
                    self.sinners_last_machine_clear_s = obs_s
                self.sinners_last_clear_location = _map_quadrant_label(
                    _world_xy(merged), team_a_name="Hidden King", team_b_name="The Archmother"
                )
            elif kind in ("koth_spawner", "koth_cashin"):
                loc = _side_bridge_label(merged)
                if obs_s is not None:
                    self.rift_last_spawner_seen_s = obs_s
                self.rift_last_spawner_location = loc
                if not any(i["entity_index"] == eidx and i["kind"] == kind for i in self.rift_instances_seen):
                    self.rift_instances_seen.append({
                        "kind": kind,
                        "entity_index": eidx,
                        "location": loc,
                        "first_seen_seconds": obs_s,
                        "spawn_origin_verified": bool(merged.get("spawn_origin_verified")),
                    })

        if self.last_event_tick is None or tick >= self.last_event_tick:
            self.last_event_tick = tick
        self._record_entity_snapshot(
            tick=tick,
            observed_seconds=obs_s,
            received_mono=now_m,
            received_at_utc=received_at_utc,
        )
        return True

    def _select_causal_snapshot(
        self,
        history_ticks: list[int],
        history_states: list[dict[str, Any]],
        pruned: bool,
        *,
        target_tick: int | None,
        obs_s: float | None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Select latest snapshot at or before (target_tick, obs_s) without leaking future state."""
        if not history_states:
            return None, "none"

        if target_tick is not None:
            idx = bisect_right(history_ticks, int(target_tick)) - 1
            if idx < 0:
                return None, "pruned" if pruned else "before_history"
            # Guard against pause-boundary / clock-origin drift where tick <= target_tick
            # still carries a strictly future observed_seconds timestamp.
            if obs_s is not None:
                while idx >= 0:
                    s_obs = history_states[idx].get("observed_seconds")
                    if s_obs is None or s_obs <= obs_s + 1.0:
                        break
                    idx -= 1
                if idx < 0:
                    return None, "before_history"
            return history_states[idx], "aligned"

        if obs_s is not None:
            # Direct observed_seconds query (without explicit tick): require causal observed_seconds <= obs_s
            for idx in range(len(history_states) - 1, -1, -1):
                s_obs = history_states[idx].get("observed_seconds")
                if s_obs is not None and s_obs <= obs_s + 1e-6:
                    return history_states[idx], "aligned"
            return None, "pruned" if pruned else "before_history"

        return None, "none"

    def build_snapshot(
        self,
        *,
        observed_seconds: float | None,
        mode: str | None,
        status: str | None,
        stale: bool = False,
        paused: bool = False,
        playback_state: str | None = None,
        focus_side: str | None = None,
        focus_team: str | None = None,
        team_a_name: str = "Hidden King",
        team_b_name: str = "The Archmother",
        team_readiness: Mapping[str, Any] | None = None,
        soul_gap: int | None = None,
        primary_play_id: str | None = None,
        session_id: str | None = None,
        target_tick: int | None = None,
        tick_rate: float | None = None,
        now_mono: float | None = None,
    ) -> dict[str, Any]:
        """Build the unified, causally aligned Map Opportunities payload shared by / and /coaching."""
        obs_s = (
            float(observed_seconds)
            if observed_seconds is not None and not isinstance(observed_seconds, bool) and math.isfinite(float(observed_seconds))
            else None
        )
        req_tick = int(target_tick) if target_tick is not None and not isinstance(target_tick, bool) else None
        rate = float(tick_rate) if tick_rate is not None and float(tick_rate) > 0 else DEFAULT_TICK_RATE
        now_m = time.monotonic() if now_mono is None else float(now_mono)

        is_recorded = mode == "recorded"
        is_paused = bool(paused or (is_recorded and playback_state == "paused"))
        is_player_noncurrent = bool(
            stale
            or (mode == "live" and status in ("stopped", "error", "rate_limited", "reconnecting", "ended"))
            or (is_recorded and playback_state in ("stopped", "finished"))
        )

        # Select strictly causal entity and GameRules snapshots at or before (req_tick, obs_s)
        ent_snap, ent_align = self._select_causal_snapshot(
            self._entity_history_ticks,
            self._entity_history,
            self._entity_history_pruned,
            target_tick=req_tick,
            obs_s=obs_s,
        )
        gr_snap, gr_align = self._select_causal_snapshot(
            self._gr_history_ticks,
            self._gr_history,
            self._gr_history_pruned,
            target_tick=req_tick,
            obs_s=obs_s,
        )

        # Independent POI stream health, quiet age, and causal lag contract (live mode only)
        poi_stream_failed = bool(mode == "live" and not self.stream_connected)
        poi_quiet_age_s: float | None = None
        if mode == "live" and self.last_received_mono is not None:
            poi_quiet_age_s = max(0.0, now_m - self.last_received_mono)
        poi_stream_quiet = bool(
            mode == "live"
            and self.stream_connected
            and poi_quiet_age_s is not None
            and poi_quiet_age_s > self.max_quiet_seconds
        )

        poi_lag_s: float | None = None
        if mode == "live" and obs_s is not None:
            if req_tick is not None and self.source_watermark_tick is not None:
                if self.source_watermark_tick >= req_tick:
                    poi_lag_s = 0.0
                else:
                    poi_lag_s = (req_tick - self.source_watermark_tick) / rate
            elif self.source_watermark_seconds is not None and ent_snap is not None:
                poi_lag_s = max(0.0, obs_s - self.source_watermark_seconds)
            elif ent_snap is not None and ent_snap.get("observed_seconds") is not None:
                poi_lag_s = max(0.0, obs_s - float(ent_snap["observed_seconds"]))

        poi_stream_lagging = bool(
            mode == "live"
            and self.stream_connected
            and poi_lag_s is not None
            and poi_lag_s > self.max_lag_seconds
        )

        # Late clock initialization guard: if entity snapshot lacks observed_seconds when querying by time
        ent_clock_unverified = bool(
            ent_snap is not None
            and ent_snap.get("observed_seconds") is None
            and req_tick is None
        )
        if ent_clock_unverified:
            ent_snap = None
            ent_align = "clock_uninitialized"

        poi_awaiting_recovery = bool(
            mode == "live"
            and self.stream_generation > 0
            and (
                self._current_gen_poi_events == 0
                or ent_snap is None
                or ent_snap.get("stream_generation") != self.stream_generation
            )
        )
        poi_stream_stale = bool(poi_stream_failed or poi_stream_quiet or poi_stream_lagging or poi_awaiting_recovery)
        is_poi_noncurrent = bool(is_player_noncurrent or poi_stream_stale)
        is_live_active = bool(
            mode == "live"
            and status == "live"
            and not is_poi_noncurrent
            and not is_paused
            and self.stream_connected
        )

        # Build honest freshness status & label
        if mode is None or obs_s is None:
            freshness_status = "standby"
            freshness_label = "Waiting for match clock"
        elif is_paused:
            freshness_status = "paused"
            freshness_label = f"Paused at {_fmt_mmss(obs_s)} — timers frozen"
        elif is_recorded:
            freshness_status = "recorded"
            freshness_label = f"Recorded at {_fmt_mmss(obs_s)} (schedule context only)"
        elif is_player_noncurrent:
            freshness_status = "stale"
            freshness_label = f"Stale / {status or 'historical'} at {_fmt_mmss(obs_s)}"
        elif self.stream_reconnecting:
            freshness_status = "poi_reconnecting"
            freshness_label = f"POI stream reconnecting at {_fmt_mmss(obs_s)} (retained)"
        elif poi_stream_failed:
            freshness_status = "poi_unavailable"
            freshness_label = f"POI stream unavailable at {_fmt_mmss(obs_s)} (retained)"
        elif poi_awaiting_recovery:
            freshness_status = "poi_awaiting_recovery"
            freshness_label = f"POI awaiting recovery keyframe at {_fmt_mmss(obs_s)} (retained)"
        elif poi_stream_quiet:
            freshness_status = "poi_quiet"
            freshness_label = f"POI stream quiet ({int(round(poi_quiet_age_s or 0))}s) — retained"
        elif poi_stream_lagging:
            freshness_status = "poi_lagging"
            freshness_label = f"POI stream lagging ({int(round(poi_lag_s or 0))}s) — retained"
        elif ent_align in ("before_history", "pruned"):
            freshness_status = "live_unaligned"
            freshness_label = f"Live · clock {_fmt_mmss(obs_s)} (no causal POI snapshot at tick)"
        elif self.stream_connected and ent_snap is not None:
            freshness_status = "live_observed"
            freshness_label = f"Live · clock {_fmt_mmss(obs_s)} (spectator delayed)"
        else:
            freshness_status = "live_waiting"
            freshness_label = f"Live · clock {_fmt_mmss(obs_s)} (awaiting POI rows)"

        # Extract readiness context for conditional cues (never invents missing values)
        coached_tr = (team_readiness or {}).get("coached") if isinstance(team_readiness, Mapping) else None
        opp_tr = (team_readiness or {}).get("opponent") if isinstance(team_readiness, Mapping) else None
        coached_alive = coached_tr.get("alive_count") if isinstance(coached_tr, Mapping) and coached_tr.get("alive_verified") else None
        opp_alive = opp_tr.get("alive_count") if isinstance(opp_tr, Mapping) and opp_tr.get("alive_verified") else None
        coached_dead = (6 - int(coached_alive)) if coached_alive is not None else None
        opp_dead = (6 - int(opp_alive)) if opp_alive is not None else None

        stale_reason_short = (
            "stream reconnecting"
            if self.stream_reconnecting
            else "stream unavailable"
            if poi_stream_failed
            else "awaiting recovery keyframe"
            if poi_awaiting_recovery
            else "stream quiet"
            if poi_stream_quiet
            else "stream lagging"
            if poi_stream_lagging
            else "feed stale"
        )

        mid_boss = self._build_mid_boss(
            obs_s=obs_s,
            mode=mode,
            is_live_active=is_live_active,
            is_paused=is_paused,
            is_poi_noncurrent=is_poi_noncurrent,
            stale_reason_short=stale_reason_short,
            freshness_label=freshness_label,
            focus_team=focus_team,
            coached_dead=coached_dead,
            opp_dead=opp_dead,
            ent_snap=ent_snap,
            gr_snap=gr_snap,
        )
        unstable_rifts = self._build_unstable_rifts(
            obs_s=obs_s,
            mode=mode,
            is_live_active=is_live_active,
            is_paused=is_paused,
            is_poi_noncurrent=is_poi_noncurrent,
            stale_reason_short=stale_reason_short,
            freshness_label=freshness_label,
            focus_team=focus_team,
            coached_dead=coached_dead,
            soul_gap=soul_gap,
            ent_snap=ent_snap,
        )
        sinners = self._build_sinners(
            obs_s=obs_s,
            mode=mode,
            is_live_active=is_live_active,
            is_paused=is_paused,
            is_poi_noncurrent=is_poi_noncurrent,
            stale_reason_short=stale_reason_short,
            freshness_label=freshness_label,
            focus_team=focus_team,
            team_a_name=team_a_name,
            team_b_name=team_b_name,
            soul_gap=soul_gap,
            ent_snap=ent_snap,
        )

        return {
            "session_id": session_id,
            "rules_version": POI_RULES_VERSION,
            "rules_sources": copy.deepcopy(POI_RULES_SOURCES),
            "observed_seconds": obs_s,
            "observed_clock": _fmt_mmss(obs_s) or "—:—",
            "requested_tick": req_tick,
            "poi_snapshot_tick": ent_snap["tick"] if ent_snap is not None else None,
            "poi_snapshot_generation": ent_snap.get("stream_generation") if ent_snap is not None else None,
            "poi_awaiting_recovery": poi_awaiting_recovery,
            "poi_alignment_status": ent_align,
            "gamerules_alignment_status": gr_align,
            "mode": mode,
            "paused": is_paused,
            "stale": is_poi_noncurrent,
            "player_feed_stale": is_player_noncurrent,
            "poi_stream_stale": poi_stream_stale,
            "poi_stream_reconnecting": self.stream_reconnecting,
            "poi_quiet_age_seconds": round(poi_quiet_age_s, 1) if poi_quiet_age_s is not None else None,
            "poi_lag_seconds": round(poi_lag_s, 1) if poi_lag_s is not None else None,
            "freshness_status": freshness_status,
            "freshness_label": freshness_label,
            "stream_generation": self.stream_generation,
            "stream_connected": self.stream_connected,
            "events_received": self.events_received,
            "schema_checked": self.schema_checked,
            "supported_tables": dict(self.supported_tables),
            "stream_unavailable_reason": self.stream_unavailable_reason,
            "focus_side": focus_side,
            "focus_team": focus_team,
            "primary_play_id": primary_play_id,
            "ml_excluded_note": "Map opportunities provide conditional coaching context only and never enter ML models or alter win probabilities.",
            "items": [mid_boss, unstable_rifts, sinners],
            "by_id": {
                "mid_boss": mid_boss,
                "unstable_rifts": unstable_rifts,
                "sinners_sacrifice": sinners,
            },
        }

    def _build_mid_boss(
        self,
        *,
        obs_s: float | None,
        mode: str | None,
        is_live_active: bool,
        is_paused: bool,
        is_poi_noncurrent: bool,
        stale_reason_short: str,
        freshness_label: str,
        focus_team: str | None,
        coached_dead: int | None,
        opp_dead: int | None,
        ent_snap: Mapping[str, Any] | None,
        gr_snap: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        entities = ent_snap["entities"] if ent_snap is not None else {}
        standing = [
            e for (k, _idx), e in entities.items()
            if k == "midboss" and e.get("life_state") == 0 and (e.get("health") or 0) > 0
        ]
        table_supported = (not self.schema_checked) or self.supported_tables.get("midboss", False)
        kill_count = gr_snap.get("midboss_kill_count") if gr_snap is not None else None
        amber_rejuv = gr_snap.get("amber_rejuv_count") if gr_snap is not None else None
        sapphire_rejuv = gr_snap.get("sapphire_rejuv_count") if gr_snap is not None else None

        # Combine causal defeat timestamps from entity and GameRules snapshots (both <= playbook clock)
        ent_defeat_s = ent_snap.get("midboss_last_defeat_s") if ent_snap is not None else None
        gr_defeat_s = gr_snap.get("midboss_last_defeat_s") if gr_snap is not None else None
        if ent_defeat_s is not None and (gr_defeat_s is None or ent_defeat_s >= gr_defeat_s):
            last_defeat_s = ent_defeat_s
            defeat_kill_num = ent_snap.get("midboss_defeat_kill_number")
        else:
            last_defeat_s = gr_defeat_s
            defeat_kill_num = gr_snap.get("midboss_defeat_kill_number") if gr_snap is not None else None

        state = "unknown"
        state_label = "Unknown"
        source_basis = "unknown"
        window_text = "Respawn 7:00 / 6:00 / 5:00 after defeats"
        countdown_seconds: float | None = None
        countdown_is_range = False
        health_pct: float | None = None
        location = "Mid Pit (Center)"
        detail_lines: list[str] = [
            "Starts spawned at 0:00 (May 22, 2026 patch); respawns 7m after 1st kill, 6m after 2nd, 5m after 3rd+.",
        ]
        if kill_count is not None:
            detail_lines.append(f"Observed GameRules Mid Boss kills: {kill_count}.")
        if amber_rejuv is not None or sapphire_rejuv is not None:
            detail_lines.append(
                f"Observed Rejuvenator credits — Hidden King: {amber_rejuv or 0}, "
                f"The Archmother: {sapphire_rejuv or 0}."
            )

        if obs_s is None or mode is None:
            state = "unknown"
            state_label = "Waiting"
            source_basis = "none"
            window_text = "Spawns at 0:00"
        elif mode == "live" and self.schema_checked and not table_supported:
            state = "unsupported"
            state_label = "Unsupported"
            source_basis = "unsupported"
            window_text = "CNPC_MidBoss not in current schema"
            detail_lines.append("Mid Boss entity table is unavailable in the current schema.")
        elif standing:
            ent = standing[0]
            hp = ent.get("health")
            mhp = ent.get("max_health")
            if hp is not None and mhp is not None and int(mhp) > 0:
                health_pct = round(100.0 * max(0, int(hp)) / int(mhp), 1)
            if is_poi_noncurrent:
                state = "stale"
                state_label = "Stale · last seen alive"
                source_basis = "stale_observed"
                seen_clock = _fmt_mmss(ent_snap.get("observed_seconds")) or _fmt_mmss(obs_s)
                window_text = f"Last seen alive at {seen_clock} ({stale_reason_short})"
            else:
                state = "observed_alive"
                state_label = "Observed alive"
                source_basis = "observed_live"
                if health_pct is not None and health_pct < 99.5:
                    roar = " (below 25% roar)" if health_pct <= 25.0 else ""
                    window_text = f"Alive · {health_pct:.0f}% HP{roar}"
                else:
                    window_text = "Alive in Mid Pit"
            if health_pct is not None:
                detail_lines.append(f"Verified CNPC_MidBoss health: {int(hp):,} / {int(mhp):,} ({health_pct:.1f}%).")
        elif last_defeat_s is not None and obs_s >= last_defeat_s:
            elapsed_since_defeat = obs_s - last_defeat_s
            if defeat_kill_num is not None:
                respawn_s = mid_boss_respawn_duration(int(defeat_kill_num))
                rem = respawn_s - elapsed_since_defeat
                if is_poi_noncurrent:
                    state = "stale"
                    state_label = "Stale · defeated"
                    source_basis = "stale_observed"
                    window_text = f"Defeated at {_fmt_mmss(last_defeat_s)} ({stale_reason_short})"
                elif rem > 0:
                    state = "confirmed_cleared"
                    state_label = "Defeated · respawning"
                    source_basis = "observed_live"
                    countdown_seconds = round(rem, 1)
                    target_clock = _fmt_mmss(last_defeat_s + respawn_s)
                    window_text = f"Respawns in {_fmt_mmss(rem)} (est. {target_clock})"
                else:
                    state = "expected_window"
                    state_label = "Expected up (unconfirmed)"
                    source_basis = "schedule_estimate"
                    window_text = "Respawn timer elapsed — awaiting live entity confirmation"
                detail_lines.append(
                    f"Confirmed in-session defeat #{defeat_kill_num} at {_fmt_mmss(last_defeat_s)} "
                    f"({int(respawn_s // 60)}m respawn rule)."
                )
            else:
                rem_min = 300.0 - elapsed_since_defeat
                rem_max = 420.0 - elapsed_since_defeat
                countdown_is_range = True
                if is_poi_noncurrent:
                    state = "stale"
                    state_label = "Stale · defeated"
                    source_basis = "stale_observed"
                    window_text = f"Defeated at {_fmt_mmss(last_defeat_s)} ({stale_reason_short})"
                elif rem_max > 0:
                    state = "confirmed_cleared"
                    state_label = "Defeated · respawn window"
                    source_basis = "schedule_estimate"
                    lo_txt = _fmt_mmss(max(0.0, rem_min))
                    hi_txt = _fmt_mmss(rem_max)
                    window_text = f"Respawn window {lo_txt}–{hi_txt} (prior kill count unknown)"
                else:
                    state = "expected_window"
                    state_label = "Expected up (unconfirmed)"
                    source_basis = "schedule_estimate"
                    window_text = "5–7m window elapsed — awaiting live entity confirmation"
                detail_lines.append(
                    f"Confirmed defeat at {_fmt_mmss(last_defeat_s)}, but prior kill count is unknown (respawn is 7m/6m/5m by kill #)."
                )
        elif mode == "recorded":
            state = "unknown"
            state_label = "Unknown (recorded)"
            source_basis = "schedule_estimate"
            window_text = "Starts spawned at 0:00 · live state not in replay"
            detail_lines.append("Recorded research playback does not include live CNPC_MidBoss entity rows.")
        elif is_poi_noncurrent:
            state = "stale"
            state_label = "Stale · unknown"
            source_basis = "stale_observed"
            window_text = f"POI feed not current ({stale_reason_short}); Mid Boss status unknown"
        else:
            state = "unknown"
            state_label = "Unknown"
            source_basis = "unknown"
            if kill_count is not None and kill_count > 0:
                window_text = f"Not seen alive ({kill_count} prior kill{'s' if kill_count != 1 else ''}; defeat time unknown)"
                detail_lines.append("Late join with prior Mid Boss kills; defeat timestamp is unknown so no respawn timer is invented.")
            else:
                window_text = "Awaiting live Mid Boss entity confirmation"

        # Conditional coaching cue — strictly suppressed on noncurrent, paused, unknown, or unsupported states
        suggested_play_id: str | None = None
        if obs_s is None or mode is None:
            cue = "Connect a match to monitor Mid Boss status alongside team readiness."
        elif is_poi_noncurrent or is_paused:
            cue = "Paused, stale, or unavailable POI feed — verify Mid Pit live in-game before calling a play."
        elif state == "observed_alive" and is_live_active:
            if coached_dead is not None and coached_dead >= 2:
                suggested_play_id = "recover_economy"
                cue = f"Consider holding waves while {coached_dead} allies are dead; check enemy pit threat before contesting."
            elif opp_dead is not None and opp_dead >= 2 and (coached_dead is None or coached_dead == 0):
                suggested_play_id = "fight_with_advantage"
                cue = f"Consider checking Mid Boss or opposite-lane pressure with {opp_dead} opponents dead (confirm pit vision and cooldowns first)."
            else:
                suggested_play_id = "trade_map_pressure"
                cue = "Consider checking team readiness, lane waves, and pit vision before committing to Mid Boss or trading side pressure."
        elif state == "confirmed_cleared" and is_live_active and countdown_seconds is not None and countdown_seconds <= 90.0:
            suggested_play_id = "trade_map_pressure"
            cue = "Consider prepping lane waves and checking readiness ahead of the Mid Boss respawn window."
        elif state == "expected_window" and is_live_active:
            suggested_play_id = "trade_map_pressure"
            cue = "Respawn window reached (unconfirmed live) — check minimap icon and team readiness before rotating."
        else:
            cue = "Mid Boss status unconfirmed — check Tab / minimap timer in-game before calling pit plays."

        return {
            "id": "mid_boss",
            "name": "Mid Boss",
            "location": location,
            "state": state,
            "state_label": state_label,
            "source_basis": source_basis,
            "window_text": window_text,
            "countdown_seconds": countdown_seconds,
            "countdown_is_range": countdown_is_range,
            "health_pct": health_pct,
            "freshness_label": freshness_label,
            "coaching_cue": cue,
            "suggested_play_id": suggested_play_id,
            "details": detail_lines,
            "locations": [],
        }

    def _build_unstable_rifts(
        self,
        *,
        obs_s: float | None,
        mode: str | None,
        is_live_active: bool,
        is_paused: bool,
        is_poi_noncurrent: bool,
        stale_reason_short: str,
        freshness_label: str,
        focus_team: str | None,
        coached_dead: int | None,
        soul_gap: int | None,
        ent_snap: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        entities = ent_snap["entities"] if ent_snap is not None else {}
        active_spawners = [
            e for (k, _idx), e in entities.items()
            if k in ("koth_spawner", "koth_cashin")
        ]
        rift_last_cleared_s = ent_snap.get("rift_last_cleared_s") if ent_snap is not None else None
        spawner_supported = (not self.schema_checked) or self.supported_tables.get("koth_spawner", False) or self.supported_tables.get("koth_cashin", False)

        state = "unknown"
        state_label = "Unknown"
        source_basis = "unknown"
        location = "Side-lane bridge (random)"
        window_text = "Variable window: 10:00–12:00, then every 6:00–8:00"
        countdown_seconds: float | None = None
        countdown_is_range = True
        locations_list: list[dict[str, Any]] = []
        detail_lines: list[str] = [
            "Variable spawn window (Jun 30 / Jul 9, 2026 patches): first teaser 10:00–12:00, +60s map reveal, +20s opens, despawns 60s later if unclaimed; subsequent rifts 6:00–8:00 after previous.",
            "Capture progress/contest control fields are not shown until empirically verified live.",
        ]

        if obs_s is None or mode is None:
            state = "unknown"
            state_label = "Waiting"
            source_basis = "none"
            window_text = "First window 10:00–12:00"
        elif mode == "live" and self.schema_checked and not spawner_supported:
            state = "unsupported"
            state_label = "Unsupported"
            source_basis = "unsupported"
            window_text = "Rift spawner/cash-in tables not in current schema"
        elif active_spawners:
            for ent in sorted(active_spawners, key=lambda x: int(x["entity_index"])):
                loc = _side_bridge_label(ent)
                locations_list.append({
                    "entity_index": int(ent["entity_index"]),
                    "kind": ent["kind"],
                    "location": loc,
                    "first_seen_clock": _fmt_mmss(ent.get("first_seen_seconds")),
                    "spawn_origin_verified": bool(ent.get("spawn_origin_verified")),
                })
            location = locations_list[0]["location"]
            has_cashin = any(e["kind"] == "koth_cashin" for e in active_spawners)
            if is_poi_noncurrent:
                state = "stale"
                state_label = "Stale · last seen"
                source_basis = "stale_observed"
                seen_clock = _fmt_mmss(ent_snap.get("observed_seconds")) or _fmt_mmss(obs_s)
                window_text = f"Last seen at {location} ({seen_clock}, {stale_reason_short})"
            elif has_cashin:
                state = "observed_available"
                state_label = "Observed active"
                source_basis = "observed_live"
                countdown_is_range = False
                window_text = f"Active rift entity at {location} (confirm safety in-game)"
            else:
                state = "observed_spawning"
                state_label = "Observed spawning"
                source_basis = "observed_live"
                countdown_is_range = False
                spawner = sorted(active_spawners, key=lambda x: int(x["entity_index"]))[0]
                if spawner.get("spawn_origin_verified") and spawner.get("verified_spawn_seconds") is not None:
                    spawn_s = float(spawner["verified_spawn_seconds"])
                    open_eta = (spawn_s + UNSTABLE_RIFT_ANNOUNCE_DELAY_S + UNSTABLE_RIFT_OPEN_AFTER_ANNOUNCE_S) - obs_s
                    if open_eta > 0:
                        countdown_seconds = round(open_eta, 1)
                        window_text = f"Bridge spawner seen ({location}) · opens ~{_fmt_mmss(open_eta)}"
                    else:
                        window_text = f"Bridge spawner active ({location}) · check open/despawn in-game"
                else:
                    # Late join or reconnect discovery time is NOT a verified spawn origin!
                    countdown_seconds = None
                    window_text = f"Bridge spawner observed ({location}) · opening time unknown"
                    detail_lines.append(
                        "Observed on initial join/reconnect keyframe — spawn origin is unverified, so opening countdown is withheld."
                    )
            detail_lines.append(f"Observed {len(active_spawners)} live rift entity instance(s) via CCitadelItemKothSpawner / CCitadel_KothCashIn.")
        elif is_poi_noncurrent:
            state = "stale"
            state_label = "Stale · unknown"
            source_basis = "stale_observed"
            window_text = f"POI feed not current ({stale_reason_short}) at {_fmt_mmss(obs_s)}"
        elif rift_last_cleared_s is not None and obs_s >= rift_last_cleared_s:
            elapsed = obs_s - rift_last_cleared_s
            rem_min = UNSTABLE_RIFT_RESPAWN_MIN_S - elapsed
            rem_max = UNSTABLE_RIFT_RESPAWN_MAX_S - elapsed
            if rem_min > 0:
                state = "expected_window"
                state_label = "Expected window (est.)"
                source_basis = "schedule_estimate"
                window_text = f"Next window in {_fmt_mmss(rem_min)}–{_fmt_mmss(rem_max)} (6:00–8:00 rule)"
            elif rem_max >= 0:
                state = "expected_window"
                state_label = "In spawn window (est.)"
                source_basis = "schedule_estimate"
                window_text = f"Inside 6:00–8:00 window (up to {_fmt_mmss(rem_max)} left; unconfirmed)"
            else:
                state = "unknown"
                state_label = "Unknown (window passed)"
                source_basis = "unknown"
                window_text = "Estimated window passed without live confirmation"
            detail_lines.append(
                f"Previous rift cleared/ended at {_fmt_mmss(rift_last_cleared_s)}; next spawn is variable (+/- 1m)."
            )
        elif obs_s < UNSTABLE_RIFT_FIRST_MIN_S:
            rem_min = UNSTABLE_RIFT_FIRST_MIN_S - obs_s
            rem_max = UNSTABLE_RIFT_FIRST_MAX_S - obs_s
            state = "expected_window"
            state_label = "Expected window (est.)"
            source_basis = "schedule_estimate"
            window_text = f"First window 10:00–12:00 (in {_fmt_mmss(rem_min)}–{_fmt_mmss(rem_max)})"
        elif obs_s <= UNSTABLE_RIFT_FIRST_MAX_S:
            rem_max = UNSTABLE_RIFT_FIRST_MAX_S - obs_s
            state = "expected_window"
            state_label = "In first window (est.)"
            source_basis = "schedule_estimate"
            window_text = f"Inside 10:00–12:00 teaser window ({_fmt_mmss(rem_max)} left; unconfirmed)"
        else:
            state = "unknown"
            state_label = "Unknown"
            source_basis = "unknown"
            window_text = "Past 12:00 with no observed rift history (respawns every 6:00–8:00)"
            detail_lines.append("Without an observed prior rift clear or live spawner row, exact rift availability is unknown.")

        # Conditional coaching cue
        suggested_play_id: str | None = None
        trailing = soul_gap is not None and soul_gap < -1500
        if obs_s is None or mode is None:
            cue = "Connect a match to track Unstable Rift windows and bridge spawns."
        elif is_poi_noncurrent or is_paused:
            cue = "Paused, stale, or unavailable POI feed — confirm rift announcements in-game."
        elif state in ("observed_spawning", "observed_available") and is_live_active:
            if coached_dead is not None and coached_dead >= 2:
                suggested_play_id = "trade_map_pressure"
                cue = f"Rift at {location}, but {coached_dead} allies are dead — consider trading opposite-lane waves instead of contesting down numbers."
            elif trailing:
                suggested_play_id = "fight_with_advantage"
                cue = f"Consider checking readiness for {location} (comeback capture/resist scaling applies when trailing) — confirm enemy positions first."
            else:
                suggested_play_id = "fight_with_advantage"
                cue = f"Consider checking team readiness and side-lane pressure around {location} before committing (bridge fights reveal participants)."
        elif state == "expected_window" and (is_live_active or mode == "recorded"):
            suggested_play_id = "trade_map_pressure" if is_live_active else None
            cue = "Schedule window only (not confirmed active) — prep side-lane waves and check readiness before the bridge reveal."
        else:
            cue = "Rift cycle unconfirmed — watch for the 60s in-world bridge teaser and 20s global announcement."

        return {
            "id": "unstable_rifts",
            "name": "Unstable Rifts",
            "location": location,
            "state": state,
            "state_label": state_label,
            "source_basis": source_basis,
            "window_text": window_text,
            "countdown_seconds": countdown_seconds,
            "countdown_is_range": countdown_is_range,
            "freshness_label": freshness_label,
            "coaching_cue": cue,
            "suggested_play_id": suggested_play_id,
            "details": detail_lines,
            "locations": locations_list,
        }

    def _build_sinners(
        self,
        *,
        obs_s: float | None,
        mode: str | None,
        is_live_active: bool,
        is_paused: bool,
        is_poi_noncurrent: bool,
        stale_reason_short: str,
        freshness_label: str,
        focus_team: str | None,
        team_a_name: str,
        team_b_name: str,
        soul_gap: int | None,
        ent_snap: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        entities = ent_snap["entities"] if ent_snap is not None else {}
        standing = [
            e for (k, _idx), e in entities.items()
            if k == "sinners" and e.get("life_state") == 0 and (e.get("health") or 0) > 0
        ]
        cleared_in_session = int(ent_snap.get("sinners_cleared_in_session", 0)) if ent_snap is not None else 0
        last_clear_s = ent_snap.get("sinners_last_machine_clear_s") if ent_snap is not None else None
        table_supported = (not self.schema_checked) or self.supported_tables.get("sinners", False)
        sites = _cluster_sinners_sites(standing, team_a_name=team_a_name, team_b_name=team_b_name) if standing else []

        state = "unknown"
        state_label = "Unknown"
        source_basis = "unknown"
        location = f"11 map sites ({SINNERS_TOTAL_MACHINES} machines)"
        window_text = "Spawns at 8:00 · 5:00 respawn after full site clear"
        countdown_seconds: float | None = None
        detail_lines: list[str] = [
            "Initial spawn 8:00; 15 machines across 11 sites (6 solo, 4 hybrid camps with Haunts, 1 triple-machine site).",
            "Respawns 5:00 ONLY after the entire site is cleared (all machines AND all Haunts in hybrid camps); clearing one machine does not start a hybrid camp's respawn.",
        ]

        if obs_s is None or mode is None:
            state = "unknown"
            state_label = "Waiting"
            source_basis = "none"
            window_text = "First spawn at 8:00"
        elif mode == "live" and self.schema_checked and not table_supported:
            state = "unsupported"
            state_label = "Unsupported"
            source_basis = "unsupported"
            window_text = "CNPC_Neutral_SinnersSacrifice not in current schema"
        elif obs_s < SINNERS_INITIAL_SPAWN_S:
            rem = SINNERS_INITIAL_SPAWN_S - obs_s
            if is_poi_noncurrent:
                state = "stale"
                state_label = "Stale · pre-spawn"
                source_basis = "stale_observed"
                window_text = f"Initial spawn at 8:00 ({_fmt_mmss(rem)} left · {stale_reason_short})"
            else:
                state = "expected_window"
                state_label = "Initial spawn (est.)"
                source_basis = "schedule_estimate"
                countdown_seconds = round(rem, 1)
                window_text = f"Initial spawn at 8:00 (in {_fmt_mmss(rem)})"
        elif standing:
            n_m = len(standing)
            n_s = len(sites)
            top_loc = sites[0]["location"] if sites else "Map jungle"
            location = f"{n_s} active site{'s' if n_s != 1 else ''} (e.g. {top_loc})"
            if is_poi_noncurrent:
                state = "stale"
                state_label = f"Stale · {n_m} seen"
                source_basis = "stale_observed"
                window_text = f"Last seen: {n_m} machine{'s' if n_m != 1 else ''} across {n_s} site{'s' if n_s != 1 else ''} ({stale_reason_short})"
            else:
                state = "observed_available"
                state_label = f"Observed · {n_m} up"
                source_basis = "observed_live"
                window_text = f"{n_m} standing machine{'s' if n_m != 1 else ''} across {n_s} site{'s' if n_s != 1 else ''}"
            detail_lines.append(
                f"Observed standing CNPC_Neutral_SinnersSacrifice entities: {n_m}/{SINNERS_TOTAL_MACHINES} machines in {n_s}/{SINNERS_TOTAL_SITES} clustered sites."
            )
            if cleared_in_session > 0:
                detail_lines.append(
                    f"In-session machine clears observed: {cleared_in_session} (latest at {_fmt_mmss(last_clear_s)}; hybrid-camp Haunt clears not tracked)."
                )
        elif mode == "recorded":
            state = "unknown"
            state_label = "Unknown (recorded)"
            source_basis = "unknown"
            window_text = "Past 8:00 · live machine state not in replay (5:00 respawn after full clear)"
            detail_lines.append("Recorded research playback does not include live Sinner's Sacrifice entity rows.")
        elif is_poi_noncurrent:
            state = "stale"
            state_label = "Stale · unknown"
            source_basis = "stale_observed"
            window_text = f"POI feed not current ({stale_reason_short}) at {_fmt_mmss(obs_s)}"
        elif cleared_in_session > 0 and last_clear_s is not None:
            state = "confirmed_cleared"
            state_label = "Cleared · respawn est."
            source_basis = "observed_live"
            window_text = (
                f"0 standing seen · last machine clear {_fmt_mmss(last_clear_s)} "
                f"(5:00+ respawn after full camp clear)"
            )
            detail_lines.append(
                "No standing machines observed; respawn depends on full clear of each site (including hybrid-camp Haunts)."
            )
        else:
            state = "unknown"
            state_label = "Unknown"
            source_basis = "unknown"
            window_text = "Past 8:00 · awaiting live Sinner's Sacrifice rows (5:00 respawn after full clear)"

        # Conditional coaching cue
        suggested_play_id: str | None = None
        if obs_s is None or mode is None:
            cue = "Connect a match to monitor Sinner's Sacrifice economy routes."
        elif is_poi_noncurrent or is_paused:
            cue = "Paused, stale, or unavailable POI feed — check minimap slot icons in-game."
        elif state == "observed_available" and is_live_active:
            suggested_play_id = "recover_economy"
            cue = "Consider routing a safe hero to punch standing Sinner's Sacrifice machines for souls + permanent buffs (melee-only; confirm enemy vision first)."
        elif state == "expected_window" and is_live_active and countdown_seconds is not None and countdown_seconds <= 90.0:
            suggested_play_id = "recover_economy"
            cue = "Initial 8:00 spawn approaching — consider clearing nearby waves to contest safe Sinner's Sacrifice sites on spawn."
        elif state == "expected_window":
            suggested_play_id = "recover_economy" if is_live_active else None
            cue = "Pre-8:00 — focus lane waves until Sinner's Sacrifice machines spawn at 8:00."
        else:
            suggested_play_id = None
            cue = "Machine availability unconfirmed — check minimap icons and clear full hybrid camps to reset 5:00 respawns."

        return {
            "id": "sinners_sacrifice",
            "name": "Sinner's Sacrifice",
            "location": location,
            "state": state,
            "state_label": state_label,
            "source_basis": source_basis,
            "window_text": window_text,
            "countdown_seconds": countdown_seconds,
            "countdown_is_range": False,
            "standing_machines": len(standing) if standing else (0 if (is_live_active and ent_snap is not None and obs_s is not None and obs_s >= SINNERS_INITIAL_SPAWN_S) else None),
            "standing_sites": len(sites) if sites else (0 if (is_live_active and ent_snap is not None and obs_s is not None and obs_s >= SINNERS_INITIAL_SPAWN_S) else None),
            "freshness_label": freshness_label,
            "coaching_cue": cue,
            "suggested_play_id": suggested_play_id,
            "details": detail_lines,
            "locations": sites,
        }
