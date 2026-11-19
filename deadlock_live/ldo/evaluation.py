"""Precommitted, leakage-free LDO-v1 evaluation & hypothesis-testing pipeline.

Imports frozen ``deadlock_live.v2.model`` primitives (``FitOnlyPreprocessor``,
``SigmoidCalibrator``, ``extract_positive_class_proba``, ``canonical_json_sha256``)
and ``deadlock_live.v2.training`` metrics/baselines (``ClassPriorBaseline``,
``SoulLeadLogisticBaseline``, ``compute_point_metrics``,
``compute_match_cluster_bootstrap``) without modifying any frozen v2 file.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

from deadlock_live.ldo import LIVE_V2_ROOT, VERSION_DIR
from deadlock_live.ldo.features import LADDER_SPECS, assemble_ldo_sample_features
from deadlock_live.ldo.objectives import parse_objective_events
from deadlock_live.v2.budget import atomic_write_json, utc_now
from deadlock_live.v2.model import (
    PREPROCESSOR_MODE_HGB,
    PREPROCESSOR_MODE_LR,
    FitOnlyPreprocessor,
    SigmoidCalibrator,
    canonical_json_sha256,
    extract_positive_class_proba,
)
from deadlock_live.v2.training import (
    ClassPriorBaseline,
    SoulLeadLogisticBaseline,
    compute_calibration_bins_10,
    compute_match_cluster_bootstrap,
    compute_point_metrics,
)

DEFAULT_SEED = 42
TIME_BANDS_LDO: tuple[tuple[str, float, float | None], ...] = (
    ("0-20", 0.0, 1200.0),
    ("20-30", 1200.0, 1800.0),
    ("30-40", 1800.0, 2400.0),
    ("40+", 2400.0, None),
    ("30+", 1800.0, None),
)


def _candidate_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for c in (0.1, 1.0, 10.0):
        specs.append({"name": f"lr_c_{c}", "family": "logistic_regression", "params": {"C": c, "max_iter": 1000, "random_state": DEFAULT_SEED, "solver": "lbfgs"}})
    for leaves in (15, 31):
        specs.append({
            "name": f"hgb_leaves_{leaves}",
            "family": "hist_gradient_boosting",
            "params": {
                "max_leaf_nodes": leaves,
                "max_iter": 200,
                "learning_rate": 0.05,
                "l2_regularization": 1.0,
                "early_stopping": False,
                "random_state": DEFAULT_SEED,
            },
        })
    return specs


def _build_estimator(spec: Mapping[str, Any]) -> Any:
    if spec["family"] == "logistic_regression":
        return LogisticRegression(**spec["params"])
    return HistGradientBoostingClassifier(**spec["params"])


def load_ldo_match_rows(
    match_ids: Sequence[int],
    *,
    match_dirs: Sequence[Path],
    obj_meta_dir: Path,
    feature_cols: Sequence[str],
    require_objectives: bool = False,
) -> dict[str, Any]:
    """Load causal frame matrix for a list of match IDs."""
    X_rows: list[list[float]] = []
    y_list: list[int] = []
    mid_list: list[int] = []
    obs_s_list: list[float] = []
    weights_list: list[float] = []
    raw_dicts: list[dict[str, float | None]] = []
    matches_loaded = 0
    matches_missing_obj = 0

    file_map: dict[int, Path] = {}
    for d in match_dirs:
        if d.exists():
            for p in d.glob("*.json"):
                if p.stem.isdigit():
                    file_map.setdefault(int(p.stem), p)

    for mid in match_ids:
        fpath = file_map.get(int(mid))
        if fpath is None:
            continue
        mdata = json.loads(fpath.read_text(encoding="utf-8"))
        meta = mdata.get("metadata") or {}
        team_a_win = meta.get("team_a_win")
        if team_a_win not in (0, 1):
            continue
        dur_s = float(meta.get("duration_s") or 0)

        obj_path = obj_meta_dir / f"{int(mid)}.json"
        obj_meta = json.loads(obj_path.read_text(encoding="utf-8")) if obj_path.exists() else None
        obj_events = parse_objective_events(obj_meta)
        if obj_events is None:
            matches_missing_obj += 1
            if require_objectives:
                continue

        valid_samples = [
            s for s in (mdata.get("samples") or [])
            if (s.get("feature_coverage") or {}).get("valid_for_ml") is True
            and (dur_s <= 0 or float(s.get("observed_seconds", 0.0)) < dur_s)
        ]
        if not valid_samples:
            continue

        matches_loaded += 1
        w = 1.0 / float(len(valid_samples))
        for s in valid_samples:
            feats = assemble_ldo_sample_features(s, obj_events)
            row_vec = [float("nan") if feats.get(c) is None else float(feats[c]) for c in feature_cols]
            X_rows.append(row_vec)
            y_list.append(int(team_a_win))
            mid_list.append(int(mid))
            obs_s_list.append(float(s["observed_seconds"]))
            weights_list.append(w)
            raw_dicts.append(feats)

    return {
        "X": np.asarray(X_rows, dtype=np.float64) if X_rows else np.empty((0, len(feature_cols)), dtype=np.float64),
        "y": np.asarray(y_list, dtype=np.int64),
        "match_ids": np.asarray(mid_list, dtype=np.int64),
        "observed_seconds": np.asarray(obs_s_list, dtype=np.float64),
        "weights": np.asarray(weights_list, dtype=np.float64),
        "raw_dicts": raw_dicts,
        "matches_loaded": matches_loaded,
        "matches_missing_obj": matches_missing_obj,
    }


def _fit_step_model(
    step_name: str,
    feature_cols: Sequence[str],
    fit_data: dict[str, Any],
    tune_data: dict[str, Any],
    cal_data: dict[str, Any],
) -> dict[str, Any]:
    """Fit LR & HGB candidates on fit_data, select on tune Brier (ties favor LR), calibrate on cal_data."""
    specs = _candidate_specs()
    best_entry: dict[str, Any] | None = None
    candidate_results: list[dict[str, Any]] = []

    for spec in specs:
        mode = PREPROCESSOR_MODE_LR if spec["family"] == "logistic_regression" else PREPROCESSOR_MODE_HGB
        prep = FitOnlyPreprocessor(feature_cols, mode=mode)
        X_fit = prep.fit_transform(fit_data["X"], sample_weight=fit_data["weights"])
        est = _build_estimator(spec)
        est.fit(X_fit, fit_data["y"], sample_weight=fit_data["weights"])

        X_tune = prep.transform(tune_data["X"])
        p_tune_raw = extract_positive_class_proba(est, X_tune)
        tune_metrics = compute_point_metrics(tune_data["y"], p_tune_raw, tune_data["weights"])
        rec = {
            "name": spec["name"],
            "family": spec["family"],
            "tune_brier_raw": float(tune_metrics["brier"]),
            "tune_auroc": tune_metrics["auroc"],
        }
        candidate_results.append(rec)
        if best_entry is None:
            best_entry = {"spec": spec, "prep": prep, "est": est, **rec}
        else:
            # Ties within 1e-9 favor LR / lower complexity
            diff = rec["tune_brier_raw"] - best_entry["tune_brier_raw"]
            if diff < -1e-9 or (abs(diff) <= 1e-9 and spec["family"] == "logistic_regression" and best_entry["family"] != "logistic_regression"):
                best_entry = {"spec": spec, "prep": prep, "est": est, **rec}

    assert best_entry is not None
    # Fit SigmoidCalibrator on calibration partition ONLY
    X_cal = best_entry["prep"].transform(cal_data["X"])
    p_cal_raw = extract_positive_class_proba(best_entry["est"], X_cal)
    calibrator = SigmoidCalibrator()
    calibrator.fit(p_cal_raw, cal_data["y"], sample_weight=cal_data["weights"])

    return {
        "step_name": step_name,
        "feature_cols": tuple(feature_cols),
        "selected_spec": best_entry["spec"],
        "preprocessor": best_entry["prep"],
        "estimator": best_entry["est"],
        "calibrator": calibrator,
        "candidate_results": candidate_results,
    }


def _score_step_model(model_bundle: Mapping[str, Any], split_data: dict[str, Any]) -> dict[str, Any]:
    X_t = model_bundle["preprocessor"].transform(split_data["X"])
    p_raw = extract_positive_class_proba(model_bundle["estimator"], X_t)
    p_cal = model_bundle["calibrator"].predict_proba(p_raw)
    m_cal = compute_point_metrics(split_data["y"], p_cal, split_data["weights"])
    m_raw = compute_point_metrics(split_data["y"], p_raw, split_data["weights"])
    return {
        "p_cal": p_cal,
        "p_raw": p_raw,
        "metrics_calibrated": m_cal,
        "metrics_raw": m_raw,
        "calibration_bins_10": compute_calibration_bins_10(
            split_data["y"],
            p_cal,
            split_data["match_ids"],
            split_data["weights"],
            np.ones_like(split_data["weights"]),
        ),
    }


def evaluate_combined_state_stratification(
    raw_dicts: Sequence[Mapping[str, float | None]],
    y: np.ndarray,
    match_ids: np.ndarray,
    obs_s: np.ndarray,
    p_cal: np.ndarray,
    *,
    min_seconds: float = 1800.0,
    respawn_cutoff_s: float = 45.0,
) -> dict[str, Any]:
    """Stratify late-game frames into the 4 prespecified combined states (descriptive, non-causal).

    States from Team A's perspective (and symmetrically evaluated):
      - neither: team_a max_respawn < cutoff AND team_a base_exposed == 0 and walkers_lost_diff <= 0
      - long_respawn_only: team_a max_respawn >= cutoff AND not objective_deficit
      - objective_deficit_only: team_a max_respawn < cutoff AND (team_a base_exposed == 1 or walkers_lost_diff > 0)
      - both: team_a max_respawn >= cutoff AND (team_a base_exposed == 1 or walkers_lost_diff > 0)
    """
    buckets: dict[str, list[int]] = defaultdict(list)
    missing_count = 0
    for i, d in enumerate(raw_dicts):
        if obs_s[i] < min_seconds:
            continue
        max_r = d.get("team_a_max_respawn_s")
        base_exp = d.get("team_a_base_exposed")
        walk_diff = d.get("walkers_lost_diff")
        if max_r is None or base_exp is None or walk_diff is None:
            missing_count += 1
            continue
        long_r = float(max_r) >= respawn_cutoff_s
        obj_def = (float(base_exp) >= 1.0) or (float(walk_diff) > 0.0)
        if not long_r and not obj_def:
            buckets["neither"].append(i)
        elif long_r and not obj_def:
            buckets["long_respawn_only"].append(i)
        elif not long_r and obj_def:
            buckets["objective_deficit_only"].append(i)
        else:
            buckets["both"].append(i)

    summary: dict[str, Any] = {}
    for name in ("neither", "long_respawn_only", "objective_deficit_only", "both"):
        idxs = buckets[name]
        if not idxs:
            summary[name] = {"frames": 0, "unique_matches": 0, "sparse_lt_30_matches": True}
            continue
        idx_arr = np.asarray(idxs, dtype=np.int64)
        mids = match_ids[idx_arr]
        uniq = np.unique(mids)
        # Match-balanced weights within this stratum
        counts = Counter(mids.tolist())
        w = np.asarray([1.0 / counts[int(m)] for m in mids], dtype=np.float64)
        w_sum = float(np.sum(w))
        win_rate = float(np.sum(w * y[idx_arr]) / w_sum)
        brier = float(np.sum(w * ((p_cal[idx_arr] - y[idx_arr]) ** 2)) / w_sum)
        souls_diffs = [float(raw_dicts[k]["souls_difference"]) for k in idxs if raw_dicts[k].get("souls_difference") is not None]
        opp_alive = [float(raw_dicts[k]["team_b_alive_count"]) for k in idxs if raw_dicts[k].get("team_b_alive_count") is not None]
        summary[name] = {
            "frames": len(idxs),
            "unique_matches": int(len(uniq)),
            "sparse_lt_30_matches": len(uniq) < 30,
            "match_balanced_team_a_win_rate": round(win_rate, 4),
            "match_balanced_brier": round(brier, 4),
            "mean_souls_difference": round(float(np.mean(souls_diffs)), 1) if souls_diffs else None,
            "mean_opp_alive_count": round(float(np.mean(opp_alive)), 2) if opp_alive else None,
        }
    return {
        "min_seconds": min_seconds,
        "respawn_cutoff_s": respawn_cutoff_s,
        "missing_frames_in_band": missing_count,
        "strata": summary,
    }
