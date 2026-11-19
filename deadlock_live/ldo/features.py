"""Feature definitions and causal frame assembler for the LDO-v1 feature ladder.

Imports constants from ``deadlock_live.v2.model`` without modifying any frozen
v2 source file. Keeps item/currency features out of Steps 1..5 so the paired
death/objective comparisons are strictly controlled.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from deadlock_live.ldo.objectives import OBJECTIVE_FEATURE_NAMES, compute_objective_state_asof
from deadlock_live.v2.model import (
    FEATURE_GROUPS,
    FULL_FEATURE_ORDER,
    normalize_team_side,
    validate_no_forbidden_keys,
)

LONG_DEATH_PRIMARY_THRESHOLD_S: float = 45.0
LONG_DEATH_SENSITIVITY_THRESHOLD_S: float = 60.0

LONG_DEATH_FEATURE_NAMES: tuple[str, ...] = (
    "team_a_long_dead_45s_count",
    "team_b_long_dead_45s_count",
    "long_dead_45s_diff",
    "team_a_long_dead_60s_count",
    "team_b_long_dead_60s_count",
    "long_dead_60s_diff",
    "team_a_max_respawn_s",
    "team_b_max_respawn_s",
    "max_respawn_s_diff",
)

INTERACTION_FEATURE_NAMES: tuple[str, ...] = (
    # Respawn burden x own base exposure
    "team_a_respawn_total_x_base_exposed",
    "team_b_respawn_total_x_base_exposed",
    "respawn_total_x_base_exposed_diff",
    # Respawn burden x walkers lost
    "team_a_respawn_total_x_walkers_lost",
    "team_b_respawn_total_x_walkers_lost",
    "respawn_total_x_walkers_lost_diff",
    # Respawn burden x open lanes
    "team_a_respawn_total_x_open_lanes",
    "team_b_respawn_total_x_open_lanes",
    "respawn_total_x_open_lanes_diff",
    # Long-death (>=45s) count x own base exposure
    "team_a_long45_x_base_exposed",
    "team_b_long45_x_base_exposed",
    "long45_x_base_exposed_diff",
    # Opponent availability control: own respawn burden x opponent alive count
    "team_a_respawn_x_opp_alive",
    "team_b_respawn_x_opp_alive",
    "respawn_x_opp_alive_diff",
    # Late-game (elapsed >= 1800s) indicator x interaction control
    "team_a_late30_x_respawn_x_base_exposed",
    "team_b_late30_x_respawn_x_base_exposed",
    "late30_x_respawn_x_base_exposed_diff",
)

BASE_FEATURES: tuple[str, ...] = FEATURE_GROUPS["time"] + FEATURE_GROUPS["economy_kda_core"]
DEATH_FEATURES: tuple[str, ...] = FEATURE_GROUPS["death_respawn"] + LONG_DEATH_FEATURE_NAMES

LADDER_SPECS: dict[str, tuple[str, ...]] = {
    "step1_base": BASE_FEATURES,
    "step2_death": BASE_FEATURES + DEATH_FEATURES,
    "step3_objectives": BASE_FEATURES + OBJECTIVE_FEATURE_NAMES,
    "step4_additive": BASE_FEATURES + DEATH_FEATURES + OBJECTIVE_FEATURE_NAMES,
    "step5_interactions": BASE_FEATURES + DEATH_FEATURES + OBJECTIVE_FEATURE_NAMES + INTERACTION_FEATURE_NAMES,
    "v2_full_80": FULL_FEATURE_ORDER,
}


def compute_long_death_features(players: Sequence[Mapping[str, Any]]) -> dict[str, float | None]:
    """Extract >=45s, >=60s, and max remaining respawn features from verified player life states."""
    by_side: dict[str, list[float]] = {"team_a": [], "team_b": []}
    for pl in players:
        side = normalize_team_side(pl.get("side") or pl.get("team"))
        life = pl.get("life") if isinstance(pl.get("life"), Mapping) else {}
        avail = life.get("availability")
        if avail != "verified":
            return {k: None for k in LONG_DEATH_FEATURE_NAMES}
        alive = life.get("alive")
        rem = life.get("respawn_remaining_s")
        if alive is False:
            if rem is None:
                return {k: None for k in LONG_DEATH_FEATURE_NAMES}
            by_side[side].append(max(0.0, float(rem)))
        elif alive is True:
            by_side[side].append(0.0)
        else:
            return {k: None for k in LONG_DEATH_FEATURE_NAMES}

    if len(by_side["team_a"]) != 6 or len(by_side["team_b"]) != 6:
        return {k: None for k in LONG_DEATH_FEATURE_NAMES}

    out: dict[str, float | None] = {}
    for side in ("team_a", "team_b"):
        rems = by_side[side]
        out[f"{side}_long_dead_45s_count"] = float(sum(1 for r in rems if r >= LONG_DEATH_PRIMARY_THRESHOLD_S))
        out[f"{side}_long_dead_60s_count"] = float(sum(1 for r in rems if r >= LONG_DEATH_SENSITIVITY_THRESHOLD_S))
        out[f"{side}_max_respawn_s"] = float(max(rems)) if rems else 0.0
    out["long_dead_45s_diff"] = out["team_a_long_dead_45s_count"] - out["team_b_long_dead_45s_count"]
    out["long_dead_60s_diff"] = out["team_a_long_dead_60s_count"] - out["team_b_long_dead_60s_count"]
    out["max_respawn_s_diff"] = out["team_a_max_respawn_s"] - out["team_b_max_respawn_s"]
    return out


def compute_interaction_features(row: Mapping[str, float | None]) -> dict[str, float | None]:
    """Compute declared respawn x defensive-objective interaction terms (None if inputs missing)."""
    req = (
        "elapsed_seconds",
        "team_a_respawn_total_s",
        "team_b_respawn_total_s",
        "team_a_long_dead_45s_count",
        "team_b_long_dead_45s_count",
        "team_a_alive_count",
        "team_b_alive_count",
        "team_a_base_exposed",
        "team_b_base_exposed",
        "team_a_walkers_lost",
        "team_b_walkers_lost",
        "team_a_open_lanes_count",
        "team_b_open_lanes_count",
    )
    if any(row.get(k) is None for k in req):
        return {k: None for k in INTERACTION_FEATURE_NAMES}

    late30 = 1.0 if float(row["elapsed_seconds"]) >= 1800.0 else 0.0
    ta_resp = float(row["team_a_respawn_total_s"])
    tb_resp = float(row["team_b_respawn_total_s"])
    ta_l45 = float(row["team_a_long_dead_45s_count"])
    tb_l45 = float(row["team_b_long_dead_45s_count"])
    ta_alive = float(row["team_a_alive_count"])
    tb_alive = float(row["team_b_alive_count"])
    ta_exp = float(row["team_a_base_exposed"])
    tb_exp = float(row["team_b_base_exposed"])
    ta_walk = float(row["team_a_walkers_lost"])
    tb_walk = float(row["team_b_walkers_lost"])
    ta_open = float(row["team_a_open_lanes_count"])
    tb_open = float(row["team_b_open_lanes_count"])

    out: dict[str, float | None] = {
        "team_a_respawn_total_x_base_exposed": ta_resp * ta_exp,
        "team_b_respawn_total_x_base_exposed": tb_resp * tb_exp,
        "respawn_total_x_base_exposed_diff": (ta_resp * ta_exp) - (tb_resp * tb_exp),
        "team_a_respawn_total_x_walkers_lost": ta_resp * ta_walk,
        "team_b_respawn_total_x_walkers_lost": tb_resp * tb_walk,
        "respawn_total_x_walkers_lost_diff": (ta_resp * ta_walk) - (tb_resp * tb_walk),
        "team_a_respawn_total_x_open_lanes": ta_resp * ta_open,
        "team_b_respawn_total_x_open_lanes": tb_resp * tb_open,
        "respawn_total_x_open_lanes_diff": (ta_resp * ta_open) - (tb_resp * tb_open),
        "team_a_long45_x_base_exposed": ta_l45 * ta_exp,
        "team_b_long45_x_base_exposed": tb_l45 * tb_exp,
        "long45_x_base_exposed_diff": (ta_l45 * ta_exp) - (tb_l45 * tb_exp),
        "team_a_respawn_x_opp_alive": ta_resp * tb_alive,
        "team_b_respawn_x_opp_alive": tb_resp * ta_alive,
        "respawn_x_opp_alive_diff": (ta_resp * tb_alive) - (tb_resp * ta_alive),
        "team_a_late30_x_respawn_x_base_exposed": late30 * ta_resp * ta_exp,
        "team_b_late30_x_respawn_x_base_exposed": late30 * tb_resp * tb_exp,
        "late30_x_respawn_x_base_exposed_diff": late30 * ((ta_resp * ta_exp) - (tb_resp * tb_exp)),
    }
    return out


def assemble_ldo_sample_features(
    sample: Mapping[str, Any],
    objective_events: list[dict[str, Any]] | None,
) -> dict[str, float | None]:
    """Combine existing causal sample features with causal as-of objective & interaction features."""
    base_feats = dict(sample.get("features") or {})
    validate_no_forbidden_keys(base_feats, context="ldo_base_features")

    obs_s = float(sample["observed_seconds"])
    players = sample.get("players") or []
    long_death = compute_long_death_features(players)
    obj_feats = compute_objective_state_asof(objective_events, obs_s)

    combined: dict[str, float | None] = {}
    combined.update(base_feats)
    combined.update(long_death)
    combined.update(obj_feats)
    combined.update(compute_interaction_features(combined))
    validate_no_forbidden_keys(combined, context="ldo_combined_features")
    return combined
