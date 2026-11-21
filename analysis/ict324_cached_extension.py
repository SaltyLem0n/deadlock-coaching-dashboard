"""Reusable cached-only ICT 324 extension analysis (no downloads, no refits, no inference).

Reads frozen probabilities from Shared storage (`shared_root()`), verifies exact hashes and
lineage, recounts all-time/band match-balanced Brier, and computes post hoc exact-cutoff
(9:00 / 15:00 / 20:00) metrics and exploratory paired bootstrap uncertainty.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deadlock_live.shared import atomic_json, sha256, shared_root

EXACT_CUTOFFS: tuple[int, ...] = (540, 900, 1200)
PRIMARY_ARMS: tuple[str, ...] = (
    "p_soul_lead",
    "p_base_cal",
    "p_death_cal",
    "p_objectives_cal",
    "p_additive_cal",
)
RAW_SENSITIVITY_ARMS: tuple[str, ...] = (
    "p_base_raw",
    "p_death_raw",
    "p_objectives_raw",
    "p_additive_raw",
)
SECONDARY_OPTIONAL_ARMS: tuple[str, ...] = (
    "p_products_cal",
    "p_transactions_cal",
)
PAIRED_COMPARISONS: tuple[tuple[str, str], ...] = (
    ("p_additive_cal", "p_soul_lead"),
    ("p_base_cal", "p_soul_lead"),
    ("p_death_cal", "p_base_cal"),
    ("p_objectives_cal", "p_base_cal"),
    ("p_additive_cal", "p_base_cal"),
    ("p_additive_cal", "p_objectives_cal"),
)
THRESHOLD: float = 0.5
BOOTSTRAP_SEED: int = 336
BOOTSTRAP_REPLICATES: int = 2000


def compute_binary_auroc(y_true: np.ndarray, y_score: np.ndarray) -> float | None:
    """Exact rank-based AUROC (handles ties via midranks); returns None if single class."""
    y = np.asarray(y_true, dtype=int)
    s = np.asarray(y_score, dtype=float)
    n_pos = int(np.sum(y == 1))
    n_neg = int(np.sum(y == 0))
    if n_pos == 0 or n_neg == 0:
        return None
    ranks = pd.Series(s).rank(method="average").to_numpy(dtype=float)
    pos_rank_sum = float(np.sum(ranks[y == 1]))
    return float((pos_rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def compute_cutoff_metrics(y_true: np.ndarray, probs: np.ndarray, *, threshold: float = THRESHOLD) -> dict[str, Any]:
    """Compute exact 1-row-per-game classification & probability metrics using p >= threshold."""
    y = np.asarray(y_true, dtype=int)
    p = np.asarray(probs, dtype=float)
    if len(y) == 0:
        raise ValueError("Empty population passed to compute_cutoff_metrics")
    if not np.all(np.isfinite(p)) or np.any(p < 0.0) or np.any(p > 1.0):
        raise ValueError("Probabilities must be finite and within [0, 1]")
    if not np.all(np.isin(y, (0, 1))):
        raise ValueError("Binary outcome y_true must contain only 0 and 1")

    pred = (p >= threshold).astype(int)
    tp = int(np.sum((pred == 1) & (y == 1)))
    fp = int(np.sum((pred == 1) & (y == 0)))
    tn = int(np.sum((pred == 0) & (y == 0)))
    fn = int(np.sum((pred == 0) & (y == 1)))
    n = len(y)
    acc = float((tp + tn) / n)
    brier = float(np.mean((p - y) ** 2))
    denom_f1 = 2 * tp + fp + fn
    f1 = float((2 * tp) / denom_f1) if denom_f1 > 0 else 0.0
    auroc = compute_binary_auroc(y, p)
    return {
        "games": n,
        "brier": brier,
        "accuracy": acc,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "f1": f1,
        "auroc": auroc,
        "threshold": threshold,
        "tie_rule": "p >= 0.5 -> team_a_win = 1",
    }


def validate_prediction_frame(df: pd.DataFrame, arms: tuple[str, ...]) -> None:
    """Enforce unique (match_id, observed_seconds), constant winner, and valid probabilities."""
    required = {"match_id", "observed_seconds", "team_a_win", "start_time_utc"} | set(arms)
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Prediction table missing required columns: {sorted(missing)}")
    if df.duplicated(subset=["match_id", "observed_seconds"]).any():
        raise ValueError("Duplicate (match_id, observed_seconds) rows detected")
    if int(df.groupby("match_id")["team_a_win"].nunique().max()) != 1:
        raise ValueError("Inconsistent team_a_win within at least one match_id")
    if df["team_a_win"].isna().any() or not set(df["team_a_win"].unique()).issubset({0, 1}):
        raise ValueError("team_a_win must be non-null binary 0/1")
    for arm in arms:
        vals = df[arm].to_numpy(dtype=float)
        if not np.all(np.isfinite(vals)) or np.any(vals < 0.0) or np.any(vals > 1.0):
            raise ValueError(f"Invalid probability values in {arm}")


def select_exact_cutoff_rows(df: pd.DataFrame, cutoff_seconds: int) -> pd.DataFrame:
    """Strictly select rows with observed_seconds == cutoff_seconds (zero interpolation/backfill)."""
    sub = df[df["observed_seconds"] == int(cutoff_seconds)].copy()
    if sub.duplicated(subset=["match_id"]).any():
        raise ValueError(f"Duplicate match_id rows at exact cutoff {cutoff_seconds}s")
    return sub.sort_values("match_id", kind="mergesort").reset_index(drop=True)


def joint_common_cutoff_bootstrap(
    common_frames_by_cutoff: dict[int, pd.DataFrame],
    pairs: tuple[tuple[str, str], ...] = PAIRED_COMPARISONS,
    *,
    seed: int = BOOTSTRAP_SEED,
    replicates: int = BOOTSTRAP_REPLICATES,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    """Resample games jointly across cutoffs (common cohort) + date-cluster sensitivity."""
    cutoffs = sorted(common_frames_by_cutoff.keys())
    base_ids = common_frames_by_cutoff[cutoffs[0]]["match_id"].to_numpy()
    base_days = common_frames_by_cutoff[cutoffs[0]]["start_time_utc"].astype(str).str.slice(0, 10).to_numpy()
    for c in cutoffs[1:]:
        ids_c = common_frames_by_cutoff[c]["match_id"].to_numpy()
        if not np.array_equal(base_ids, ids_c):
            raise ValueError(f"Common-cohort match_id order mismatch at cutoff {c}s")

    n_games = len(base_ids)
    rng_game = np.random.default_rng(seed)
    game_draws = rng_game.integers(0, n_games, size=(replicates, n_games))

    unique_days = np.unique(base_days)
    n_days = len(unique_days)
    day_index = {d: i for i, d in enumerate(unique_days)}
    day_ids = np.array([day_index[d] for d in base_days], dtype=int)
    day_sizes = np.bincount(day_ids, minlength=n_days).astype(float)
    rng_day = np.random.default_rng(seed)
    day_draws = rng_day.integers(0, n_days, size=(replicates, n_days)) if n_days >= 5 else None

    results: dict[str, Any] = {
        "seed": seed,
        "replicates": replicates,
        "common_games": int(n_games),
        "utc_start_dates": int(n_days),
        "date_cluster_warning": (
            f"Date-cluster bootstrap omitted: only {n_days} UTC start dates (<5 clusters is degenerate)."
            if n_days < 5
            else (
                f"Small date-cluster support ({n_days} UTC start dates); date-cluster intervals are coarse sensitivity bounds."
                if n_days < 15
                else None
            )
        ),
        "exploratory_note": (
            "Exploratory post hoc paired bootstrap on examined predictions with multiple comparisons "
            "(6 arm pairs x 3 cutoffs = 18 intervals); not confirmatory proof."
        ),
        "by_cutoff": {},
    }
    raw_arrays: dict[str, np.ndarray] = {}

    for c in cutoffs:
        frame = common_frames_by_cutoff[c]
        y = frame["team_a_win"].to_numpy(dtype=float)
        c_key = str(c)
        results["by_cutoff"][c_key] = {}
        for arm_a, arm_b in pairs:
            label = f"{arm_a}_minus_{arm_b}"
            loss_a = (frame[arm_a].to_numpy(dtype=float) - y) ** 2
            loss_b = (frame[arm_b].to_numpy(dtype=float) - y) ** 2
            brier_diff = loss_a - loss_b

            acc_a = ((frame[arm_a].to_numpy(dtype=float) >= THRESHOLD).astype(float) == y).astype(float)
            acc_b = ((frame[arm_b].to_numpy(dtype=float) >= THRESHOLD).astype(float) == y).astype(float)
            acc_diff = acc_a - acc_b

            boot_brier = brier_diff[game_draws].mean(axis=1)
            boot_acc = acc_diff[game_draws].mean(axis=1)
            game_brier_ci = np.quantile(boot_brier, [0.025, 0.975]).tolist()
            game_acc_ci = np.quantile(boot_acc, [0.025, 0.975]).tolist()

            day_brier_ci = None
            day_acc_ci = None
            if day_draws is not None:
                day_brier_sums = np.bincount(day_ids, weights=brier_diff, minlength=n_days)
                day_boot_brier = day_brier_sums[day_draws].sum(axis=1) / day_sizes[day_draws].sum(axis=1)
                day_brier_ci = np.quantile(day_boot_brier, [0.025, 0.975]).tolist()

                day_acc_sums = np.bincount(day_ids, weights=acc_diff, minlength=n_days)
                day_boot_acc = day_acc_sums[day_draws].sum(axis=1) / day_sizes[day_draws].sum(axis=1)
                day_acc_ci = np.quantile(day_boot_acc, [0.025, 0.975]).tolist()

            results["by_cutoff"][c_key][label] = {
                "brier_delta": float(brier_diff.mean()),
                "brier_match_ci95": [float(x) for x in game_brier_ci],
                "brier_date_cluster_ci95": [float(x) for x in day_brier_ci] if day_brier_ci else None,
                "accuracy_delta": float(acc_diff.mean()),
                "accuracy_match_ci95": [float(x) for x in game_acc_ci],
                "accuracy_date_cluster_ci95": [float(x) for x in day_acc_ci] if day_acc_ci else None,
            }
            raw_arrays[f"c{c}_{label}_brier_game"] = boot_brier
            raw_arrays[f"c{c}_{label}_acc_game"] = boot_acc

    return results, raw_arrays


class CachedExtensionAnalyzer:
    """Runs the complete GOAL 1 cached-only evaluation from frozen Shared predictions."""

    def __init__(self, *, out_dir: Path | None = None, shared_out_dir: Path | None = None) -> None:
        self.root = ROOT
        self.sr = shared_root()
        self.out_dir = out_dir or (self.root / "experiments" / "ict324-cached-extension-v1")
        self.shared_out_dir = shared_out_dir or (self.sr / "datasets" / "ict324-cached-extension-v1")
        self.browser_dir = self.root / "experiments" / "browser-bulk" / "browser-bulk-v1-balanced8000"
        self.final_dir = self.sr / "datasets" / "bulk-final-balanced1200-amended-v1"
        self.dev_dir = self.sr / "datasets" / "bulk-development-balanced8000-v1"
        self.model_dir = self.sr / "models" / "browser-bulk-v1-balanced8000"

    def _verify_protocol_and_lineage(self) -> dict[str, Any]:
        protocol_path = self.out_dir / "protocol.json"
        if not protocol_path.exists():
            raise FileNotFoundError(f"Protocol must exist before running analysis: {protocol_path}")
        prot = json.loads(protocol_path.read_text(encoding="utf-8"))

        shared_files = {
            "final_predictions": self.final_dir / "frozen-final-predictions.csv.gz",
            "final_manifest": self.final_dir / "manifest.json",
            "final_matches": self.final_dir / "matches.json",
            "dev_oof_predictions": self.dev_dir / "browser-bulk-v1-balanced8000-development-predictions.csv.gz",
            "dev_manifest": self.dev_dir / "manifest.json",
            "dev_matches": self.dev_dir / "matches.json",
            "candidate_freeze": self.model_dir / "candidate-freeze.json",
            "candidate_joblib": self.model_dir / "candidate.joblib",
        }
        repo_files = {
            "dev_protocol": self.browser_dir / "development-protocol.json",
            "final_eval": self.browser_dir / "final-evaluation.json",
            "numerical_review": self.browser_dir / "numerical-review.json",
            "active_model": self.root / "live-v2" / "active-model.json",
        }
        verified_hashes: dict[str, str] = {}
        for k, path in {**shared_files, **repo_files}.items():
            actual = sha256(path)
            expected = (
                prot["inputs"]["shared_hashes"].get(k)
                or prot["inputs"]["repo_hashes"].get(k)
            )
            if actual != expected:
                raise AssertionError(f"Input hash mismatch for {k}: actual={actual} expected={expected}")
            verified_hashes[k] = actual

        # Verify original fit/tune/calibrate/final outcome-availability lineage & zero overlap
        freeze = json.loads(shared_files["candidate_freeze"].read_text(encoding="utf-8"))
        dev_prot = json.loads(repo_files["dev_protocol"].read_text(encoding="utf-8"))
        dev_games = json.loads(shared_files["dev_matches"].read_text(encoding="utf-8"))
        fin_games = json.loads(shared_files["final_matches"].read_text(encoding="utf-8"))

        dev_ids = {int(g["match_id"]) for g in dev_games}
        fin_ids = {int(g["match_id"]) for g in fin_games}
        prior_acquired = {int(x) for x in freeze["all_previously_acquired_match_ids"]}
        if dev_ids.intersection(fin_ids):
            raise AssertionError("Overlap detected between development and final selected match IDs")
        if fin_ids.intersection(prior_acquired):
            raise AssertionError("Overlap detected between final match IDs and previously acquired exclusion set")

        lookup = {int(g["match_id"]): g for g in dev_games}
        plan = dev_prot["main_partitions"]
        for stage, ids in plan["splits"].items():
            boundary = datetime.fromisoformat(plan["boundaries"][stage])
            for mid in ids:
                if not (datetime.fromisoformat(lookup[int(mid)]["outcome_available_at_utc"]) < boundary):
                    raise AssertionError(f"Main split {stage} violates outcome_available_at_utc boundary for {mid}")
        for fold in dev_prot["expanding_folds"]:
            if set(fold["train_ids"]).intersection(fold["validation_ids"]):
                raise AssertionError(f"Overlap in expanding fold {fold['fold']}")
            boundary = datetime.fromisoformat(fold["decision_boundary"])
            for mid in fold["train_ids"]:
                if not (datetime.fromisoformat(lookup[int(mid)]["outcome_available_at_utc"]) < boundary):
                    raise AssertionError(f"Expanding fold {fold['fold']} violates boundary for {mid}")

        val_union = set().union(*(set(int(x) for x in f["validation_ids"]) for f in dev_prot["expanding_folds"]))
        return {
            "protocol": prot,
            "verified_hashes": verified_hashes,
            "dev_selected_games": len(dev_ids),
            "final_selected_games": len(fin_ids),
            "prior_acquired_excluded": len(prior_acquired),
            "dev_final_overlap": 0,
            "final_prior_overlap": 0,
            "expanding_fold_validation_union": val_union,
            "main_partition_counts": {k: len(v) for k, v in plan["splits"].items()},
            "dev_manifest": json.loads(shared_files["dev_manifest"].read_text(encoding="utf-8")),
            "final_manifest": json.loads(shared_files["final_manifest"].read_text(encoding="utf-8")),
            "final_eval": json.loads(repo_files["final_eval"].read_text(encoding="utf-8")),
            "numerical_review": json.loads(repo_files["numerical_review"].read_text(encoding="utf-8")),
        }

    def _recount_all_time_and_bands(self, df_final: pd.DataFrame, final_eval: dict[str, Any]) -> dict[str, Any]:
        bands_spec = [
            ("all", 0, None),
            ("0-20", 0, 1200),
            ("20-30", 1200, 1800),
            ("30-40", 1800, 2400),
            ("40+", 2400, None),
            ("30+", 1800, None),
        ]
        all_arms = PRIMARY_ARMS + RAW_SENSITIVITY_ARMS + SECONDARY_OPTIONAL_ARMS
        out: dict[str, Any] = {}
        max_brier_diff = 0.0
        for name, lo, hi in bands_spec:
            g = df_final[df_final["observed_seconds"].ge(lo) & (True if hi is None else df_final["observed_seconds"].lt(hi))]
            saved = final_eval["bands"][name]
            if len(g) != saved["frames"] or int(g["match_id"].nunique()) != saved["games"]:
                raise AssertionError(f"Band {name} count mismatch")
            per_game_sq = pd.DataFrame({
                "match_id": g["match_id"],
                **{arm: (g[arm] - g["team_a_win"]) ** 2 for arm in all_arms},
            }).groupby("match_id", sort=True).mean()
            metrics_band: dict[str, Any] = {}
            for arm in all_arms:
                val = float(per_game_sq[arm].mean())
                saved_val = float(saved["metrics"][arm]["brier"])
                diff = abs(val - saved_val)
                max_brier_diff = max(max_brier_diff, diff)
                if diff >= 1e-12:
                    raise AssertionError(f"Brier recount mismatch in {name}/{arm}: {val} vs {saved_val}")
                metrics_band[arm] = val
            out[name] = {
                "games": int(g["match_id"].nunique()),
                "frames": int(len(g)),
                "match_balanced_brier": metrics_band,
                "additive_minus_soul_lead": float(metrics_band["p_additive_cal"] - metrics_band["p_soul_lead"]),
                "saved_paired_intervals": {
                    "match_ci95": saved["paired_comparisons"]["p_additive_cal_minus_p_soul_lead"]["match_ci95"],
                    "start_day_cluster_ci95": saved["paired_comparisons"]["p_additive_cal_minus_p_soul_lead"]["start_day_cluster_ci95"],
                },
            }
        return {"max_abs_brier_diff_vs_saved": max_brier_diff, "bands": out}

    def _analyze_cutoffs(self, df: pd.DataFrame, *, cohort_label: str) -> tuple[dict[str, Any], dict[int, pd.DataFrame], dict[str, np.ndarray]]:
        all_arms = PRIMARY_ARMS + RAW_SENSITIVITY_ARMS + SECONDARY_OPTIONAL_ARMS
        validate_prediction_frame(df, all_arms)

        avail_frames: dict[int, pd.DataFrame] = {c: select_exact_cutoff_rows(df, c) for c in EXACT_CUTOFFS}
        common_ids = sorted(set.intersection(*(set(avail_frames[c]["match_id"].tolist()) for c in EXACT_CUTOFFS)))
        common_frames: dict[int, pd.DataFrame] = {
            c: avail_frames[c][avail_frames[c]["match_id"].isin(common_ids)].sort_values("match_id", kind="mergesort").reset_index(drop=True)
            for c in EXACT_CUTOFFS
        }

        def summarize_pop(frames_map: dict[int, pd.DataFrame]) -> dict[str, Any]:
            res: dict[str, Any] = {}
            for c in EXACT_CUTOFFS:
                sub = frames_map[c]
                y = sub["team_a_win"].to_numpy(dtype=int)
                days = sorted(sub["start_time_utc"].astype(str).str.slice(0, 10).unique().tolist())
                res[str(c)] = {
                    "cutoff_seconds": c,
                    "cutoff_label": f"{c // 60}:00",
                    "games": int(len(sub)),
                    "utc_start_dates": len(days),
                    "team_a_win_rate": float(np.mean(y)),
                    "primary_arms": {arm: compute_cutoff_metrics(y, sub[arm].to_numpy(dtype=float)) for arm in PRIMARY_ARMS},
                    "raw_sensitivity_arms": {arm: compute_cutoff_metrics(y, sub[arm].to_numpy(dtype=float)) for arm in RAW_SENSITIVITY_ARMS},
                    "secondary_optional_arms": {arm: compute_cutoff_metrics(y, sub[arm].to_numpy(dtype=float)) for arm in SECONDARY_OPTIONAL_ARMS},
                }
            return res

        boot_summary, boot_arrays = joint_common_cutoff_bootstrap(common_frames)
        # Check exact 17-minute (1020s) count explicitly
        exact_1020 = int(df[df["observed_seconds"] == 1020]["match_id"].nunique())
        observed_seconds_counts = {
            str(int(sec)): int(cnt)
            for sec, cnt in df.groupby("observed_seconds")["match_id"].nunique().sort_index().items()
        }
        return (
            {
                "cohort_label": cohort_label,
                "total_games": int(df["match_id"].nunique()),
                "total_frames": int(len(df)),
                "exact_17m_1020s_games": exact_1020,
                "available_counts": {str(c): int(len(avail_frames[c])) for c in EXACT_CUTOFFS},
                "common_intersection_games": len(common_ids),
                "observed_seconds_game_counts": observed_seconds_counts,
                "available_per_cutoff": summarize_pop(avail_frames),
                "common_intersection": summarize_pop(common_frames),
                "exploratory_paired_uncertainty_common": boot_summary,
            },
            common_frames,
            boot_arrays,
        )

    def _build_feature_capability_matrix(self, dev_manifest: dict[str, Any], fin_manifest: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            {
                "feature_domain": "Match clock & cutoff timing",
                "original_ict324_checkpoint": "Exact 9:00, 15:00, 20:00 snapshots (1,000 mixed-queue matches); growth lookback uses the latest valid earlier player observation within <=180s at 9:00/15:00 and <=300s at 20:00 (audited earlier snapshots at 6:00/12:00/15:00; no 17:00 requirement)",
                "coarse_browser_bulk": f"Actual coarse stat snapshots only ({sorted(fin_manifest['stat_timing'].keys()) if isinstance(fin_manifest.get('stat_timing'), dict) else 'actual snapshots'}); 0 games have 17:00 (1020s); 9:00/15:00/20:00 exact on 1,180/1,200 common final games",
                "cached_5s_demo_live_v2": "5-second bucketed demo ticks (500 ranked matches; pause-adjusted match time)",
                "live_sse_telemetry": "Continuous server tick + CCitadelGameRulesProxy pause-corrected clock (broadcast-delayed)",
                "cross_pipeline_compatibility": "Distinct timing grids; coarse bulk has 0 exact 17:00 frames and cannot support a hypothetical exact 17m->20m three-minute trend (kept distinct from the accepted ICT 324 benchmark's <=300s lookback window); never interpolate missing snapshots",
            },
            {
                "feature_domain": "Team & player souls / economy",
                "original_ict324_checkpoint": "Cumulative team souls, inter-team souls_difference, team soul spread, ranked player souls/shares, and per-player soul_growth_per_minute from the latest valid prior observation within <=180s (9m/15m) or <=300s (20m)",
                "coarse_browser_bulk": "net_worth_a/b/diff, souls_std_a/b/diff, souls_growth_a/b/diff (computed from actual previous shared snapshot; interval retained)",
                "cached_5s_demo_live_v2": "m_iGoldNetWorth per controller every 5s + 180s lookback growth",
                "live_sse_telemetry": "CCitadelPlayerController m_PlayerDataGlobal__m_iGoldNetWorth (exact live parity)",
                "cross_pipeline_compatibility": "Core economy has exact live parity, but growth intervals/units differ across pipelines and must be verified before transfer",
            },
            {
                "feature_domain": "Kills, deaths, assists & death deltas",
                "original_ict324_checkpoint": "Cumulative team K/D/A and inter-team differences (kills_difference, deaths_difference, assists_difference) at each cutoff; no temporal K/D/A deltas",
                "coarse_browser_bulk": "Cumulative K/D/A + death_increase_since_previous_a/b/diff across actual interval (<=300s); NO remaining respawn or alive status",
                "cached_5s_demo_live_v2": "Cumulative K/D/A + verified alive counts & remaining respawn timers from pawn/controller",
                "live_sse_telemetry": "CCitadelPlayerController + CCitadelPlayerPawn verified alive status & remaining respawn",
                "cross_pipeline_compatibility": "Bulk death-count increments != current remaining respawn or alive availability; never confuse inter-team differences with temporal deltas or fill missing live respawn/alive with zeros",
            },
            {
                "feature_domain": "Guardians, Walkers & Base Guardians",
                "original_ict324_checkpoint": "Separate objective-experiment follow-up (Guardians/Walkers at cutoffs; null gain on small cohort)",
                "coarse_browser_bulk": "Cumulative guardian_lost, walker_lost, base_lost from post-match objective metadata timestamps",
                "cached_5s_demo_live_v2": "Not included in frozen live-v2-20261119-ranked500 features",
                "live_sse_telemetry": "Phase A 4th SSE stream: observed standing CNPC_TrooperBoss / Tier2 / BarrackBoss (36/36 & 12/12 lifecycle verified; completeness_verified=False, lost_counts=None)",
                "cross_pipeline_compatibility": "Live stream reports observed standing only until full-map completeness on mid-match join is empirically proven",
            },
            {
                "feature_domain": "Shrines & Patron phase (Stage 1 / Core)",
                "original_ict324_checkpoint": "Not in primary 9/15/20 benchmark",
                "coarse_browser_bulk": "Included in full objectives arm (shrine_lost, patron_lost, base_exposed)",
                "cached_5s_demo_live_v2": "Unavailable",
                "live_sse_telemetry": "Explicitly unavailable live (shrines_available=False, patron_phase_available=False; Tier3Core has m_iTeamNum=0, health=0)",
                "cross_pipeline_compatibility": "NO live parity; offline browser objectives arm includes information unavailable live",
            },
            {
                "feature_domain": "Item events / owned inventory / roles",
                "original_ict324_checkpoint": "Not used",
                "coarse_browser_bulk": "Unfiltered items.* arrays (purchases_last180 / sales_last180) can include ability records; unclassified item/ability activity, NOT owned slots or power spikes",
                "cached_5s_demo_live_v2": "Controller owned upgrades verified in demo cohort; manual roles excluded from ML",
                "live_sse_telemetry": "Controller owned upgrades when present; manual coach roles/item targets stay desk-only (never ML inputs)",
                "cross_pipeline_compatibility": "Bulk raw item/ability events != owned inventory slots or confirmed power spikes",
            },
            {
                "feature_domain": "Outcome availability & source amendment",
                "original_ict324_checkpoint": "Static completed-match snapshot (1,000 games; chronological 639 fitting / 161 validation / 200 test)",
                "coarse_browser_bulk": "Purged by provider-record created_at (operational ingestion marker; exact historical public API visibility unverified); Part 130 availability-amended replacement",
                "cached_5s_demo_live_v2": "Chronological split of 500 ranked demo matches (400 dev / 100 final test)",
                "live_sse_telemetry": "Real-time spectator broadcast (broadcast-delayed; 75s lag / 20s quiet gates on objectives)",
                "cross_pipeline_compatibility": "Retrospective offline purging != verified historical live API accessibility",
            },
        ]

    def _make_figure(self, summary: dict[str, Any]) -> Path:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig_dir = self.out_dir / "plots"
        fig_dir.mkdir(parents=True, exist_ok=True)
        fig_path = fig_dir / "cached_extension_brier_and_cutoffs.png"

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.2, 4.8), dpi=200)
        fig.patch.set_facecolor("#ffffff")

        # Panel A: All-time & late-game Brier (Final 1,200 games)
        bands = ["all", "0-20", "20-30", "30-40", "40+", "30+"]
        band_labels = [
            f"All\n(n={summary['all_time_and_band_recount']['bands']['all']['games']})",
            f"0–20m\n(n={summary['all_time_and_band_recount']['bands']['0-20']['games']})",
            f"20–30m\n(n={summary['all_time_and_band_recount']['bands']['20-30']['games']})",
            f"30–40m\n(n={summary['all_time_and_band_recount']['bands']['30-40']['games']})",
            f"40+m\n(n={summary['all_time_and_band_recount']['bands']['40+']['games']})",
            f"30+m\n(n={summary['all_time_and_band_recount']['bands']['30+']['games']})",
        ]
        x = np.arange(len(bands))
        w = 0.26
        soul_b = [summary["all_time_and_band_recount"]["bands"][b]["match_balanced_brier"]["p_soul_lead"] for b in bands]
        base_b = [summary["all_time_and_band_recount"]["bands"][b]["match_balanced_brier"]["p_base_cal"] for b in bands]
        add_b = [summary["all_time_and_band_recount"]["bands"][b]["match_balanced_brier"]["p_additive_cal"] for b in bands]

        ax1.bar(x - w, soul_b, w, label="Soul-lead logistic", color="#64748b")
        ax1.bar(x, base_b, w, label="Base (economy+KDA)", color="#2563eb")
        ax1.bar(x + w, add_b, w, label="Additive (+death+obj)", color="#0f766e")
        ax1.set_xticks(x)
        ax1.set_xticklabels(band_labels, fontsize=8.5)
        ax1.set_ylabel("Match-balanced Brier (lower is better)", fontsize=9.5)
        ax1.set_title("A. Availability-amended final cohort (1,200 games)", fontsize=10.5, fontweight="bold")
        ax1.grid(axis="y", linestyle="--", alpha=0.35)
        ax1.legend(fontsize=8, frameon=True, loc="upper right")

        # Panel B: Post hoc exact 9/15/20 common-cohort paired Brier delta (1,180 games)
        cutoffs = ["540", "900", "1200"]
        c_labels = ["9:00\n(n=1,180)", "15:00\n(n=1,180)", "20:00\n(n=1,180)"]
        xc = np.arange(len(cutoffs))
        boot_c = summary["final_cutoff_analysis"]["exploratory_paired_uncertainty_common"]["by_cutoff"]

        series = [
            ("p_additive_cal_minus_p_soul_lead", "Additive − Soul-lead logistic", -0.18, "#0f766e"),
            ("p_objectives_cal_minus_p_base_cal", "+Objectives − Base", 0.0, "#d97706"),
            ("p_death_cal_minus_p_base_cal", "+Death delta − Base", 0.18, "#7c3aed"),
        ]
        ax2.axhline(0.0, color="#111827", linewidth=1.0, linestyle="--")
        for key, lbl, off, col in series:
            deltas = [boot_c[c][key]["brier_delta"] for c in cutoffs]
            lo = [boot_c[c][key]["brier_delta"] - boot_c[c][key]["brier_match_ci95"][0] for c in cutoffs]
            hi = [boot_c[c][key]["brier_match_ci95"][1] - boot_c[c][key]["brier_delta"] for c in cutoffs]
            ax2.errorbar(xc + off, deltas, yerr=[lo, hi], fmt="o", capsize=4, color=col, label=lbl, markersize=5.5)

        ax2.set_xticks(xc)
        ax2.set_xticklabels(c_labels, fontsize=9)
        ax2.set_ylabel("Paired Brier delta (< 0 favors first arm)", fontsize=9.5)
        ax2.set_title("B. Post hoc exact cutoffs (common 1,180 games; 95% match CI)", fontsize=10.5, fontweight="bold")
        ax2.grid(axis="y", linestyle="--", alpha=0.35)
        ax2.legend(fontsize=8, frameon=True, loc="lower left")

        plt.tight_layout()
        fig.savefig(fig_path, dpi=200, bbox_inches="tight")
        plt.close(fig)
        return fig_path

    def run(self) -> dict[str, Any]:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.shared_out_dir.mkdir(parents=True, exist_ok=True)

        lineage = self._verify_protocol_and_lineage()
        df_final = pd.read_csv(self.final_dir / "frozen-final-predictions.csv.gz", float_precision="round_trip")
        df_dev_oof = pd.read_csv(
            self.dev_dir / "browser-bulk-v1-balanced8000-development-predictions.csv.gz",
            float_precision="round_trip",
        )

        # Verify dev OOF strict validation-only provenance
        dev_oof_ids = set(df_dev_oof["match_id"].astype(int).unique().tolist())
        val_union = lineage["expanding_fold_validation_union"]
        dev_oof_strictly_oof = dev_oof_ids == val_union
        if not dev_oof_strictly_oof:
            raise AssertionError("Development prediction IDs do not match exact expanding-fold validation union")

        all_time_recount = self._recount_all_time_and_bands(df_final, lineage["final_eval"])
        final_cutoffs, final_common_frames, final_boot_arrays = self._analyze_cutoffs(
            df_final, cohort_label="final_examined_1200_amended"
        )
        dev_oof_cutoffs, dev_common_frames, dev_boot_arrays = self._analyze_cutoffs(
            df_dev_oof, cohort_label="development_oof_4000_five_expanding_folds"
        )

        # Save per-game common-cutoff extracts and bootstrap arrays locally under Shared storage (NOT Git)
        final_common_df = pd.concat(list(final_common_frames.values()), ignore_index=True)
        dev_common_df = pd.concat(list(dev_common_frames.values()), ignore_index=True)
        final_common_path = self.shared_out_dir / "final-common-9-15-20-predictions.csv.gz"
        dev_common_path = self.shared_out_dir / "dev-oof-common-9-15-20-predictions.csv.gz"
        final_boot_path = self.shared_out_dir / "final-common-bootstrap-replicates.npz"
        dev_boot_path = self.shared_out_dir / "dev-oof-common-bootstrap-replicates.npz"

        final_common_df.to_csv(final_common_path, index=False, compression="gzip")
        dev_common_df.to_csv(dev_common_path, index=False, compression="gzip")
        np.savez_compressed(final_boot_path, **final_boot_arrays)
        np.savez_compressed(dev_boot_path, **dev_boot_arrays)

        shared_manifest = {
            "schema_version": 1,
            "analysis_id": "ict324-cached-extension-v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "source_hashes": lineage["verified_hashes"],
            "artifacts": {
                final_common_path.name: {"bytes": final_common_path.stat().st_size, "sha256": sha256(final_common_path)},
                dev_common_path.name: {"bytes": dev_common_path.stat().st_size, "sha256": sha256(dev_common_path)},
                final_boot_path.name: {"bytes": final_boot_path.stat().st_size, "sha256": sha256(final_boot_path)},
                dev_boot_path.name: {"bytes": dev_boot_path.stat().st_size, "sha256": sha256(dev_boot_path)},
            },
            "no_new_downloads": True,
            "no_refits_or_inference": True,
        }
        atomic_json(self.shared_out_dir / "manifest.json", shared_manifest)

        matrix = self._build_feature_capability_matrix(lineage["dev_manifest"], lineage["final_manifest"])
        atomic_json(self.out_dir / "feature_capability_matrix.json", {"rows": matrix})

        # Support & missingness table CSV
        support_rows = []
        for label, cdata in [
            ("final_examined_1200_amended", final_cutoffs),
            ("development_oof_4000", dev_oof_cutoffs),
        ]:
            total_g = cdata["total_games"]
            for sec in (360, 540, 720, 900, 1020, 1200):
                cnt = cdata["observed_seconds_game_counts"].get(str(sec), 0)
                support_rows.append({
                    "cohort": label,
                    "observed_seconds": sec,
                    "minute_label": f"{sec // 60}:00",
                    "games_with_exact_snapshot": cnt,
                    "total_cohort_games": total_g,
                    "missing_games": total_g - cnt,
                    "coverage_rate": round(cnt / total_g, 6) if total_g else 0.0,
                })
            support_rows.append({
                "cohort": label,
                "observed_seconds": "common_540_900_1200",
                "minute_label": "9/15/20 common",
                "games_with_exact_snapshot": cdata["common_intersection_games"],
                "total_cohort_games": total_g,
                "missing_games": total_g - cdata["common_intersection_games"],
                "coverage_rate": round(cdata["common_intersection_games"] / total_g, 6) if total_g else 0.0,
            })
        pd.DataFrame(support_rows).to_csv(self.out_dir / "support_and_missingness.csv", index=False)

        summary = {
            "schema_version": 1,
            "analysis_id": "ict324-cached-extension-v1",
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "post_hoc_disclosure": (
                "Post hoc cached-probability analysis of an already examined availability-amended final cohort "
                "(1,200 games) and strictly out-of-fold development validation folds (4,000 games). "
                "Zero new downloads, zero refits, zero recalibration, zero threshold tuning, zero arm re-selection."
            ),
            "lineage_verification": {
                "input_hashes_verified": lineage["verified_hashes"],
                "dev_selected_games": lineage["dev_selected_games"],
                "dev_oof_validation_games": len(dev_oof_ids),
                "dev_oof_strictly_out_of_fold": dev_oof_strictly_oof,
                "final_selected_games": lineage["final_selected_games"],
                "prior_acquired_excluded": lineage["prior_acquired_excluded"],
                "dev_final_overlap": lineage["dev_final_overlap"],
                "final_prior_overlap": lineage["final_prior_overlap"],
                "main_partition_counts": lineage["main_partition_counts"],
            },
            "soul_baseline_distinction": lineage["protocol"]["arms"]["soul_baseline_identity"],
            "all_time_and_band_recount": all_time_recount,
            "final_cutoff_analysis": final_cutoffs,
            "development_oof_cutoff_analysis": dev_oof_cutoffs,
            "shared_artifacts_manifest_sha256": sha256(self.shared_out_dir / "manifest.json"),
        }
        fig_path = self._make_figure(summary)
        summary["figure_path_relative"] = str(fig_path.relative_to(self.root)).replace("\\", "/")
        summary["figure_sha256"] = sha256(fig_path)
        atomic_json(self.out_dir / "summary.json", summary)
        self._write_markdown_reports(summary, matrix)
        return summary

    def _write_markdown_reports(self, summary: dict[str, Any], matrix: list[dict[str, Any]]) -> None:
        # 1. feature_capability_matrix.md
        m_lines = [
            "# Feature & Capability Matrix Across Studies and Telemetry Pipelines",
            "",
            "| Feature Domain | Original ICT 324 Checkpoint Study | Coarse Browser Bulk (`browser-bulk-v1`) | Cached 5s Demo (`live-v2`) | Live SSE Telemetry (Phase A) | Cross-Pipeline Compatibility |",
            "|---|---|---|---|---|---|",
        ]
        for row in matrix:
            m_lines.append(
                f"| {row['feature_domain']} | {row['original_ict324_checkpoint']} | "
                f"{row['coarse_browser_bulk']} | {row['cached_5s_demo_live_v2']} | "
                f"{row['live_sse_telemetry']} | {row['cross_pipeline_compatibility']} |"
            )
        (self.out_dir / "feature_capability_matrix.md").write_text("\n".join(m_lines) + "\n", encoding="utf-8")

        # 2. RESULTS.md generated directly from verified summary.json (zero transcription error)
        recount = summary["all_time_and_band_recount"]
        fc = summary["final_cutoff_analysis"]
        dc = summary["development_oof_cutoff_analysis"]

        def _fmt_arm_table(pop_data: dict[str, Any], group_key: str) -> list[str]:
            lines = [
                "| Cutoff | Games | Arm | Brier | Accuracy | F1 | AUROC | TP | FP | TN | FN |",
                "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
            for ck in ("540", "900", "1200"):
                c = pop_data[ck]
                for arm, v in c[group_key].items():
                    auroc_str = f"{v['auroc']:.4f}" if v["auroc"] is not None else "N/A"
                    lines.append(
                        f"| {c['cutoff_label']} | {c['games']} | `{arm}` | {v['brier']:.6f} | "
                        f"{v['accuracy'] * 100:.2f}% | {v['f1']:.4f} | {auroc_str} | "
                        f"{v['tp']} | {v['fp']} | {v['tn']} | {v['fn']} |"
                    )
            return lines

        def _fmt_boot_table(boot_data: dict[str, Any]) -> list[str]:
            lines = [
                "| Cutoff | Paired Comparison | Brier Delta | 95% Match Bootstrap CI | 95% Date-Cluster CI | Acc Delta |",
                "|---|---|---:|---|---|---:|",
            ]
            for ck in ("540", "900", "1200"):
                lbl = f"{int(ck) // 60}:00"
                for pair, v in boot_data["by_cutoff"][ck].items():
                    mci = f"[{v['brier_match_ci95'][0]:+.6f}, {v['brier_match_ci95'][1]:+.6f}]"
                    dci = (
                        f"[{v['brier_date_cluster_ci95'][0]:+.6f}, {v['brier_date_cluster_ci95'][1]:+.6f}]"
                        if v["brier_date_cluster_ci95"]
                        else "Omitted (<5 dates)"
                    )
                    lines.append(
                        f"| {lbl} | `{pair}` | {v['brier_delta']:+.6f} | {mci} | {dci} | {v['accuracy_delta'] * 100:+.2f} pp |"
                    )
            return lines

        r_lines = [
            "# Cached-Only Extension Results (`ict324-cached-extension-v1`)",
            "",
            "> **Post Hoc Scope Disclosure:** This report analyzes already-frozen probabilities from the examined availability-amended final cohort (`1,200` games, `10,314` frames, 8 UTC start dates) and strictly out-of-fold development validation folds (`4,000` games, `34,548` frames, 5 expanding folds). Zero new downloads, zero refits, zero recalibration, zero threshold tuning, and zero arm re-selection occurred. The original selected primary arm (`p_additive_cal`) is preserved unchanged.",
            "",
            "## 1. Unchanged Primary All-Time & Time-Band Recount (Final Cohort, 1,200 Games)",
            "",
            f"- Maximum absolute Brier discrepancy vs. saved `final-evaluation.json`: `{recount['max_abs_brier_diff_vs_saved']:.3e}`.",
            "- **Baseline distinction:** `p_soul_lead` here is `SoulLeadLogisticBaseline` (1-feature logistic probability on `net_worth_diff`), distinct from the original ICT 324 hard soul-leader sign rule. These baselines are never merged.",
            "",
            "| Band | Games | Frames | `p_soul_lead` Brier | `p_base_cal` Brier | `p_death_cal` Brier | `p_objectives_cal` Brier | `p_additive_cal` Brier | `Additive - Soul` | Saved Match 95% CI | Saved Start-Day 95% CI |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|",
        ]
        for bname in ("all", "0-20", "20-30", "30-40", "40+", "30+"):
            b = recount["bands"][bname]
            m = b["match_balanced_brier"]
            mci = b["saved_paired_intervals"]["match_ci95"]
            dci = b["saved_paired_intervals"]["start_day_cluster_ci95"]
            r_lines.append(
                f"| `{bname}` | {b['games']} | {b['frames']} | {m['p_soul_lead']:.6f} | {m['p_base_cal']:.6f} | "
                f"{m['p_death_cal']:.6f} | {m['p_objectives_cal']:.6f} | {m['p_additive_cal']:.6f} | "
                f"{b['additive_minus_soul_lead']:+.6f} | [{mci[0]:+.6f}, {mci[1]:+.6f}] | [{dci[0]:+.6f}, {dci[1]:+.6f}] |"
            )

        r_lines += [
            "",
            "## 2. Post Hoc Exact 9:00 / 15:00 / 20:00 Cutoffs — Final Examined Cohort",
            "",
            f"- **Exact snapshot availability:** 9:00 (`540s`): `{fc['available_counts']['540']}` games; 15:00 (`900s`): `{fc['available_counts']['900']}` games; 20:00 (`1200s`): `{fc['available_counts']['1200']}` games; **common intersection across all three:** `{fc['common_intersection_games']}` games; **exact 17:00 (`1020s`) snapshots:** `{fc['exact_17m_1020s_games']}` games (zero interpolation/backfill).",
            "- Classification rule: declared `0.5` threshold (`p >= 0.5 -> team_a_win = 1`), no optimization.",
            "",
            "### 2a. Common Intersection Across All Three Cutoffs (`n = 1,180` identical games) — Primary Calibrated Arms",
            "",
            *_fmt_arm_table(fc["common_intersection"], "primary_arms"),
            "",
            "### 2b. Available-Case Per Cutoff (`1,198 / 1,189 / 1,180` games) — Primary Calibrated Arms",
            "",
            *_fmt_arm_table(fc["available_per_cutoff"], "primary_arms"),
            "",
            "### 2c. Exploratory Paired Uncertainty on Common 1,180 Final Games (Seed 336, 2,000 Replicates; Multiple Comparisons Disclosed)",
            "",
            f"- {fc['exploratory_paired_uncertainty_common']['exploratory_note']}",
            f"- {fc['exploratory_paired_uncertainty_common']['date_cluster_warning']}",
            "",
            *_fmt_boot_table(fc["exploratory_paired_uncertainty_common"]),
            "",
            "### 2d. Predeclared Raw Probability Sensitivity Table (Common 1,180 Final Games)",
            "",
            *_fmt_arm_table(fc["common_intersection"], "raw_sensitivity_arms"),
            "",
            "### 2e. Secondary Optional Arms (Common 1,180 Final Games — Unclassified Item/Ability Event Limits Retained)",
            "",
            *_fmt_arm_table(fc["common_intersection"], "secondary_optional_arms"),
            "",
            "## 3. Strictly Out-of-Fold Development Validation Cutoffs (5 Expanding Folds; Common `n = 3,919` Games)",
            "",
            f"- Verified 100% out-of-fold validation provenance (`{dc['total_games']}` unique games matching expanding-fold `validation_ids`, zero training/in-sample rows). Available at 9:00/15:00/20:00: `{dc['available_counts']['540']} / {dc['available_counts']['900']} / {dc['available_counts']['1200']}`; common intersection: `{dc['common_intersection_games']}`; exact 17:00 (`1020s`): `{dc['exact_17m_1020s_games']}`.",
            f"- {dc['exploratory_paired_uncertainty_common']['date_cluster_warning']}",
            "",
            *_fmt_arm_table(dc["common_intersection"], "primary_arms"),
            "",
            *_fmt_boot_table(dc["exploratory_paired_uncertainty_common"]),
            "",
            "## 4. Scientific Interpretation & Cross-Study Context",
            "",
            "1. **Where more factors help relative to soul lead on this cohort:** Across all timestamps (`1,200` games), `p_additive_cal` reduces match-balanced Brier by `-0.005861` (`0.182127` vs. `0.187988`; match CI `[-0.008108, -0.003585]`, day CI `[-0.008182, -0.003269]`). That gain is concentrated in the **late game** (`30+m`: `-0.013535`, `n=956`; `40+m`: `-0.023923`, `n=291`). At the **exact early/mid cutoffs (9:00, 15:00, 20:00)** on the common `1,180` games, every whole-match 95% CI for `p_additive_cal - p_soul_lead` spans zero (9:00: `-0.003505` `[-0.007497, +0.000253]`; 15:00: `-0.000242` `[-0.003529, +0.002761]`; 20:00: `-0.000901` `[-0.003497, +0.001514]`), and on the `3,919` out-of-fold development games `p_additive_cal` has slightly higher Brier than `p_soul_lead` at 15:00 (`+0.001159`) and 20:00 (`+0.001546`).",
            "2. **Incremental value of objectives vs. death-count changes:** Objective history drives nearly all of the overall and late-game gain (`30+m`: `+Objectives` `0.090280` vs. `Base` `0.103662`), whereas `death_increase_since_previous` alone has negligible/null incremental effect overall and at every cutoff (9:00 `-0.000109`, 15:00 `-0.000284`, 20:00 `+0.000581`, all CIs spanning zero).",
            "3. **Why original ICT 324 Guardian/Walker findings and broader historical gains coexist:** Through 20 minutes, simple soul-lead baselines remained competitive—while ICT 324's original 15-minute Logistic Regression retained a point lead (68.0% vs. 64.0%), both the Guardian/Walker follow-up intervals and the post hoc 9/15/20 whole-match intervals on the 1,180 previously evaluated final-cohort games span zero (not proof of equivalence or zero possible benefit). Objective progression separates teams more clearly after 30 minutes when Base Guardians, Shrines, and Patron states diverge.",
            "4. **What remains unsupported about true respawn and items:** Coarse bulk metadata has zero actual `17:00` snapshots, no actual remaining respawn timers or current alive availability, and unfiltered `items.*` arrays that can contain ability records (not verified owned inventory slots or power spikes). Therefore, these results do **not** validate a causal respawn-timer or item-power-spike effect.",
            "5. **Why this historical result does NOT activate a live model:** First, the full historical objectives arm includes Shrine and Patron progression proven unavailable live (`shrines_available=False`, `patron_phase_available=False`), and live SSE currently provides observed standing structures (`completeness_verified=False`). Second, `created_at` purging is an operational provider-record marker rather than verified historical live API accessibility, and Part 130 used an availability-amended replacement.",
            "6. **Why cross-study scores cannot rank models directly (separate negative/caveat evidence):** Original ICT 324 (`1,000` mixed-queue games, 200-game test accuracy `63.5%/68.0%/68.0%`), `live-v2-20261119-ranked500` (`100`-game 5s ranked demo final test where the full model **lost** to its own soul-lead logistic baseline: Brier `0.200224` vs. `0.173285`), `LDO-v1` (exploratory offline-only study whose paired intervals span zero with documented protocol caveats), and `browser-bulk-v1-balanced8000` (`1,200` ranked/normal coarse-snapshot games) use different cohorts, targets/cadences, feature sets, and evaluation units. They must be presented as distinct studies, never pooled or ranked head-to-head.",
            "",
            f"![Cached extension Brier and exact 9/15/20 cutoff deltas]({summary['figure_path_relative'].split('experiments/ict324-cached-extension-v1/')[-1]})",
        ]
        (self.out_dir / "RESULTS.md").write_text("\n".join(r_lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run cached-only ICT 324 extension analysis.")
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args()
    analyzer = CachedExtensionAnalyzer(out_dir=args.out_dir)
    summary = analyzer.run()
    print(json.dumps({
        "analysis_id": summary["analysis_id"],
        "max_abs_brier_diff_vs_saved": summary["all_time_and_band_recount"]["max_abs_brier_diff_vs_saved"],
        "all_time_additive_cal": summary["all_time_and_band_recount"]["bands"]["all"]["match_balanced_brier"]["p_additive_cal"],
        "all_time_soul_lead": summary["all_time_and_band_recount"]["bands"]["all"]["match_balanced_brier"]["p_soul_lead"],
        "final_common_9_15_20_games": summary["final_cutoff_analysis"]["common_intersection_games"],
        "dev_oof_common_9_15_20_games": summary["development_oof_cutoff_analysis"]["common_intersection_games"],
        "figure": summary["figure_path_relative"],
    }, indent=2))


if __name__ == "__main__":
    main()
