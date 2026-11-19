"""Compare comeback probabilities on matched, chronological validation folds."""

import argparse
import json
from pathlib import Path

import pandas as pd
import sklearn
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler


ROOT = Path(__file__).resolve().parents[1] / "data" / "ranked-500"
CHECKPOINTS = (540, 720, 900)
TARGET = "trailing_team_won"
BASELINE = "dummy_prior"


def checkpoint_frames(csv):
    data = pd.read_csv(csv, parse_dates=["start_time_utc"])
    if data.duplicated(["match_id", "checkpoint_seconds"]).any():
        raise ValueError("Duplicate match/checkpoint rows.")
    if set(data["checkpoint_seconds"]) != set(CHECKPOINTS):
        raise ValueError("Expected only 9:00, 12:00 and 15:00 checkpoint rows.")
    frames = {
        checkpoint: data.loc[data["checkpoint_seconds"] == checkpoint]
        .sort_values(["start_time_utc", "match_id"])
        .reset_index(drop=True)
        for checkpoint in CHECKPOINTS
    }
    reference = frames[CHECKPOINTS[0]][["match_id", "start_time_utc"]]
    if any(not frame[reference.columns].equals(reference) for frame in frames.values()):
        raise ValueError("All checkpoints must contain the same matches and start times.")
    return frames


def score(targets, probabilities):
    return {
        "brier": float(brier_score_loss(targets, probabilities)),
        "roc_auc": float(roc_auc_score(targets, probabilities)),
    }


def chronological_folds(frame):
    dates = frame["start_time_utc"].dt.tz_convert("Asia/Bangkok").dt.strftime("%Y-%m-%d")
    validation_dates = sorted(dates.unique())[-5:]
    if len(set(dates)) <= len(validation_dates):
        raise ValueError("Five validation dates require at least one earlier training date.")
    folds = [(frame.index[dates < day], frame.index[dates == day]) for day in validation_dates]
    return dates, validation_dates, folds


def compare(frames):
    dates, validation_dates, date_folds = chronological_folds(frames[CHECKPOINTS[0]])

    deficit = ["soul_deficit"]
    model_specs = {
        BASELINE: (DummyClassifier(strategy="prior"), deficit),
        "logistic_deficit": (make_pipeline(StandardScaler(), LogisticRegression()), deficit),
        "logistic_deficit_and_change": (
            make_pipeline(StandardScaler(), LogisticRegression()),
            deficit + ["deficit_change_3min"],
        ),
    }
    results = {}
    for checkpoint, frame in frames.items():
        by_model = {}
        for name, (estimator, features) in model_specs.items():
            pooled_targets, pooled_probabilities, folds = [], [], []
            for day, (train_indices, validation_indices) in zip(validation_dates, date_folds, strict=True):
                train, validation = frame.iloc[train_indices], frame.iloc[validation_indices]
                model = clone(estimator).fit(train[features], train[TARGET])
                probabilities = model.predict_proba(validation[features])[:, 1]
                folds.append({
                    "validation_date_bangkok": day,
                    "train_matches": len(train),
                    "validation_matches": len(validation),
                    "brier": float(brier_score_loss(validation[TARGET], probabilities)),
                })
                pooled_targets.extend(validation[TARGET].tolist())
                pooled_probabilities.extend(probabilities.tolist())
            by_model[name] = {
                **score(pooled_targets, pooled_probabilities),
                "validation_matches": len(pooled_targets),
                "folds": folds,
            }

        baseline = by_model[BASELINE]["brier"]
        for result in by_model.values():
            result["brier_reduction_vs_dummy"] = 1.0 - result["brier"] / baseline
        results[checkpoint] = by_model

    return {
        "development_matches": len(dates),
        "development_date_range_bangkok": [min(dates), max(dates)],
        "validation_dates_bangkok": validation_dates,
        "scikit_learn": sklearn.__version__,
        "pandas": pd.__version__,
        "scores": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--development", type=Path, default=ROOT / "development" / "checkpoint-data.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "validation-results.json")
    args = parser.parse_args()
    results = compare(checkpoint_frames(args.development))
    args.output.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    for checkpoint, models in results["scores"].items():
        for name, result in models.items():
            print(f"{checkpoint // 60:02}:00  {name:29}  "
                  f"Brier {result['brier']:.4f}  AUC {result['roc_auc']:.4f}  "
                  f"vs dummy {result['brier_reduction_vs_dummy']:+.1%}")


if __name__ == "__main__":
    main()
