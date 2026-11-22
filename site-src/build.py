"""Build the isolated public-site/ static showcase for ICT 336."""

import csv
import hashlib
from html import escape
import json
from pathlib import Path
import re
import shutil
from string import Template

SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parent
OUT = ROOT / "public-site"
ICT324 = Path(r"D:\SCHOOL DOCs\ICT 324\Deadlock Project")

PAGES = (
    ("home", "Home", "Deadlock Coaching", None),
    ("features", "Dashboard & coaching", "Dashboard and coaching features", "a3eb16dffa36-280px-Item_Nav.png"),
    ("results", "Models & results", "Models, data and research results", "f0110fb22ccb-280px-Map_Nav.png"),
    ("guide", "Guide & local setup", "Guide and local installation", "e50a5a985ad1-280px-Mechanics_Nav.png"),
    ("about", "About, limits & sources", "About, limitations and sources", "f599b9664a6a-280px-Lore_Nav.png"),
)

SCREENSHOT_SOURCES = (
    ("docs/user-guide/screenshots/01-standby-overview.png", "files/screenshots/01-standby-overview.png", "Standby desk overview (recorded walkthrough, 20-21 Nov 2026)"),
    ("docs/user-guide/screenshots/02-recorded-demo-paused.png", "files/screenshots/02-recorded-demo-paused.png", "Recorded live-model demo (Match 139652900) paused at 13:44"),
    ("docs/user-guide/screenshots/03-focus-team-flipped.png", "files/screenshots/03-focus-team-flipped.png", "Recorded demo paused at 13:44 with Coach focus switched to The Archmother"),
    ("docs/user-guide/screenshots/04-scoreboard-and-checkpoints.png", "files/screenshots/04-scoreboard-and-checkpoints.png", "Observed scoreboard and evaluated checkpoint cards at 13:44"),
    ("docs/user-guide/screenshots/05-readiness-objectives-playbook.png", "files/screenshots/05-readiness-objectives-playbook.png", "Explainable comeback playbook, team readiness, and unavailable recorded objectives at 13:44"),
    ("docs/user-guide/screenshots/06-roles-items-and-timeline.png", "files/screenshots/06-roles-items-and-timeline.png", "Hero role editor (14 searchable tags), unordered inventory, and core-item milestones for Warden"),
    ("docs/user-guide/screenshots/07-completed-winner-reveal.png", "files/screenshots/07-completed-winner-reveal.png", "Natural playback completion at 39:20 revealing Actual match winner (Hidden King won)"),
    ("docs/user-guide/screenshots/08-random-recorded-match.png", "files/screenshots/08-random-recorded-match.png", "Random recorded development Match 139624486 paused at 27:32 showing honest Not captured ICT 324 cutoffs"),
    ("docs/user-guide/screenshots/09-mobile-390px.png", "files/screenshots/09-mobile-390px.png", "Mobile 390x844 responsive layout check with zero horizontal overflow"),
    ("validation/ui-usability/screenshots/desktop-controls-overview.jpg", "files/screenshots/desktop-controls-overview.jpg", "Desktop independent sidebar scroll, sticky status header, and floating replay control (21 Nov 2026)"),
    ("validation/ui-usability/screenshots/mobile-controls-drawer.jpg", "files/screenshots/mobile-controls-drawer.jpg", "Mobile 390x844 Controls drawer with internal scrolling and background lock (21 Nov 2026)"),
    ("validation/ui-usability/screenshots/floating-replay-mobile.jpg", "files/screenshots/floating-replay-mobile.jpg", "Mobile 390x844 persistent status bar and floating Resume replay button (21 Nov 2026)"),
    ("validation/ui-usability/screenshots/connection-loading-offline.jpg", "files/screenshots/connection-loading-offline.jpg", "Offline synthetic UI fixture 1002 showing connection loading state and active Stop collecting control"),
)

FIGURE_SOURCES = (
    ("validation/notebook/figures/final-test-brier.png", "files/figures/final-test-brier.png", "Continuous live-v2-20261119-ranked500 100-match held-out match-balanced frame Brier comparison"),
    ("validation/notebook/figures/time-bands-and-coverage.png", "files/figures/time-bands-and-coverage.png", "Continuous live-v2-20261119-ranked500 Brier and unique test-match coverage by time band"),
    ("validation/notebook/figures/exploratory-comeback-20m.png", "files/figures/exploratory-comeback-20m.png", "Exploratory 9/12/15/20-minute comeback timing comparison on 183 out-of-fold development games"),
    ("validation/notebook/figures/ldo-v1-overall-brier.png", "files/figures/ldo-v1-overall-brier.png", "LDO-v1 overall match-balanced Brier across 202 designated final matches (190,332 frames)"),
    ("validation/notebook/figures/ldo-v1-paired-uncertainty.png", "files/figures/ldo-v1-paired-uncertainty.png", "LDO-v1 independent Codex review paired 95% match-bootstrap intervals (all spanning zero)"),
    ("experiments/ict324-cached-extension-v1/plots/cached_extension_brier_and_cutoffs.png", "files/figures/cached-extension-brier-and-cutoffs.png", "Browser-bulk 1,200-game multi-date final Brier by time band and post hoc exact 9/15/20m cutoff deltas"),
)

