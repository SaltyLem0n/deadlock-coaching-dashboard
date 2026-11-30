"""Isolated live objective tracker & combined-budget 4th SSE stream (Phase A2–A5).

Design invariants (post-Codex A1 & A2 reviews):
  - Shows **observed standing** aggregate counts (Guardians, Walkers, Base
    Guardian statues, observed Patron entity) using ``m_lifeState == 0`` and
    ``m_iHealth > 0``.
  - Keeps ``lost_counts = None`` (unknown) until full-map completeness is
    empirically proven; never computes ``expected_total - observed_standing``.
  - Explicitly sets ``shrines_available = False`` and
    ``patron_phase_available = False``; makes no Patron Stage-1/Core claims.
  - Retains per-generation deletion tombstones and explicit same-tick ordering
    (``create < update < delete``) so delayed older updates/creates can never
    resurrect deleted entities; allows re-incarnation only via a verified
    ``create`` at ``tick > tombstone_tick``.
  - Enforces a bounded-lag and wall-clock freshness contract on
    ``state_at_tick`` so large tick gaps, quiet/stalled streams, and paused
    matches produce retained observations (``aligned=False``,
    ``current_supported=False``) rather than claiming current alignment.
  - Enforces BOTH a per-session byte allowance AND the combined 20 GB ceiling
    (API + browser via ``BrowserBudget``) using a bounded byte reader
    (``raw.read(remaining)``), an incremental byte-level SSE parser, in-place
    chunk reservation renewal (without reconnecting), and cross-process
    locking via ``BrowserBudget.locked()``.
"""

from __future__ import annotations

from bisect import bisect_right
from contextlib import nullcontext
import copy
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterator, Mapping

import requests
from urllib3 import exceptions as urllib3_exceptions

from deadlock_live.shared import BrowserBudget
from deadlock_live.tower_health import (
    HealthSample,
    StructureHealthRecord,
    TowerCueConfig,
    compute_recent_damage_from_samples,
    parse_valid_float,
    parse_valid_int,
)
from deadlock_live.v2.budget import (
    DEFAULT_LIVE_V2_ROOT,
    HARD_CAP_BYTES,
    BudgetExceededError,
    BudgetLedger,
    utc_now,
)

DEFAULT_OBJECTIVE_SESSION_MAX_BYTES: int = 50_000_000  # 50 MB per-session allowance
DEFAULT_CHUNK_RESERVATION_BYTES: int = 2_000_000       # 2 MB bounded chunk reservation
DEFAULT_READ_BLOCK_BYTES: int = 8_192                  # Max bytes per bounded read() call
DEFAULT_TICK_RATE: float = 64.0
DEFAULT_MAX_CURRENT_LAG_SECONDS: float = 75.0          # Covers 60s keyframe cadence + 15s margin
DEFAULT_QUIET_THRESHOLD_SECONDS: float = 15.0          # Marks connected_quiet=True
DEFAULT_MAX_URGENT_QUIET_SECONDS: float = 20.0         # Matches player feed 20s staleness bound

OBJECTIVE_TABLES: tuple[tuple[str, str], ...] = (
    ("t1", "CNPC_TrooperBoss"),
    ("t2", "CNPC_Boss_Tier2"),
    ("barrack", "CNPC_BarrackBoss"),
    ("t3", "CNPC_Boss_Tier3"),
)
POI_ENTITY_TABLES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("midboss", "CNPC_MidBoss", ("tick", "entity_index", "delta_type", "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState")),
    ("sinners", "CNPC_Neutral_SinnersSacrifice", ("tick", "entity_index", "delta_type", "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState")),
    ("koth_spawner", "CCitadelItemKothSpawner", ("tick", "entity_index", "delta_type", "m_iTeamNum", "m_iHealth", "m_iMaxHealth")),
    ("koth_cashin", "CCitadel_KothCashIn", ("tick", "entity_index", "delta_type", "m_iTeamNum", "m_iHealth", "m_iMaxHealth")),
)
POSITION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("CBodyComponent__m_cellX", "BIGINT"),
    ("CBodyComponent__m_cellY", "BIGINT"),
    ("CBodyComponent__m_vecX", "FLOAT"),
    ("CBodyComponent__m_vecY", "FLOAT"),
)
REQUIRED_OBJECTIVE_COLUMNS: tuple[str, ...] = (
    "tick",
    "entity_index",
    "delta_type",
    "m_iTeamNum",
    "m_iHealth",
    "m_iMaxHealth",
    "m_lifeState",
    "m_iLane",
)
TEAM_NUM_TO_SIDE: dict[int, str] = {2: "team_a", 3: "team_b"}
DELTA_TYPE_ORDER: dict[str, int] = {"create": 0, "update": 1, "delete": 2}

_COMBINED_BUDGET_LOCK = threading.RLock()


def _schema_table_columns(schema_payload: Any) -> dict[str, set[str]]:
    """Extract {table_name_lower: {column_names}} from demo/schema payload."""
    if not isinstance(schema_payload, Mapping):
        return {}
    tables = schema_payload.get("tables")
    if isinstance(tables, list):
        out: dict[str, set[str]] = {}
        for tbl in tables:
            if not isinstance(tbl, Mapping):
                continue
            name = str(tbl.get("name") or tbl.get("table_name") or "").strip().lower()
            if not name:
                continue
            cols = tbl.get("columns") or []
            out[name] = {
                str(c.get("name") if isinstance(c, Mapping) else c)
                for c in cols
            }
        return out
    return {}


def build_live_objective_query(schema_payload: Any = None) -> str | None:
    """Build narrow 4-table UNION ALL SSE query; fail closed (None) if schema lacks required fields."""
    if schema_payload is not None:
        table_cols = _schema_table_columns(schema_payload)
        if not table_cols:
            return None
        for _kind, tbl in OBJECTIVE_TABLES:
            cols = table_cols.get(tbl.lower())
            if not cols or not set(REQUIRED_OBJECTIVE_COLUMNS).issubset(cols):
                return None

    parts = [
        f"SELECT '{kind}' AS kind, tick, entity_index, delta_type, "
        f"\"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", \"m_lifeState\", \"m_iLane\" FROM {tbl}"
        for kind, tbl in OBJECTIVE_TABLES
    ]
    return " UNION ALL ".join(parts)


def _col_or_cast_null(cols: set[str], col: str, cast_type: str) -> str:
    return f'"{col}"' if col in cols else f'CAST(NULL AS {cast_type}) AS "{col}"'


