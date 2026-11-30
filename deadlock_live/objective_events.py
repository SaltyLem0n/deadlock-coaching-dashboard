"""Bounded, schema-checked objective-kill event adapter and Shrine-candidate tracker.

Design invariants:
  - Uses narrow streaming SQL projections over ``BossKilledEvent`` (and optional
    ``ObjectiveMaskEvent`` / ``CCitadel_Destroyable_Building``) verified against
    ``/v1/matches/demo/schema``, with ZERO ``ORDER BY``, ZERO aggregation, and
    ZERO hard-coded missing columns.
  - Preserves raw identifying/classification fields (``tick``, ``objective_team``,
    ``entity_killed``, ``entity_killed_class``, ``gametime``, ``objective_mask_change``,
    ``bosses_remaining``) for independent audit against completed-match metadata.
  - Explicit versioned class mapping with unknown fallback: NEVER collapses
    ``tier3``, ``weakpoint``, or ``titan`` substrings into one Patron outcome.
    Keeps Guardian, Walker, individual Base Guardian statue, Shrine, Patron Stage 1,
    and final Core strictly separate.
  - Deduplicates by stable event identity, rejects future ticks on causal lookup,
    tracks pre-join replay evidence, and distinguishes stream recovery from
    verified historical completeness.
  - An unavailable, empty, timed-out, or errored event stream yields an explicit
    ``unsupported`` / ``inconclusive`` status and never breaks player data,
    historical prediction, or tower HP tracking.
"""

from __future__ import annotations

import copy
import time
from typing import Any, Mapping, Sequence

from deadlock_live.tower_health import parse_valid_float, parse_valid_int
from deadlock_live.v2.budget import utc_now
from deadlock_live.v2.schema import DemoSchemaCatalog, SchemaContractError

OBJECTIVE_EVENT_MAPPING_VERSION = "boss-killed-event-v1"

BOSS_KILLED_TABLE = "BossKilledEvent"
BOSS_KILLED_REQUIRED_COLUMNS: tuple[str, ...] = ("tick",)
BOSS_KILLED_OPTIONAL_COLUMNS: tuple[str, ...] = (
    "objective_team",
    "entity_killed",
    "entity_killed_class",
    "entity_killer",
    "bosses_remaining",
    "gametime",
    "objective_mask_change",
    "killfeed_gold",
    "killer_ability_id",
)

OBJECTIVE_MASK_TABLE = "ObjectiveMaskEvent"
OBJECTIVE_MASK_COLUMNS: tuple[str, ...] = (
    "tick",
    "objective_mask_team0",
    "objective_mask_team1",
)

SHRINE_CANDIDATE_TABLE = "CCitadel_Destroyable_Building"
SHRINE_CANDIDATE_REQUIRED_COLUMNS: tuple[str, ...] = (
    "tick",
    "entity_index",
    "delta_type",
    "m_iTeamNum",
    "m_iHealth",
    "m_iMaxHealth",
)
SHRINE_CANDIDATE_OPTIONAL_COLUMNS: tuple[str, ...] = (
    "m_nEntityId",
    "m_pEntity__m_nameStringTableIndex",
    "CBodyComponent__m_cellX",
    "CBodyComponent__m_cellY",
    "CBodyComponent__m_vecX",
    "CBodyComponent__m_vecY",
)

# Verified integer entity_killed_class IDs — intentionally empty until empirically
# captured live and reconciled against independent completed-match metadata.
VERIFIED_INT_CLASS_MAP: dict[int, tuple[str, str]] = {}

CANONICAL_EVENT_CATEGORIES: tuple[str, ...] = (
    "guardian",
    "walker",
    "base_guardian_statue",
    "shrine",
    "patron_stage1",
    "patron_core",
    "mid_boss",
    "ambiguous_patron_related",
    "unknown",
)


def _quote_col(col_name: str) -> str:
    if col_name.islower() and col_name.replace("_", "").isalnum():
        return col_name
    return f'"{col_name}"'


