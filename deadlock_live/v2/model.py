"""Time-aware Live v2 feature schema, fit-only preprocessing, calibration, and serving adapter.

Design invariants:
- No networking, file mutation, or autotraining on import.
- Shared causal feature assembly and validation for both historical training and live inference.
- Explicit feature allowlist aligned with ``deadlock_live.v2.historical._compute_features`` plus
  verified inventory tier counts and symmetric team differences; strict denylist fails closed on
  labels, IDs, final totals, match duration, future events, manual roles, and coach item targets.
- Unknown values stay ``None`` / ``np.nan``; never fabricate ``0`` for unknown inventory, unspent
  souls, or death/respawn state.
- ``LiveV2ModelAdapter`` exposes calibrated ``prob_team_a`` (Hidden King) and exact opponent
  complement ``prob_team_b = 1.0 - prob_team_a`` (The Archmother) with explicit availability and
  time-coverage gating rather than legacy checkpoint threshold class calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import joblib
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

MODEL_SCHEMA_VERSION = "live-v2-model-1"
PREPROCESSOR_MODE_LR = "lr_median_indicator_scale"
PREPROCESSOR_MODE_HGB = "hgb_native_nan_indicator"

TEAM_A_KEY = "team_a"
TEAM_B_KEY = "team_b"
LIVE_TEAM_SIDES: dict[int, str] = {2: TEAM_A_KEY, 3: TEAM_B_KEY}
METADATA_TEAM_SIDES: dict[str, str] = {"Team0": TEAM_A_KEY, "Team1": TEAM_B_KEY}
TEAM_DISPLAY_NAMES: dict[str, str] = {
    TEAM_A_KEY: "Hidden King",
    TEAM_B_KEY: "The Archmother",
}
TEAM_ALIASES: dict[str, str] = {
    "team_a": TEAM_A_KEY,
    "team0": TEAM_A_KEY,
    "2": TEAM_A_KEY,
    "hidden king": TEAM_A_KEY,
    "amber": TEAM_A_KEY,
    "amber hand": TEAM_A_KEY,
    "team_b": TEAM_B_KEY,
    "team1": TEAM_B_KEY,
    "3": TEAM_B_KEY,
    "the archmother": TEAM_B_KEY,
    "archmother": TEAM_B_KEY,
    "sapphire": TEAM_B_KEY,
    "sapphire flame": TEAM_B_KEY,
}

# Exact time bands required for coverage reporting and match-cluster bootstrap evaluation.
TIME_BANDS: tuple[tuple[str, float, float | None], ...] = (
    ("0-9", 0.0, 540.0),
    ("9-15", 540.0, 900.0),
    ("15-20", 900.0, 1200.0),
    ("20-30", 1200.0, 1800.0),
    ("30+", 1800.0, None),
)
TIME_BAND_NAMES: tuple[str, ...] = tuple(band[0] for band in TIME_BANDS)

CORE_STAT_FIELDS: tuple[str, ...] = ("souls", "kills", "deaths", "assists")
INVENTORY_TIERS: tuple[int, ...] = (1, 2, 3, 4)


def _build_economy_kda_core_features() -> tuple[str, ...]:
    cols: list[str] = [
        "team_a_souls",
        "team_b_souls",
        "souls_difference",
        "team_a_kills",
        "team_b_kills",
        "kills_difference",
        "team_a_deaths",
        "team_b_deaths",
        "deaths_difference",
        "team_a_assists",
        "team_b_assists",
        "assists_difference",
        "team_a_soul_spread",
        "team_b_soul_spread",
    ]
    for side in (TEAM_A_KEY, TEAM_B_KEY):
        for rank in range(1, 7):
            cols.append(f"{side}_rank_{rank}_souls")
            cols.append(f"{side}_rank_{rank}_soul_share")
            cols.append(f"{side}_rank_{rank}_soul_growth_per_minute")
    return tuple(cols)


FEATURE_GROUPS: dict[str, tuple[str, ...]] = {
    "time": ("elapsed_seconds",),
    "economy_kda_core": _build_economy_kda_core_features(),
    "death_respawn": (
        "team_a_alive_count",
        "team_b_alive_count",
        "alive_count_difference",
        "team_a_dead_count",
        "team_b_dead_count",
        "team_a_respawn_total_s",
        "team_b_respawn_total_s",
        "respawn_total_s_difference",
        "team_a_dead_unavailable_souls",
        "team_b_dead_unavailable_souls",
        "dead_unavailable_souls_difference",
    ),
    "inventory_unspent": (
        "team_a_owned_item_count",
        "team_b_owned_item_count",
        "owned_item_count_difference",
        "team_a_owned_item_value",
        "team_b_owned_item_value",
        "owned_item_value_difference",
        "team_a_owned_tier_1_count",
        "team_a_owned_tier_2_count",
        "team_a_owned_tier_3_count",
        "team_a_owned_tier_4_count",
        "team_b_owned_tier_1_count",
        "team_b_owned_tier_2_count",
        "team_b_owned_tier_3_count",
        "team_b_owned_tier_4_count",
        "owned_tier_3_plus_difference",
        "team_a_unspent_souls",
        "team_b_unspent_souls",
        "unspent_souls_difference",
    ),
}

REQUIRED_FEATURE_GROUPS: tuple[str, ...] = (
    "time",
    "economy_kda_core",
    "death_respawn",
    "inventory_unspent",
)

FULL_FEATURE_ORDER: tuple[str, ...] = tuple(
    col for group_name in REQUIRED_FEATURE_GROUPS for col in FEATURE_GROUPS[group_name]
)
ALLOWLIST_FEATURE_SET: frozenset[str] = frozenset(FULL_FEATURE_ORDER)

# Core features that must be non-null on every valid frame for inference
# (soul_growth_per_minute is structurally null during the first 180s lookback window,
# and soul_share is null if total_souls == 0 at t == 0).
MANDATORY_CORE_FEATURES: tuple[str, ...] = (
    "elapsed_seconds",
    "team_a_souls",
    "team_b_souls",
    "souls_difference",
    "team_a_kills",
    "team_b_kills",
    "kills_difference",
    "team_a_deaths",
    "team_b_deaths",
    "deaths_difference",
    "team_a_assists",
    "team_b_assists",
    "assists_difference",
    "team_a_soul_spread",
    "team_b_soul_spread",
    *(f"{side}_rank_{rank}_souls" for side in (TEAM_A_KEY, TEAM_B_KEY) for rank in range(1, 7)),
)

# Strictly non-negative features (differences and growth rates may be negative).
NON_NEGATIVE_FEATURES: frozenset[str] = frozenset(
    col
    for col in FULL_FEATURE_ORDER
    if not col.endswith("_difference") and not col.endswith("_soul_growth_per_minute")
)

# Non-feature diagnostic metadata emitted by historical._compute_features; accepted as
# diagnostic context but never admitted into the model feature matrix.
DIAGNOSTIC_NON_FEATURE_KEYS: frozenset[str] = frozenset({
    "is_paused",
    "team_a_unspent_souls_known_count",
    "team_b_unspent_souls_known_count",
    "team_a_alive_known_count",
    "team_b_alive_known_count",
    "team_a_inventory_known_count",
    "team_b_inventory_known_count",
})

# Explicit denylist blocking labels, IDs, PII, final totals, duration, future events,
# manual coaching roles, coach item targets, and legacy heuristic scores.
FORBIDDEN_FEATURE_KEYS: frozenset[str] = frozenset({
    "match_id",
    "team_a_win",
    "team_b_win",
    "winning_team",
    "winner",
    "label",
    "target",
    "y",
    "match_outcome",
    "outcome",
    "start_time",
    "start_time_utc",
    "duration_s",
    "match_duration",
    "remaining_seconds",
    "remaining_duration",
    "time_remaining",
    "split",
    "partition",
    "fold",
    "retrieved_at_utc",
    "collected_at_utc",
    "account_id",
    "steam_id",
    "steamid",
    "player_name",
    "persona",
    "persona_name",
    "final_souls",
    "final_kills",
    "final_deaths",
    "final_assists",
    "final_items",
    "final_loadout",
    "post_game",
    "manual_role",
    "manual_roles",
    "roles",
    "role_tags",
    "hero_roles",
    "assigned_roles",
    "coach_item_target",
    "coach_item_targets",
    "core_item_milestones",
    "item_milestones",
    "intended_items",
    "milestone_deadline",
    "coaching_advice",
    "comeback_prob",
    "historical_prob",
    "legacy_prob",
})

FORBIDDEN_FEATURE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(^|_)winning($|_)"),
    re.compile(r"(^|_)winner($|_)"),
    re.compile(r"(^|_)label($|_)"),
    re.compile(r"(^|_)target($|_)"),
    re.compile(r"^final_"),
    re.compile(r"^future_"),
    re.compile(r"^next_"),
    re.compile(r"^post_game"),
    re.compile(r"remaining_duration|time_remaining"),
    re.compile(r"duration_s|match_duration"),
    re.compile(r"manual_role|role_tag|assigned_role|hero_role"),
    re.compile(r"coach_item|item_milestone|intended_item|milestone_"),
    re.compile(r"account_id|steam_?id|persona|player_name"),
)


class ModelAdapterError(RuntimeError):
    """Base error for Live v2 model assembly, loading, and serving."""


class FeatureValidationError(ModelAdapterError, ValueError):
    """Raised when feature inputs contain forbidden columns, unknown keys, or invalid values."""


class CoverageGateError(ModelAdapterError):
    """Raised when required telemetry or coverage policy fails in strict mode."""


class BundleIntegrityError(ModelAdapterError):
    """Raised when a model bundle or manifest is missing, malformed, or hash-mismatched."""


def json_safe(value: Any) -> Any:
    """Recursively convert numpy/Path/non-finite values into strict JSON-safe primitives."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        fval = float(value)
        return fval if math.isfinite(fval) else None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return [json_safe(item) for item in value.tolist()]
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): json_safe(v) for k, v in value.items()}
    return str(value)


