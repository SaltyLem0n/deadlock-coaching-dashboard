"""Tune and freeze a 12-minute comeback model, then score the final cohort once."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import joblib
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix
from sklearn.model_selection import GridSearchCV, cross_val_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

from compare_checkpoints import ROOT, TARGET, checkpoint_frames, chronological_folds, score


CHECKPOINT = 720
FEATURES = ["soul_deficit", "deficit_change_3min"]
TARGET_REDUCTION = 0.10
DECISION_THRESHOLD = 0.50
SEED = 336
SCORING = "neg_brier_score"
PACKAGES = ("pandas", "scikit-learn", "joblib", "numpy", "scipy", "tzdata")
MODEL_FILE = "comeback_pipeline.joblib"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def model_specs():
    return {
        "logistic_regression": (
            Pipeline([("scale", StandardScaler()), ("classifier", LogisticRegression())]),
            {"classifier__C": [0.01, 0.1, 1.0, 10.0]},
        ),
        "random_forest": (
            Pipeline([("classifier", RandomForestClassifier(n_estimators=200, random_state=SEED))]),
            {"classifier__max_depth": [2, 4, 6], "classifier__min_samples_leaf": [5, 15, 30]},
        ),
        "hist_gradient_boosting": (
            Pipeline([("classifier", HistGradientBoostingClassifier(early_stopping=False, random_state=SEED))]),
            {
                "classifier__learning_rate": [0.04, 0.1],
                "classifier__max_iter": [50, 100],
                "classifier__max_leaf_nodes": [3, 7],
                "classifier__min_samples_leaf": [15, 30],
            },
        ),
    }


def fit_and_freeze(development_csv, reserved_coverage, output):
    output.mkdir(parents=True, exist_ok=True)
    if (output / "selection.json").exists() or (output / "model_info.json").exists():
        raise FileExistsError(f"A selection is already frozen in {output}.")

    frame = checkpoint_frames(development_csv)[CHECKPOINT]
    if len(frame) != 400:
        raise ValueError("The selected development dataset must contain 400 matches.")
    reserved = read_json(reserved_coverage)
    if reserved["selected_matches"] != 100 or reserved["by_checkpoint_seconds"][str(CHECKPOINT)] != {"matches": 100}:
        raise ValueError("Expected coverage for the 100 reserved matches without outcome counts.")
    _, validation_days, folds = chronological_folds(frame)
    features, outcomes = frame[FEATURES], frame[TARGET]
    if len({len(validation) for _, validation in folds}) != 1:
        raise ValueError("The selection expects equally sized chronological validation folds.")

    baseline_folds = -cross_val_score(DummyClassifier(strategy="prior"), features, outcomes, cv=folds, scoring=SCORING)
    fits, candidates = {}, {}
    for name, (estimator, grid) in model_specs().items():
        search = GridSearchCV(estimator, grid, cv=folds, scoring=SCORING, error_score="raise")
        search.fit(features, outcomes)
        fits[name] = search.best_estimator_
        candidates[name] = {
            "grid": grid,
            "settings_tried": len(search.cv_results_["params"]),
            "parameters": search.best_params_,
            "validation_brier": float(-search.best_score_),
            "validation_fold_brier": [
                float(-search.cv_results_[f"split{index}_test_score"][search.best_index_])
                for index in range(len(folds))
            ],
        }
        print(f"{name}: validation Brier {candidates[name]['validation_brier']:.6f}", flush=True)

    selected = min(candidates, key=lambda name: candidates[name]["validation_brier"])
    model_path = output / MODEL_FILE
    joblib.dump(fits[selected], model_path)
    package_versions = {package: version(package) for package in PACKAGES}
    (output / "requirements.txt").write_text(
        "".join(f"{package}=={release}\n" for package, release in package_versions.items()),
        encoding="utf-8",
    )
    selection = {
        "frozen_at_utc": datetime.now(UTC).isoformat(),
        "checkpoint_seconds": CHECKPOINT,
        "features": FEATURES,
        "target": TARGET,
        "required_relative_brier_reduction": TARGET_REDUCTION,
        "classification_threshold": DECISION_THRESHOLD,
        "validation_dates_bangkok": validation_days,
        "development_matches": len(frame),
        "validation_matches": sum(len(validation) for _, validation in folds),
        "development_csv_sha256": sha256(development_csv),
        "reserved_test_csv_sha256": reserved["csv_sha256"],
        "latest_development_start_utc": frame["start_time_utc"].max().isoformat(),
        "dummy_comeback_probability": float(outcomes.mean()),
        "dummy_validation_brier": float(baseline_folds.mean()),
        "dummy_validation_fold_brier": baseline_folds.tolist(),
        "rank_badge_cutoff": float(frame["average_badge"].median()),
        "candidates": candidates,
        "selected_classifier": selected,
        "model_file": MODEL_FILE,
        "model_sha256": sha256(model_path),
        "package_versions": package_versions,
    }
    write_json(output / "selection.json", selection)
    print(f"Frozen selection: {selected} {candidates[selected]['parameters']}", flush=True)


def evaluate_frozen(test_csv, output):
    result_path = output / "model_info.json"
    if result_path.exists():
        raise FileExistsError(f"The final test result is already recorded in {result_path}.")
    lock_path = output / "final-test.lock"
    with lock_path.open("x", encoding="utf-8"):
        pass
    try:
        if result_path.exists():
            raise FileExistsError(f"The final test result is already recorded in {result_path}.")
        selection_path = output / "selection.json"
        selection = read_json(selection_path)
        model_path = output / selection["model_file"]
        if sha256(test_csv) != selection["reserved_test_csv_sha256"] or sha256(model_path) != selection["model_sha256"]:
            raise ValueError("The test data or trained pipeline differs from the frozen selection.")
        if version("scikit-learn") != selection["package_versions"]["scikit-learn"]:
            raise ValueError("Use the frozen scikit-learn version to load the trained pipeline.")

        frame = checkpoint_frames(test_csv)[selection["checkpoint_seconds"]]
        outcomes = frame[TARGET]
        if len(frame) != 100 or set(outcomes) != {0, 1}:
            raise ValueError("Expected 100 reserved matches with both outcomes represented.")
        if frame["start_time_utc"].min().isoformat() <= selection["latest_development_start_utc"]:
            raise ValueError("The reserved test must start after the development cohort.")
        model = joblib.load(model_path)
        probabilities = model.predict_proba(frame[selection["features"]])[:, 1]
        dummy_probabilities = [selection["dummy_comeback_probability"]] * len(frame)
        model_score, dummy_score = score(outcomes, probabilities), score(outcomes, dummy_probabilities)
        reduction = 1 - model_score["brier"] / dummy_score["brier"]
        threshold = selection["classification_threshold"]
        matrix = confusion_matrix(outcomes, probabilities >= threshold, labels=[0, 1]).tolist()

        rank_cutoff = selection["rank_badge_cutoff"]
        rank_groups = {}
        for label, rows in {
            "at_or_below_development_median": frame["average_badge"] <= rank_cutoff,
            "above_development_median": frame["average_badge"] > rank_cutoff,
        }.items():
            if rows.any():
                errors = (outcomes.loc[rows].to_numpy() - probabilities[rows.to_numpy()]) ** 2
                rank_groups[label] = {"matches": int(rows.sum()), "brier": float(errors.mean())}

        result = {
            "evaluated_at_utc": datetime.now(UTC).isoformat(),
            "selection_sha256": sha256(selection_path),
            "model_file": selection["model_file"],
            "model_sha256": selection["model_sha256"],
            "scikit_learn": selection["package_versions"]["scikit-learn"],
            "classifier": selection["selected_classifier"],
            "checkpoint_seconds": selection["checkpoint_seconds"],
            "features": selection["features"],
            "target": selection["target"],
            "test_matches": len(frame),
            "test_comebacks": int(outcomes.sum()),
            "model": model_score,
            "dummy": dummy_score,
            "relative_brier_reduction": reduction,
            "required_relative_brier_reduction": selection["required_relative_brier_reduction"],
            "success_criterion_met": reduction >= selection["required_relative_brier_reduction"],
            "classification_threshold": threshold,
            "confusion_matrix_labels": [0, 1],
            "confusion_matrix": matrix,
            "rank_badge_cutoff": rank_cutoff,
            "rank_groups": rank_groups,
        }
        write_json(result_path, result)
        print(json.dumps(result, indent=2), flush=True)
    finally:
        lock_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("fit", "test"))
    parser.add_argument("--development", type=Path, default=ROOT / "development" / "checkpoint-data.csv")
    parser.add_argument("--reserved-coverage", type=Path, default=ROOT / "final-test" / "coverage.json")
    parser.add_argument("--test", type=Path, default=ROOT / "final-test" / "checkpoint-data.csv")
    parser.add_argument("--output-dir", type=Path, default=ROOT.parents[1] / "model")
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        if args.stage == "fit":
            fit_and_freeze(args.development, args.reserved_coverage, args.output_dir)
        else:
            evaluate_frozen(args.test, args.output_dir)


if __name__ == "__main__":
    main()