EXTRA_CSS = """
/* ICT 336 showcase additions reusing ICT 324 brown/mint palette and typography */
.showcase-notice {
  margin: 14px 0 18px;
  padding: 13px 16px;
  background: var(--background-color-base-2);
  border: 1px solid var(--panel-edge);
  border-left: 4px solid var(--accent);
  border-radius: 4px;
  font-size: 14px;
  line-height: 1.55;
}
.showcase-notice strong { color: var(--accent); }
.screenshot-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
  margin: 20px 0;
  align-items: start;
}
.screenshot-figure {
  margin: 20px 0;
  padding: clamp(12px, 2vw, 18px);
  background: var(--background-color-base-2);
  border: 1px solid var(--panel-edge);
  border-radius: 4px;
  min-width: 0;
}
.screenshot-grid .screenshot-figure { margin: 0; }
.screenshot-badge-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px 12px;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border-color-subtle);
}
.fixture-badge {
  display: inline-block;
  padding: 3px 8px;
  background: var(--background-color-base-4);
  border: 1px solid var(--accent);
  border-radius: 3px;
  color: var(--accent);
  font: 700 10px/1.4 Inter, sans-serif;
  letter-spacing: 0.05em;
}
.fixture-meta {
  font: 600 11px/1.4 Inter, sans-serif;
  color: var(--color-subtle);
}
.screenshot-figure img {
  display: block;
  width: 100%;
  height: auto;
  max-height: 680px;
  object-fit: contain;
  background: #140f0c;
  border: 1px solid var(--border-color-subtle);
  border-radius: 3px;
}
.screenshot-figure figcaption {
  margin-top: 10px;
  font-size: 13px;
  line-height: 1.55;
  color: var(--color-base);
}
.status-pill {
  display: inline-block;
  padding: 3px 8px;
  border-radius: 3px;
  font: 700 11px/1.35 Inter, sans-serif;
  white-space: nowrap;
  margin-bottom: 4px;
}
.status-released { background: #1c4c38; color: #8ff0bd; border: 1px solid #3ca879; }
.status-implemented { background: #264538; color: #b7f5d4; border: 1px solid #49896d; }
.status-experimental { background: #4f3917; color: #ffd48a; border: 1px solid #b58331; }
.status-offline { background: #3b312a; color: #e6d5c3; border: 1px solid #806446; }
.status-gated, .status-proposed { background: #3c2d3d; color: #e6c5ea; border: 1px solid #7d5b80; }
.status-unavailable { background: #4a2323; color: #f7b4b4; border: 1px solid #964747; }
.card ul { padding-inline-start: 20px; margin: 0; }
.card li { margin-bottom: 8px; font-size: 14px; line-height: 1.55; }
.card li:last-child { margin-bottom: 0; }
.note ul { padding-inline-start: 20px; margin: 8px 0 0; }
.note li { margin-bottom: 7px; font-size: 13.5px; line-height: 1.55; }
.workflow li > strong:first-of-type { display: block; margin-bottom: 4px; color: var(--color-emphasized); font-size: 13px; }
@media (max-width: 800px) {
  .screenshot-grid { grid-template-columns: 1fr; }
}
"""


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def destination(page: str) -> str:
    return "index.html" if page == "home" else f"{page}.html"


def navigation(active: str) -> str:
    links = []
    for page, label, _, _ in PAGES:
        current = ' aria-current="page"' if page == active else ""
        links.append(f'<li><a href="{destination(page)}"{current}>{escape(label)}</a></li>')
    return "\n".join(links)


