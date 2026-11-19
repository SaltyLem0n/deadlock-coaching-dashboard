"""Describe saved winner predictions at fixed cutoffs; no model calls or refits.

One causal as-of row per match/cutoff, maximum age five seconds. Compare the
same eligible matches at all cutoffs. This is a retrospective analysis of an
already evaluated test set, not an additional untouched confirmation.
"""
from pathlib import Path
from datetime import datetime, timezone
import csv
import hashlib
import json

import numpy as np
from sklearn.metrics import roc_auc_score


ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT.parents[2] / "ICT 324" / "Deadlock Project"
CUTOFFS = (540, 900, 1200)
STREAMS = {
    "continuous_calibrated": "prob_team_a_full",
    "continuous_raw": "prob_team_a_full_uncalibrated",
    "soul_lead_logistic": "prob_team_a_soul_lead_logistic",
}


def main():
    source = ROOT / "live-v2/models/live-v2-20261119-ranked500/final_test_receipt.json"
    original = RESEARCH / "data-study/final-comparison/test_scores.csv"
    receipt = json.loads(source.read_text(encoding="utf-8"))
    rows = receipt["test_predictions"]
    selected = {t: {} for t in CUTOFFS}
    for row in rows:
        observed = float(row["observed_seconds"])
        mid = int(row["match_id"])
        for cutoff in CUTOFFS:
            if 0 <= cutoff - observed <= 5:
                old = selected[cutoff].get(mid)
                if old is None or observed > old["observed_seconds"]:
                    selected[cutoff][mid] = row
    common = sorted(set.intersection(*(set(x) for x in selected.values())))
    assert common, "No common eligible matches"
    y = np.array([selected[CUTOFFS[0]][m]["y_true_team_a_win"] for m in common])
    assert all(selected[t][m]["y_true_team_a_win"] == y[i]
               for t in CUTOFFS for i, m in enumerate(common))
    metrics, vectors = [], {}
    for label, column in STREAMS.items():
        vectors[label] = {}
        for cutoff in CUTOFFS:
            p = np.array([selected[cutoff][m][column] for m in common])
            correct = (p >= 0.5) == y
            losses = (p - y) ** 2
            vectors[label][cutoff] = (correct, losses)
            metrics.append({
                "model": label, "minute": cutoff // 60,
                "matches": len(common), "correct": int(correct.sum()),
                "accuracy": float(correct.mean()), "brier": float(losses.mean()),
                "auroc": float(roc_auc_score(y, p)),
                "max_observation_age_s": max(cutoff - selected[cutoff][m]["observed_seconds"] for m in common),
            })
    # Paired resampling of unique games, with fixed already-saved probabilities.
    # These are exploratory intervals conditional on the frozen fitted model.
    rng = np.random.default_rng(336)
    indices = rng.integers(0, len(common), size=(10000, len(common)))
    comparisons = []
    for model in STREAMS:
        correct20, loss20 = vectors[model][1200]
        for earlier in (540, 900):
            correct_old, loss_old = vectors[model][earlier]
            acc_delta = correct20.astype(float) - correct_old.astype(float)
            loss_delta = loss20 - loss_old
            comparisons.append({
                "model": model, "comparison": f"20_minus_{earlier // 60}",
                "accuracy_difference_pp": float(100 * acc_delta.mean()),
                "accuracy_difference_95pct_game_bootstrap_pp": (100 * np.quantile(acc_delta[indices].mean(axis=1), [.025, .975])).tolist(),
                "brier_difference": float(loss_delta.mean()),
                "brier_difference_95pct_game_bootstrap": np.quantile(loss_delta[indices].mean(axis=1), [.025, .975]).tolist(),
                "earlier_wrong_20_correct": int((~correct_old & correct20).sum()),
                "earlier_correct_20_wrong": int((correct_old & ~correct20).sum()),
            })
    original_rows = list(csv.DictReader(original.open(encoding="utf-8-sig", newline="")))
    original_summary = [{k: row[k] for k in ("minute", "model", "threshold", "matches", "correct", "accuracy", "roc_auc")}
                        for row in original_rows if row["primary"] == "True" or row["model"] == "Soul-lead baseline"]
    result = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Descriptive fixed-cutoff analysis of previously evaluated, saved probabilities; no training, inference, new raw histories or API calls.",
        "source_sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (source, original)},
        "continuous_test_total_matches": len({r["match_id"] for r in rows}),
        "available_matches_by_minute": {str(t // 60): len(selected[t]) for t in CUTOFFS},
        "common_matches": len(common), "common_match_ids": common,
        "max_age_s": 5, "classification_threshold": .5,
        "metrics": metrics, "paired_comparisons": comparisons,
        "original_ict324_saved_scores": original_summary,
        "limitations": [
            "Common-cohort eligibility conditions on fresh saved observations at all three cutoffs and on reaching 20 minutes.",
            "Continuous cohort covers one narrow day/time window; these games do not establish current-patch or prospective live accuracy.",
            "The test set was already examined; comparisons and bootstrap intervals are exploratory, conditional on the frozen model.",
            "Original checkpoint models change family/features/threshold by time; that table does not isolate time alone.",
            "Classification accuracy does not establish calibration of the displayed win probability.",
        ],
    }
    output = ROOT / "validation/snapshot-timing-check-2026-11-19.json"
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("common_match_ids", "source_sha256", "limitations")}, indent=2))


if __name__ == "__main__":
    main()
