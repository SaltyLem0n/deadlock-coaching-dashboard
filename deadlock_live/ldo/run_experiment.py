"""Frozen-protocol runner for LDO-v1 (Late-Game Death x Defensive-Objective Interactions).

Freezes the protocol BEFORE loading or scoring the untouched final_test holdout.
Evaluates the controlled 5-step feature ladder + v2_full_80 + soul_lead + class_prior,
4-state combined-state stratification, synthetic counterexamples, and 9/12/15/20 timing.
"""

from __future__ import annotations

import csv
import datetime
import gzip
import json
from collections import Counter
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from deadlock_live.ldo import LIVE_V2_ROOT, VERSION_DIR
from deadlock_live.ldo.evaluation import (
    DEFAULT_SEED,
    TIME_BANDS_LDO,
    _candidate_specs,
    _fit_step_model,
    _score_step_model,
    evaluate_combined_state_stratification,
    load_ldo_match_rows,
)
from deadlock_live.ldo.features import LADDER_SPECS, compute_interaction_features
from deadlock_live.ldo.timing_9_12_15_20 import run_9_12_15_20_comparison
from deadlock_live.v2.budget import atomic_write_json, utc_now
from deadlock_live.v2.model import canonical_json_sha256, file_sha256
from deadlock_live.v2.training import (
    ClassPriorBaseline,
    SoulLeadLogisticBaseline,
    compute_match_cluster_bootstrap,
    compute_point_metrics,
)

LADDER_ORDER: tuple[str, ...] = (
    "step1_base",
    "step2_death",
    "step3_objectives",
    "step4_additive",
    "step5_interactions",
    "v2_full_80",
)