def build_research_summary() -> dict:
    return {
        "schema_version": "ict336-public-research-summary-1",
        "project_title": "ICT 336 — Predicting Comebacks in Ranked Deadlock",
        "verified_date_bangkok": "2026-11-22",
        "application_boundary": "Static public showcase only; live prediction and coaching desk runs strictly locally on loopback (127.0.0.1:8765).",
        "stable_teams": {
            "team_a": {
                "display_name": "Hidden King",
                "live_team": 2,
                "metadata_team": 0,
                "legacy_alias": "Amber Hand",
            },
            "team_b": {
                "display_name": "The Archmother",
                "live_team": 3,
                "metadata_team": 1,
                "legacy_alias": "Sapphire Flame",
            },
        },
        "active_local_model_pointer": {
            "source_file": "live-v2/active-model.json",
            "source_sha256": sha256_file(ROOT / "live-v2/active-model.json"),
            "active": True,
            "version": "live-v2-20261119-ranked500",
            "allow_experimental": True,
            "production_approved": False,
            "activation_scope": "local_experimental_testing",
        },
        "studies": {
            "ict324_frozen_checkpoints_639fit": {
                "source_file": "models/manifest.json",
                "source_sha256": sha256_file(ROOT / "models/manifest.json"),
                "target": "team_a_win (fixed-side eventual match winner)",
                "cohort": {"total_common_matches": 1000, "fit": 639, "validation": 161, "test": 200},
                "calibrated": False,
                "checkpoints": [
                    {"minute": 9, "model": "Random Forest", "features": 38, "threshold": 0.45, "test_correct": 127, "test_matches": 200, "test_accuracy": 0.635, "hard_soul_lead_accuracy": 0.620, "bundle_sha256": "deb3ffd81f2c6f334c3302d632088fe82b48dc2a8641817af119dd98b9031515"},
                    {"minute": 15, "model": "Logistic Regression", "features": 12, "threshold": 0.50, "test_correct": 136, "test_matches": 200, "test_accuracy": 0.680, "hard_soul_lead_accuracy": 0.640, "bundle_sha256": "dde82c273c348e4e4e2eb7b566e46ccd12103e73ca0d446f50fc0e1923cbb221"},
                    {"minute": 20, "model": "Random Forest", "features": 50, "threshold": 0.50, "test_correct": 136, "test_matches": 200, "test_accuracy": 0.680, "hard_soul_lead_accuracy": 0.725, "bundle_sha256": "6fe9d96c8d0ce3b7b8eaa308a119fc240b6ce8e17f9dd3206112781fb3fa28c0"},
                ],
            },
            "ict324_expanded_main_study_5879fit": {
                "public_site_url": "https://saltylem0n.github.io/deadlock-early-game/",
                "revision_date": "2026-11-22",
                "target": "team_a_win (fixed-side eventual match winner)",
                "cohort": {
                    "selected_development_pool": 8000,
                    "eligible_development": 7840,
                    "fit": 5879,
                    "validation": 1961,
                    "previously_evaluated_cohort": 1176,
                    "additional_holdout_in_prior_acquired_ids": 1600,
                    "total_unique_eligible_matches": 10616,
                    "cleaned_common_cutoff_rows": 31848,
                },
                "selected_models": {
                    "9m": {"family": "Logistic Regression", "features": 12, "threshold": 0.55, "val_acc": 0.6211, "eval_1176_acc": 0.6148, "hard_1176_acc": 0.6310, "holdout_1600_acc": 0.6338, "hard_1600_acc": 0.6275},
                    "15m": {"family": "Logistic Regression", "features": 50, "threshold": 0.50, "val_acc": 0.6639, "eval_1176_acc": 0.6862, "hard_1176_acc": 0.6888, "holdout_1600_acc": 0.6912, "hard_1600_acc": 0.6888},
                    "20m": {"family": "HistGradientBoosting", "features": 12, "threshold": 0.50, "val_acc": 0.7119, "eval_1176_acc": 0.7347, "hard_1176_acc": 0.7449, "holdout_1600_acc": 0.7262, "hard_1600_acc": 0.7394},
                },
                "conclusion": "All six paired 95% match-bootstrap intervals against the hard soul-lead rule across both evaluation cohorts include zero.",
            },
            "ict336_comeback_12m_released": {
                "source_files": ["model/model_info.json", "model/selection.json"],
                "model_info_sha256": sha256_file(ROOT / "model/model_info.json"),
                "selection_sha256": sha256_file(ROOT / "model/selection.json"),
                "pipeline_sha256": "6c37df0413fcacb23a6ed2d451f9268cecba8a2e39c10600cb07ce28700784a1",
                "checkpoint_seconds": 720,
                "target": "trailing_team_won (team trailing on souls at 12:00 eventually won)",
                "features": ["soul_deficit", "deficit_change_3min"],
                "cohort": {"development_matches": 400, "validation_matches": 200, "reserved_test_matches": 100, "test_comebacks": 42},
                "validation_brier": {
                    "dummy_prior": 0.21693211217009956,
                    "logistic_regression_c10": 0.19351801597884558,
                    "random_forest": 0.20114738920741826,
                    "hist_gradient_boosting": 0.19839940154469926,
                },
                "final_test": {
                    "model_brier": 0.21653322094781152,
                    "dummy_brier": 0.25082499999999996,
                    "relative_brier_reduction": 0.13671595356199917,
                    "required_relative_brier_reduction": 0.10,
                    "success_criterion_met": True,
                    "model_roc_auc": 0.7196223316912973,
                    "dummy_roc_auc": 0.50,
                    "threshold_050_confusion_matrix_tn_fp_fn_tp": [52, 6, 31, 11],
                    "rank_badge_subgroups": {
                        "at_or_below_46": {"matches": 44, "brier": 0.2341051097807135},
                        "above_46": {"matches": 56, "brier": 0.2027267368648172},
                    },
                },
            },
            "exploratory_comeback_timing_20m": {
                "source_file": "experiments/comeback-20m/results.json",
                "source_sha256": sha256_file(ROOT / "experiments/comeback-20m/results.json"),
                "claim_scope": "Exploratory forward validation on a development cohort; not a final-test result",
                "matched_development_matches": 365,
                "out_of_fold_validation_matches": 183,
                "trailing_side_changed_12m_to_20m_matches": 49,
                "paired_20m_minus_12m_brier": -0.05198556484184484,
                "paired_game_bootstrap_95ci": [-0.08156451054352644, -0.021841202559221774],
                "cutoffs": {
                    "9m": {"comebacks": 72, "rate": 0.39344262295081966, "dummy_brier": 0.24877019429523758, "lr_deficit_trend_brier": 0.24704869303055418, "auroc": 0.5768268268268268},
                    "12m": {"comebacks": 60, "rate": 0.32786885245901637, "dummy_brier": 0.2216927767033216, "lr_deficit_trend_brier": 0.23326313782442035, "auroc": 0.539159891598916},
                    "15m": {"comebacks": 53, "rate": 0.2896174863387978, "dummy_brier": 0.20844811440467123, "lr_deficit_trend_brier": 0.19867582909272177, "auroc": 0.6319303338171263},
                    "20m": {"comebacks": 51, "rate": 0.2786885245901639, "dummy_brier": 0.20174853753963481, "lr_deficit_trend_brier": 0.18127757298257552, "auroc": 0.7128639334521688},
                },
            },
            "continuous_live_v2_ranked500": {
                "source_files": [
                    "live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md",
                    "live-v2/models/live-v2-20261119-ranked500/model_manifest.json",
                    "live-v2/audit/independent-real-model-verification.json",
                ],
                "model_card_sha256": sha256_file(ROOT / "live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md"),
                "model_manifest_sha256": sha256_file(ROOT / "live-v2/models/live-v2-20261119-ranked500/model_manifest.json"),
                "bundle_sha256": "69304d36a5615d3340e07c1e08b64f13421db07b868a18db23f146b516e443da",
                "release_status": "evaluated_experimental",
                "production_approved": False,
                "target": "team_a_win (1 = Hidden King / Team0, 0 = The Archmother / Team1)",
                "feature_count": 80,
                "feature_groups": {"time": 1, "economy_kda_core": 50, "death_respawn": 11, "inventory_unspent": 18},
                "cohort": {
                    "unique_matches": 500,
                    "short_games_lt_20m": 7,
                    "raw_frames": 468344,
                    "excluded_stale_core_frames": 10039,
                    "retained_frames": 458305,
                    "splits": {"fit": 300, "tune": 50, "calibrate": 50, "test": 100},
                    "test_frames": 91984,
                    "start_window_utc": ["2026-11-18T11:04:48+00:00", "2026-11-18T14:55:17+00:00"],
                },
                "test_metrics_match_balanced": {
                    "soul_lead_logistic": {"brier": 0.17328469519816392, "ci95": [0.1574, 0.1912], "row_weighted_brier": 0.17700719082697017, "log_loss": 0.5064, "auroc": 0.8179, "frame_accuracy": 0.7232717021289318},
                    "full_uncalibrated": {"brier": 0.18246212644906618, "ci95": [0.1615, 0.2042], "row_weighted_brier": 0.18871959776185637, "log_loss": 0.5278, "auroc": 0.7936, "frame_accuracy": 0.6967386902066681},
                    "without_inventory": {"brier": 0.19979601950734127, "ci95": [0.1719, 0.2299], "row_weighted_brier": 0.20210191165760696, "log_loss": 0.5734, "auroc": 0.7962, "frame_accuracy": 0.6716421797584019},
                    "full_calibrated": {"brier": 0.200223516722519, "ci95": [0.17086958, 0.23112025], "row_weighted_brier": 0.20269769691940628, "log_loss": 0.5740610336307006, "auroc": 0.7935759502706854, "frame_accuracy": 0.6739771187886194},
                    "without_death_respawn": {"brier": 0.20106441895830926, "ci95": [0.1713, 0.2321], "row_weighted_brier": 0.20354443189624785, "log_loss": 0.5762, "auroc": 0.7919, "frame_accuracy": 0.6722120401078704},
                    "class_prior": {"brier": 0.25090000000000023, "ci95": [0.2449, 0.2569], "row_weighted_brier": 0.2515444599060706, "log_loss": 0.6950, "auroc": 0.5000, "frame_accuracy": 0.5000},
                    "soul_lead_sign": {"brier": 0.27478891286682094, "ci95": [0.2333, 0.3191], "row_weighted_brier": 0.2840792963993738, "log_loss": 9.4294, "auroc": 0.7250, "frame_accuracy": 0.7232717021289318},
                },
                "paired_full_calibrated_minus_soul_lead_logistic": {
                    "brier_delta": 0.026938821524355082,
                    "match_bootstrap_95ci": [0.00277227260487745, 0.054120418967764664],
                },
            },
            "ldo_v1_late_game_death_objectives": {
                "source_files": [
                    "experiments/late-game-death-objectives/ldo-v1/MODEL_CARD.md",
                    "experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md",
                    "experiments/late-game-death-objectives/ldo-v1/codex-review/audit.json",
                ],
                "model_card_sha256": sha256_file(ROOT / "experiments/late-game-death-objectives/ldo-v1/MODEL_CARD.md"),
                "codex_review_sha256": sha256_file(ROOT / "experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md"),
                "codex_audit_sha256": sha256_file(ROOT / "experiments/late-game-death-objectives/ldo-v1/codex-review/audit.json"),
                "status": "research_only_offline_only",
                "cohort": {"unique_matches": 1018, "calendar_days": 9, "splits": {"fit": 612, "tune": 102, "calibrate": 102, "final_test": 202}, "final_test_frames": 190332},
                "overall_brier_202_games": {
                    "class_prior": 0.24939,
                    "soul_lead_logistic": 0.19157118860816527,
                    "step1_base": 0.19522866722670534,
                    "step2_death": 0.1946003431316424,
                    "step3_objectives": 0.1939562733019561,
                    "step4_additive": 0.19221622665278162,
                    "step5_interactions": 0.1926529315693287,
                    "v2_full_80": 0.19198754686737218,
                },
                "late_band_brier": {
                    "30_plus_m_166_games": {"soul_lead_logistic": 0.11277, "step1_base": 0.11679, "step4_additive": 0.10182, "step5_interactions": 0.10219},
                    "40_plus_m_61_games": {"soul_lead_logistic": 0.13263, "step1_base": 0.13875, "step4_additive": 0.09545, "step5_interactions": 0.09593},
                },
                "codex_paired_intervals_all_include_zero": {
                    "step4_minus_soul_lead_all_202g": {"delta": 0.00065, "ci95": [-0.00649, 0.00843]},
                    "step4_minus_soul_lead_30m_166g": {"delta": -0.01096, "ci95": [-0.02783, 0.00702]},
                    "step4_minus_soul_lead_40m_61g": {"delta": -0.03719, "ci95": [-0.08631, 0.00795]},
                    "step4_minus_step1_30m_166g": {"delta": -0.01497, "ci95": [-0.03215, 0.00286]},
                    "step5_minus_step4_all_202g": {"delta": 0.00044, "ci95": [-0.00009, 0.00097]},
                },
                "caveats": [
                    "All listed paired 95% match-bootstrap intervals include zero.",
                    "All 202 final matches started in a 52-minute window on 19 Nov 2026 (05:07:00-05:59:45 UTC).",
                    "Development 612/102/102 partitions were not purged by outcome availability (98 fit/tune and 81 tune/calibrate lower-bound overlaps).",
                    "Final metadata files were fetched before protocol freeze timestamp.",
                    "30+m state strata are heavily confounded by economy (both mean soul diff -17,815.9 vs neither +18,263.8).",
                    "Shrines (TitanShieldGenerator) are not exposed in live SSE; model remains offline-only.",
                ],
            },
            "browser_bulk_v1_balanced8000_and_cached_extension": {
                "source_files": [
                    "experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md",
                    "experiments/browser-bulk/browser-bulk-v1-balanced8000/final-evaluation.json",
                    "experiments/ict324-cached-extension-v1/RESULTS.md",
                    "experiments/ict324-cached-extension-v1/summary.json",
                ],
                "model_card_sha256": sha256_file(ROOT / "experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md"),
                "final_eval_sha256": sha256_file(ROOT / "experiments/browser-bulk/browser-bulk-v1-balanced8000/final-evaluation.json"),
                "cached_extension_results_sha256": sha256_file(ROOT / "experiments/ict324-cached-extension-v1/RESULTS.md"),
                "cached_extension_summary_sha256": sha256_file(ROOT / "experiments/ict324-cached-extension-v1/summary.json"),
                "candidate_sha256": "d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508",
                "predictions_sha256": "46a32470357c2de765eb281104d3a104766eed4ffe87de8394e4d5cd033006ed",
                "status": "experimental_offline_only_not_activated_availability_amended",
                "development_cohort": {"games": 8000, "snapshots": 69406, "utc_dates": 4, "purged_splits": {"fit": 3626, "tune": 981, "calibrate": 1319}, "oof_validation_games": 4000, "oof_common_9_15_20_games": 3919},
                "final_cohort": {"dataset_version": "bulk-final-balanced1200-amended-v1", "games": 1200, "utc_dates": 8, "snapshots": 10314, "common_9_15_20_games": 1180, "part130_amendment_sha256": "645ea505d08efdfaa68336226fd5766a039e00dc9cbf64bf5696f0ae2261927e"},
                "overall_pipelines_1200g": {
                    "prior": {"brier": 0.250244, "weighted_frame_acc": 0.4917},
                    "soul_lead_logistic": {"brier": 0.187988, "weighted_frame_acc": 0.7120},
                    "base": {"brier": 0.185471, "weighted_frame_acc": 0.7042},
                    "plus_death": {"brier": 0.185318, "weighted_frame_acc": 0.7043},
                    "plus_objectives": {"brier": 0.182234, "weighted_frame_acc": 0.7133},
                    "additive_both": {"brier": 0.182127, "weighted_frame_acc": 0.7130},
                    "plus_products": {"brier": 0.181991, "weighted_frame_acc": 0.7113},
                    "plus_raw_item_events": {"brier": 0.182038, "weighted_frame_acc": 0.7127},
                },
                "time_bands": {
                    "all_1200g": {"soul_lead": 0.187988, "base": 0.185471, "objectives": 0.182234, "additive": 0.182127, "delta": -0.005861, "match_ci95": [-0.008108, -0.003585], "day_ci95": [-0.008182, -0.003269]},
                    "0_20m_1200g": {"soul_lead": 0.224165, "base": 0.221980, "objectives": 0.221687, "additive": 0.221874, "delta": -0.002291, "match_ci95": [-0.005054, 0.000498]},
                    "20_30m_1180g": {"soul_lead": 0.154366, "base": 0.154692, "objectives": 0.151523, "additive": 0.151430, "delta": -0.002936, "match_ci95": [-0.005602, -0.000401]},
                    "30_40m_956g": {"soul_lead": 0.114734, "base": 0.114863, "objectives": 0.103434, "additive": 0.102544, "delta": -0.012190, "match_ci95": [-0.016892, -0.007903]},
                    "40_plus_m_291g": {"soul_lead": 0.137323, "base": 0.135713, "objectives": 0.114496, "additive": 0.113400, "delta": -0.023923, "match_ci95": [-0.039152, -0.008706]},
                    "30_plus_m_956g": {"soul_lead": 0.102726, "base": 0.103662, "objectives": 0.090280, "additive": 0.089191, "delta": -0.013535, "match_ci95": [-0.018462, -0.009045]},
                },
                "post_hoc_exact_cutoffs_common_1180g": {
                    "9m": {"soul_lead": 0.228920, "base": 0.225923, "objectives": 0.225223, "additive": 0.225415, "delta_vs_soul": -0.003505, "match_ci95": [-0.007497, 0.000253]},
                    "15m": {"soul_lead": 0.198719, "base": 0.199343, "objectives": 0.198286, "additive": 0.198477, "delta_vs_soul": -0.000242, "match_ci95": [-0.003529, 0.002761]},
                    "20m": {"soul_lead": 0.169385, "base": 0.169498, "objectives": 0.168550, "additive": 0.168484, "delta_vs_soul": -0.000901, "match_ci95": [-0.003497, 0.001514]},
                },
            },
        },
        "budget_accounting": {
            "hard_cap_bytes": 20000000000,
            "api_ledger_downloaded_bytes": 840126053,
            "browser_charged_or_reserved_bytes": 6506000000,
            "combined_incoming_bytes": 7346126053,
            "additional_workspace_bytes": 4841307357,
            "basis": "decoded_payload_bytes_conservative",
        },
    }