def canonical_json_sha256(payload: Any) -> str:
    """Return deterministic SHA-256 hex digest of a JSON-serializable object."""
    encoded = json.dumps(
        json_safe(payload),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def file_sha256(path: Path | str) -> str:
    """Compute SHA-256 hex digest of a local file in bounded chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(65_536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def normalize_team_side(team: Any) -> str:
    """Resolve team IDs, metadata names, or display aliases to canonical ``team_a`` / ``team_b``."""
    if isinstance(team, int) and not isinstance(team, bool):
        if team in LIVE_TEAM_SIDES:
            return LIVE_TEAM_SIDES[team]
        raise ValueError(f"Unsupported live team numeric ID: {team!r}")
    key = str(team or "").strip().lower()
    if key in TEAM_ALIASES:
        return TEAM_ALIASES[key]
    raise ValueError(f"Unsupported team identifier: {team!r}")


def time_band_for_seconds(observed_seconds: float) -> str:
    """Map elapsed match seconds to one of the five canonical Live v2 evaluation time bands."""
    if not isinstance(observed_seconds, (int, float)) or isinstance(observed_seconds, bool) or not math.isfinite(float(observed_seconds)):
        raise FeatureValidationError(f"observed_seconds must be a finite number, got {observed_seconds!r}")
    sec = float(observed_seconds)
    if sec < 0.0:
        raise FeatureValidationError(f"observed_seconds must be >= 0, got {sec}")
    for band_name, lo, hi in TIME_BANDS:
        if hi is None:
            if sec >= lo:
                return band_name
        elif lo <= sec < hi:
            return band_name
    return TIME_BANDS[-1][0]


def is_forbidden_feature_key(key: str) -> bool:
    """Return True if a column key matches the explicit leak/denylist rules."""
    lower = str(key).strip().lower()
    if lower in FORBIDDEN_FEATURE_KEYS:
        return True
    return any(pattern.search(lower) is not None for pattern in FORBIDDEN_FEATURE_PATTERNS)


def validate_no_forbidden_keys(mapping: Mapping[str, Any], *, context: str = "features") -> None:
    """Fail closed if any forbidden leak, ID, final-stat, role, or milestone key is present."""
    forbidden = sorted(str(k) for k in mapping.keys() if is_forbidden_feature_key(str(k)))
    if forbidden:
        raise FeatureValidationError(
            f"Forbidden non-causal or disallowed keys found in {context}: {forbidden}"
        )


def feature_schema_descriptor(
    feature_order: Sequence[str] = FULL_FEATURE_ORDER,
    groups: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Return a canonical hashable schema descriptor for the active feature allowlist."""
    active_groups = groups if groups is not None else FEATURE_GROUPS
    return {
        "schema_version": MODEL_SCHEMA_VERSION,
        "feature_order": list(feature_order),
        "feature_groups": {k: list(v) for k, v in active_groups.items()},
        "mandatory_core_features": list(MANDATORY_CORE_FEATURES),
        "diagnostic_non_feature_keys": sorted(DIAGNOSTIC_NON_FEATURE_KEYS),
        "forbidden_feature_keys": sorted(FORBIDDEN_FEATURE_KEYS),
    }


def _coerce_nullable_float(value: Any, *, key: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise FeatureValidationError(f"Feature {key!r} must be numeric or null, got bool {value!r}")
    if isinstance(value, (int, float, np.integer, np.floating)):
        fval = float(value)
        if math.isnan(fval):
            return None
        if not math.isfinite(fval):
            raise FeatureValidationError(f"Feature {key!r} contains non-finite value {value!r}")
        return fval
    raise FeatureValidationError(f"Feature {key!r} must be numeric or null, got {type(value).__name__}")


def _extract_verified_player_aggregates(players: Sequence[Mapping[str, Any]]) -> tuple[dict[str, float | None], dict[str, Any]]:
    """Derive strictly causal team features from 12 player snapshots without fabricating unknowns."""
    if len(players) != 12:
        raise FeatureValidationError(f"Expected 12 players in causal snapshot, got {len(players)}")
    slots = []
    grouped: dict[str, list[Mapping[str, Any]]] = {TEAM_A_KEY: [], TEAM_B_KEY: []}
    for player in players:
        if not isinstance(player, Mapping):
            raise FeatureValidationError("Each player entry must be a mapping")
        validate_no_forbidden_keys(player, context="player")
        slot = player.get("slot")
        if type(slot) is not int or slot < 0:
            raise FeatureValidationError(f"Invalid player slot: {slot!r}")
        slots.append(slot)

        side_raw = player.get("side")
        team_raw = player.get("team")
        if side_raw in (TEAM_A_KEY, TEAM_B_KEY):
            side = str(side_raw)
        elif type(team_raw) is int and team_raw in LIVE_TEAM_SIDES:
            side = LIVE_TEAM_SIDES[team_raw]
        else:
            raise FeatureValidationError(f"Player slot {slot} has invalid team/side: {team_raw!r}/{side_raw!r}")
        grouped[side].append(player)

    if len(set(slots)) != 12:
        raise FeatureValidationError("Snapshot contains duplicate player slots")
    if len(grouped[TEAM_A_KEY]) != 6 or len(grouped[TEAM_B_KEY]) != 6:
        raise FeatureValidationError(
            f"Snapshot roster must have 6 team_a and 6 team_b players, got "
            f"{len(grouped[TEAM_A_KEY])}/{len(grouped[TEAM_B_KEY])}"
        )

    derived: dict[str, float | None] = {}
    diagnostics: dict[str, Any] = {}

    for side in (TEAM_A_KEY, TEAM_B_KEY):
        roster = sorted(
            grouped[side],
            key=lambda p: (-float(_coerce_nullable_float(p.get("souls"), key="souls") or 0.0), int(p["slot"])),
        )
        for col in CORE_STAT_FIELDS:
            vals = [_coerce_nullable_float(p.get(col), key=f"{side}.{col}") for p in roster]
            if any(v is None or v < 0.0 for v in vals):
                raise FeatureValidationError(f"Core stat {col!r} missing or negative for {side}")
            derived[f"{side}_{col}"] = float(sum(v for v in vals if v is not None))

        total_souls = derived[f"{side}_souls"]
        assert total_souls is not None
        rank_souls = [float(_coerce_nullable_float(p.get("souls"), key="souls") or 0.0) for p in roster]
        derived[f"{side}_soul_spread"] = float(rank_souls[0] - rank_souls[-1])
        for rank, s_val in enumerate(rank_souls, 1):
            derived[f"{side}_rank_{rank}_souls"] = s_val
            derived[f"{side}_rank_{rank}_soul_share"] = round(s_val / total_souls, 8) if total_souls > 0.0 else None

        # Unspent souls: unknown stays None (never imputed as 0).
        unspent_vals = [_coerce_nullable_float(p.get("unspent_souls"), key=f"{side}.unspent_souls") for p in roster]
        known_unspent = [v for v in unspent_vals if v is not None]
        diagnostics[f"{side}_unspent_souls_known_count"] = len(known_unspent)
        derived[f"{side}_unspent_souls"] = float(sum(known_unspent)) if len(known_unspent) == 6 else None

        # Life / death / respawn: unknown stays None.
        life_entries = [p.get("life") if isinstance(p.get("life"), Mapping) else {} for p in roster]
        known_life = [lf for lf in life_entries if isinstance(lf.get("alive"), bool)]
        diagnostics[f"{side}_alive_known_count"] = len(known_life)
        if len(known_life) == 6:
            alive_count = sum(1 for lf in life_entries if lf.get("alive") is True)
            dead_pairs = [
                (p, lf) for p, lf in zip(roster, life_entries) if lf.get("alive") is False
            ]
            derived[f"{side}_alive_count"] = float(alive_count)
            derived[f"{side}_dead_count"] = float(len(dead_pairs))
            derived[f"{side}_dead_unavailable_souls"] = float(
                sum(float(p["souls"]) for p, _lf in dead_pairs)
            )
            dead_timers = [
                _coerce_nullable_float(lf.get("respawn_remaining_s"), key=f"{side}.respawn_remaining_s")
                for _p, lf in dead_pairs
            ]
            if all(t is not None for t in dead_timers):
                derived[f"{side}_respawn_total_s"] = round(sum(float(t) for t in dead_timers if t is not None), 3)
            else:
                derived[f"{side}_respawn_total_s"] = None
        else:
            derived[f"{side}_alive_count"] = None
            derived[f"{side}_dead_count"] = None
            derived[f"{side}_dead_unavailable_souls"] = None
            derived[f"{side}_respawn_total_s"] = None

        # Inventory: verified ONLY when all 6 players have availability == "verified".
        # Unknown inventory MUST stay None, NEVER zero.
        inv_entries = [p.get("inventory") if isinstance(p.get("inventory"), Mapping) else {} for p in roster]
        verified_inv = [inv for inv in inv_entries if inv.get("availability") == "verified"]
        diagnostics[f"{side}_inventory_known_count"] = len(verified_inv)
        diagnostics[f"{side}_slot_positions_available"] = (
            len(verified_inv) == 6 and all(bool(inv.get("slot_positions_available")) for inv in verified_inv)
        )
        if len(verified_inv) == 6:
            item_counts = [_coerce_nullable_float(inv.get("owned_item_count"), key=f"{side}.owned_item_count") for inv in verified_inv]
            item_values = [_coerce_nullable_float(inv.get("owned_item_value"), key=f"{side}.owned_item_value") for inv in verified_inv]
            derived[f"{side}_owned_item_count"] = (
                float(sum(c for c in item_counts if c is not None)) if all(c is not None for c in item_counts) else None
            )
            derived[f"{side}_owned_item_value"] = (
                float(sum(v for v in item_values if v is not None)) if all(v is not None for v in item_values) else None
            )

            tier_dicts = [inv.get("tier_counts") for inv in verified_inv]
            if all(isinstance(td, Mapping) for td in tier_dicts):
                tier_totals = {tier: 0.0 for tier in INVENTORY_TIERS}
                for td in tier_dicts:
                    assert isinstance(td, Mapping)
                    for raw_tier, raw_cnt in td.items():
                        try:
                            tier_int = int(raw_tier)
                        except (TypeError, ValueError) as exc:
                            raise FeatureValidationError(f"Invalid inventory tier key: {raw_tier!r}") from exc
                        cnt = _coerce_nullable_float(raw_cnt, key=f"{side}.tier_{tier_int}")
                        if cnt is None or cnt < 0.0:
                            raise FeatureValidationError(f"Invalid tier count for tier {tier_int}: {raw_cnt!r}")
                        if tier_int in tier_totals:
                            tier_totals[tier_int] += cnt
                for tier in INVENTORY_TIERS:
                    derived[f"{side}_owned_tier_{tier}_count"] = tier_totals[tier]
            else:
                for tier in INVENTORY_TIERS:
                    derived[f"{side}_owned_tier_{tier}_count"] = None
        else:
            derived[f"{side}_owned_item_count"] = None
            derived[f"{side}_owned_item_value"] = None
            for tier in INVENTORY_TIERS:
                derived[f"{side}_owned_tier_{tier}_count"] = None

    return derived, diagnostics


def _populate_symmetric_differences(features: dict[str, float | None]) -> None:
    """Populate derived team_a - team_b difference features strictly when both sides are known."""
    pairs = (
        ("souls_difference", "team_a_souls", "team_b_souls"),
        ("kills_difference", "team_a_kills", "team_b_kills"),
        ("deaths_difference", "team_a_deaths", "team_b_deaths"),
        ("assists_difference", "team_a_assists", "team_b_assists"),
        ("alive_count_difference", "team_a_alive_count", "team_b_alive_count"),
        ("respawn_total_s_difference", "team_a_respawn_total_s", "team_b_respawn_total_s"),
        ("dead_unavailable_souls_difference", "team_a_dead_unavailable_souls", "team_b_dead_unavailable_souls"),
        ("owned_item_count_difference", "team_a_owned_item_count", "team_b_owned_item_count"),
        ("owned_item_value_difference", "team_a_owned_item_value", "team_b_owned_item_value"),
        ("unspent_souls_difference", "team_a_unspent_souls", "team_b_unspent_souls"),
    )
    for diff_key, a_key, b_key in pairs:
        a_val = features.get(a_key)
        b_val = features.get(b_key)
        if features.get(diff_key) is None and a_val is not None and b_val is not None:
            features[diff_key] = float(a_val - b_val)

    a_t3 = features.get("team_a_owned_tier_3_count")
    a_t4 = features.get("team_a_owned_tier_4_count")
    b_t3 = features.get("team_b_owned_tier_3_count")
    b_t4 = features.get("team_b_owned_tier_4_count")
    if features.get("owned_tier_3_plus_difference") is None:
        if a_t3 is not None and a_t4 is not None and b_t3 is not None and b_t4 is not None:
            features["owned_tier_3_plus_difference"] = float((a_t3 + a_t4) - (b_t3 + b_t4))


@dataclass(frozen=True)
class AssembledFeatureRow:
    """Validated causal feature row shared by offline training and live model serving."""

    observed_seconds: float
    time_band: str
    features: dict[str, float | None]
    group_availability: dict[str, dict[str, Any]]
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_vector(self, feature_order: Sequence[str] = FULL_FEATURE_ORDER) -> np.ndarray:
        """Convert validated features into a 1D float64 vector with ``np.nan`` for nulls."""
        vec = np.empty(len(feature_order), dtype=np.float64)
        for idx, col in enumerate(feature_order):
            val = self.features.get(col)
            vec[idx] = np.nan if val is None else float(val)
        return vec


def summarize_row_group_availability(features: Mapping[str, float | None]) -> dict[str, dict[str, Any]]:
    """Compute per-group non-null counts and availability flags for a single causal feature row."""
    summary: dict[str, dict[str, Any]] = {}
    for group_name, cols in FEATURE_GROUPS.items():
        non_null = sum(1 for col in cols if features.get(col) is not None)
        total = len(cols)
        if group_name == "economy_kda_core":
            mandatory_present = all(
                features.get(col) is not None
                for col in MANDATORY_CORE_FEATURES
                if col in cols
            )
            available = mandatory_present
        else:
            available = non_null == total
        summary[group_name] = {
            "non_null_count": non_null,
            "total_count": total,
            "coverage_rate": round(non_null / total, 6) if total else 0.0,
            "available": available,
        }
    return summary


def assemble_causal_features(
    sample_or_features: Mapping[str, Any],
    *,
    players: Sequence[Mapping[str, Any]] | None = None,
    observed_seconds: float | None = None,
    duration_s: float | None = None,
    strict: bool = True,
) -> AssembledFeatureRow:
    """Assemble and strictly validate one causal feature row for historical or live inference.

    Accepts either:
    - A full snapshot dict containing ``features`` and/or ``players`` plus ``observed_seconds``
      (matching ``CausalMatchReconstructor`` outputs in ``deadlock_live.v2.historical``), OR
    - A flat mapping of allowlisted causal feature keys containing ``elapsed_seconds``.
    """
    if not isinstance(sample_or_features, Mapping):
        raise FeatureValidationError(f"Expected mapping input, got {type(sample_or_features).__name__}")

    if "features" in sample_or_features and isinstance(sample_or_features.get("features"), Mapping):
        raw_features: Mapping[str, Any] = sample_or_features["features"]
        effective_players = players if players is not None else sample_or_features.get("players")
        effective_obs = (
            observed_seconds
            if observed_seconds is not None
            else sample_or_features.get("observed_seconds")
        )
        sample_paused = sample_or_features.get("paused")
    elif "players" in sample_or_features and "elapsed_seconds" not in sample_or_features:
        raw_features = {}
        effective_players = players if players is not None else sample_or_features.get("players")
        effective_obs = (
            observed_seconds
            if observed_seconds is not None
            else sample_or_features.get("observed_seconds")
        )
        sample_paused = sample_or_features.get("paused")
    else:
        raw_features = sample_or_features
        effective_players = players
        effective_obs = observed_seconds
        sample_paused = raw_features.get("is_paused")

    validate_no_forbidden_keys(raw_features, context="features")

    if strict:
        unknown_keys = sorted(
            str(k)
            for k in raw_features.keys()
            if str(k) not in ALLOWLIST_FEATURE_SET and str(k) not in DIAGNOSTIC_NON_FEATURE_KEYS
        )
        if unknown_keys:
            raise FeatureValidationError(
                f"Unknown keys outside explicit causal feature allowlist: {unknown_keys}"
            )

    assembled: dict[str, float | None] = {col: None for col in FULL_FEATURE_ORDER}
    diagnostics: dict[str, Any] = {}
    if sample_paused is not None:
        diagnostics["is_paused"] = bool(sample_paused)

    for key in DIAGNOSTIC_NON_FEATURE_KEYS:
        if key in raw_features:
            diagnostics[key] = raw_features[key]

    # 1. Extract player-level verified aggregates first when raw player snapshots are available.
    player_derived: dict[str, float | None] = {}
    if effective_players is not None:
        player_derived, player_diag = _extract_verified_player_aggregates(effective_players)
        for col, val in player_derived.items():
            if col in assembled:
                assembled[col] = val
        diagnostics.update(player_diag)

    # 2. Overlay explicit allowlisted feature values (failing closed on player/feature conflicts).
    for col in FULL_FEATURE_ORDER:
        if col in raw_features:
            coerced = _coerce_nullable_float(raw_features[col], key=col)
            if col in player_derived:
                derived_val = player_derived[col]
                if derived_val is None and coerced is not None:
                    raise FeatureValidationError(
                        f"Feature conflict for {col!r}: flat feature is {coerced}, "
                        f"but players snapshot did not verify all 6 players (unknown cannot be fabricated)"
                    )
                if derived_val is not None and coerced is not None and abs(derived_val - coerced) > 1e-2:
                    raise FeatureValidationError(
                        f"Feature conflict for {col!r}: players snapshot gives {derived_val}, "
                        f"but flat feature gives {coerced}"
                    )
                if derived_val is not None:
                    assembled[col] = derived_val
            else:
                assembled[col] = coerced

    # 3. Validate elapsed_seconds / observed_seconds causality.
    elapsed = assembled["elapsed_seconds"]
    obs_float = _coerce_nullable_float(effective_obs, key="observed_seconds") if effective_obs is not None else None
    if elapsed is None and obs_float is not None:
        elapsed = obs_float
        assembled["elapsed_seconds"] = elapsed
    if elapsed is None:
        raise FeatureValidationError("Missing required causal timestamp: elapsed_seconds / observed_seconds")
    if obs_float is not None and abs(elapsed - obs_float) > 1e-2:
        raise FeatureValidationError(
            f"Timestamp mismatch between elapsed_seconds ({elapsed}) and observed_seconds ({obs_float})"
        )
    if elapsed < 0.0:
        raise FeatureValidationError(f"elapsed_seconds cannot be negative: {elapsed}")
    if duration_s is not None and elapsed >= float(duration_s):
        raise FeatureValidationError(
            f"Non-causal sample timestamp elapsed_seconds={elapsed} >= match duration_s={duration_s}"
        )

    # 4. Populate symmetric team_a - team_b differences strictly when both sides are known.
    _populate_symmetric_differences(assembled)

    # 5. Enforce domain bounds (non-negative counters, valid alive/dead sums).
    for col in NON_NEGATIVE_FEATURES:
        val = assembled[col]
        if val is not None and val < -1e-9:
            raise FeatureValidationError(f"Non-negative feature {col!r} has negative value {val}")
        if val is not None and val < 0.0:
            assembled[col] = 0.0

    for side in (TEAM_A_KEY, TEAM_B_KEY):
        alive = assembled[f"{side}_alive_count"]
        dead = assembled[f"{side}_dead_count"]
        if alive is not None and not (0.0 <= alive <= 6.0):
            raise FeatureValidationError(f"{side}_alive_count out of [0, 6]: {alive}")
        if dead is not None and not (0.0 <= dead <= 6.0):
            raise FeatureValidationError(f"{side}_dead_count out of [0, 6]: {dead}")
        if alive is not None and dead is not None and abs((alive + dead) - 6.0) > 1e-6:
            raise FeatureValidationError(
                f"{side}_alive_count ({alive}) + {side}_dead_count ({dead}) must equal 6"
            )

    group_avail = summarize_row_group_availability(assembled)
    return AssembledFeatureRow(
        observed_seconds=float(elapsed),
        time_band=time_band_for_seconds(float(elapsed)),
        features=assembled,
        group_availability=group_avail,
        diagnostics=diagnostics,
    )


def _weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    """Compute deterministic weighted median of finite 1D values."""
    if values.size == 0:
        raise FeatureValidationError("Cannot compute median on an all-null column")
    if values.size == 1:
        return float(values[0])
    order = np.argsort(values, kind="mergesort")
    v = values[order]
    w = weights[order]
    total = float(np.sum(w))
    if total <= 0.0:
        return float(np.median(v))
    cum = np.cumsum(w)
    half = 0.5 * total
    idx = int(np.searchsorted(cum, half, side="left"))
    idx = min(max(idx, 0), v.size - 1)
    if idx + 1 < v.size and math.isclose(float(cum[idx]), half, rel_tol=0.0, abs_tol=1e-12):
        return float(0.5 * (v[idx] + v[idx + 1]))
    return float(v[idx])


class FitOnlyPreprocessor:
    """Fit-only numeric preprocessor that never imputes unknown inventory as zero.

    Modes:
    - ``lr_median_indicator_scale``: computes fit-only weighted medians for missing values,
      standardizes imputed numeric columns using fit-only weighted mean/std, and appends
      explicit binary ``<feature>__is_missing`` indicators for every input feature.
    - ``hgb_native_nan_indicator``: preserves ``np.nan`` natively for HistGradientBoosting
      missing-value splits (never replacing unknowns with zero) while appending explicit
      binary ``<feature>__is_missing`` indicators and recording fit-only distribution stats.
    """

    def __init__(self, feature_names: Sequence[str], *, mode: str):
        if mode not in (PREPROCESSOR_MODE_LR, PREPROCESSOR_MODE_HGB):
            raise ValueError(f"Unsupported preprocessor mode: {mode!r}")
        if not feature_names:
            raise ValueError("feature_names must be non-empty")
        self.feature_names: tuple[str, ...] = tuple(str(f) for f in feature_names)
        self.mode: str = str(mode)
        self.output_feature_names_: tuple[str, ...] = self.feature_names + tuple(
            f"{name}__is_missing" for name in self.feature_names
        )
        self.medians_: np.ndarray | None = None
        self.means_: np.ndarray | None = None
        self.stds_: np.ndarray | None = None
        self.fit_missing_rates_: np.ndarray | None = None
        self.fit_non_null_counts_: np.ndarray | None = None
        self.fit_distinct_counts_: np.ndarray | None = None
        self.fit_row_count_: int = 0
        self.is_fitted_: bool = False

    def fit(self, X: np.ndarray, sample_weight: np.ndarray | None = None) -> "FitOnlyPreprocessor":
        arr = np.asarray(X, dtype=np.float64)
        if arr.ndim != 2 or arr.shape[1] != len(self.feature_names):
            raise FeatureValidationError(
                f"Expected 2D feature matrix with {len(self.feature_names)} columns, got shape {arr.shape}"
            )
        if arr.shape[0] == 0:
            raise FeatureValidationError("Cannot fit preprocessor on zero rows")
        if np.isinf(arr).any():
            raise FeatureValidationError("Input matrix contains infinite values")

        if sample_weight is None:
            weights = np.ones(arr.shape[0], dtype=np.float64)
        else:
            weights = np.asarray(sample_weight, dtype=np.float64)
            if weights.shape != (arr.shape[0],) or np.any(~np.isfinite(weights)) or np.any(weights <= 0.0):
                raise FeatureValidationError("sample_weight must be a positive finite 1D array matching X rows")

        n_rows, n_cols = arr.shape
        medians = np.empty(n_cols, dtype=np.float64)
        means = np.empty(n_cols, dtype=np.float64)
        stds = np.ones(n_cols, dtype=np.float64)
        miss_rates = np.empty(n_cols, dtype=np.float64)
        non_null_counts = np.empty(n_cols, dtype=np.int64)
        distinct_counts = np.empty(n_cols, dtype=np.int64)

        all_null_cols: list[str] = []
        for j, col_name in enumerate(self.feature_names):
            col = arr[:, j]
            valid_mask = ~np.isnan(col)
            n_valid = int(np.sum(valid_mask))
            non_null_counts[j] = n_valid
            miss_rates[j] = float((n_rows - n_valid) / n_rows)
            if n_valid == 0:
                all_null_cols.append(col_name)
                medians[j] = np.nan
                means[j] = np.nan
                stds[j] = 1.0
                distinct_counts[j] = 0
                continue

            valid_vals = col[valid_mask]
            valid_w = weights[valid_mask]
            distinct_counts[j] = int(np.unique(valid_vals).size)
            med = _weighted_median(valid_vals, valid_w)
            medians[j] = med

            filled = np.where(valid_mask, col, med)
            w_mean = float(np.average(filled, weights=weights))
            w_var = float(np.average((filled - w_mean) ** 2, weights=weights))
            w_std = math.sqrt(max(w_var, 0.0))
            means[j] = w_mean
            stds[j] = w_std if w_std >= 1e-12 else 1.0

        if all_null_cols:
            raise FeatureValidationError(
                f"Fail-closed: required features are 100% null in fit partition: {all_null_cols}"
            )

        self.medians_ = medians
        self.means_ = means
        self.stds_ = stds
        self.fit_missing_rates_ = miss_rates
        self.fit_non_null_counts_ = non_null_counts
        self.fit_distinct_counts_ = distinct_counts
        self.fit_row_count_ = n_rows
        self.is_fitted_ = True
        return self

    def transform(self, X: np.ndarray) -> np.ndarray:
        if not self.is_fitted_ or self.medians_ is None or self.means_ is None or self.stds_ is None:
            raise ModelAdapterError("FitOnlyPreprocessor must be fitted before transform()")
        arr = np.asarray(X, dtype=np.float64)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        if arr.ndim != 2 or arr.shape[1] != len(self.feature_names):
            raise FeatureValidationError(
                f"Expected {len(self.feature_names)} feature columns, got shape {arr.shape}"
            )
        if np.isinf(arr).any():
            raise FeatureValidationError("Input matrix contains infinite values")

        missing_mask = np.isnan(arr)
        missing_indicators = missing_mask.astype(np.float64)

        if self.mode == PREPROCESSOR_MODE_LR:
            filled = np.where(missing_mask, self.medians_[None, :], arr)
            scaled = (filled - self.means_[None, :]) / self.stds_[None, :]
            return np.hstack([scaled, missing_indicators])

        # HGB preserves np.nan natively (zero-imputation never occurs) + explicit missing flags.
        return np.hstack([arr, missing_indicators])

    def fit_transform(self, X: np.ndarray, sample_weight: np.ndarray | None = None) -> np.ndarray:
        return self.fit(X, sample_weight=sample_weight).transform(X)

    def to_manifest_dict(self) -> dict[str, Any]:
        if not self.is_fitted_:
            return {"mode": self.mode, "is_fitted": False, "feature_names": list(self.feature_names)}
        assert self.medians_ is not None and self.means_ is not None and self.stds_ is not None
        assert self.fit_missing_rates_ is not None and self.fit_non_null_counts_ is not None
        assert self.fit_distinct_counts_ is not None
        per_feature = {}
        for idx, name in enumerate(self.feature_names):
            per_feature[name] = {
                "fit_median": float(self.medians_[idx]),
                "fit_mean": float(self.means_[idx]),
                "fit_std": float(self.stds_[idx]),
                "fit_missing_rate": float(self.fit_missing_rates_[idx]),
                "fit_non_null_count": int(self.fit_non_null_counts_[idx]),
                "fit_distinct_count": int(self.fit_distinct_counts_[idx]),
            }
        return {
            "mode": self.mode,
            "is_fitted": True,
            "fit_row_count": int(self.fit_row_count_),
            "input_feature_count": len(self.feature_names),
            "output_feature_count": len(self.output_feature_names_),
            "output_feature_names": list(self.output_feature_names_),
            "zero_imputation_forbidden": True,
            "per_feature_fit_stats": per_feature,
        }


class SigmoidCalibrator:
    """Monotonic Platt/sigmoid calibrator fitted strictly on the dedicated calibration partition.

    Optimizes weighted binary cross-entropy on logit(p_raw) with tiny L2 stabilization around
    the identity map (slope=1, intercept=0) and slope >= 0 so calibration is well-behaved
    even on small or separable calibration slices without relying on deprecated sklearn CV flags.
    """

    def __init__(self, *, l2_reg: float = 1e-4, clip_eps: float = 1e-6):
        self.l2_reg = float(l2_reg)
        self.clip_eps = float(clip_eps)
        self.slope_: float = 1.0
        self.intercept_: float = 0.0
        self.fit_row_count_: int = 0
        self.fit_weight_sum_: float = 0.0
        self.converged_: bool = False
        self.is_fitted_: bool = False

    def _to_logit(self, raw_probs: np.ndarray) -> np.ndarray:
        clipped = np.clip(np.asarray(raw_probs, dtype=np.float64), self.clip_eps, 1.0 - self.clip_eps)
        return np.log(clipped / (1.0 - clipped))

    def fit(
        self,
        raw_probs: np.ndarray,
        y_true: np.ndarray,
        sample_weight: np.ndarray | None = None,
    ) -> "SigmoidCalibrator":
        probs = np.asarray(raw_probs, dtype=np.float64)
        y = np.asarray(y_true, dtype=np.float64)
        if probs.ndim != 1 or y.ndim != 1 or probs.shape[0] != y.shape[0]:
            raise ValueError("raw_probs and y_true must be matching 1D arrays")
        if probs.shape[0] == 0:
            raise ValueError("Cannot fit SigmoidCalibrator on empty calibration partition")
        if not np.all(np.isin(y, (0.0, 1.0))):
            raise ValueError("y_true must be binary {0, 1}")
        if np.unique(y).size < 2:
            raise ValueError("Calibration partition must contain both classes (0 and 1)")

        if sample_weight is None:
            w = np.ones(probs.shape[0], dtype=np.float64)
        else:
            w = np.asarray(sample_weight, dtype=np.float64)
            if w.shape != probs.shape or np.any(~np.isfinite(w)) or np.any(w <= 0.0):
                raise ValueError("sample_weight must be positive finite weights matching calibration rows")

        z = self._to_logit(probs)
        w_sum = float(np.sum(w))
        l2 = self.l2_reg

        def objective(params: np.ndarray) -> tuple[float, np.ndarray]:
            slope = float(params[0])
            intercept = float(params[1])
            u = slope * z + intercept
            bce = np.logaddexp(0.0, u) - y * u
            loss = float(np.dot(w, bce) / w_sum) + 0.5 * l2 * ((slope - 1.0) ** 2 + intercept ** 2)
            p = expit(u)
            resid = (w * (p - y)) / w_sum
            grad_slope = float(np.dot(resid, z) + l2 * (slope - 1.0))
            grad_intercept = float(np.sum(resid) + l2 * intercept)
            return loss, np.array([grad_slope, grad_intercept], dtype=np.float64)

        result = minimize(
            objective,
            x0=np.array([1.0, 0.0], dtype=np.float64),
            method="L-BFGS-B",
            jac=True,
            bounds=[(0.0, 20.0), (-20.0, 20.0)],
        )
        self.slope_ = float(result.x[0])
        self.intercept_ = float(result.x[1])
        self.fit_row_count_ = int(probs.shape[0])
        self.fit_weight_sum_ = w_sum
        self.converged_ = bool(result.success)
        self.is_fitted_ = True
        return self

    def predict_proba(self, raw_probs: np.ndarray) -> np.ndarray:
        if not self.is_fitted_:
            raise ModelAdapterError("SigmoidCalibrator must be fitted before predict_proba()")
        z = self._to_logit(raw_probs)
        calibrated = expit(self.slope_ * z + self.intercept_)
        return np.clip(np.asarray(calibrated, dtype=np.float64), self.clip_eps, 1.0 - self.clip_eps)

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "method": "sigmoid_platt_logit_l2",
            "is_fitted": self.is_fitted_,
            "slope": float(self.slope_),
            "intercept": float(self.intercept_),
            "l2_reg": float(self.l2_reg),
            "clip_eps": float(self.clip_eps),
            "fit_row_count": int(self.fit_row_count_),
            "fit_weight_sum": float(self.fit_weight_sum_),
            "converged": bool(self.converged_),
        }


@dataclass(frozen=True)
class CoveragePolicy:
    """Trained timing and feature-group coverage bounds enforced by the serving adapter."""

    min_observed_seconds: float
    max_trained_observed_seconds: float
    p99_trained_observed_seconds: float
    trained_time_band_matches: dict[str, int]
    required_groups: tuple[str, ...] = REQUIRED_FEATURE_GROUPS
    allow_time_extrapolation_with_warning: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "min_observed_seconds": float(self.min_observed_seconds),
            "max_trained_observed_seconds": float(self.max_trained_observed_seconds),
            "p99_trained_observed_seconds": float(self.p99_trained_observed_seconds),
            "trained_time_band_matches": {str(k): int(v) for k, v in self.trained_time_band_matches.items()},
            "required_groups": list(self.required_groups),
            "allow_time_extrapolation_with_warning": bool(self.allow_time_extrapolation_with_warning),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "CoveragePolicy":
        return cls(
            min_observed_seconds=float(raw["min_observed_seconds"]),
            max_trained_observed_seconds=float(raw["max_trained_observed_seconds"]),
            p99_trained_observed_seconds=float(raw["p99_trained_observed_seconds"]),
            trained_time_band_matches={str(k): int(v) for k, v in dict(raw["trained_time_band_matches"]).items()},
            required_groups=tuple(str(g) for g in raw.get("required_groups", REQUIRED_FEATURE_GROUPS)),
            allow_time_extrapolation_with_warning=bool(raw.get("allow_time_extrapolation_with_warning", True)),
        )


@dataclass(frozen=True)
class PredictionResult:
    """Continuous calibrated live probability estimate (never a legacy checkpoint class call)."""

    available: bool
    model_version: str
    release_status: str
    model_family: str
    candidate_id: str
    observed_seconds: float | None
    time_band: str | None
    prob_team_a: float | None
    prob_team_b: float | None
    prob_team_a_uncalibrated: float | None
    coached_team: str
    coached_team_name: str
    opponent_team: str
    opponent_team_name: str
    prob_coached_team: float | None
    prob_opponent_team: float | None
    coverage_status: str
    time_coverage_status: str
    gate_reasons: tuple[str, ...]
    group_availability: dict[str, dict[str, Any]]
    diagnostics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "model_version": self.model_version,
            "release_status": self.release_status,
            "model_family": self.model_family,
            "candidate_id": self.candidate_id,
            "observed_seconds": self.observed_seconds,
            "time_band": self.time_band,
            "prob_team_a": self.prob_team_a,
            "prob_team_b": self.prob_team_b,
            "prob_team_a_uncalibrated": self.prob_team_a_uncalibrated,
            "team_a_name": TEAM_DISPLAY_NAMES[TEAM_A_KEY],
            "team_b_name": TEAM_DISPLAY_NAMES[TEAM_B_KEY],
            "coached_team": self.coached_team,
            "coached_team_name": self.coached_team_name,
            "opponent_team": self.opponent_team,
            "opponent_team_name": self.opponent_team_name,
            "prob_coached_team": self.prob_coached_team,
            "prob_opponent_team": self.prob_opponent_team,
            "coverage_status": self.coverage_status,
            "time_coverage_status": self.time_coverage_status,
            "gate_reasons": list(self.gate_reasons),
            "group_availability": self.group_availability,
            "diagnostics": self.diagnostics,
        }