def build_live_objective_and_poi_query(schema_payload: Any = None) -> tuple[str | None, dict[str, bool]]:
    """Build combined schema-verified objective + optional POI UNION ALL query.

    Each POI table is checked independently so an unsupported POI never disables
    healthy core objective streams. When no POI tables are present in the schema,
    returns the exact 4-table objective query.
    """
    poi_support: dict[str, bool] = {kind: False for kind, _tbl, _req in POI_ENTITY_TABLES}
    base_sql = build_live_objective_query(schema_payload)
    if base_sql is None:
        return None, poi_support
    if schema_payload is None:
        return base_sql, poi_support

    table_cols = _schema_table_columns(schema_payload)
    enabled_poi: list[tuple[str, str, set[str]]] = []
    for kind, tbl, req_cols in POI_ENTITY_TABLES:
        cols = table_cols.get(tbl.lower())
        if cols and set(req_cols).issubset(cols):
            poi_support[kind] = True
            enabled_poi.append((kind, tbl, cols))

    if not enabled_poi:
        return base_sql, poi_support

    parts: list[str] = []
    for kind, tbl in OBJECTIVE_TABLES:
        cols = table_cols.get(tbl.lower(), set())
        pos_sel = ", ".join(_col_or_cast_null(cols, col, typ) for col, typ in POSITION_COLUMNS)
        parts.append(
            f"SELECT '{kind}' AS kind, tick, entity_index, delta_type, "
            f"\"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", \"m_lifeState\", \"m_iLane\", {pos_sel} FROM {tbl}"
        )
    for kind, tbl, cols in enabled_poi:
        life_sel = _col_or_cast_null(cols, "m_lifeState", "BIGINT")
        lane_sel = _col_or_cast_null(cols, "m_iLane", "BIGINT")
        pos_sel = ", ".join(_col_or_cast_null(cols, col, typ) for col, typ in POSITION_COLUMNS)
        parts.append(
            f"SELECT '{kind}' AS kind, tick, entity_index, delta_type, "
            f"\"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", {life_sel}, {lane_sel}, {pos_sel} FROM {tbl}"
        )
    return " UNION ALL ".join(parts), poi_support