def write_supporting_files():
    files_dir = OUT / "files"
    files_dir.mkdir(parents=True, exist_ok=True)

    summary = build_research_summary()
    (files_dir / "ict336-research-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8", newline="\n"
    )

    csv_rows = [
        ["study_id", "display_name", "target", "cadence", "cohort_summary", "primary_metric", "metric_direction", "model_score", "baseline_name", "baseline_score", "paired_delta_or_note", "activation_status"],
        ["ict324-639fit-9m", "ICT 324 9:00 Checkpoint (Random Forest, thr 0.45)", "team_a_win", "fixed_9m", "1000 common (639 fit / 161 val / 200 test)", "accuracy", "higher_is_better", "0.6350 (127/200)", "Hard soul-lead rule", "0.6200 (124/200)", "+1.50 pp", "frozen_in_local_desk_historical_reference"],
        ["ict324-639fit-15m", "ICT 324 15:00 Checkpoint (Logistic Regression, thr 0.50)", "team_a_win", "fixed_15m", "1000 common (639 fit / 161 val / 200 test)", "accuracy", "higher_is_better", "0.6800 (136/200)", "Hard soul-lead rule", "0.6400 (128/200)", "+4.00 pp", "frozen_in_local_desk_historical_reference"],
        ["ict324-639fit-20m", "ICT 324 20:00 Checkpoint (Random Forest + growth, thr 0.50)", "team_a_win", "fixed_20m", "1000 common (639 fit / 161 val / 200 test)", "accuracy", "higher_is_better", "0.6800 (136/200)", "Hard soul-lead rule", "0.7250 (145/200)", "-4.50 pp", "frozen_in_local_desk_historical_reference"],
        ["ict324-expanded-5879fit", "ICT 324 Expanded Main Study (9m LR / 15m LR / 20m HGB)", "team_a_win", "fixed_9_15_20m", "10616 eligible (5879 fit / 1961 val / 1176 eval / 1600* holdout)", "accuracy", "higher_is_better", "1176: 61.48%/68.62%/73.47% | 1600*: 63.38%/69.12%/72.62%", "Hard soul-lead rule", "1176: 63.10%/68.88%/74.49% | 1600*: 62.75%/68.88%/73.94%", "All 6 paired 95% CIs include 0", "published_on_ict324_research_site"],
        ["ict336-comeback-12m", "ICT 336 12:00 Comeback Model (Logistic Regression C=10)", "trailing_team_won", "fixed_12m_with_9m_lookback", "500 ranked (400 dev 5-fold / 100 reserved test, 42 comebacks)", "match_brier", "lower_is_better", "0.216533 (ROC-AUC 0.7196)", "Dummy class prior (0.335)", "0.250825 (ROC-AUC 0.5000)", "-13.67% relative Brier reduction (met 10% target)", "released_in_local_desk"],
        ["ict336-comeback-20m-exploratory", "Exploratory 9/12/15/20m Comeback Timing Study", "trailing_team_won_at_cutoff", "fixed_9_12_15_20m", "365 matched dev / 183 OOF forward validation (no final test)", "oof_validation_brier", "lower_is_better", "20m: 0.181278 vs 12m: 0.233263", "20m dummy prior (0.2787)", "0.201749", "20m-12m delta -0.051986 [-0.081565, -0.021841]; 49/183 trailing side switches", "exploratory_development_only"],
        ["live-v2-20261119-ranked500", "Continuous Live-v2 (80-feature LR C=0.1 + sigmoid cal)", "team_a_win", "continuous_5s_and_transitions", "500 ranked (300 fit / 50 tune / 50 cal / 100 test, 91984 test frames)", "match_balanced_frame_brier", "lower_is_better", "0.200224 [0.1709, 0.2311] (raw 0.182462; no-inv 0.199796)", "Soul-lead logistic (1 feature)", "0.173285 [0.1574, 0.1912]", "Paired delta +0.026939 [+0.002772, +0.054120] (lost to baseline)", "active_locally_experimental_only_not_production_approved"],
        ["ldo-v1", "LDO-v1 5-Step Death & Objectives Ladder (Step 4 Additive HGB)", "team_a_win", "continuous_5s_and_transitions", "1018 ranked across 9 UTC days (612 fit / 102 tune / 102 cal / 202 final, 190332 frames)", "match_balanced_frame_brier", "lower_is_better", "All: 0.192216 | 30+m (166g): 0.10182 | 40+m (61g): 0.09545", "Soul-lead logistic (1 feature)", "All: 0.191571 | 30+m: 0.11277 | 40+m: 0.13263", "All paired 95% match CIs include 0; protocol & confounding caveats", "exploratory_offline_only"],
        ["browser-bulk-v1-balanced8000", "Browser-Bulk Multi-Date Candidate (Additive +Death +Objectives)", "team_a_win", "coarse_snapshots_180_300s", "8000 dev (4 UTC dates; purged 3626/981/1319) / 1200 availability-amended final (8 UTC dates, 10314 rows)", "match_balanced_frame_brier", "lower_is_better", "All: 0.182127 | 30+m (956g): 0.089191 | 40+m (291g): 0.113400", "Soul-lead logistic (1 feature)", "All: 0.187988 | 30+m: 0.102726 | 40+m: 0.137323", "All delta -0.005861 [-0.008108, -0.003585]; post hoc 9/15/20m (1180g) CIs span 0", "offline_candidate_not_activated_shrines_unavailable_live"],
    ]
    with (files_dir / "ict336-model-comparison.csv").open("w", encoding="utf-8", newline="\n") as fp:
        writer = csv.writer(fp, lineterminator="\n")
        writer.writerows(csv_rows)

    notes_md = """# ICT 336 — Study Notes, Model Status & Provenance Digest

Verified **22 November 2026 (Asia/Bangkok)**. This public-safe digest accompanies the ICT 336 static project showcase and summarizes the verified findings from the private ICT 336 repository (`SaltyLem0n/deadlock-coaching-dashboard`) and its companion ICT 324 research site (`https://saltylem0n.github.io/deadlock-early-game/`).

## 1. Local Application Boundary

- This website is a **static information showcase**. The interactive prediction and coaching desk runs strictly on local loopback (`http://127.0.0.1:8765/` when started via `.\\Start.ps1`).
- Stable team identities: **Hidden King** (`team_a` / live team `2` / metadata `Team0`) and **The Archmother** (`team_b` / live team `3` / metadata `Team1`). Legacy *Amber Hand* / *Sapphire Flame* aliases map to these stable identities.
- Manual coach settings (focus team, 14 searchable hero role tags, and optional core-item milestones) drive rule-based comeback playbook cards only. They **never** alter machine-learning inputs or apply manual win-probability bonuses or penalties.

## 2. Separated Studies & Verified Metrics

1. **Frozen ICT 324 Checkpoints (`9:00`, `15:00`, `20:00`)**:
   - The local desk embeds the preserved 639-fitting / 161-validation / 200-test benchmark bundles (`models/checkpoint-9.joblib` Random Forest thr `0.45`: `127/200 = 63.5%` vs `62.0%` hard soul-lead rule; `checkpoint-15.joblib` Logistic Regression thr `0.50`: `136/200 = 68.0%` vs `64.0%`; `checkpoint-20.joblib` Random Forest + growth thr `0.50`: `136/200 = 68.0%` vs `72.5%`).
   - On 22 November 2026, ICT 324 promoted its chronological `5,879`-fitting / `1,961`-validation study (`10,616` unique eligible matches across `7,840` dev, `1,176` previously evaluated, and `1,600*` additional holdout matches present in prior `acquired_match_ids`) to the main ICT 324 study; all six paired 95% match-bootstrap intervals against the hard soul-lead rule include zero.
2. **Released ICT 336 12-Minute Comeback Model (`model/comeback_pipeline.joblib`)**:
   - Predicts `trailing_team_won` for whichever side trails on souls at `12:00`, using `soul_deficit` at 12:00 and `deficit_change_3min` (`9:00 -> 12:00`).
   - Selected Logistic Regression (`C = 10.0`) across five 40-match chronological validation folds (`400` development matches; validation Brier `0.1935` vs dummy `0.2169`).
   - Evaluated once on `100` reserved final-test matches (`42` comebacks, `58` losses): Brier **`0.216533`** vs dummy **`0.250825`** (**`13.67%` relative Brier reduction**, meeting the predeclared 10% target; ROC-AUC **`0.7196`** vs `0.5000`).
   - The separate exploratory `9/12/15/20m` comeback timing check (`experiments/comeback-20m/results.json`, `365` matched dev / `183` OOF validation games) is development-only (`20m` Brier `0.181278` vs `12m` `0.233263` and `20m` dummy `0.201749`; trailing side switched between 12m and 20m in `49/183` games).
3. **Experimental Continuous Model (`live-v2-20261119-ranked500`)**:
   - Uses 80 causal features (`1` time, `50` economy/KDA/rank/growth, `11` death/respawn, `18` inventory/unspent) across `500` completed ranked games from 18 Nov 2026 (`300` fit / `50` tune / `50` calibrate / `100` final test; `458,305` retained frames; `91,984` test frames).
   - On the 100-match final test, full calibrated Logistic Regression (`C = 0.1`) scored **`0.200224`** match-balanced Brier (`95% CI [0.170870, 0.231120]`), **worse** than the 1-feature soul-lead logistic baseline (**`0.173285`**, `95% CI [0.1574, 0.1912]`; paired difference **`+0.026939`**, `95% CI [+0.002772, +0.054120]`).
   - Sigmoid calibration worsened raw Brier (`0.182462 -> 0.200224`), and removing inventory/unspent slightly lowered Brier (`0.199796`). Active locally for experimental testing only (`production_approved: false`).
4. **Exploratory Late-Game Death & Objectives Study (`ldo-v1`)**:
   - `1,018` combined ranked matches across 9 UTC days (`612` fit / `102` tune / `102` calibrate / `202` final test from a 52-minute window on 19 Nov 2026; `190,332` final frames).
   - Overall (`0-40+m`), Step 4 Additive (`0.192216`) and Step 5 Products (`0.192653`) trailed soul-lead logistic (`0.191571`). While `30+m` (`0.10182` vs `0.11277`, `n=166`) and `40+m` (`0.09545` vs `0.13263`, `n=61`) point estimates favored Step 4, independent Codex review confirmed that **all listed paired 95% match-bootstrap intervals include zero**, development boundaries lacked outcome-availability purging, final metadata receipts predated protocol freeze, and `30+m` state strata are heavily confounded by economy (`both` mean soul diff `-17,815.9` vs `neither` `+18,263.8`). Offline-only.
5. **Multi-Date Browser-Bulk Candidate (`browser-bulk-v1-balanced8000`) & Post Hoc Cutoff Extension (`ict324-cached-extension-v1`)**:
   - `8,000` development games (`69,406` coarse snapshots across 4 UTC dates; `created_at`-purged `3,626` fit / `981` tune / `1,319` calibrate) and `1,200` availability-amended final games across 8 UTC start dates (`24 Oct-4 Nov 2026`, `10,314` snapshots; pre-scoring Part 130 replacement disclosed).
   - Additive (`+Death +Objectives`) calibrated Brier **`0.182127`** vs soul-lead logistic **`0.187988`** (paired difference **`-0.005861`**, match 95% CI **`[-0.008108, -0.003585]`**, start-day 95% CI **`[-0.008182, -0.003269]`**), with the largest reductions concentrated in `30+m` (`0.089191` vs `0.102726`, `n=956`) and `40+m` (`0.113400` vs `0.137323`, `n=291`) observations with historical objective features.
   - In the post hoc exact `9:00 / 15:00 / 20:00` cutoff check on the `1,180` common final games, all three paired 95% match CIs between additive and soul-lead logistic span zero (`9m: -0.003505 [-0.007497, +0.000253]`, `15m: -0.000242 [-0.003529, +0.002761]`, `20m: -0.000901 [-0.003497, +0.001514]`).
   - Remains **offline and not activated** because historical objectives include Shrine and Patron states unavailable in the verified live objective SSE contract.
"""
    (files_dir / "ict336-study-notes.md").write_text(notes_md, encoding="utf-8", newline="\n")

    attribution_md = """# UI Sources, Asset Attribution & Provenance

**Independent Academic Project · No Valve Affiliation:** This website (`ICT 336 — Predicting Comebacks in Ranked Deadlock`) and the companion `ICT 324` research showcase are independent academic projects. They are **not** the official Deadlock Wiki and are **not affiliated with, sponsored by, or endorsed by Valve Corporation**.

## Visual Theme & Stylesheet Provenance

The visual shell, dark/brown color palette, four numbered MediaWiki Vector-Legacy stylesheets (`styles/01-vector.css` through `styles/04-templates.css`), Broadway wallpaper (`assets/9e7bc6eec86a-Broadway_01.jpg`), City Never Sleeps poster (`assets/e48092267cb2-CityNeverSleepsSteam.png`), header banner texture (`assets/6218d2ff309c-Main_header.jpeg`), font declarations, and navigation illustrations are reused from our local ICT 324 extraction of the public [Deadlock Wiki](https://deadlock.wiki/) homepage captured on **27 October 2026 (UTC)** at revision `194398`.

## License & Ownership Boundaries

- **Wiki text vs. non-text media:** The original Deadlock Wiki notice makes wiki *text* available under [Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)](https://creativecommons.org/licenses/by-sa/4.0/), **excluding non-text media and game content**. Do **not** treat CC BY-SA 4.0 as a blanket license for images, fonts, trademarks, or game assets. All ICT 336 and ICT 324 project prose, tables, charts, and dashboard screenshots are original academic project content separate from the source wiki's text.
- **Game imagery & trademarks:** *Deadlock*, hero portraits, map artwork, icons, and related trademarks belong to [Valve Corporation](https://www.valvesoftware.com/) and their respective rights holders.
- **Fonts:** Extracted webfont files — including *Valve Occult*, *Valve Pulp*, *Retail Demo*, *Forevs Demo*, *Radiance*, *Reaver*, *Inter*, *Open Sans*, and *Exo* — retain their respective original ownership, foundry terms, and source notices.
- **Asset reuse manifest:** Only assets referenced by this site's HTML and CSS dependency tree are included in `public-site/`. See [`files/asset-reuse-manifest.json`](files/asset-reuse-manifest.json) for the complete file-by-file provenance table with original relative paths, upstream source URLs, local destination paths, byte counts, and SHA-256 hashes.
"""
    (OUT / "ATTRIBUTION.md").write_text(attribution_md, encoding="utf-8", newline="\n")


