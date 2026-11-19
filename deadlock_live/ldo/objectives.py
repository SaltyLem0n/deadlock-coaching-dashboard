"""Causal as-of objective state extractor for LDO-v1.

Strictly enforces:
  - Team0 = team_a (Hidden King), Team1 = team_b (The Archmother)
  - Event ``team`` is the OWNER that LOST the structure
  - Only events with ``0 < destroyed_time_s <= t`` enter features at time ``t``
  - ``destroyed_time_s <= 0`` placeholders are excluded
  - Missing objective history returns ``None`` (never 0)
  - No final masks, final damage, or future events enter features
"""

from __future__ import annotations

import re
from typing import Any, Mapping

from deadlock_live.ldo.objective_pilot import classify_objective_kind, team_to_side

# Empirically verified active lanes on current Deadlock map (Lanes 1, 3, 4; Lane 2 is unused)
ACTIVE_LANES: tuple[str, ...] = ("1", "3", "4")
_LANE_RE = re.compile(r"Lane(\d+)$")

OBJECTIVE_FEATURE_NAMES: tuple[str, ...] = (
    # Per-type losses + symmetric differences (team_a - team_b; positive = team_a lost more)
    "team_a_guardians_lost",
    "team_b_guardians_lost",
    "guardians_lost_diff",
    "team_a_walkers_lost",
    "team_b_walkers_lost",
    "walkers_lost_diff",
    "team_a_base_guardians_lost",
    "team_b_base_guardians_lost",
    "base_guardians_lost_diff",
    "team_a_shrines_lost",
    "team_b_shrines_lost",
    "shrines_lost_diff",
    "team_a_patron_stage1_lost",
    "team_b_patron_stage1_lost",
    "patron_stage1_lost_diff",
    # Absolute own-base exposure & lane defense (verified distinct structures)
    "team_a_open_lanes_count",
    "team_b_open_lanes_count",
    "open_lanes_diff",
    "team_a_lanes_breached_count",
    "team_b_lanes_breached_count",
    "lanes_breached_diff",
    "team_a_base_exposed",
    "team_b_base_exposed",
    "base_exposed_diff",
    "team_a_shrines_both_lost",
    "team_b_shrines_both_lost",
)


def parse_objective_events(metadata: Mapping[str, Any] | None) -> list[dict[str, Any]] | None:
    """Parse positive-time objective destruction events from match metadata.

    Returns ``None`` if objective history is missing (not an empty list).
    """
    if not isinstance(metadata, Mapping):
        return None
    raw_objs = metadata.get("objectives")
    if raw_objs is None or not isinstance(raw_objs, list):
        return None
    events: list[dict[str, Any]] = []
    for o in raw_objs:
        if not isinstance(o, Mapping):
            continue
        t_raw = o.get("destroyed_time_s")
        if t_raw is None:
            continue
        t_s = float(t_raw)
        if t_s <= 0.0:
            # Zero-time placeholder (structure not destroyed at that timestamp)
            continue
        side = team_to_side(o.get("team"))
        raw_name = o.get("team_objective")
        kind = classify_objective_kind(raw_name)
        if side is None or kind is None:
            continue
        m = _LANE_RE.search(raw_name) if isinstance(raw_name, str) else None
        lane = m.group(1) if m else None
        events.append({
            "side": side,
            "kind": kind,
            "lane": lane,
            "destroyed_time_s": t_s,
            "raw_name": raw_name,
        })
    events.sort(key=lambda e: e["destroyed_time_s"])
    return events


def compute_objective_state_asof(
    events: list[dict[str, Any]] | None,
    observed_seconds: float,
) -> dict[str, float | None]:
    """Compute causal as-of objective features for ``0 < destroyed_time_s <= observed_seconds``."""
    if events is None:
        return {k: None for k in OBJECTIVE_FEATURE_NAMES}

    t = float(observed_seconds)
    counts: dict[str, dict[str, int]] = {
        "team_a": {"guardian": 0, "walker": 0, "base_guardian_group": 0, "shrine": 0, "patron_stage1": 0},
        "team_b": {"guardian": 0, "walker": 0, "base_guardian_group": 0, "shrine": 0, "patron_stage1": 0},
    }
    lane_flags: dict[str, dict[str, set[str]]] = {
        "team_a": {"guardian": set(), "walker": set(), "base_guardian_group": set()},
        "team_b": {"guardian": set(), "walker": set(), "base_guardian_group": set()},
    }

    for ev in events:
        if ev["destroyed_time_s"] > t:
            break
        side = ev["side"]
        kind = ev["kind"]
        if kind in counts[side]:
            counts[side][kind] += 1
        lane = ev.get("lane")
        if lane in ACTIVE_LANES and kind in lane_flags[side]:
            lane_flags[side][kind].add(lane)

    out: dict[str, float | None] = {}
    for side in ("team_a", "team_b"):
        c = counts[side]
        lf = lane_flags[side]
        out[f"{side}_guardians_lost"] = float(c["guardian"])
        out[f"{side}_walkers_lost"] = float(c["walker"])
        out[f"{side}_base_guardians_lost"] = float(c["base_guardian_group"])
        out[f"{side}_shrines_lost"] = float(c["shrine"])
        out[f"{side}_patron_stage1_lost"] = float(c["patron_stage1"])
        open_lanes = sum(1 for ln in ACTIVE_LANES if (ln in lf["guardian"] and ln in lf["walker"]))
        breached = len(lf["base_guardian_group"])
        base_exp = 1.0 if (c["base_guardian_group"] >= 1 or c["shrine"] >= 1 or c["patron_stage1"] >= 1) else 0.0
        shrines_both = 1.0 if c["shrine"] >= 2 else 0.0
        out[f"{side}_open_lanes_count"] = float(open_lanes)
        out[f"{side}_lanes_breached_count"] = float(breached)
        out[f"{side}_base_exposed"] = base_exp
        out[f"{side}_shrines_both_lost"] = shrines_both

    out["guardians_lost_diff"] = out["team_a_guardians_lost"] - out["team_b_guardians_lost"]
    out["walkers_lost_diff"] = out["team_a_walkers_lost"] - out["team_b_walkers_lost"]
    out["base_guardians_lost_diff"] = out["team_a_base_guardians_lost"] - out["team_b_base_guardians_lost"]
    out["shrines_lost_diff"] = out["team_a_shrines_lost"] - out["team_b_shrines_lost"]
    out["patron_stage1_lost_diff"] = out["team_a_patron_stage1_lost"] - out["team_b_patron_stage1_lost"]
    out["open_lanes_diff"] = out["team_a_open_lanes_count"] - out["team_b_open_lanes_count"]
    out["lanes_breached_diff"] = out["team_a_lanes_breached_count"] - out["team_b_lanes_breached_count"]
    out["base_exposed_diff"] = out["team_a_base_exposed"] - out["team_b_base_exposed"]
    return out