def extract_positive_class_proba(estimator: Any, X_transformed: np.ndarray) -> np.ndarray:
    """Safely extract class-1 probabilities from a fitted sklearn binary classifier."""
    probs = np.asarray(estimator.predict_proba(X_transformed), dtype=np.float64)
    if probs.ndim != 2 or probs.shape[1] != 2:
        raise ModelAdapterError(f"Expected binary predict_proba output shape (N, 2), got {probs.shape}")
    classes = list(getattr(estimator, "classes_", [0, 1]))
    if 1 not in classes:
        raise ModelAdapterError(f"Binary classifier classes_ does not include class 1: {classes!r}")
    pos_idx = classes.index(1)
    return probs[:, pos_idx]


class LiveV2ModelAdapter:
    """Serving adapter for a versioned Live v2 joblib bundle with strict validation and coverage gates."""

    def __init__(self, bundle: Mapping[str, Any], *, bundle_path: Path | None = None):
        required_keys = (
            "schema_version",
            "model_version",
            "release_status",
            "model_family",
            "candidate_id",
            "feature_order",
            "preprocessor",
            "estimator",
            "calibrator",
            "coverage_policy",
        )
        missing = [k for k in required_keys if k not in bundle]
        if missing:
            raise BundleIntegrityError(f"Model bundle is missing required keys: {missing}")
        if bundle["schema_version"] != MODEL_SCHEMA_VERSION:
            raise BundleIntegrityError(
                f"Unsupported model bundle schema_version: {bundle['schema_version']!r} "
                f"(expected {MODEL_SCHEMA_VERSION!r})"
            )

        feature_order = tuple(str(col) for col in bundle["feature_order"])
        if not feature_order:
            raise BundleIntegrityError("Model bundle has empty feature_order")
        forbidden = [col for col in feature_order if is_forbidden_feature_key(col)]
        if forbidden:
            raise BundleIntegrityError(f"Model bundle contains forbidden features: {forbidden}")
        unknown = [col for col in feature_order if col not in ALLOWLIST_FEATURE_SET]
        if unknown:
            raise BundleIntegrityError(f"Model bundle contains features outside allowlist: {unknown}")

        preprocessor = bundle["preprocessor"]
        calibrator = bundle["calibrator"]
        if not isinstance(preprocessor, FitOnlyPreprocessor) or not preprocessor.is_fitted_:
            raise BundleIntegrityError("Model bundle contains an unfitted or invalid FitOnlyPreprocessor")
        if preprocessor.feature_names != feature_order:
            raise BundleIntegrityError("Preprocessor feature_names do not match bundle feature_order")
        if not isinstance(calibrator, SigmoidCalibrator) or not calibrator.is_fitted_:
            raise BundleIntegrityError("Model bundle contains an unfitted or invalid SigmoidCalibrator")

        raw_policy = bundle["coverage_policy"]
        coverage_policy = (
            raw_policy if isinstance(raw_policy, CoveragePolicy) else CoveragePolicy.from_dict(raw_policy)
        )

        self.schema_version: str = str(bundle["schema_version"])
        self.model_version: str = str(bundle["model_version"])
        self.release_status: str = str(bundle["release_status"])
        self.model_family: str = str(bundle["model_family"])
        self.candidate_id: str = str(bundle["candidate_id"])
        self.hyperparameters: dict[str, Any] = dict(bundle.get("hyperparameters") or {})
        self.feature_order: tuple[str, ...] = feature_order
        self.active_groups: tuple[str, ...] = tuple(
            str(g) for g in bundle.get("active_groups", coverage_policy.required_groups)
        )
        self.preprocessor: FitOnlyPreprocessor = preprocessor
        self.estimator: Any = bundle["estimator"]
        self.calibrator: SigmoidCalibrator = calibrator
        self.coverage_policy: CoveragePolicy = coverage_policy
        self.protocol_hash: str | None = bundle.get("protocol_hash")
        self.bundle_path: Path | None = bundle_path

    @classmethod
    def load(
        cls,
        bundle_path: Path | str,
        *,
        manifest_path: Path | str | None = None,
        verify_manifest: bool = True,
    ) -> "LiveV2ModelAdapter":
        """Load a versioned Live v2 bundle and verify integrity against its manifest when present."""
        b_path = Path(bundle_path)
        if not b_path.exists():
            raise BundleIntegrityError(f"Model bundle not found: {b_path}")

        m_path = (
            Path(manifest_path)
            if manifest_path is not None
            else (b_path.parent / "model_manifest.json" if verify_manifest else None)
        )
        manifest: dict[str, Any] | None = None
        if m_path is not None and m_path.exists():
            try:
                manifest = json.loads(m_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise BundleIntegrityError(f"Failed to read model manifest {m_path}: {exc}") from exc
            if verify_manifest:
                expected_sha = manifest.get("bundle_sha256")
                actual_sha = file_sha256(b_path)
                if not expected_sha or expected_sha != actual_sha:
                    raise BundleIntegrityError(
                        f"Bundle SHA-256 mismatch for {b_path}: expected {expected_sha!r}, got {actual_sha!r}"
                    )

        bundle = joblib.load(b_path)
        if not isinstance(bundle, Mapping):
            raise BundleIntegrityError(f"Unexpected bundle payload type: {type(bundle).__name__}")
        adapter = cls(bundle, bundle_path=b_path)

        if manifest is not None and verify_manifest:
            if manifest.get("model_version") != adapter.model_version:
                raise BundleIntegrityError("Manifest model_version does not match bundle")
            if list(manifest.get("feature_order") or []) != list(adapter.feature_order):
                raise BundleIntegrityError("Manifest feature_order does not match bundle")
            if manifest.get("protocol_hash") is not None and manifest.get("protocol_hash") != adapter.protocol_hash:
                raise BundleIntegrityError("Manifest protocol_hash does not match bundle")
            if manifest.get("release_status"):
                adapter.release_status = str(manifest["release_status"])
        return adapter

    def predict_proba_matrix(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(calibrated_prob_team_a, uncalibrated_prob_team_a)`` for a validated 2D matrix."""
        transformed = self.preprocessor.transform(X)
        raw = extract_positive_class_proba(self.estimator, transformed)
        calibrated = self.calibrator.predict_proba(raw)
        return calibrated, raw

    def predict(
        self,
        sample_or_features: Mapping[str, Any],
        *,
        coached_team: Any = TEAM_A_KEY,
        is_stale: bool = False,
        allow_partial_optional_groups: bool = False,
        allow_time_extrapolation: bool | None = None,
        strict_schema: bool = True,
    ) -> PredictionResult:
        """Validate causal features, apply availability/time gates, and return calibrated probabilities."""
        coached_side = normalize_team_side(coached_team)
        opponent_side = TEAM_B_KEY if coached_side == TEAM_A_KEY else TEAM_A_KEY

        assembled = assemble_causal_features(sample_or_features, strict=strict_schema)
        obs = assembled.observed_seconds
        band = assembled.time_band
        reasons: list[str] = []

        # 1. Staleness gate.
        if is_stale:
            reasons.append("Telemetry marked stale; suppressing live prediction")
            return self._blocked_result(
                assembled=assembled,
                coached_side=coached_side,
                opponent_side=opponent_side,
                coverage_status="blocked_stale",
                time_coverage_status="blocked_stale",
                reasons=reasons,
            )

        # 2. Mandatory core features gate (elapsed_seconds + team souls/KDA/rank souls).
        missing_core = [
            col
            for col in MANDATORY_CORE_FEATURES
            if col in self.feature_order and assembled.features.get(col) is None
        ]
        if missing_core:
            reasons.append(f"Missing mandatory core features: {missing_core}")
            return self._blocked_result(
                assembled=assembled,
                coached_side=coached_side,
                opponent_side=opponent_side,
                coverage_status="blocked_missing_core",
                time_coverage_status="unassessed",
                reasons=reasons,
            )

        # 3. Time-coverage gate (continuous >20m supported; warns or blocks only beyond trained bounds).
        band_matches = int(self.coverage_policy.trained_time_band_matches.get(band, 0))
        extrap_allowed = (
            self.coverage_policy.allow_time_extrapolation_with_warning
            if allow_time_extrapolation is None
            else bool(allow_time_extrapolation)
        )
        time_status = "covered"
        if obs < self.coverage_policy.min_observed_seconds:
            reasons.append(
                f"observed_seconds ({obs:.1f}s) below trained minimum ({self.coverage_policy.min_observed_seconds:.1f}s)"
            )
            return self._blocked_result(
                assembled=assembled,
                coached_side=coached_side,
                opponent_side=opponent_side,
                coverage_status="blocked_time_coverage",
                time_coverage_status="below_trained_min",
                reasons=reasons,
            )
        if band_matches <= 0:
            time_status = "untrained_time_band"
            reasons.append(f"Time band {band!r} had 0 trained matches in this bundle")
            if not extrap_allowed:
                return self._blocked_result(
                    assembled=assembled,
                    coached_side=coached_side,
                    opponent_side=opponent_side,
                    coverage_status="blocked_time_coverage",
                    time_coverage_status=time_status,
                    reasons=reasons,
                )
        elif obs > self.coverage_policy.max_trained_observed_seconds:
            time_status = "extrapolated_beyond_trained_max"
            reasons.append(
                f"observed_seconds ({obs:.1f}s) exceeds max trained timestamp "
                f"({self.coverage_policy.max_trained_observed_seconds:.1f}s)"
            )
            if not extrap_allowed:
                return self._blocked_result(
                    assembled=assembled,
                    coached_side=coached_side,
                    opponent_side=opponent_side,
                    coverage_status="blocked_time_coverage",
                    time_coverage_status=time_status,
                    reasons=reasons,
                )

        # 4. Verified group availability gate (death_respawn & inventory_unspent).
        unavailable_groups = [
            group_name
            for group_name in self.active_groups
            if group_name in assembled.group_availability
            and not assembled.group_availability[group_name]["available"]
        ]
        if unavailable_groups:
            reasons.append(f"Incomplete verified feature groups: {unavailable_groups}")
            if not allow_partial_optional_groups:
                return self._blocked_result(
                    assembled=assembled,
                    coached_side=coached_side,
                    opponent_side=opponent_side,
                    coverage_status="blocked_missing_verified_groups",
                    time_coverage_status=time_status,
                    reasons=reasons,
                )
            coverage_status = "degraded_partial_groups"
        elif time_status != "covered":
            coverage_status = "extrapolated_time"
        else:
            coverage_status = "full"

        vec = assembled.to_vector(self.feature_order).reshape(1, -1)
        cal_arr, raw_arr = self.predict_proba_matrix(vec)
        prob_a = float(cal_arr[0])
        prob_b = float(1.0 - prob_a)
        raw_a = float(raw_arr[0])

        prob_coached = prob_a if coached_side == TEAM_A_KEY else prob_b
        prob_opponent = prob_b if coached_side == TEAM_A_KEY else prob_a

        return PredictionResult(
            available=True,
            model_version=self.model_version,
            release_status=self.release_status,
            model_family=self.model_family,
            candidate_id=self.candidate_id,
            observed_seconds=obs,
            time_band=band,
            prob_team_a=prob_a,
            prob_team_b=prob_b,
            prob_team_a_uncalibrated=raw_a,
            coached_team=coached_side,
            coached_team_name=TEAM_DISPLAY_NAMES[coached_side],
            opponent_team=opponent_side,
            opponent_team_name=TEAM_DISPLAY_NAMES[opponent_side],
            prob_coached_team=prob_coached,
            prob_opponent_team=prob_opponent,
            coverage_status=coverage_status,
            time_coverage_status=time_status,
            gate_reasons=tuple(reasons),
            group_availability=assembled.group_availability,
            diagnostics=assembled.diagnostics,
        )

    def _blocked_result(
        self,
        *,
        assembled: AssembledFeatureRow,
        coached_side: str,
        opponent_side: str,
        coverage_status: str,
        time_coverage_status: str,
        reasons: Sequence[str],
    ) -> PredictionResult:
        return PredictionResult(
            available=False,
            model_version=self.model_version,
            release_status=self.release_status,
            model_family=self.model_family,
            candidate_id=self.candidate_id,
            observed_seconds=assembled.observed_seconds,
            time_band=assembled.time_band,
            prob_team_a=None,
            prob_team_b=None,
            prob_team_a_uncalibrated=None,
            coached_team=coached_side,
            coached_team_name=TEAM_DISPLAY_NAMES[coached_side],
            opponent_team=opponent_side,
            opponent_team_name=TEAM_DISPLAY_NAMES[opponent_side],
            prob_coached_team=None,
            prob_opponent_team=None,
            coverage_status=coverage_status,
            time_coverage_status=time_coverage_status,
            gate_reasons=tuple(reasons),
            group_availability=assembled.group_availability,
            diagnostics=assembled.diagnostics,
        )


__all__ = [
    "ALLOWLIST_FEATURE_SET",
    "AssembledFeatureRow",
    "BundleIntegrityError",
    "CORE_STAT_FIELDS",
    "CoverageGateError",
    "CoveragePolicy",
    "DIAGNOSTIC_NON_FEATURE_KEYS",
    "FEATURE_GROUPS",
    "FORBIDDEN_FEATURE_KEYS",
    "FORBIDDEN_FEATURE_PATTERNS",
    "FULL_FEATURE_ORDER",
    "FitOnlyPreprocessor",
    "INVENTORY_TIERS",
    "LIVE_TEAM_SIDES",
    "LiveV2ModelAdapter",
    "MANDATORY_CORE_FEATURES",
    "METADATA_TEAM_SIDES",
    "MODEL_SCHEMA_VERSION",
    "ModelAdapterError",
    "NON_NEGATIVE_FEATURES",
    "PREPROCESSOR_MODE_HGB",
    "PREPROCESSOR_MODE_LR",
    "PredictionResult",
    "REQUIRED_FEATURE_GROUPS",
    "SigmoidCalibrator",
    "TEAM_ALIASES",
    "TEAM_A_KEY",
    "TEAM_B_KEY",
    "TEAM_DISPLAY_NAMES",
    "TIME_BANDS",
    "TIME_BAND_NAMES",
    "FeatureValidationError",
    "assemble_causal_features",
    "canonical_json_sha256",
    "extract_positive_class_proba",
    "feature_schema_descriptor",
    "file_sha256",
    "is_forbidden_feature_key",
    "json_safe",
    "normalize_team_side",
    "summarize_row_group_availability",
    "time_band_for_seconds",
    "validate_no_forbidden_keys",
]