def collect_needed_ict324_assets(rendered_htmls: list[str]) -> list[str]:
    css_assets = set()
    for f in sorted((OUT / "styles").glob("*.css")):
        text = f.read_text(encoding="utf-8")
        for u in re.findall(r"url\(([^)]+)\)", text):
            u = u.strip("\"' ")
            if not u.startswith("data:"):
                norm = u.replace("../assets/", "assets/")
                css_assets.add(norm)

    html_assets = set()
    for text in rendered_htmls:
        for m in re.findall(r"assets/[A-Za-z0-9_.-]+", text):
            html_assets.add(m)

    return sorted(css_assets | html_assets)


def build():
    # Regenerate only this known output directory; never follow a redirected target.
    expected_out = ROOT.resolve() / "public-site"
    if OUT.is_symlink() or OUT.resolve() != expected_out:
        raise RuntimeError(f"Refusing to replace redirected build output: {OUT}")
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "styles").mkdir(parents=True, exist_ok=True)
    (OUT / "assets").mkdir(parents=True, exist_ok=True)
    (OUT / "files" / "screenshots").mkdir(parents=True, exist_ok=True)
    (OUT / "files" / "figures").mkdir(parents=True, exist_ok=True)

    # 1. Copy 01-vector.css .. 04-templates.css byte-for-byte, and research.css + ICT 336 additions
    for css_name in ("01-vector.css", "02-gadgets.css", "03-site.css", "04-templates.css"):
        shutil.copy2(ICT324 / "styles" / css_name, OUT / "styles" / css_name)

    base_research_css = (ICT324 / "styles" / "research.css").read_text(encoding="utf-8")
    (OUT / "styles" / "research.css").write_text(
        base_research_css.rstrip() + "\n" + EXTRA_CSS.lstrip(), encoding="utf-8", newline="\n"
    )

    # 2. Copy app.js and create .nojekyll
    shutil.copy2(SOURCE / "app.js", OUT / "app.js")
    (OUT / ".nojekyll").write_text("", encoding="utf-8", newline="\n")

    # 3. Render HTML pages
    layout = Template((SOURCE / "layout.html").read_text(encoding="utf-8"))
    rendered_htmls = []
    for page, _, heading, image in PAGES:
        article = (SOURCE / f"{page}.html").read_text(encoding="utf-8").strip()
        title = "Predicting Comebacks in Ranked Deadlock | ICT 336 Project Showcase"
        description = "ICT 336 project showcase: Predicting Comebacks in Ranked Deadlock — explainable coaching desk, 12-minute comeback model, and continuous telemetry evaluation building on ICT 324 research."
        if image:
            title = f"{heading} | ICT 336 Deadlock Coaching Showcase"
            description = f"{heading} for ICT 336 — Predicting Comebacks in Ranked Deadlock."
            article = f"""<header class="page-masthead">
  <h1>{escape(heading)}</h1>
  <img src="assets/{image}" width="280" height="140" alt=""/>
</header>
{article}"""
        rendered = layout.substitute(
            page=page,
            title=title,
            description=description,
            navigation=navigation(page),
            content=article,
        )
        rendered_htmls.append(rendered)
        (OUT / destination(page)).write_text(rendered, encoding="utf-8", newline="\n")

    # 4. Copy only needed ICT 324 theme/font/style/nav assets and record manifest
    ict324_manifest = json.loads((ICT324 / "ui-asset-manifest.json").read_text(encoding="utf-8"))
    ict324_by_path = {a["path"]: a for a in ict324_manifest["assets"]}
    ict324_styles_by_path = {s["path"]: s for s in ict324_manifest.get("stylesheets", [])}

    needed_assets = collect_needed_ict324_assets(rendered_htmls)
    reuse_entries = []

    for css_name in ("01-vector.css", "02-gadgets.css", "03-site.css", "04-templates.css", "research.css"):
        rel_path = f"styles/{css_name}"
        src_file = ICT324 / rel_path
        dst_file = OUT / rel_path
        upstream = ict324_styles_by_path.get(rel_path, {}).get(
            "source", "Adapted ICT 324 / ICT 336 project stylesheet"
        )
        reuse_entries.append({
            "category": "stylesheet",
            "original_relative_path": f"ict324/{rel_path}",
            "upstream_source": upstream,
            "destination_path": rel_path,
            "bytes": dst_file.stat().st_size,
            "sha256": sha256_file(dst_file),
            "byte_identical_to_ict324": sha256_file(src_file) == sha256_file(dst_file),
        })

    for rel_asset in needed_assets:
        src_file = ICT324 / rel_asset
        dst_file = OUT / rel_asset
        shutil.copy2(src_file, dst_file)
        meta = ict324_by_path.get(rel_asset, {})
        actual_sha = sha256_file(dst_file)
        expected_sha = meta.get("sha256")
        if expected_sha and actual_sha != expected_sha:
            raise AssertionError(f"Asset hash mismatch for {rel_asset}: {actual_sha} != {expected_sha}")
        reuse_entries.append({
            "category": "theme_asset",
            "original_relative_path": f"ict324/{rel_asset}",
            "upstream_source": meta.get("source", "https://deadlock.wiki/"),
            "destination_path": rel_asset,
            "bytes": dst_file.stat().st_size,
            "sha256": actual_sha,
        })

    # 5. Copy reviewed ICT 336 screenshots and figures
    for src_rel, dst_rel, note in SCREENSHOT_SOURCES:
        src_file = ROOT / src_rel
        dst_file = OUT / dst_rel
        shutil.copy2(src_file, dst_file)
        reuse_entries.append({
            "category": "dashboard_screenshot",
            "original_relative_path": f"ict336/{src_rel}",
            "upstream_source": "Local ICT 336 recorded-playback / synthetic UI fixture verification capture (privacy-safe)",
            "description": note,
            "destination_path": dst_rel,
            "bytes": dst_file.stat().st_size,
            "sha256": sha256_file(dst_file),
        })

    for src_rel, dst_rel, note in FIGURE_SOURCES:
        src_file = ROOT / src_rel
        dst_file = OUT / dst_rel
        shutil.copy2(src_file, dst_file)
        reuse_entries.append({
            "category": "research_chart",
            "original_relative_path": f"ict336/{src_rel}",
            "upstream_source": "Saved ICT 336 deterministic evaluation / evidence notebook plot",
            "description": note,
            "destination_path": dst_rel,
            "bytes": dst_file.stat().st_size,
            "sha256": sha256_file(dst_file),
        })

    # 6. Write supporting downloads and ATTRIBUTION.md
    write_supporting_files()

    # 7. Write asset-reuse-manifest.json
    manifest_payload = {
        "schema_version": "ict336-asset-reuse-manifest-1",
        "generated_by": "python site-src/build.py",
        "theme_source": "https://deadlock.wiki/",
        "theme_captured_at_utc": ict324_manifest["captured_at_utc"],
        "theme_source_revision": ict324_manifest["source_revision"],
        "license_notice": "Deadlock Wiki text is available under CC BY-SA 4.0, excluding non-text media and game content. Do not treat CC BY-SA 4.0 as a blanket license for images, fonts, or trademarks. Deadlock game content and trademarks belong to Valve Corporation; fonts retain their original ownership and source notices.",
        "total_copied_entries": len(reuse_entries),
        "total_copied_bytes": sum(e["bytes"] for e in reuse_entries),
        "entries": reuse_entries,
    }
    manifest_json = json.dumps(manifest_payload, indent=2) + "\n"
    (OUT / "files" / "asset-reuse-manifest.json").write_text(manifest_json, encoding="utf-8", newline="\n")
    (SOURCE / "asset-reuse-manifest.json").write_text(manifest_json, encoding="utf-8", newline="\n")
    print(f"Built public-site/ with {len(PAGES)} HTML pages and {len(reuse_entries)} tracked assets/stylesheets.")


if __name__ == "__main__":
    build()