def build_boss_killed_event_query(schema_payload: Any) -> tuple[str | None, dict[str, Any]]:
    """Build narrow schema-checked streaming SQL for ``BossKilledEvent`` (no ORDER BY/aggs)."""
    info: dict[str, Any] = {
        "table": BOSS_KILLED_TABLE,
        "supported": False,
        "selected_columns": [],
        "missing_optional_columns": list(BOSS_KILLED_OPTIONAL_COLUMNS),
        "column_types": {},
        "reason": None,
    }
    if not schema_payload:
        info["reason"] = "Demo schema payload is unavailable."
        return None, info
    try:
        catalog = DemoSchemaCatalog.from_payload(schema_payload)
    except SchemaContractError as exc:
        info["reason"] = f"Demo schema unreadable: {exc}"
        return None, info

    table = catalog.find_table(BOSS_KILLED_TABLE)
    if table is None:
        info["reason"] = f"Table {BOSS_KILLED_TABLE} is absent from current demo schema."
        return None, info

    req_specs = []
    for col in BOSS_KILLED_REQUIRED_COLUMNS:
        spec = table.get_column(col)
        if spec is None:
            info["reason"] = f"Table {BOSS_KILLED_TABLE} is missing required column {col!r}."
            return None, info
        req_specs.append(spec)

    selected_specs = list(req_specs)
    missing_opt: list[str] = []
    for col in BOSS_KILLED_OPTIONAL_COLUMNS:
        spec = table.get_column(col)
        if spec is not None:
            selected_specs.append(spec)
        else:
            missing_opt.append(col)

    col_sql = ", ".join(_quote_col(spec.name) for spec in selected_specs)
    sql = f"SELECT {col_sql} FROM {table.name}"
    info.update(
        supported=True,
        table=table.name,
        selected_columns=[spec.name for spec in selected_specs],
        missing_optional_columns=missing_opt,
        column_types={spec.name: spec.data_type for spec in selected_specs},
        reason=None,
    )
    return sql, info


def build_objective_mask_event_query(schema_payload: Any) -> tuple[str | None, dict[str, Any]]:
    """Build narrow schema-checked streaming SQL for ``ObjectiveMaskEvent``."""
    info: dict[str, Any] = {
        "table": OBJECTIVE_MASK_TABLE,
        "supported": False,
        "selected_columns": [],
        "column_types": {},
        "reason": None,
    }
    if not schema_payload:
        info["reason"] = "Demo schema payload is unavailable."
        return None, info
    try:
        catalog = DemoSchemaCatalog.from_payload(schema_payload)
    except SchemaContractError as exc:
        info["reason"] = f"Demo schema unreadable: {exc}"
        return None, info

    table = catalog.find_table(OBJECTIVE_MASK_TABLE)
    if table is None:
        info["reason"] = f"Table {OBJECTIVE_MASK_TABLE} is absent from current demo schema."
        return None, info

    selected = []
    for col in OBJECTIVE_MASK_COLUMNS:
        spec = table.get_column(col)
        if spec is None:
            info["reason"] = f"Table {OBJECTIVE_MASK_TABLE} is missing column {col!r}."
            return None, info
        selected.append(spec)

    col_sql = ", ".join(_quote_col(spec.name) for spec in selected)
    sql = f"SELECT {col_sql} FROM {table.name}"
    info.update(
        supported=True,
        table=table.name,
        selected_columns=[spec.name for spec in selected],
        column_types={spec.name: spec.data_type for spec in selected},
        reason=None,
    )
    return sql, info


