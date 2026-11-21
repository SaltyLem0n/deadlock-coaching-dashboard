"""Unit tests preventing reporting, cutoff, matching, duplicate, and arithmetic errors in GOAL 1."""
from __future__ import annotations

import unittest
import numpy as np
import pandas as pd

from analysis.ict324_cached_extension import (
    compute_binary_auroc,
    compute_cutoff_metrics,
    joint_common_cutoff_bootstrap,
    select_exact_cutoff_rows,
    validate_prediction_frame,
)


class TestCachedExtensionInvariants(unittest.TestCase):
    def _sample_df(self) -> pd.DataFrame:
        rows = []
        for mid in (1, 2, 3, 4, 5, 6):
            win = mid % 2
            day = f"2026-10-{(20 + mid):02d}T12:00:00+00:00"
            for sec in (540, 900, 1200):
                rows.append({
                    "match_id": mid,
                    "observed_seconds": sec,
                    "team_a_win": win,
                    "start_time_utc": day,
                    "p_soul_lead": 0.5 if mid == 1 else (0.8 if win == 1 else 0.2),
                    "p_base_cal": 0.7 if win == 1 else 0.3,
                })
        return pd.DataFrame(rows)

    def test_exact_cutoff_selection_rejects_neighbor_seconds_no_interpolation(self):
        df = self._sample_df()
        # Add non-exact snapshots (539, 541, 1020)
        extra = pd.DataFrame([
            {"match_id": 99, "observed_seconds": 539, "team_a_win": 1, "start_time_utc": "2026-10-28T00:00:00+00:00", "p_soul_lead": 0.7, "p_base_cal": 0.7},
            {"match_id": 99, "observed_seconds": 541, "team_a_win": 1, "start_time_utc": "2026-10-28T00:00:00+00:00", "p_soul_lead": 0.7, "p_base_cal": 0.7},
            {"match_id": 99, "observed_seconds": 1020, "team_a_win": 1, "start_time_utc": "2026-10-28T00:00:00+00:00", "p_soul_lead": 0.7, "p_base_cal": 0.7},
        ])
        combined = pd.concat([df, extra], ignore_index=True)
        cut540 = select_exact_cutoff_rows(combined, 540)
        self.assertNotIn(99, set(cut540["match_id"]))
        self.assertEqual(len(cut540), 6)

    def test_duplicate_rows_inconsistent_winner_and_missing_probs_rejected(self):
        df = self._sample_df()
        validate_prediction_frame(df, ("p_soul_lead", "p_base_cal"))

        # Duplicate (match_id, observed_seconds)
        dup = pd.concat([df, df.iloc[[0]]], ignore_index=True)
        with self.assertRaises(ValueError):
            validate_prediction_frame(dup, ("p_soul_lead", "p_base_cal"))

        # Inconsistent winner per match_id
        bad_win = df.copy()
        bad_win.loc[(bad_win["match_id"] == 1) & (bad_win["observed_seconds"] == 900), "team_a_win"] = 0
        with self.assertRaises(ValueError):
            validate_prediction_frame(bad_win, ("p_soul_lead", "p_base_cal"))

        # Missing / NaN probability
        nan_df = df.copy()
        nan_df.loc[0, "p_base_cal"] = np.nan
        with self.assertRaises(ValueError):
            validate_prediction_frame(nan_df, ("p_soul_lead", "p_base_cal"))

        # Out-of-bounds probability > 1
        oob_df = df.copy()
        oob_df.loc[0, "p_soul_lead"] = 1.01
        with self.assertRaises(ValueError):
            validate_prediction_frame(oob_df, ("p_soul_lead", "p_base_cal"))

    def test_metric_arithmetic_tie_rule_and_single_class_auroc(self):
        # Tie at p == 0.5 must predict 1 (p >= 0.5)
        y = np.array([1, 0, 1, 0])
        p = np.array([0.5, 0.5, 0.9, 0.1])
        m = compute_cutoff_metrics(y, p)
        # Predictions: [1, 1, 1, 0] -> TP=2, FP=1, TN=1, FN=0
        self.assertEqual((m["tp"], m["fp"], m["tn"], m["fn"]), (2, 1, 1, 0))
        self.assertAlmostEqual(m["accuracy"], 0.75, places=12)
        self.assertAlmostEqual(m["f1"], 4.0 / 5.0, places=12)
        expected_brier = float(np.mean((p - y) ** 2))
        self.assertAlmostEqual(m["brier"], expected_brier, places=12)
        self.assertAlmostEqual(m["auroc"], 0.875, places=12)

        # Single-class population must return auroc=None rather than raising
        m_single = compute_cutoff_metrics(np.array([1, 1, 1]), np.array([0.6, 0.7, 0.4]))
        self.assertIsNone(m_single["auroc"])
        self.assertIsNone(compute_binary_auroc(np.array([0, 0]), np.array([0.2, 0.8])))

    def test_joint_bootstrap_rejects_mismatched_common_cohorts_and_guards_small_date_clusters(self):
        df = self._sample_df()
        frames = {c: select_exact_cutoff_rows(df, c) for c in (540, 900, 1200)}
        res, arrays = joint_common_cutoff_bootstrap(
            frames,
            pairs=(("p_base_cal", "p_soul_lead"),),
            seed=336,
            replicates=200,
        )
        # 6 unique dates (>=5) -> date cluster CI computed with small-cluster warning
        self.assertEqual(res["utc_start_dates"], 6)
        self.assertIsNotNone(res["date_cluster_warning"])
        self.assertIsNotNone(res["by_cutoff"]["540"]["p_base_cal_minus_p_soul_lead"]["brier_date_cluster_ci95"])
        self.assertEqual(len(arrays["c540_p_base_cal_minus_p_soul_lead_brier_game"]), 200)

        # Degenerate 2-date cohort -> date_cluster_ci95 must be None (omitted)
        df2 = df.copy()
        df2["start_time_utc"] = "2026-10-21T00:00:00+00:00"
        df2.loc[df2["match_id"] >= 4, "start_time_utc"] = "2026-10-22T00:00:00+00:00"
        frames2 = {c: select_exact_cutoff_rows(df2, c) for c in (540, 900, 1200)}
        res2, _ = joint_common_cutoff_bootstrap(
            frames2, pairs=(("p_base_cal", "p_soul_lead"),), seed=336, replicates=50,
        )
        self.assertIsNone(res2["by_cutoff"]["540"]["p_base_cal_minus_p_soul_lead"]["brier_date_cluster_ci95"])

        # Mismatched match_id sets across cutoffs must raise ValueError
        bad_frames = dict(frames)
        bad_frames[900] = frames[900].iloc[:-1].copy()
        with self.assertRaises(ValueError):
            joint_common_cutoff_bootstrap(bad_frames, pairs=(("p_base_cal", "p_soul_lead"),), seed=336, replicates=50)


if __name__ == "__main__":
    unittest.main()
