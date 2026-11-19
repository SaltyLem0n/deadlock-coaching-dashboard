"""Offline timing & respawn audit for the late-game death x objective experiment.

Reads cached CausalMatchReconstructor outputs (only development matches, never
touching the frozen v2 100-match test partition) and compares:
  1. First-observed remaining respawn seconds at alive -> dead transitions
  2. Genuinely observed completed death -> respawn intervals (unpaused)
  3. Observation gaps, pauses, disconnects, pawn-link changes, and timer jumps
     (such as Patron phase-1 shortening or revives).
"""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from deadlock_live.ldo import LIVE_V2_ROOT, VERSION_DIR
from deadlock_live.v2.budget import atomic_write_json, utc_now
from deadlock_live.v2.model import file_sha256

BANDS: tuple[tuple[str, float, float | None], ...] = (
    ("under_20", 0.0, 1200.0),
    ("20_30", 1200.0, 1800.0),
    ("30_40", 1800.0, 2400.0),
    ("40_plus", 2400.0, None),
)


def _band_for_seconds(sec: float) -> str:
    for name, lo, hi in BANDS:
        if sec >= lo and (hi is None or sec < hi):
            return name
    return "under_20"


def _summarize_values(vals: list[float]) -> dict[str, Any]:
    if not vals:
        return {"count": 0, "median": None, "min": None, "max": None, "p10": None, "p90": None}
    s = sorted(vals)
    n = len(s)
    return {
        "count": n,
        "median": round(statistics.median(s), 3),
        "min": round(s[0], 3),
        "max": round(s[-1], 3),
        "p10": round(s[int(0.1 * (n - 1))], 3),
        "p90": round(s[int(0.9 * (n - 1))], 3),
    }