def build_shrine_candidate_query(schema_payload: Any) -> tuple[str | None, dict[str, Any]]:
    """Build narrow schema-checked streaming SQL for candidate Shrine entity ``CCitadel_Destroyable_Building``."""
    info: dict[str, Any] = {
        "table": SHRINE_CANDIDATE_TABLE,
        "supported": False,
        "selected_columns": [],
        "missing_optional_columns": list(SHRINE_CANDIDATE_OPTIONAL_COLUMNS),
        "column_types": {},
        "mapping_verified": False,
        "reason": None,
    }
    if not schema_payload:
        info["reason"] = "Demo schema payload is unavailable."
        return None, info
    try:
        catalog = DemoSchemaCatalog.from_payload(schema_payload)
    except SchemaContractError as exc:
        info["reason"] = f"Demo schema unreadable: {exc}"
        return None, info

    table = catalog.find_table(SHRINE_CANDIDATE_TABLE)
    if table is None:
        info["reason"] = f"Table {SHRINE_CANDIDATE_TABLE} is absent from current demo schema."
        return None, info

    selected = []
    for col in SHRINE_CANDIDATE_REQUIRED_COLUMNS:
        spec = table.get_column(col)
        if spec is None:
            info["reason"] = f"Table {SHRINE_CANDIDATE_TABLE} is missing required column {col!r}."
            return None, info
        selected.append(spec)

    missing_opt: list[str] = []
    for col in SHRINE_CANDIDATE_OPTIONAL_COLUMNS:
        spec = table.get_column(col)
        if spec is not None:
            selected.append(spec)
        else:
            missing_opt.append(col)

    col_sql = ", ".join(_quote_col(spec.name) for spec in selected)
    sql = f"SELECT 'shrine_candidate' AS kind, {col_sql} FROM {table.name}"
    info.update(
        supported=True,
        table=table.name,
        selected_columns=[spec.name for spec in selected],
        missing_optional_columns=missing_opt,
        column_types={spec.name: spec.data_type for spec in selected},
        reason=None,
    )
    return sql, info


def classify_boss_killed_class(raw_class: Any) -> dict[str, Any]:
    """Classify observed raw ``entity_killed_class`` using explicit versioned rules.

    Never collapses ``tier3``, ``weakpoint``, or ``titan`` substrings into a single
    Patron outcome. Unrecognized strings or unverified integer class IDs fall back
    explicitly to ``unknown`` while preserving the raw value for audit.
    """
    if raw_class is None or isinstance(raw_class, bool):
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": raw_class,
            "raw_class_type": type(raw_class).__name__,
            "category": "unknown",
            "model_unit": "unmapped",
            "mapping_confidence": "missing_class",
            "note": "entity_killed_class is null or invalid.",
        }

    # Integer class IDs (schema Int32) require empirical metadata reconciliation first.
    if isinstance(raw_class, int):
        if raw_class in VERIFIED_INT_CLASS_MAP:
            cat, unit = VERIFIED_INT_CLASS_MAP[raw_class]
            return {
                "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
                "raw_class": raw_class,
                "raw_class_type": "int",
                "category": cat,
                "model_unit": unit,
                "mapping_confidence": "verified_int_class_map",
                "note": None,
            }
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": raw_class,
            "raw_class_type": "int",
            "category": "unknown",
            "model_unit": "unmapped",
            "mapping_confidence": "unverified_int_class_id",
            "note": (
                f"Numeric entity_killed_class={raw_class} is unmapped; pair with independent "
                "completed metadata before assigning a structure category."
            ),
        }

    text = str(raw_class).strip()
    if not text:
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": raw_class,
            "raw_class_type": "str",
            "category": "unknown",
            "model_unit": "unmapped",
            "mapping_confidence": "empty_class",
            "note": "entity_killed_class is empty.",
        }

    # Numeric strings are treated identically to integer class IDs.
    if text.lstrip("-").isdigit():
        return classify_boss_killed_class(int(text))

    low = text.lower()

    if "mid_boss" in low or "midboss" in low:
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "mid_boss",
            "model_unit": "neutral_non_model",
            "mapping_confidence": "explicit_string_rule",
            "note": None,
        }

    if "titanshieldgenerator" in low or "shield_generator" in low or "shrine" in low:
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "shrine",
            "model_unit": "shrine",
            "mapping_confidence": "explicit_string_rule",
            "note": "Requires completed-match metadata verification for TitanShieldGenerator1/2 parity.",
        }

    if "barrack" in low:
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "base_guardian_statue",
            "model_unit": "base_statue_requires_pair",
            "mapping_confidence": "explicit_string_rule",
            "note": "Individual Base Guardian statue; 2 statues in one lane equal 1 paired model base_lost unit.",
        }

    if "trooperboss" in low or "trooper_boss" in low or "tier1" in low or "tier_1" in low:
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "guardian",
            "model_unit": "guardian",
            "mapping_confidence": "explicit_string_rule",
            "note": None,
        }

    if "boss_tier2" in low or "tier2" in low or "tier_2" in low or "walker" in low:
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "walker",
            "model_unit": "walker",
            "mapping_confidence": "explicit_string_rule",
            "note": None,
        }

    # Strictly separate final Core vs Patron Stage 1; NEVER collapse ambiguous tier3/weakpoint/titan!
    if "tier3core" in low or "tier3_core" in low or "patron_core" in low or low == "core":
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "patron_core",
            "model_unit": "final_core_not_patron_stage1",
            "mapping_confidence": "explicit_string_rule",
            "note": "Final Core destruction is NOT a substitute for model patron_lost (metadata Titan Stage 1).",
        }

    if low in ("titan", "patron_stage1", "patron_stage_1", "titan_stage1", "titan_stage_1"):
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "patron_stage1",
            "model_unit": "patron_stage1",
            "mapping_confidence": "explicit_string_rule",
            "note": "Distinct from final Core; verify timestamp against metadata Titan event.",
        }

    if any(tok in low for tok in ("tier3", "weakpoint", "titan", "patron")):
        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "raw_class": text,
            "raw_class_type": "str",
            "category": "ambiguous_patron_related",
            "model_unit": "unverified_patron_stage",
            "mapping_confidence": "ambiguous_stage_refused",
            "note": (
                f"Refused to collapse {text!r} into Patron Stage 1 or Core without "
                "verified metadata stage alignment."
            ),
        }

    return {
        "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
        "raw_class": text,
        "raw_class_type": "str",
        "category": "unknown",
        "model_unit": "unmapped",
        "mapping_confidence": "unrecognized_string",
        "note": f"Unrecognized entity_killed_class={text!r}; retained as unknown.",
    }