def _gather_available_matches() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (dev_matches, final_test_matches) sorted chronologically, with strict separation."""
    inv = json.loads((VERSION_DIR / "manifests" / "prior_exclusion_inventory.json").read_text(encoding="utf-8"))
    prior_ids = set(inv["excluded_match_ids"])

    m500 = json.loads((LIVE_V2_ROOT / "cohort-500" / "cohort_manifest.json").read_text(encoding="utf-8"))
    c_ldo = json.loads((VERSION_DIR / "cohort" / "cohort_manifest.json").read_text(encoding="utf-8"))
    cand_info = json.loads((VERSION_DIR / "manifests" / "discovered_candidates.json").read_text(encoding="utf-8"))
    future_ids = {int(r["match_id"]) for r in cand_info["future_candidates"]}

    dev_rows: list[dict[str, Any]] = []
    final_rows: list[dict[str, Any]] = []
    seen: set[int] = set()

    for r in m500["matches"]:
        mid = int(r["match_id"])
        if mid in seen:
            continue
        seen.add(mid)
        dev_rows.append({"match_id": mid, "start_time_utc": r["start_time_utc"], "duration_s": r["duration_s"], "team_a_win": r["team_a_win"], "source": "cohort_500"})

    max_dev_time = max(r["start_time_utc"] for r in dev_rows)
    for r in c_ldo["matches"]:
        mid = int(r["match_id"])
        if mid in seen:
            continue
        seen.add(mid)
        entry = {"match_id": mid, "start_time_utc": r["start_time_utc"], "duration_s": r["duration_s"], "team_a_win": r["team_a_win"], "source": "ldo_new"}
        if mid in future_ids:
            assert mid not in prior_ids, f"Leakage: {mid} in prior_ids"
            assert r["start_time_utc"] > max_dev_time, f"Chronology violation: {mid} {r['start_time_utc']} <= {max_dev_time}"
            final_rows.append(entry)
        else:
            dev_rows.append(entry)

    dev_rows.sort(key=lambda r: (r["start_time_utc"], r["match_id"]))
    final_rows.sort(key=lambda r: (r["start_time_utc"], r["match_id"]))
    return dev_rows, final_rows


def _split_dev_60_10_10(dev_rows: list[dict[str, Any]]) -> dict[str, list[int]]:
    n = len(dev_rows)
    # 60 / 10 / 10 out of 80 -> 75% / 12.5% / 12.5% of dev
    n_fit = int(round(0.75 * n))
    n_tune = int(round(0.125 * n))
    return {
        "fit": [int(r["match_id"]) for r in dev_rows[:n_fit]],
        "tune": [int(r["match_id"]) for r in dev_rows[n_fit : n_fit + n_tune]],
        "calibrate": [int(r["match_id"]) for r in dev_rows[n_fit + n_tune :]],
    }


def _compute_band_metrics(
    y: np.ndarray,
    match_ids: np.ndarray,
    obs_s: np.ndarray,
    p_cal: np.ndarray,
    p_raw: np.ndarray,
    p_soul: np.ndarray,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for bname, lo, hi in TIME_BANDS_LDO:
        mask = (obs_s >= lo) & (obs_s < hi if hi is not None else True)
        if not np.any(mask):
            out[bname] = {"frames": 0, "unique_matches": 0}
            continue
        mids_b = match_ids[mask]
        counts = Counter(mids_b.tolist())
        w_b = np.asarray([1.0 / counts[int(m)] for m in mids_b], dtype=np.float64)
        m_cal = compute_point_metrics(y[mask], p_cal[mask], w_b)
        m_raw = compute_point_metrics(y[mask], p_raw[mask], w_b)
        m_soul = compute_point_metrics(y[mask], p_soul[mask], w_b)
        boot = compute_match_cluster_bootstrap(
            mids_b, y[mask], p_cal[mask],
            n_bootstrap=1000, seed=42, paired_ref_prob=p_soul[mask],
        )
        out[bname] = {
            "frames": int(np.sum(mask)),
            "unique_matches": int(len(counts)),
            "cal_brier": round(float(m_cal["brier"]), 5),
            "cal_auroc": round(float(m_cal["auroc"]), 5) if m_cal["auroc"] is not None else None,
            "raw_brier": round(float(m_raw["brier"]), 5),
            "soul_brier": round(float(m_soul["brier"]), 5),
            "bootstrap": boot,
        }
    return out


def _synthetic_counterexample_checks(step5_model: dict[str, Any], cal_data: dict[str, Any]) -> dict[str, Any]:
    """Explicit synthetic model-sensitivity checks on feasible late-game states (never causal claims)."""
    cols = step5_model["feature_cols"]
    # Build a balanced late-game template from median of cal_data >= 1800s
    mask_30p = cal_data["observed_seconds"] >= 1800.0
    X_30p = cal_data["X"][mask_30p] if np.any(mask_30p) else cal_data["X"]
    med_vec = np.nanmedian(X_30p, axis=0)
    base_dict = {c: float(med_vec[i]) for i, c in enumerate(cols)}
    base_dict["elapsed_seconds"] = 2100.0
    base_dict["souls_difference"] = 0.0

    scenarios: dict[str, dict[str, float]] = {
        "balanced_alive_no_exposure": {
            "team_a_alive_count": 6.0, "team_b_alive_count": 6.0, "alive_count_difference": 0.0,
            "team_a_dead_count": 0.0, "team_b_dead_count": 0.0,
            "team_a_respawn_total_s": 0.0, "team_b_respawn_total_s": 0.0, "respawn_total_s_difference": 0.0,
            "team_a_long_dead_45s_count": 0.0, "team_b_long_dead_45s_count": 0.0, "long_dead_45s_diff": 0.0,
            "team_a_long_dead_60s_count": 0.0, "team_b_long_dead_60s_count": 0.0, "long_dead_60s_diff": 0.0,
            "team_a_max_respawn_s": 0.0, "team_b_max_respawn_s": 0.0, "max_respawn_s_diff": 0.0,
            "team_a_base_exposed": 0.0, "team_b_base_exposed": 0.0, "base_exposed_diff": 0.0,
            "team_a_walkers_lost": 1.0, "team_b_walkers_lost": 1.0, "walkers_lost_diff": 0.0,
            "team_a_open_lanes_count": 1.0, "team_b_open_lanes_count": 1.0, "open_lanes_diff": 0.0,
        },
        "team_a_long_dead_and_base_exposed_enemy_alive": {
            "team_a_alive_count": 4.0, "team_b_alive_count": 6.0, "alive_count_difference": -2.0,
            "team_a_dead_count": 2.0, "team_b_dead_count": 0.0,
            "team_a_respawn_total_s": 140.0, "team_b_respawn_total_s": 0.0, "respawn_total_s_difference": 140.0,
            "team_a_long_dead_45s_count": 2.0, "team_b_long_dead_45s_count": 0.0, "long_dead_45s_diff": 2.0,
            "team_a_long_dead_60s_count": 2.0, "team_b_long_dead_60s_count": 0.0, "long_dead_60s_diff": 2.0,
            "team_a_max_respawn_s": 75.0, "team_b_max_respawn_s": 0.0, "max_respawn_s_diff": 75.0,
            "team_a_base_exposed": 1.0, "team_b_base_exposed": 0.0, "base_exposed_diff": 1.0,
            "team_a_walkers_lost": 3.0, "team_b_walkers_lost": 1.0, "walkers_lost_diff": 2.0,
            "team_a_open_lanes_count": 3.0, "team_b_open_lanes_count": 1.0, "open_lanes_diff": 2.0,
        },
        "counterexample_team_a_base_exposed_but_all_enemies_dead": {
            "team_a_alive_count": 5.0, "team_b_alive_count": 0.0, "alive_count_difference": 5.0,
            "team_a_dead_count": 1.0, "team_b_dead_count": 6.0,
            "team_a_respawn_total_s": 50.0, "team_b_respawn_total_s": 360.0, "respawn_total_s_difference": -310.0,
            "team_a_long_dead_45s_count": 1.0, "team_b_long_dead_45s_count": 6.0, "long_dead_45s_diff": -5.0,
            "team_a_long_dead_60s_count": 0.0, "team_b_long_dead_60s_count": 4.0, "long_dead_60s_diff": -4.0,
            "team_a_max_respawn_s": 50.0, "team_b_max_respawn_s": 75.0, "max_respawn_s_diff": -25.0,
            "team_a_base_exposed": 1.0, "team_b_base_exposed": 0.0, "base_exposed_diff": 1.0,
            "team_a_walkers_lost": 3.0, "team_b_walkers_lost": 1.0, "walkers_lost_diff": 2.0,
            "team_a_open_lanes_count": 3.0, "team_b_open_lanes_count": 1.0, "open_lanes_diff": 2.0,
        },
        "counterexample_patron_phase_shortened_timer": {
            "team_a_alive_count": 4.0, "team_b_alive_count": 6.0, "alive_count_difference": -2.0,
            "team_a_dead_count": 2.0, "team_b_dead_count": 0.0,
            "team_a_respawn_total_s": 30.0, "team_b_respawn_total_s": 0.0, "respawn_total_s_difference": 30.0,
            "team_a_long_dead_45s_count": 0.0, "team_b_long_dead_45s_count": 0.0, "long_dead_45s_diff": 0.0,
            "team_a_long_dead_60s_count": 0.0, "team_b_long_dead_60s_count": 0.0, "long_dead_60s_diff": 0.0,
            "team_a_max_respawn_s": 18.0, "team_b_max_respawn_s": 0.0, "max_respawn_s_diff": 18.0,
            "team_a_base_exposed": 1.0, "team_b_base_exposed": 0.0, "base_exposed_diff": 1.0,
            "team_a_patron_stage1_lost": 1.0, "team_b_patron_stage1_lost": 0.0, "patron_stage1_lost_diff": 1.0,
            "team_a_walkers_lost": 3.0, "team_b_walkers_lost": 1.0, "walkers_lost_diff": 2.0,
            "team_a_open_lanes_count": 3.0, "team_b_open_lanes_count": 1.0, "open_lanes_diff": 2.0,
        },
    }
    out: dict[str, float] = {}
    for sname, overrides in scenarios.items():
        row = dict(base_dict)
        row.update(overrides)
        row.update(compute_interaction_features(row))
        vec = np.asarray([[row[c] for c in cols]], dtype=np.float64)
        X_t = step5_model["preprocessor"].transform(vec)
        from deadlock_live.v2.model import extract_positive_class_proba
        p_raw = extract_positive_class_proba(step5_model["estimator"], X_t)
        p_cal = step5_model["calibrator"].predict_proba(p_raw)
        out[sname] = round(float(p_cal[0]), 4)
    return out


def _make_plots(results: dict[str, Any], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    # 1. Ladder Brier comparison
    steps = ["class_prior", "soul_lead_logistic", *LADDER_ORDER]
    labels = ["Class\nPrior", "Soul\nLead", "1. Base", "2. +Death", "3. +Obj", "4. Add", "5. +Inter", "v2 Full\n80"]
    briers = [results["final_test"]["models"][s]["calibrated"]["brier"] for s in steps]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    colors = ["#8d7b68", "#a4907c", "#5b7065", "#4f6d7a", "#3d5a80", "#293241", "#ee6c4d", "#6d597a"]
    bars = ax.bar(labels, briers, color=colors)
    ax.set_ylabel("Match-Balanced Test Brier (lower is better)")
    ax.set_title("LDO-v1 Controlled Feature Ladder — Untouched Final Test")
    for b, val in zip(bars, briers):
        ax.text(b.get_x() + b.get_width() / 2, val + 0.002, f"{val:.4f}", ha="center", va="bottom", fontsize=8)
    ax.set_ylim(0, max(briers) * 1.15)
    fig.tight_layout()
    fig.savefig(out_dir / "ladder_brier.png", dpi=150)
    plt.close(fig)

    # 2. Combined states win rate (30+ min)
    strata = results["final_test"]["combined_states_30p_45s"]["strata"]
    s_keys = ["neither", "long_respawn_only", "objective_deficit_only", "both"]
    s_labels = ["Neither", "Long Respawn\nOnly (>=45s)", "Objective Deficit /\nExposed Only", "Both\n(Long + Exposed)"]
    rates = [strata[k].get("match_balanced_team_a_win_rate", 0.0) for k in s_keys]
    ns = [strata[k].get("unique_matches", 0) for k in s_keys]
    fig, ax = plt.subplots(figsize=(7.5, 4.2))
    bars = ax.bar(s_labels, rates, color=["#6b705c", "#ddbea9", "#cb997e", "#9b2226"])
    ax.set_ylabel("Match-Balanced Team A Win Rate")
    ax.set_title("Late-Game (30+m) Eventual Win Rate by State (Descriptive, Non-Causal)")
    ax.set_ylim(0, 1.0)
    for b, val, n in zip(bars, rates, ns):
        ax.text(b.get_x() + b.get_width() / 2, val + 0.02, f"{val:.1%}\n(n={n}m)", ha="center", va="bottom", fontsize=8)
    fig.tight_layout()
    fig.savefig(out_dir / "combined_states_30p.png", dpi=150)
    plt.close(fig)


def run_full_ldo_experiment() -> dict[str, Any]:
    dev_rows, final_rows = _gather_available_matches()
    dev_splits = _split_dev_60_10_10(dev_rows)
    final_ids = [int(r["match_id"]) for r in final_rows]

    match_dirs = [LIVE_V2_ROOT / "cohort-500" / "matches", VERSION_DIR / "cohort" / "matches"]
    obj_meta_dir = VERSION_DIR / "raw" / "objectives_metadata"

    # Freeze protocol BEFORE opening/scoring final_test
    protocol = {
        "schema_version": "ldo-v1-protocol-1",
        "frozen_at_utc": utc_now(),
        "seed": DEFAULT_SEED,
        "primary_metric": "match_balanced_brier_calibrated",
        "secondary_reporting": "uncalibrated_raw",
        "tie_rule": "logistic_regression_favored_within_1e-9",
        "long_death_primary_s": 45.0,
        "long_death_sensitivity_s": 60.0,
        "late_game_primary_s": 1800.0,
        "candidate_grid": _candidate_specs(),
        "ladder_specs": {k: list(v) for k, v in LADDER_SPECS.items()},
        "splits": {**dev_splits, "final_test": final_ids},
        "split_counts": {**{k: len(v) for k, v in dev_splits.items()}, "final_test": len(final_ids)},
        "chronology": {
            "dev_min_utc": dev_rows[0]["start_time_utc"],
            "dev_max_utc": dev_rows[-1]["start_time_utc"],
            "final_min_utc": final_rows[0]["start_time_utc"],
            "final_max_utc": final_rows[-1]["start_time_utc"],
        },
    }
    protocol["protocol_hash"] = canonical_json_sha256(protocol)
    atomic_write_json(VERSION_DIR / "protocol.json", protocol)

    # Load dev splits ONLY for fitting/tuning/calibrating
    all_cols = LADDER_SPECS["step5_interactions"]
    fit_all = load_ldo_match_rows(dev_splits["fit"], match_dirs=match_dirs, obj_meta_dir=obj_meta_dir, feature_cols=LADDER_SPECS["v2_full_80"])
    # Wait: v2_full_80 has inventory_unspent, whereas step5_interactions has objectives+interactions.
    # Load union of columns so each step slices cleanly.
    union_cols = tuple(dict.fromkeys([*LADDER_SPECS["step5_interactions"], *LADDER_SPECS["v2_full_80"]]))
    col_idx = {c: i for i, c in enumerate(union_cols)}

    fit_u = load_ldo_match_rows(dev_splits["fit"], match_dirs=match_dirs, obj_meta_dir=obj_meta_dir, feature_cols=union_cols)
    tune_u = load_ldo_match_rows(dev_splits["tune"], match_dirs=match_dirs, obj_meta_dir=obj_meta_dir, feature_cols=union_cols)
    cal_u = load_ldo_match_rows(dev_splits["calibrate"], match_dirs=match_dirs, obj_meta_dir=obj_meta_dir, feature_cols=union_cols)

    def _slice(data: dict[str, Any], cols: tuple[str, ...]) -> dict[str, Any]:
        idxs = [col_idx[c] for c in cols]
        return {**data, "X": data["X"][:, idxs]}

    fitted_models: dict[str, dict[str, Any]] = {}
    for step_name in LADDER_ORDER:
        cols = LADDER_SPECS[step_name]
        fitted_models[step_name] = _fit_step_model(
            step_name, cols, _slice(fit_u, cols), _slice(tune_u, cols), _slice(cal_u, cols)
        )

    # Baselines
    cp_base = ClassPriorBaseline().fit(fit_u["y"], fit_u["weights"])
    sl_idx = col_idx["souls_difference"]
    sl_base = SoulLeadLogisticBaseline().fit(fit_u["X"][:, sl_idx], fit_u["y"], fit_u["weights"])

    # 9/12/15/20 dev timing comparison
    dev_all_ids = dev_splits["fit"] + dev_splits["tune"] + dev_splits["calibrate"]
    timing_cmp = run_9_12_15_20_comparison(dev_all_ids, match_dirs=match_dirs, obj_meta_dir=obj_meta_dir)

    # Synthetic counterexamples (using step5_interactions)
    counterexamples = _synthetic_counterexample_checks(fitted_models["step5_interactions"], _slice(cal_u, LADDER_SPECS["step5_interactions"]))

    # --- FINAL TEST (EVALUATED ONCE, AFTER ALL CHOICES FROZEN) ---
    test_u = load_ldo_match_rows(final_ids, match_dirs=match_dirs, obj_meta_dir=obj_meta_dir, feature_cols=union_cols)

    p_cp = cp_base.predict_proba(len(test_u["y"]))
    p_sl = sl_base.predict_proba(test_u["X"][:, sl_idx])

    test_models_out: dict[str, Any] = {
        "class_prior": {"calibrated": compute_point_metrics(test_u["y"], p_cp, test_u["weights"]), "p": p_cp},
        "soul_lead_logistic": {"calibrated": compute_point_metrics(test_u["y"], p_sl, test_u["weights"]), "p": p_sl},
    }
    for step_name in LADDER_ORDER:
        cols = LADDER_SPECS[step_name]
        scored = _score_step_model(fitted_models[step_name], _slice(test_u, cols))
        test_models_out[step_name] = {
            "selected_candidate": fitted_models[step_name]["selected_spec"]["name"],
            "candidate_grid_tune": fitted_models[step_name]["candidate_results"],
            "calibrated": scored["metrics_calibrated"],
            "raw": scored["metrics_raw"],
            "calibration_bins_10": scored["calibration_bins_10"],
            "time_bands": _compute_band_metrics(
                test_u["y"], test_u["match_ids"], test_u["observed_seconds"],
                scored["p_cal"], scored["p_raw"], p_sl,
            ),
            "p_cal": scored["p_cal"],
            "p_raw": scored["p_raw"],
        }

    # Paired match-cluster bootstrap comparisons
    boot_overall = {
        f"step5_vs_{bname}": compute_match_cluster_bootstrap(
            test_u["match_ids"],
            test_u["y"],
            test_models_out["step5_interactions"]["p_cal"],
            n_bootstrap=1000,
            seed=42,
            paired_ref_prob=bprob,
        )
        for bname, bprob in (
            ("step4", test_models_out["step4_additive"]["p_cal"]),
            ("step1", test_models_out["step1_base"]["p_cal"]),
            ("soul", p_sl),
        )
    }

    # Combined-state stratification on 30+m (primary >=45s and sensitivity >=60s)
    strat_45 = evaluate_combined_state_stratification(
        test_u["raw_dicts"], test_u["y"], test_u["match_ids"], test_u["observed_seconds"],
        test_models_out["step5_interactions"]["p_cal"], min_seconds=1800.0, respawn_cutoff_s=45.0,
    )
    strat_60 = evaluate_combined_state_stratification(
        test_u["raw_dicts"], test_u["y"], test_u["match_ids"], test_u["observed_seconds"],
        test_models_out["step5_interactions"]["p_cal"], min_seconds=1800.0, respawn_cutoff_s=60.0,
    )

    # Save frozen predictions
    pred_path = VERSION_DIR / "final_test_predictions.csv.gz"
    with gzip.open(pred_path, "wt", encoding="utf-8", newline="") as gz:
        w = csv.writer(gz)
        w.writerow(["match_id", "observed_seconds", "team_a_win", "weight", "p_soul_lead", "p_step1", "p_step2", "p_step3", "p_step4", "p_step5_cal", "p_step5_raw", "p_v2_80_cal"])
        for i in range(len(test_u["y"])):
            w.writerow([
                int(test_u["match_ids"][i]),
                round(float(test_u["observed_seconds"][i]), 3),
                int(test_u["y"][i]),
                round(float(test_u["weights"][i]), 6),
                round(float(p_sl[i]), 6),
                round(float(test_models_out["step1_base"]["p_cal"][i]), 6),
                round(float(test_models_out["step2_death"]["p_cal"][i]), 6),
                round(float(test_models_out["step3_objectives"]["p_cal"][i]), 6),
                round(float(test_models_out["step4_additive"]["p_cal"][i]), 6),
                round(float(test_models_out["step5_interactions"]["p_cal"][i]), 6),
                round(float(test_models_out["step5_interactions"]["p_raw"][i]), 6),
                round(float(test_models_out["v2_full_80"]["p_cal"][i]), 6),
            ])

    # Strip numpy arrays before JSON serialization
    clean_models = {}
    for k, v in test_models_out.items():
        clean_models[k] = {kk: vv for kk, vv in v.items() if kk not in ("p", "p_cal", "p_raw")}

    summary = {
        "generated_at_utc": utc_now(),
        "protocol_hash": protocol["protocol_hash"],
        "cohort_summary": {
            "total_unique_matches": len(dev_rows) + len(final_rows),
            "dev_matches": len(dev_rows),
            "final_test_matches": len(final_rows),
            "final_test_frames": int(len(test_u["y"])),
            "calendar_days_covered": sorted({r["start_time_utc"][:10] for r in (dev_rows + final_rows)}),
        },
        "final_test": {
            "models": clean_models,
            "paired_bootstrap_overall": boot_overall,
            "combined_states_30p_45s": strat_45,
            "combined_states_30p_60s": strat_60,
        },
        "synthetic_counterexamples": counterexamples,
        "timing_9_12_15_20_dev": timing_cmp,
    }
    atomic_write_json(VERSION_DIR / "RESULTS_SUMMARY.json", summary)
    _make_plots(summary, VERSION_DIR / "plots")
    return summary


if __name__ == "__main__":
    res = run_full_ldo_experiment()
    print(json.dumps({
        "cohort": res["cohort_summary"],
        "final_brier_cal": {k: round(v["calibrated"]["brier"], 5) for k, v in res["final_test"]["models"].items()},
        "combined_states_30p_45s": res["final_test"]["combined_states_30p_45s"]["strata"],
    }, indent=2))