def run_cached_dev_timing_audit(
    *,
    cohort_dir: Path = LIVE_V2_ROOT / "cohort-500" / "matches",
    protocol_path: Path = LIVE_V2_ROOT / "models" / "live-v2-20261119-ranked500" / "frozen_protocol.json",
    out_path: Path = VERSION_DIR / "audits" / "dev_timing_audit.json",
    max_prev_gap_s: float = 5.0,
) -> dict[str, Any]:
    proto = json.loads(protocol_path.read_text(encoding="utf-8"))
    splits = proto["split_manifest"]["splits"]
    dev_ids = [int(m) for k in ("fit", "tune", "calibrate") for m in splits[k]]

    first_rem_by_band: dict[str, list[float]] = defaultdict(list)
    first_rem_matches_by_band: dict[str, set[int]] = defaultdict(set)
    completed_dur_by_band: dict[str, list[float]] = defaultdict(list)
    completed_matches_by_band: dict[str, set[int]] = defaultdict(set)
    short_lt20_30p: list[dict[str, Any]] = []
    timer_jumps: list[dict[str, Any]] = []
    anomalies: Counter[str] = Counter()
    band_match_coverage: dict[str, set[int]] = defaultdict(set)

    total_deaths = 0
    total_completed = 0
    matches_audited = 0

    for mid in dev_ids:
        fpath = cohort_dir / f"{mid}.json"
        if not fpath.exists():
            anomalies["missing_match_file"] += 1
            continue
        matches_audited += 1
        data = json.loads(fpath.read_text(encoding="utf-8"))
        samples = data.get("samples", [])
        # Per-slot state tracker
        prev_by_slot: dict[int, dict[str, Any]] = {}
        active_death: dict[int, dict[str, Any]] = {}

        for samp in samples:
            obs_s = float(samp["observed_seconds"])
            paused = bool(samp.get("paused", False))
            band_match_coverage[_band_for_seconds(obs_s)].add(mid)

            for pl in samp.get("players", []):
                slot = int(pl["slot"])
                alive = pl.get("alive")
                rem = pl.get("respawn_remaining_s")
                conn = pl.get("connected_state")
                link_strat = pl.get("pawn_link_strategy")
                prev = prev_by_slot.get(slot)

                if prev is not None:
                    dt = obs_s - prev["obs_s"]
                    # Check alive -> dead transition
                    if prev["alive"] is True and alive is False:
                        total_deaths += 1
                        if paused or prev["paused"]:
                            anomalies["death_edge_paused"] += 1
                        elif dt > max_prev_gap_s:
                            anomalies["death_edge_gap_gt_5s"] += 1
                        elif rem is None or float(rem) <= 0.0:
                            anomalies["death_edge_missing_or_zero_rem"] += 1
                        else:
                            rem_f = float(rem)
                            b = _band_for_seconds(obs_s)
                            first_rem_by_band[b].append(rem_f)
                            first_rem_matches_by_band[b].add(mid)
                            if obs_s >= 1800.0 and rem_f < 20.0:
                                short_lt20_30p.append({
                                    "match_id": mid,
                                    "slot": slot,
                                    "observed_seconds": round(obs_s, 3),
                                    "first_remaining_s": round(rem_f, 3),
                                    "dt_prev_s": round(dt, 3),
                                })
                        active_death[slot] = {
                            "start_obs_s": obs_s,
                            "prev_obs_s": prev["obs_s"],
                            "first_rem_s": float(rem) if rem is not None else None,
                            "last_obs_s": obs_s,
                            "last_rem_s": float(rem) if rem is not None else None,
                            "saw_pause": paused,
                            "saw_disconnect": (conn != 0),
                            "link_changed": False,
                        }
                    elif alive is False and slot in active_death:
                        st = active_death[slot]
                        if paused:
                            st["saw_pause"] = True
                        if conn != 0:
                            st["saw_disconnect"] = True
                        if link_strat != prev.get("link_strat"):
                            st["link_changed"] = True
                        # Check for non-monotonic / shortened timer jump while unpaused
                        if (not paused) and (not prev["paused"]) and rem is not None and st["last_rem_s"] is not None:
                            expected_rem = st["last_rem_s"] - (obs_s - st["last_obs_s"])
                            jump = float(rem) - expected_rem
                            if abs(jump) > 2.0:
                                anomalies["timer_jump_gt_2s"] += 1
                                if len(timer_jumps) < 40:
                                    timer_jumps.append({
                                        "match_id": mid,
                                        "slot": slot,
                                        "observed_seconds": round(obs_s, 3),
                                        "expected_rem_s": round(expected_rem, 3),
                                        "actual_rem_s": round(float(rem), 3),
                                        "jump_s": round(jump, 3),
                                    })
                        st["last_obs_s"] = obs_s
                        st["last_rem_s"] = float(rem) if rem is not None else st["last_rem_s"]
                    elif prev["alive"] is False and alive is True and slot in active_death:
                        st = active_death.pop(slot)
                        total_completed += 1
                        if st["saw_pause"] or paused:
                            anomalies["completed_respawn_with_pause"] += 1
                        elif dt > max_prev_gap_s:
                            anomalies["completed_respawn_edge_gap_gt_5s"] += 1
                        else:
                            dur = obs_s - st["start_obs_s"]
                            b = _band_for_seconds(st["start_obs_s"])
                            completed_dur_by_band[b].append(dur)
                            completed_matches_by_band[b].add(mid)
                            if st["saw_disconnect"]:
                                anomalies["completed_with_disconnect"] += 1
                            if st["link_changed"]:
                                anomalies["completed_with_link_change"] += 1

                prev_by_slot[slot] = {
                    "obs_s": obs_s,
                    "alive": alive,
                    "paused": paused,
                    "link_strat": link_strat,
                }

    report = {
        "generated_at_utc": utc_now(),
        "scope": "development_only_fit_tune_calibrate_400",
        "matches_audited": matches_audited,
        "total_alive_to_dead_edges": total_deaths,
        "total_completed_dead_to_alive": total_completed,
        "anomalies": dict(anomalies),
        "bands": {
            b: {
                "matches_reaching_band": len(band_match_coverage[b]),
                "first_observed_remaining": {
                    **_summarize_values(first_rem_by_band[b]),
                    "unique_matches": len(first_rem_matches_by_band[b]),
                },
                "completed_death_to_respawn_unpaused": {
                    **_summarize_values(completed_dur_by_band[b]),
                    "unique_matches": len(completed_matches_by_band[b]),
                },
            }
            for b, _, _ in BANDS
        },
        "short_lt20s_at_30p_count": len(short_lt20_30p),
        "short_lt20s_at_30p_examples": short_lt20_30p[:15],
        "timer_jumps_sample": timer_jumps[:20],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out_path, report)
    return report


if __name__ == "__main__":
    res = run_cached_dev_timing_audit()
    print(json.dumps({k: v for k, v in res.items() if k not in ("short_lt20s_at_30p_examples", "timer_jumps_sample")}, indent=2))