def map_objective_team(raw_team: Any) -> dict[str, Any]:
    """Preserve raw ``objective_team`` alongside explicit side-mapping basis."""
    parsed = parse_valid_int(raw_team, min_value=0, max_value=16)
    if parsed == 2:
        return {"raw_team": 2, "side": "team_a", "basis": "live_team_num_2_3", "side_verified": True}
    if parsed == 3:
        return {"raw_team": 3, "side": "team_b", "basis": "live_team_num_2_3", "side_verified": True}
    if parsed == 0:
        return {
            "raw_team": 0,
            "side": "team_a",
            "basis": "metadata_zero_indexed_candidate",
            "side_verified": False,
        }
    if parsed == 1:
        return {
            "raw_team": 1,
            "side": "team_b",
            "basis": "metadata_zero_indexed_candidate",
            "side_verified": False,
        }
    return {"raw_team": parsed, "side": None, "basis": "unknown_team", "side_verified": False}


class ObjectiveEventTracker:
    """Causal, generation-isolated, deduplicating tracker for ``BossKilledEvent``."""

    def __init__(self, *, max_events: int = 500) -> None:
        self._max_events = max(50, int(max_events))
        self.stream_generation: int = 0
        self.availability: str = "idle"
        self.unavailable_reason: str | None = "Objective kill-event stream not started."
        self.connected: bool = False
        self.schema_supported: bool | None = None
        self.schema_info: dict[str, Any] = {}
        self.join_reference_tick: int | None = None
        self.first_event_tick: int | None = None
        self.last_event_tick: int | None = None
        self.last_received_at_utc: str | None = None
        self.last_received_mono: float | None = None
        self.raw_rows_received: int = 0
        self.duplicates_dropped: int = 0
        self.invalid_rows_dropped: int = 0
        self.pre_join_events_count: int = 0
        self.post_join_events_count: int = 0
        self.reconnect_count: int = 0
        # Deduplication set & chronological events across current session (tagged with generation)
        self._seen_ids: set[str] = set()
        self._events: list[dict[str, Any]] = []

    def configure_schema(self, schema_info: Mapping[str, Any] | None) -> None:
        self.schema_info = dict(schema_info or {})
        supported = bool(self.schema_info.get("supported", False))
        self.schema_supported = supported
        if not supported:
            self.availability = "unsupported"
            self.unavailable_reason = self.schema_info.get("reason") or "BossKilledEvent unsupported in schema."

    def set_join_reference_tick(self, tick: int | None) -> None:
        val = parse_valid_int(tick, min_value=0)
        if val is not None and self.join_reference_tick is None:
            self.join_reference_tick = val

    def mark_connected(self, *, join_tick: int | None = None) -> None:
        self.connected = True
        if join_tick is not None:
            self.set_join_reference_tick(join_tick)
        if self.availability in ("idle", "inconclusive", "error"):
            self.availability = "connected_no_events" if not self._events else "receiving"
            self.unavailable_reason = (
                "Connected to BossKilledEvent stream; zero events received so far (does not prove absence of kills)."
                if not self._events
                else None
            )

    def mark_reconnect(self) -> None:
        """Increment generation on reconnect while preserving deduplication (never claims historical completeness)."""
        self.stream_generation += 1
        self.reconnect_count += 1
        self.connected = False
        if self.availability == "receiving":
            self.unavailable_reason = "Objective event stream reconnected; stream recovery does not certify full history."

    def mark_inconclusive(self, reason: str, *, status: str = "inconclusive") -> None:
        self.connected = False
        self.availability = status
        self.unavailable_reason = str(reason)

    @staticmethod
    def _event_identity(
        *,
        tick: int,
        entity_killed: int | None,
        raw_class: Any,
        raw_team: int | None,
        mask_change: int | None,
    ) -> str:
        return f"bke:t{tick}:e{entity_killed}:c{raw_class}:tm{raw_team}:m{mask_change}"

    def apply_row(
        self,
        row: Mapping[str, Any],
        *,
        observed_seconds: float | None = None,
        received_at_utc: str | None = None,
    ) -> dict[str, Any] | None:
        """Validate, classify, deduplicate, and store one ``BossKilledEvent`` row."""
        if not isinstance(row, Mapping):
            self.invalid_rows_dropped += 1
            return None
        tick = parse_valid_int(row.get("tick"), min_value=0)
        if tick is None:
            self.invalid_rows_dropped += 1
            return None

        self.raw_rows_received += 1
        self.connected = True
        self.last_received_at_utc = received_at_utc or utc_now()
        self.last_received_mono = time.monotonic()

        entity_killed = parse_valid_int(row.get("entity_killed"), min_value=0)
        entity_killer = parse_valid_int(row.get("entity_killer"), min_value=0)
        raw_class = row.get("entity_killed_class")
        team_info = map_objective_team(row.get("objective_team"))
        mask_change = parse_valid_int(row.get("objective_mask_change"))
        bosses_rem = parse_valid_int(row.get("bosses_remaining"))
        gametime = parse_valid_float(row.get("gametime"))
        killfeed_gold = parse_valid_int(row.get("killfeed_gold"))
        killer_ability = parse_valid_int(row.get("killer_ability_id"), min_value=0)

        ev_id = self._event_identity(
            tick=tick,
            entity_killed=entity_killed,
            raw_class=raw_class,
            raw_team=team_info["raw_team"],
            mask_change=mask_change,
        )
        if ev_id in self._seen_ids:
            self.duplicates_dropped += 1
            return None
        self._seen_ids.add(ev_id)

        cls_info = classify_boss_killed_class(raw_class)
        obs_s = parse_valid_float(observed_seconds)
        is_pre_join: bool | None = None
        if self.join_reference_tick is not None:
            is_pre_join = bool(tick < self.join_reference_tick)
            if is_pre_join:
                self.pre_join_events_count += 1
            else:
                self.post_join_events_count += 1

        event_record: dict[str, Any] = {
            "event_id": ev_id,
            "tick": tick,
            "observed_seconds": round(obs_s, 3) if obs_s is not None else None,
            "event_gametime_s": round(gametime, 3) if gametime is not None else None,
            "stream_generation": self.stream_generation,
            "received_at_utc": self.last_received_at_utc,
            "entity_killed": entity_killed,
            "entity_killed_index": (entity_killed & 0x3FFF) if entity_killed is not None else None,
            "entity_killer": entity_killer,
            "raw_entity_killed_class": raw_class,
            "raw_objective_team": team_info["raw_team"],
            "side": team_info["side"],
            "side_mapping_basis": team_info["basis"],
            "side_verified": team_info["side_verified"],
            "category": cls_info["category"],
            "model_unit": cls_info["model_unit"],
            "mapping_version": cls_info["mapping_version"],
            "mapping_confidence": cls_info["mapping_confidence"],
            "mapping_note": cls_info["note"],
            "objective_mask_change": mask_change,
            "bosses_remaining": bosses_rem,
            "killfeed_gold": killfeed_gold,
            "killer_ability_id": killer_ability,
            "is_pre_join_event": is_pre_join,
        }
        self._events.append(event_record)
        self._events.sort(key=lambda e: (e["tick"], e["event_id"]))
        if len(self._events) > self._max_events:
            self._events = self._events[-self._max_events:]

        if self.first_event_tick is None or tick < self.first_event_tick:
            self.first_event_tick = tick
        if self.last_event_tick is None or tick > self.last_event_tick:
            self.last_event_tick = tick

        self.availability = "receiving"
        self.unavailable_reason = None
        return copy.deepcopy(event_record)

    def state_at_tick(self, target_tick: int | None = None) -> dict[str, Any]:
        """Return causal event state at or before ``target_tick`` (rejects future events)."""
        req = parse_valid_int(target_tick, min_value=0)
        if req is None:
            causal = list(self._events)
        else:
            causal = [ev for ev in self._events if int(ev["tick"]) <= req]

        counts_by_side: dict[str, dict[str, int]] = {
            "team_a": {cat: 0 for cat in CANONICAL_EVENT_CATEGORIES},
            "team_b": {cat: 0 for cat in CANONICAL_EVENT_CATEGORIES},
            "unknown": {cat: 0 for cat in CANONICAL_EVENT_CATEGORIES},
        }
        unmapped_raw_classes: list[Any] = []
        for ev in causal:
            sb = ev["side"] if ev["side"] in ("team_a", "team_b") else "unknown"
            cat = ev["category"] if ev["category"] in counts_by_side[sb] else "unknown"
            counts_by_side[sb][cat] += 1
            if cat in ("unknown", "ambiguous_patron_related"):
                rc = ev.get("raw_entity_killed_class")
                if rc not in unmapped_raw_classes:
                    unmapped_raw_classes.append(rc)

        if self.pre_join_events_count > 0:
            pre_join_status = "pre_join_replay_observed"
        elif self.post_join_events_count > 0 and self.join_reference_tick and self.join_reference_tick > 0:
            pre_join_status = "post_join_only_observed_so_far"
        else:
            pre_join_status = "inconclusive_no_events"

        return {
            "mapping_version": OBJECTIVE_EVENT_MAPPING_VERSION,
            "availability": self.availability,
            "unavailable_reason": self.unavailable_reason,
            "schema_supported": self.schema_supported,
            "connected": self.connected,
            "stream_generation": self.stream_generation,
            "reconnect_count": self.reconnect_count,
            "historical_completeness_verified": False,  # Stream events alone never certify full match history
            "pre_join_replay_status": pre_join_status,
            "join_reference_tick": self.join_reference_tick,
            "first_event_tick": self.first_event_tick,
            "last_event_tick": self.last_event_tick,
            "requested_tick": req,
            "raw_rows_received": self.raw_rows_received,
            "unique_events_count": len(causal),
            "duplicates_dropped": self.duplicates_dropped,
            "invalid_rows_dropped": self.invalid_rows_dropped,
            "pre_join_events_count": self.pre_join_events_count,
            "post_join_events_count": self.post_join_events_count,
            "counts_by_side": counts_by_side,
            "unmapped_raw_classes": unmapped_raw_classes,
            "events": copy.deepcopy(causal[-32:]),
        }