class IncrementalSSEParser:
    """Byte-incremental Server-Sent Events parser supporting LF, CRLF, CR, and chunk splits."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._event_name: str = "message"
        self._data_lines: list[str] = []
        self._pending_cr: bool = False
        self.comment_frames: int = 0

    def reset(self) -> None:
        self._buf.clear()
        self._event_name = "message"
        self._data_lines.clear()
        self._pending_cr = False

    def _handle_line(self, raw_line: bytes, out: list[dict[str, Any]]) -> None:
        line = raw_line.decode("utf-8", errors="replace")
        if line == "":
            if self._data_lines:
                payload_str = "\n".join(self._data_lines)
                try:
                    parsed = json.loads(payload_str)
                except ValueError:
                    parsed = {"raw": payload_str}
                out.append({"event": self._event_name, "data": parsed})
            self._event_name = "message"
            self._data_lines = []
            return
        if line.startswith(":"):
            self.comment_frames += 1
            return
        if line.startswith("event:"):
            val = line[6:]
            if val.startswith(" "):
                val = val[1:]
            self._event_name = val.strip() or "message"
        elif line.startswith("data:"):
            val = line[5:]
            if val.startswith(" "):
                val = val[1:]
            self._data_lines.append(val)
        # Other SSE fields (id:, retry:, unknown) are ignored after their bytes are counted.

    def feed(self, chunk: bytes) -> list[dict[str, Any]]:
        """Feed arbitrary bytes and return any completed SSE events."""
        out: list[dict[str, Any]] = []
        if not chunk:
            return out

        idx = 0
        n = len(chunk)
        if self._pending_cr:
            self._pending_cr = False
            if chunk[0:1] == b"\n":
                idx = 1

        while idx < n:
            b = chunk[idx]
            if b == 10:  # \n
                self._handle_line(bytes(self._buf), out)
                self._buf.clear()
                idx += 1
            elif b == 13:  # \r
                self._handle_line(bytes(self._buf), out)
                self._buf.clear()
                if idx + 1 < n and chunk[idx + 1] == 10:
                    idx += 2
                else:
                    if idx + 1 == n:
                        self._pending_cr = True
                    idx += 1
            else:
                self._buf.append(b)
                idx += 1
        return out

    def flush_eof(self) -> list[dict[str, Any]]:
        """Flush any trailing event terminated by EOF without a final blank line."""
        out: list[dict[str, Any]] = []
        if self._buf:
            self._handle_line(bytes(self._buf), out)
            self._buf.clear()
        if self._data_lines:
            self._handle_line(b"", out)
        return out


class LiveObjectiveTracker:
    """Tick-indexed, generation-isolated tracker with tombstones and bounded-lag alignment."""

    def __init__(
        self,
        *,
        max_history: int = 2000,
        tick_rate: float = DEFAULT_TICK_RATE,
        max_current_lag_seconds: float = DEFAULT_MAX_CURRENT_LAG_SECONDS,
        max_urgent_quiet_seconds: float = DEFAULT_MAX_URGENT_QUIET_SECONDS,
        quiet_threshold_seconds: float = DEFAULT_QUIET_THRESHOLD_SECONDS,
        cue_config: TowerCueConfig | None = None,
    ) -> None:
        self._max_history = max(50, int(max_history))
        self.tick_rate: float = float(tick_rate) if tick_rate and tick_rate > 0 else DEFAULT_TICK_RATE
        self.max_current_lag_seconds: float = max(1.0, float(max_current_lag_seconds))
        self.max_urgent_quiet_seconds: float = max(1.0, float(max_urgent_quiet_seconds))
        self.quiet_threshold_seconds: float = max(1.0, float(quiet_threshold_seconds))
        self.cue_config: TowerCueConfig = cue_config or TowerCueConfig()

        self.stream_generation: int = 0
        self.availability: str = "bootstrapping"
        self.unavailable_reason: str | None = "Waiting for live objective stream."
        self.connected: bool = False
        self.last_event_tick: int | None = None
        self.source_watermark_tick: int | None = None
        self.last_received_at_utc: str | None = None
        self.last_received_mono: float | None = None
        self.events_received: int = 0
        self.rejected_stale_rows: int = 0
        self.budget_used_bytes: int = 0
        self.budget_limit_bytes: int = DEFAULT_OBJECTIVE_SESSION_MAX_BYTES
        self.budget_stopped: bool = False

        # Active entities in current stream_generation: (kind, entity_index) -> dict
        self._entities: dict[tuple[str, int], dict[str, Any]] = {}
        # Deletion tombstones in current stream_generation: (kind, entity_index) -> deleted_tick
        self._tombstones: dict[tuple[str, int], int] = {}
        # Last applied (tick, delta_order) per (kind, entity_index) in current generation
        self._last_entity_event: dict[tuple[str, int], tuple[int, int]] = {}
        # Per-incarnation structure health records in current generation
        self._incarnations: dict[tuple[str, int], int] = {}
        self._structure_records: dict[tuple[str, int], StructureHealthRecord] = {}
        self._archived_structures: list[StructureHealthRecord] = []
        # Confirmed in-session destruction transitions (standing -> hp<=0 or lifeState!=0)
        self._observed_destructions: list[dict[str, Any]] = []
        # Tick-indexed snapshots for current generation: parallel lists sorted by tick
        self._history_ticks: list[int] = []
        self._history_states: list[dict[str, Any]] = []
        self._history_pruned: bool = False

    def set_tick_rate(self, tick_rate: float | None) -> None:
        if tick_rate is not None and not isinstance(tick_rate, bool) and float(tick_rate) > 0:
            self.tick_rate = float(tick_rate)

    def reset_on_reconnect(self) -> None:
        """Reset ONLY objective tracker state on objective-stream reconnect."""
        self.stream_generation += 1
        self._entities.clear()
        self._tombstones.clear()
        self._last_entity_event.clear()
        self._incarnations.clear()
        self._structure_records.clear()
        self._archived_structures.clear()
        self._history_ticks.clear()
        self._history_states.clear()
        self._history_pruned = False
        self.last_event_tick = None
        self.source_watermark_tick = None
        self.availability = "bootstrapping"
        self.unavailable_reason = "Objective stream reconnected; awaiting standing structure rows."

    def mark_connected(self) -> None:
        self.connected = True
        if self.availability == "unavailable" and not self.budget_stopped:
            self.availability = "bootstrapping"
            self.unavailable_reason = "Objective stream connected; awaiting standing structure rows."

    def mark_unavailable(self, reason: str, *, budget_stopped: bool = False) -> None:
        self.connected = False
        if budget_stopped:
            self.budget_stopped = True
            self.availability = "budget_stopped"
        else:
            self.availability = "unavailable"
        self.unavailable_reason = str(reason)

    def record_budget_usage(self, used_bytes: int | None = None, limit_bytes: int | None = None) -> None:
        if used_bytes is not None:
            self.budget_used_bytes = max(0, int(used_bytes))
        if limit_bytes is not None:
            self.budget_limit_bytes = max(0, int(limit_bytes))

    update_budget = record_budget_usage

    def record_progress_tick(self, tick: int, *, received_at_utc: str | None = None) -> None:
        """Record a verified source progress watermark tick from the objective stream."""
        t = int(tick)
        if self.source_watermark_tick is None or t >= self.source_watermark_tick:
            self.source_watermark_tick = t
        self.last_received_at_utc = received_at_utc or utc_now()
        self.last_received_mono = time.monotonic()

    def _compute_counts(self) -> dict[str, dict[str, int]]:
        counts = {
            "team_a": {"guardians": 0, "walkers": 0, "base_guardian_statues": 0, "patron_entity": 0},
            "team_b": {"guardians": 0, "walkers": 0, "base_guardian_statues": 0, "patron_entity": 0},
        }
        for (kind, _eidx), ent in self._entities.items():
            side = TEAM_NUM_TO_SIDE.get(ent.get("team"))
            if side is None:
                continue
            hp = ent.get("health")
            ls = ent.get("life_state")
            if hp is None or ls is None:
                continue
            if int(ls) != 0 or int(hp) <= 0:
                continue
            if kind == "t1":
                counts[side]["guardians"] += 1
            elif kind == "t2":
                counts[side]["walkers"] += 1
            elif kind == "barrack":
                counts[side]["base_guardian_statues"] += 1
            elif kind == "t3":
                counts[side]["patron_entity"] += 1
        return counts

    def _compute_structure_snapshots(
        self,
        *,
        at_tick: int,
        at_game_time_s: float | None,
    ) -> tuple[list[dict[str, Any]], dict[str, tuple[HealthSample, ...]]]:
        kind_order = {"t1": 0, "t2": 1, "barrack": 2, "t3": 3}
        side_order = {"team_a": 0, "team_b": 1, None: 2}
        records: list[StructureHealthRecord] = list(self._structure_records.values()) + list(self._archived_structures[-24:])
        snaps: list[dict[str, Any]] = []
        hp_windows: dict[str, tuple[HealthSample, ...]] = {}
        for rec in records:
            snaps.append(rec.to_snapshot(at_game_time_s=at_game_time_s, at_tick=at_tick))
            hp_windows[rec.structure_id] = rec.snapshot_hp_history()
        snaps.sort(
            key=lambda s: (
                side_order.get(s.get("side"), 2),
                kind_order.get(s.get("kind"), 9),
                s.get("api_lane") if s.get("api_lane") is not None else 99,
                int(s.get("entity_index") or 0),
                int(s.get("incarnation") or 0),
            )
        )
        return snaps, hp_windows

    def _record_tick_snapshot(self, tick: int, *, observed_seconds: float | None = None) -> None:
        game_t = (
            float(observed_seconds)
            if observed_seconds is not None and parse_valid_float(observed_seconds) is not None
            else (float(tick) / self.tick_rate)
        )
        structs, hp_windows = self._compute_structure_snapshots(at_tick=int(tick), at_game_time_s=game_t)
        snap = {
            "tick": int(tick),
            "observed_seconds": round(game_t, 3),
            "stream_generation": self.stream_generation,
            "observed_standing": self._compute_counts(),
            "observed_destructions_count": len(self._observed_destructions),
            "observed_destructions": copy.deepcopy(self._observed_destructions[-12:]),
            "structures": structs,
            "hp_windows": hp_windows,
        }
        if self._history_ticks and tick == self._history_ticks[-1]:
            self._history_states[-1] = snap
        elif not self._history_ticks or tick > self._history_ticks[-1]:
            self._history_ticks.append(int(tick))
            self._history_states.append(snap)
            if len(self._history_ticks) > self._max_history:
                self._history_ticks.pop(0)
                self._history_states.pop(0)
                self._history_pruned = True
        else:
            # Valid non-stale row for a distinct entity arrived with an older tick than the
            # latest snapshot: update the latest snapshot's standing counts & structures without
            # erasing monotonic tick history or re-anchoring observed_seconds backward.
            latest_snap = self._history_states[-1]
            latest_snap["observed_standing"] = self._compute_counts()
            latest_structs, latest_windows = self._compute_structure_snapshots(
                at_tick=int(latest_snap["tick"]),
                at_game_time_s=latest_snap.get("observed_seconds"),
            )
            latest_snap["structures"] = latest_structs
            latest_snap["hp_windows"] = latest_windows

    def corroborate_kill_event(
        self,
        *,
        event_id: str,
        tick: int,
        entity_index: int | None = None,
        kind: str | None = None,
        side: str | None = None,
        stream_generation: int | None = None,
        entity_handle: int | None = None,
        observed_seconds: float | None = None,
    ) -> bool:
        """Corroborate at most ONE incarnation's destruction from an independently mapped kill event.

        Binds strictly by stream generation, entity index, optional kind/side, and the incarnation's
        temporal lifetime ``[first_seen_tick, deleted_tick / next_incarnation_start)`` so a delayed
        event for an older incarnation can NEVER mark a later living incarnation dead or pull a
        newer snapshot's game clock backward.
        """
        if entity_index is None:
            return False
        ev_tick = int(tick)
        target_eidx = int(entity_index)
        target_gen = self.stream_generation if stream_generation is None else int(stream_generation)
        if target_gen != self.stream_generation:
            return False

        # Collect all incarnations in this generation matching entity_index / kind / side, grouped by (kind, entity_index)
        all_recs = list(self._archived_structures) + list(self._structure_records.values())
        by_key: dict[tuple[str, int], list[StructureHealthRecord]] = {}
        for rec in all_recs:
            if rec.stream_generation != target_gen:
                continue
            if rec.entity_index != target_eidx:
                continue
            if kind is not None and rec.kind != kind:
                continue
            if side is not None and rec.side is not None and rec.side != side:
                continue
            by_key.setdefault((rec.kind, rec.entity_index), []).append(rec)

        candidates: list[tuple[int, int, StructureHealthRecord]] = []
        for _key, recs in by_key.items():
            ordered = sorted(recs, key=lambda r: (r.incarnation, r.first_seen_tick if r.first_seen_tick is not None else -1))
            for idx, rec in enumerate(ordered):
                # Must NOT predate this incarnation's creation!
                if rec.first_seen_tick is not None and ev_tick < rec.first_seen_tick:
                    continue
                # Must strictly predate any subsequent incarnation's creation!
                next_start = ordered[idx + 1].first_seen_tick if idx + 1 < len(ordered) else None
                if next_start is not None and ev_tick >= next_start:
                    continue
                # If deleted, event tick must fall within this incarnation's lifetime (with tiny jitter only strictly before next_start)
                if rec.deleted_tick is not None:
                    if ev_tick > rec.deleted_tick + 64:
                        continue
                    # Exact interval [first_seen_tick, deleted_tick] gets highest priority (0)
                    tier = 0 if ev_tick <= rec.deleted_tick else 1
                else:
                    # Currently active incarnation: allowed only when ev_tick >= first_seen_tick (checked above)
                    # and never overriding an archived incarnation that covers ev_tick.
                    tier = 2
                dist = abs(ev_tick - (rec.deleted_tick if rec.deleted_tick is not None else (rec.observed_tick or ev_tick)))
                candidates.append((tier, dist, rec))

        if not candidates:
            return False

        candidates.sort(key=lambda item: (item[0], item[1], item[2].incarnation))
        chosen = candidates[0][2]
        chosen.corroborate_kill_event(
            event_id=event_id,
            tick=ev_tick,
            game_time_s=observed_seconds,
        )

        # Refresh snapshots at ticks >= ev_tick WITHOUT pulling any snapshot's observed_seconds backward!
        if self._history_ticks:
            latest_tick = self._history_ticks[-1]
            latest_obs_s = self._history_states[-1].get("observed_seconds")
            if ev_tick <= latest_tick:
                # Update existing snapshots at t >= ev_tick where this exact structure_id appears
                for snap in self._history_states:
                    if int(snap["tick"]) < ev_tick:
                        continue
                    snap_structs = snap.get("structures") or []
                    for sidx, item in enumerate(snap_structs):
                        if item.get("structure_id") == chosen.structure_id:
                            snap_structs[sidx] = chosen.to_snapshot(
                                at_game_time_s=snap.get("observed_seconds"),
                                at_tick=int(snap["tick"]),
                            )
                            break
                # Keep latest snapshot's standing counts/structures fresh with its OWN clock
                latest_snap = self._history_states[-1]
                latest_snap["observed_standing"] = self._compute_counts()
                latest_structs, latest_windows = self._compute_structure_snapshots(
                    at_tick=int(latest_snap["tick"]),
                    at_game_time_s=latest_obs_s,
                )
                latest_snap["structures"] = latest_structs
                latest_snap["hp_windows"] = latest_windows
            else:
                safe_obs_s = (
                    observed_seconds
                    if (observed_seconds is not None and (latest_obs_s is None or float(observed_seconds) >= float(latest_obs_s)))
                    else latest_obs_s
                )
                self._record_tick_snapshot(ev_tick, observed_seconds=safe_obs_s)
        return True

    def apply_row(
        self,
        row: Mapping[str, Any],
        *,
        received_at_utc: str | None = None,
        observed_seconds: float | None = None,
    ) -> bool:
        """Apply one decoded objective SSE row; returns True if accepted, False if rejected."""
        kind = str(row.get("kind") or "")
        eidx = parse_valid_int(row.get("entity_index"), min_value=0)
        tick = parse_valid_int(row.get("tick"), min_value=0)
        if not kind or eidx is None or tick is None:
            return False
        if kind not in ("t1", "t2", "barrack", "t3"):
            return False

        dt = str(row.get("delta_type") or "")
        order = DELTA_TYPE_ORDER.get(dt, 1)
        key = (kind, eidx)

        self.events_received += 1
        self.connected = True
        self.last_received_at_utc = received_at_utc or utc_now()
        self.last_received_mono = time.monotonic()

        obs_s = parse_valid_float(observed_seconds)
        if obs_s is not None and obs_s >= 0:
            game_time_s = obs_s
            clock_basis = "match_clock"
        else:
            game_time_s = float(tick) / self.tick_rate
            clock_basis = "tick_fallback"

        # 1. Per-generation tombstone check: deleted entities CANNOT be revived by delayed or
        #    bare updates/deletes, nor by creates at tick <= tombstone_tick.
        reincarnated = False
        if key in self._tombstones:
            tomb_tick = self._tombstones[key]
            if dt != "create" or tick <= tomb_tick:
                self.rejected_stale_rows += 1
                return False
            # Verified new incarnation via `create` strictly after deletion tick
            del self._tombstones[key]
            self._last_entity_event.pop(key, None)
            reincarnated = True

        # 2. Active-entity monotonicity & explicit same-tick ordering (create < update < delete)
        prev_event = self._last_entity_event.get(key)
        if prev_event is not None:
            prev_tick, prev_order = prev_event
            if tick < prev_tick or (tick == prev_tick and order < prev_order):
                self.rejected_stale_rows += 1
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
            # Unexplained delete without prior hp<=0/lifeState!=0 is NOT logged as verified destruction
            self._entities.pop(key, None)
            self._tombstones[key] = tick
            self._last_entity_event[key] = (tick, DELTA_TYPE_ORDER["delete"])
            rec = self._structure_records.pop(key, None)
            if rec is not None:
                rec.apply_delete(tick=tick, game_time_s=game_time_s, clock_basis=clock_basis)
                self._archived_structures.append(rec)
                if len(self._archived_structures) > 64:
                    self._archived_structures = self._archived_structures[-64:]
        else:
            team_val = parse_valid_int(row.get("m_iTeamNum"), min_value=0, max_value=16)
            lane_val = parse_valid_int(row.get("m_iLane"), min_value=0, max_value=32)
            hp_val = parse_valid_int(row.get("m_iHealth"), min_value=-1_000_000, max_value=10_000_000)
            mx_val = parse_valid_int(row.get("m_iMaxHealth"), min_value=1, max_value=10_000_000)
            ls_val = parse_valid_int(row.get("m_lifeState"), min_value=0, max_value=32)

            # Idempotent upsert on 'create' (60s baseline keyframes) or 'update'
            # If entity_index was reused for a different team/lane on a fresh 'create', replace cleanly
            reused_identity = bool(
                dt == "create" and prev is not None and (
                    (team_val is not None and prev.get("team") is not None and prev.get("team") != team_val)
                    or (lane_val is not None and prev.get("lane") is not None and prev.get("lane") != lane_val)
                )
            )
            if reused_identity:
                prev = None
                was_standing = False
                old_rec = self._structure_records.pop(key, None)
                if old_rec is not None:
                    self._archived_structures.append(old_rec)
                    if len(self._archived_structures) > 64:
                        self._archived_structures = self._archived_structures[-64:]

            merged = dict(prev) if prev is not None else {"kind": kind, "entity_index": eidx}
            merged["last_tick"] = tick
            if team_val is not None:
                merged["team"] = team_val
            if hp_val is not None:
                merged["health"] = hp_val
            if mx_val is not None:
                merged["max_health"] = mx_val
            if ls_val is not None:
                merged["life_state"] = ls_val
            if lane_val is not None:
                merged["lane"] = lane_val
            self._entities[key] = merged
            self._last_entity_event[key] = (tick, order)

            is_new_rec = key not in self._structure_records
            if is_new_rec:
                if reincarnated or reused_identity:
                    inc = self._incarnations.get(key, 0) + 1
                else:
                    inc = self._incarnations.get(key, 0)
                self._incarnations[key] = inc
                self._structure_records[key] = StructureHealthRecord(
                    kind=kind,
                    entity_index=eidx,
                    stream_generation=self.stream_generation,
                    incarnation=inc,
                    config=self.cue_config,
                )
            self._structure_records[key].apply_update(
                row,
                tick=tick,
                game_time_s=game_time_s,
                clock_basis=clock_basis,
                is_initial_observation=is_new_rec,
            )

            is_dead_now = (
                (merged.get("health") is not None and int(merged["health"]) <= 0)
                or (merged.get("life_state") is not None and int(merged["life_state"]) != 0)
            )
            if was_standing and is_dead_now:
                side = TEAM_NUM_TO_SIDE.get(merged.get("team"))
                self._observed_destructions.append({
                    "tick": tick,
                    "observed_seconds": round(game_time_s, 3),
                    "kind": kind,
                    "side": side,
                    "api_lane": self._structure_records[key].api_lane,
                    "entity_index": eidx,
                    "incarnation": self._incarnations.get(key, 0),
                    "stream_generation": self.stream_generation,
                })

        if self.last_event_tick is None or tick >= self.last_event_tick:
            self.last_event_tick = tick
        if self.source_watermark_tick is None or tick >= self.source_watermark_tick:
            self.source_watermark_tick = tick

        if self._entities or self._observed_destructions or self._tombstones:
            if not self.budget_stopped:
                self.availability = "observed_standing_only"
                self.unavailable_reason = None
        self._record_tick_snapshot(tick, observed_seconds=obs_s)
        return True

    def state_at_tick(
        self,
        target_tick: int | None = None,
        *,
        tick_rate: float | None = None,
        paused: bool = False,
        now_mono: float | None = None,
        target_game_time_s: float | None = None,
    ) -> dict[str, Any]:
        """Return tick-aligned observed standing objective state with bounded-lag & freshness gates."""
        eff_rate = float(tick_rate) if (tick_rate is not None and float(tick_rate) > 0) else self.tick_rate
        now_val = time.monotonic() if now_mono is None else float(now_mono)
        wall_idle_s = (
            round(max(0.0, now_val - self.last_received_mono), 3)
            if self.last_received_mono is not None
            else None
        )
        connected_quiet = bool(
            self.connected and wall_idle_s is not None and wall_idle_s >= self.quiet_threshold_seconds
        )

        base: dict[str, Any] = {
            "availability": self.availability,
            "unavailable_reason": self.unavailable_reason,
            "completeness_verified": False,
            "lost_counts": None,
            "shrines_available": False,
            "patron_phase_available": False,
            "stream_generation": self.stream_generation,
            "connected": self.connected,
            "events_received": self.events_received,
            "rejected_stale_rows": self.rejected_stale_rows,
            "last_event_tick": self.last_event_tick,
            "source_watermark_tick": self.source_watermark_tick,
            "last_received_at_utc": self.last_received_at_utc,
            "budget": {
                "used_bytes": self.budget_used_bytes,
                "session_limit_bytes": self.budget_limit_bytes,
                "stopped": self.budget_stopped,
            },
            "aligned": False,
            "current_supported": False,
            "retained_observation": False,
            "alignment_status": "unaligned",
            "alignment_reason": self.unavailable_reason,
            "aligned_tick": None,
            "requested_tick": int(target_tick) if target_tick is not None else None,
            "tick_lag": None,
            "lag_seconds": None,
            "tick_rate": eff_rate,
            "max_current_lag_seconds": self.max_current_lag_seconds,
            "wall_idle_seconds": wall_idle_s,
            "max_urgent_quiet_seconds": self.max_urgent_quiet_seconds,
            "connected_quiet": connected_quiet,
            "observed_standing": None,
            "observed_destructions": [],
            "base_defenses_weakened": {"team_a": False, "team_b": False},
            "structures": [],
            "structures_by_side": {"team_a": [], "team_b": [], "unknown": []},
            "structure_health_summary": {
                "standing_count": 0,
                "under_attack_count": 0,
                "destroyed_confirmed_count": 0,
                "removed_unexplained_count": 0,
                "unknown_vitals_count": 0,
                "paired_base_unit_note": (
                    "Base Guardian rows show individual statues (up to 2 per verified lane 1/4/6); "
                    "1 damaged or destroyed statue does not equal a completed paired base-lane loss."
                ),
            },
        }
        if self.availability != "observed_standing_only" or not self._history_ticks:
            return base

        if target_tick is None:
            snap = self._history_states[-1]
            tick_lag = 0
            lag_seconds = 0.0
        else:
            idx = bisect_right(self._history_ticks, int(target_tick)) - 1
            if idx < 0:
                base["availability"] = "bootstrapping"
                base["alignment_status"] = "history_pruned_before_tick" if self._history_pruned else "unaligned"
                base["unavailable_reason"] = (
                    f"Requested tick {int(target_tick)} predates retained objective history "
                    f"(earliest retained tick {self._history_ticks[0]})."
                    if self._history_pruned
                    else "No objective observation at or before current match tick."
                )
                base["alignment_reason"] = base["unavailable_reason"]
                return base
            snap = self._history_states[idx]
            tick_lag = int(target_tick) - int(snap["tick"])
            lag_seconds = round(tick_lag / eff_rate, 3)

        standing = snap["observed_standing"]
        base["aligned_tick"] = snap["tick"]
        base["tick_lag"] = tick_lag
        base["lag_seconds"] = lag_seconds
        base["observed_standing"] = standing
        base["observed_destructions"] = snap["observed_destructions"]

        # Weakened base defenses indicator at <= aligned snapshot tick (never leaks future ticks).
        for side in ("team_a", "team_b"):
            saw_barrack_kill = any(
                d.get("kind") == "barrack"
                and d.get("side") == side
                and int(d.get("tick", 0)) <= int(snap["tick"])
                for d in snap["observed_destructions"]
            )
            base["base_defenses_weakened"][side] = bool(saw_barrack_kill)

        def _attach_structures(alignment_status: str, current_ok: bool) -> dict[str, Any]:
            raw_structs = snap.get("structures") or []
            hp_windows = snap.get("hp_windows") or {}
            out_structs: list[dict[str, Any]] = []
            by_side: dict[str, list[dict[str, Any]]] = {"team_a": [], "team_b": [], "unknown": []}
            summary = {
                "standing_count": 0,
                "under_attack_count": 0,
                "destroyed_confirmed_count": 0,
                "removed_unexplained_count": 0,
                "unknown_vitals_count": 0,
                "paired_base_unit_note": (
                    "Base Guardian rows show individual statues (up to 2 per verified lane 1/4/6); "
                    "1 damaged or destroyed statue does not equal a completed paired base-lane loss."
                ),
            }
            # Causal evaluation clock for damage-window expiration (R3):
            #   - If paused: keep the snapshot's own game clock (do not advance game time while paused)
            #   - Else if caller supplied target_game_time_s: use it directly
            #   - Else if target_tick >= snap["tick"]: advance snap["observed_seconds"] by lag_seconds
            #   - Else: use snap["observed_seconds"]
            snap_obs_s = parse_valid_float(snap.get("observed_seconds"))
            req_game_t = parse_valid_float(target_game_time_s)
            if paused:
                eval_game_time_s = snap_obs_s
                eval_tick = int(snap["tick"])
            elif req_game_t is not None:
                eval_game_time_s = req_game_t
                eval_tick = int(target_tick) if target_tick is not None else int(snap["tick"])
            elif target_tick is not None and snap_obs_s is not None:
                eval_game_time_s = snap_obs_s + max(0.0, float(lag_seconds or 0.0))
                eval_tick = int(target_tick)
            elif target_tick is not None:
                eval_game_time_s = float(target_tick) / eff_rate
                eval_tick = int(target_tick)
            else:
                eval_game_time_s = snap_obs_s
                eval_tick = int(snap["tick"])

            for item in raw_structs:
                copied = dict(item)
                copied["freshness"] = alignment_status
                copied["stale"] = not current_ok
                st = copied.get("status")
                sid = copied.get("structure_id")
                samples = hp_windows.get(sid) if isinstance(hp_windows, Mapping) else None
                if samples is not None and eval_game_time_s is not None:
                    dmg = compute_recent_damage_from_samples(
                        samples,
                        health=copied.get("health"),
                        max_health=copied.get("max_health"),
                        is_standing=(st == "standing"),
                        config=self.cue_config,
                        at_game_time_s=eval_game_time_s,
                        at_tick=eval_tick,
                    )
                    copied["under_attack"] = bool(dmg["under_attack"])
                    copied["recent_drop_pct"] = dmg["recent_drop_pct"]
                    copied["recent_drop_hp"] = dmg["recent_drop_hp"]
                    copied["window_seconds"] = dmg["window_seconds"]
                if not current_ok:
                    copied["under_attack_active"] = False
                else:
                    copied["under_attack_active"] = bool(copied.get("under_attack"))
                out_structs.append(copied)
                side_bucket = copied.get("side") if copied.get("side") in ("team_a", "team_b") else "unknown"
                by_side[side_bucket].append(copied)
                if st == "standing":
                    summary["standing_count"] += 1
                    if copied["under_attack_active"]:
                        summary["under_attack_count"] += 1
                elif st in ("destroyed_confirmed", "dead_at_join"):
                    summary["destroyed_confirmed_count"] += 1
                elif st == "removed_unexplained":
                    summary["removed_unexplained_count"] += 1
                else:
                    summary["unknown_vitals_count"] += 1
            base["structures"] = out_structs
            base["structures_by_side"] = by_side
            base["structure_health_summary"] = summary
            return base

        # Evaluate bounded-lag / watermark / pause / quiet freshness contract.
        # Effective watermark lag uses the latest verified source progress tick if ahead of snap.
        watermark_lag_s = lag_seconds
        if target_tick is not None and self.source_watermark_tick is not None:
            wm_gap_ticks = max(0, int(target_tick) - int(self.source_watermark_tick))
            watermark_lag_s = round(wm_gap_ticks / eff_rate, 3)

        if paused:
            base["alignment_status"] = "paused_retained"
            base["retained_observation"] = True
            base["alignment_reason"] = (
                f"Match is paused; retaining objective observation from tick {snap['tick']} "
                f"(lag {lag_seconds:.1f}s)."
            )
            return _attach_structures("paused_retained", False)

        if not self.connected:
            base["alignment_status"] = "stale_retained"
            base["retained_observation"] = True
            base["alignment_reason"] = (
                f"Objective stream is disconnected; retaining cached observation from tick {snap['tick']}."
            )
            return _attach_structures("stale_retained", False)

        if lag_seconds > self.max_current_lag_seconds and watermark_lag_s > self.max_current_lag_seconds:
            base["alignment_status"] = "stale_retained"
            base["retained_observation"] = True
            base["alignment_reason"] = (
                f"Objective observation lags current tick by {lag_seconds:.1f}s "
                f"(exceeds {self.max_current_lag_seconds:.0f}s bound); retained historical observation only."
            )
            return _attach_structures("stale_retained", False)

        if lag_seconds > self.max_current_lag_seconds:
            base["alignment_status"] = "stale_retained"
            base["retained_observation"] = True
            base["alignment_reason"] = (
                f"Aligned objective snapshot at tick {snap['tick']} lags requested tick by {lag_seconds:.1f}s "
                f"(exceeds {self.max_current_lag_seconds:.0f}s bound); retained observation only."
            )
            return _attach_structures("stale_retained", False)

        if wall_idle_s is not None and wall_idle_s >= self.max_urgent_quiet_seconds:
            base["alignment_status"] = "quiet_retained"
            base["retained_observation"] = True
            base["alignment_reason"] = (
                f"Objective stream has been quiet for {wall_idle_s:.1f}s "
                f"(>= {self.max_urgent_quiet_seconds:.0f}s); a quiet connected stream does not prove "
                f"a complete current snapshot. Retained observation from tick {snap['tick']}."
            )
            return _attach_structures("quiet_retained", False)

        base["aligned"] = True
        base["current_supported"] = True
        base["retained_observation"] = False
        base["alignment_status"] = "current_aligned"
        base["alignment_reason"] = None
        return _attach_structures("current_aligned", True)


def _read_bounded_bytes(response: Any, max_bytes: int) -> bytes:
    """Read at most `max_bytes` body bytes from a streaming response without over-buffering.

    Prefers ``raw.read1(...)`` when available so sparse SSE streams (e.g. ``BossKilledEvent``,
    ``CCitadel_Destroyable_Building``, low-frequency clock updates) deliver events immediately
    as each HTTP chunk arrives rather than blocking in urllib3's decoded buffer until ``max_bytes``
    accumulate or a socket read timeout discards buffered bytes.
    """
    if max_bytes <= 0:
        return b""
    raw = getattr(response, "raw", None)
    if raw is not None:
        reader = getattr(raw, "read1", None) if hasattr(type(raw), "read1") else getattr(raw, "read", None)
        if callable(reader):
            try:
                data = reader(max_bytes, decode_content=True)
            except TypeError:
                data = reader(max_bytes)
            if not data:
                return b""
            if isinstance(data, str):
                data = data.encode("utf-8", errors="replace")
            if len(data) > max_bytes:
                raise RuntimeError(
                    f"Underlying stream reader violated byte bound ({len(data)} > {max_bytes})"
                )
            return bytes(data)
    raise RuntimeError("Streaming response does not expose a bounded raw.read(n) interface")


class CombinedBudgetObjectiveStream:
    """Budgeted SSE consumer enforcing per-session and combined 20 GB caps with exact byte bounds."""

    def __init__(
        self,
        *,
        api_base: str = "https://api.deadlock-api.com",
        api_key: str | None = None,
        live_v2_root: Path | str | None = None,
        ledger: BudgetLedger | None = None,
        browser_budget: BrowserBudget | None = None,
        session: requests.Session | None = None,
        session_max_bytes: int = DEFAULT_OBJECTIVE_SESSION_MAX_BYTES,
        chunk_reservation_bytes: int = DEFAULT_CHUNK_RESERVATION_BYTES,
        read_block_bytes: int = DEFAULT_READ_BLOCK_BYTES,
        max_retries: int = 3,
        read_timeout_seconds: float = 45.0,
        lock_wait_seconds: float = 5.0,
        on_response_open: Callable[[Any, int], None] | None = None,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.api_key = api_key or ""
        self.root = Path(live_v2_root) if live_v2_root is not None else DEFAULT_LIVE_V2_ROOT
        self.ledger = ledger or BudgetLedger(self.root / "budget")
        self.browser_budget = browser_budget or BrowserBudget()
        self.session = session or requests.Session()
        self.session_max_bytes = max(1, int(session_max_bytes))
        self.chunk_reservation_bytes = max(1, min(int(chunk_reservation_bytes), self.session_max_bytes))
        self.read_block_bytes = max(1, int(read_block_bytes))
        self.max_retries = max(0, int(max_retries))
        self.read_timeout_seconds = float(read_timeout_seconds)
        self.lock_wait_seconds = max(0.1, float(lock_wait_seconds))
        self.on_response_open = on_response_open
        self.used_bytes: int = 0
        self.chunk_renewals: int = 0
        self.http_connections_opened: int = 0

    def _same_api_ledger_as_browser_budget(self) -> bool:
        api_ledger = getattr(self.browser_budget, "api_ledger", None)
        if api_ledger is None:
            return False
        try:
            return Path(api_ledger).resolve() == self.ledger.ledger_path.resolve()
        except OSError:
            return False

    def combined_remaining_bytes(self) -> int:
        """Compute remaining bytes under the combined 20 GB incoming cap (API + browser)."""
        bstatus = self.browser_budget.status()
        combined_used = int(bstatus["combined_incoming_bytes"])
        if not self._same_api_ledger_as_browser_budget():
            lsum = self.ledger.summary()
            combined_used += int(lsum["total_downloaded_bytes"]) + int(lsum["active_reserved_bytes"])
        return max(0, HARD_CAP_BYTES - combined_used)

    def _acquire_browser_lock(self):
        """Acquire BrowserBudget's exclusive lock if available, with bounded retry on contention."""
        locked_fn = getattr(self.browser_budget, "locked", None)
        if not callable(locked_fn):
            return nullcontext()
        deadline = time.monotonic() + self.lock_wait_seconds
        while True:
            ctx = locked_fn()
            try:
                ctx.__enter__()
                return _EnteredContext(ctx)
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Timed out waiting for combined browser/API budget lock.")
                time.sleep(0.02)

    def _reserve_chunk(self, url: str) -> tuple[Any | None, str | None, int]:
        """Atomically check combined 20 GB + session caps and reserve the next bounded chunk."""
        with _COMBINED_BUDGET_LOCK:
            try:
                lock_ctx = self._acquire_browser_lock()
            except TimeoutError as exc:
                return None, f"Objective stream stopped: {exc}", 0
            with lock_ctx:
                if self._same_api_ledger_as_browser_budget() and not self.ledger.ledger_path.exists():
                    self.ledger.ledger_path.parent.mkdir(parents=True, exist_ok=True)
                    self.ledger.ledger_path.write_text(
                        json.dumps(self.ledger.summary(), indent=2) + "\n", encoding="utf-8"
                    )
                session_rem = self.session_max_bytes - self.used_bytes
                combined_rem = self.combined_remaining_bytes()
                allowed = min(session_rem, combined_rem, self.chunk_reservation_bytes)
                if allowed <= 0:
                    reason = (
                        "Objective stream stopped: per-session byte allowance exhausted."
                        if session_rem <= 0
                        else "Objective stream stopped: combined 20 GB incoming budget reached."
                    )
                    return None, reason, combined_rem
                try:
                    reservation = self.ledger.reserve(
                        category="live_objectives_sse",
                        url=url,
                        requested_bytes=allowed,
                        min_bytes=1,
                    )
                    return reservation, None, combined_rem
                except BudgetExceededError as exc:
                    return None, f"Objective stream budget reservation refused: {exc}", combined_rem

    def stream(self, broadcast_url: str, query: str, stop: Any) -> Iterator[dict[str, Any]]:
        """Yield SSE records with strict bounded byte reads and in-place chunk renewal."""
        url = f"{self.api_base}/v1/matches/demo/live/query"
        headers = {
            "Accept": "text/event-stream",
            "Accept-Encoding": "identity",
            "User-Agent": "ICT336-Deadlock-Live-Objectives/1.0",
        }
        if self.api_key:
            headers["X-API-KEY"] = self.api_key

        attempt = 0
        while not stop.is_set():
            reservation, stop_reason, combined_rem = self._reserve_chunk(url)
            if reservation is None:
                yield {
                    "event": "budget_stopped",
                    "data": {
                        "message": stop_reason or "Objective stream stopped at budget cap.",
                        "used_bytes": self.used_bytes,
                        "session_limit_bytes": self.session_max_bytes,
                        "combined_remaining_bytes": combined_rem,
                    },
                }
                return

            bytes_this_reservation = 0
            http_status: int | None = None
            settle_status = "ok"
            response = None
            parser = IncrementalSSEParser()

            def _settle_active(status_label: str) -> None:
                nonlocal reservation, bytes_this_reservation
                if reservation is not None:
                    self.ledger.settle(
                        reservation,
                        status=status_label,
                        decoded_bytes=bytes_this_reservation,
                        http_status=http_status,
                        attempt=attempt + 1,
                    )
                    reservation = None
                    bytes_this_reservation = 0

            try:
                response = self.session.get(
                    url,
                    params={"broadcast_url": broadcast_url, "query": query},
                    headers=headers,
                    stream=True,
                    timeout=(12.0, self.read_timeout_seconds),
                )
                self.http_connections_opened += 1
                http_status = int(response.status_code)
                if callable(self.on_response_open):
                    self.on_response_open(response, attempt)

                if http_status >= 400:
                    err_limit = min(
                        65_536,
                        reservation.reserved_bytes - bytes_this_reservation,
                        self.session_max_bytes - self.used_bytes,
                    )
                    err_body = _read_bounded_bytes(response, err_limit) if err_limit > 0 else b""
                    bytes_this_reservation += len(err_body)
                    self.used_bytes += len(err_body)
                    settle_status = f"http_{http_status}"
                    yield {
                        "event": "error",
                        "data": {
                            "status": http_status,
                            "message": err_body.decode("utf-8", errors="replace")[:300],
                            "used_bytes": self.used_bytes,
                            "session_limit_bytes": self.session_max_bytes,
                        },
                    }
                    return

                yield {
                    "event": "connection",
                    "data": {
                        "attempt": attempt,
                        "used_bytes": self.used_bytes,
                        "session_limit_bytes": self.session_max_bytes,
                    },
                }

                while not stop.is_set():
                    res_rem = reservation.reserved_bytes - bytes_this_reservation
                    sess_rem = self.session_max_bytes - self.used_bytes
                    read_limit = min(self.read_block_bytes, res_rem, sess_rem)

                    if read_limit <= 0:
                        # Exact boundary reached: settle current chunk reservation first.
                        if sess_rem <= 0:
                            settle_status = "allowance_reached"
                            _settle_active(settle_status)
                            yield {
                                "event": "budget_stopped",
                                "data": {
                                    "message": "Objective stream stopped: per-session byte allowance exhausted.",
                                    "used_bytes": self.used_bytes,
                                    "session_limit_bytes": self.session_max_bytes,
                                },
                            }
                            return

                        # Renew chunk reservation IN-PLACE without closing/reconnecting the stream!
                        _settle_active("chunk_settled")
                        next_res, next_stop_reason, next_combined_rem = self._reserve_chunk(url)
                        if next_res is None:
                            yield {
                                "event": "budget_stopped",
                                "data": {
                                    "message": next_stop_reason or "Objective stream stopped at budget cap.",
                                    "used_bytes": self.used_bytes,
                                    "session_limit_bytes": self.session_max_bytes,
                                    "combined_remaining_bytes": next_combined_rem,
                                },
                            }
                            return
                        reservation = next_res
                        self.chunk_renewals += 1
                        continue

                    chunk = _read_bounded_bytes(response, read_limit)
                    if not chunk:
                        # Clean EOF: flush any trailing complete event, then emit end.
                        for ev in parser.flush_eof():
                            yield {
                                "event": ev["event"],
                                "data": ev["data"],
                                "used_bytes": self.used_bytes,
                            }
                            if ev["event"] == "error":
                                return
                        yield {
                            "event": "end",
                            "data": {
                                "used_bytes": self.used_bytes,
                                "session_limit_bytes": self.session_max_bytes,
                            },
                        }
                        return

                    # Account for exact consumed bytes BEFORE parsing or yielding.
                    bytes_this_reservation += len(chunk)
                    self.used_bytes += len(chunk)

                    for ev in parser.feed(chunk):
                        yield {
                            "event": ev["event"],
                            "data": ev["data"],
                            "used_bytes": self.used_bytes,
                        }
                        if ev["event"] == "error":
                            return

                    # If we just hit the exact session cap, emit budget_stopped immediately
                    # without attempting another read.
                    if self.used_bytes >= self.session_max_bytes:
                        settle_status = "allowance_reached"
                        _settle_active(settle_status)
                        yield {
                            "event": "budget_stopped",
                            "data": {
                                "message": "Objective stream stopped at configured byte allowance.",
                                "used_bytes": self.used_bytes,
                                "session_limit_bytes": self.session_max_bytes,
                            },
                        }
                        return

            except (requests.RequestException, urllib3_exceptions.HTTPError, OSError, ValueError) as exc:
                settle_status = "transport_error"
                _settle_active(settle_status)
                if stop.is_set():
                    return
                if attempt >= self.max_retries:
                    yield {
                        "event": "error",
                        "data": {
                            "message": f"Objective stream failed: {exc}",
                            "used_bytes": self.used_bytes,
                            "session_limit_bytes": self.session_max_bytes,
                        },
                    }
                    return
                yield {
                    "event": "reconnecting",
                    "data": {
                        "message": f"Objective stream reconnecting: {exc}",
                        "used_bytes": self.used_bytes,
                        "session_limit_bytes": self.session_max_bytes,
                    },
                }
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass
                _settle_active(settle_status)

            attempt += 1
            if stop.wait(min(5.0, 1.5 * attempt)):
                return


class _EnteredContext:
    """Wrapper ensuring an already-entered context manager exits cleanly on `with` exit."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __enter__(self) -> Any:
        return self._inner

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> Any:
        return self._inner.__exit__(exc_type, exc, tb)