class ShrineCandidateTracker:
    """Audit tracker for ``CCitadel_Destroyable_Building`` without relabelling all rows as Shrines."""

    def __init__(self) -> None:
        self._entities: dict[int, dict[str, Any]] = {}
        self._transitions: list[dict[str, Any]] = []
        self.rows_received: int = 0

    def apply_row(
        self,
        row: Mapping[str, Any],
        *,
        observed_seconds: float | None = None,
    ) -> bool:
        eidx = parse_valid_int(row.get("entity_index"), min_value=0)
        tick = parse_valid_int(row.get("tick"), min_value=0)
        if eidx is None or tick is None:
            return False
        self.rows_received += 1
        dt = str(row.get("delta_type") or "")
        obs_s = parse_valid_float(observed_seconds)
        prev = self._entities.get(eidx)

        if dt == "delete":
            if prev is not None:
                self._transitions.append({
                    "entity_index": eidx,
                    "event": "delete",
                    "tick": tick,
                    "observed_seconds": round(obs_s, 3) if obs_s is not None else None,
                    "last_health": prev.get("health"),
                    "max_health": prev.get("max_health"),
                    "team": prev.get("team"),
                    "name_table_index": prev.get("name_table_index"),
                    "cell_x": prev.get("cell_x"),
                    "cell_y": prev.get("cell_y"),
                })
                prev["deleted_tick"] = tick
                prev["deleted_seconds"] = round(obs_s, 3) if obs_s is not None else None
            return True

        ent = dict(prev) if prev is not None else {
            "entity_index": eidx,
            "first_tick": tick,
            "first_seconds": round(obs_s, 3) if obs_s is not None else None,
            "mapping_verified": False,
            "candidate_label": "unverified_destroyable_building",
        }
        ent["last_tick"] = tick
        if obs_s is not None:
            ent["last_seconds"] = round(obs_s, 3)

        prev_hp = ent.get("health")
        for dst, src, mn in (
            ("team", "m_iTeamNum", 0),
            ("health", "m_iHealth", -1_000_000),
            ("max_health", "m_iMaxHealth", 1),
            ("entity_id", "m_nEntityId", 0),
            ("name_table_index", "m_pEntity__m_nameStringTableIndex", -1_000_000),
            ("cell_x", "CBodyComponent__m_cellX", 0),
            ("cell_y", "CBodyComponent__m_cellY", 0),
        ):
            val = parse_valid_int(row.get(src), min_value=mn)
            if val is not None:
                ent[dst] = val
        for dst, src in (("vec_x", "CBodyComponent__m_vecX"), ("vec_y", "CBodyComponent__m_vecY")):
            fval = parse_valid_float(row.get(src))
            if fval is not None:
                ent[dst] = round(fval, 2)

        self._entities[eidx] = ent
        cur_hp = ent.get("health")
        if prev_hp is not None and prev_hp > 0 and cur_hp is not None and cur_hp <= 0:
            self._transitions.append({
                "entity_index": eidx,
                "event": "hp_reached_zero",
                "tick": tick,
                "observed_seconds": round(obs_s, 3) if obs_s is not None else None,
                "team": ent.get("team"),
                "max_health": ent.get("max_health"),
                "name_table_index": ent.get("name_table_index"),
                "cell_x": ent.get("cell_x"),
                "cell_y": ent.get("cell_y"),
            })
        return True

    def summary(self) -> dict[str, Any]:
        return {
            "table": SHRINE_CANDIDATE_TABLE,
            "mapping_verified": False,
            "note": (
                "Candidate destroyable-building telemetry only; do not relabel all "
                "CCitadel_Destroyable_Building entities as Shrines without independent metadata matching."
            ),
            "rows_received": self.rows_received,
            "unique_entities": len(self._entities),
            "entities": [copy.deepcopy(v) for _k, v in sorted(self._entities.items())],
            "transitions": copy.deepcopy(self._transitions),
        }
