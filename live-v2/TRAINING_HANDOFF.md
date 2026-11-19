# Stage D Handoff — Offline Time-Aware Live v2 Trainer & Serving Adapter

**Status:** Implementation complete (offline code + synthetic unit/integration tests only). Real-data training, real calibration, and final test evaluation remain **blocked** pending verified capability/pilot/500-match empirical proof.

**Execution note:** Sandbox Python execution was denied for this agent, so Codex must execute the exact verification commands below inside the workspace `.venv` (Python 3.14 / `scikit-learn==1.9.1`).

---

## 1. Owned Files Created (Zero Protected Artifact Edits)

- `deadlock_live/v2/model.py` — Shared causal feature schema/allowlist/denylist, `assemble_causal_features()`, `FitOnlyPreprocessor` (LR fit-only weighted median + missing indicators + scaling; HGB fit-only native NaN + missing indicators; never imputes unknown inventory as zero), `SigmoidCalibrator` (Platt logit-sigmoid on separate calibration partition only), `CoveragePolicy`, `PredictionResult`, and `LiveV2ModelAdapter`.
- `deadlock_live/v2/training.py` — Non-recursive `load_dataset()` adapter, `load_and_validate_semantics_manifest()`, `assign_chronological_match_splits()`, `validate_fit_feature_groups()`, exact 5-candidate grid & LR-favored tie-breaker, `ClassPriorBaseline`, `SoulLeadLogisticBaseline` / `predict_soul_lead_sign_baseline` (exact `0.5` on tie), fixed-hyperparameter ablations, 10-bin calibration, 5-band match-cluster bootstrap (`seed=42`), 4-stage pipeline (`freeze_protocol`, `fit_and_select`, `evaluate_final_test`, `reproduce_final_test`), unified `train()`, `MODEL_CARD.md` renderer, and standalone CLI `python -m deadlock_live.v2.training`.
- `tests/test_v2_training.py` — Offline `unittest` suite on synthetic causal match fixtures covering eligibility, `<20m` inclusion, forbidden fields, zero-fabrication conflict, chronological grouping & boundary ties, `1 / n_frames` match-balanced weights, fit-only preprocessing & leakage isolation, calibration isolation, missing/constant groups fail-closed, LR tie-break, checkpoint reuse guard, one-shot final test guard, deterministic reproduction parity, continuous `>20m` (`20-30`, `30+`) serving coverage, exact team/opponent complement, availability/staleness/extrapolation gates, and production CLI anti-bypass guards.
- `live-v2/TRAINING_HANDOFF.md` — This handoff receipt.

Untouched protected scope: `deadlock_live/cli.py`, `deadlock_live/v2/{budget,schema,decoding,historical,live_probe,__init__}.py`, `live-v2/protocol.json`, `models/`, `model/`, `data/`, `examples/`, and `D:\SCHOOL DOCs\ICT 324`.

---

## 2. Exact Commands for Codex (`.venv` Python 3.14 / `scikit-learn==1.9.1`)

Run from `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`:

### A. Static compile + zero-side-effect import check
```powershell
.\.venv\Scripts\python.exe -m py_compile deadlock_live\v2\model.py deadlock_live\v2\training.py tests\test_v2_training.py
.\.venv\Scripts\python.exe -c "import deadlock_live.v2.model as m, deadlock_live.v2.training as t; print('OK features:', len(m.FULL_FEATURE_ORDER), 'candidates:', [c.candidate_id for c in t.build_candidate_grid()])"
```

### B. Run Stage D unit & integration test suite
```powershell
.\.venv\Scripts\python.exe -m unittest -v tests\test_v2_training.py
```

### C. Inspect standalone CLI help (confirm no `min-matches` / synthetic bypass flags)
```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2.training --help
.\.venv\Scripts\python.exe -m deadlock_live.v2.training freeze --help
.\.venv\Scripts\python.exe -m deadlock_live.v2.training fit --help
.\.venv\Scripts\python.exe -m deadlock_live.v2.training finalize --help
.\.venv\Scripts\python.exe -m deadlock_live.v2.training reproduce --help
.\.venv\Scripts\python.exe -m deadlock_live.v2.training train --help
```

### D. Future Production Execution Commands (ONLY after >=500 real verified matches & real `verified_semantics.json` exist)

Do **not** run these until all pending real-data gates in Section 5 pass:

```powershell
# 1. Freeze dataset, chronological 60/10/10/20 split, feature schema, semantics, and code hashes BEFORE final test
.\.venv\Scripts\python.exe -m deadlock_live.v2.training freeze `
  --dataset-dir "live-v2\cohort-500\matches" `
  --semantics-manifest "live-v2\audit\verified_semantics.json" `
  --version "v2-2026-11-prod1" `
  --tie-policy group_ties `
  --seed 42

# 2. Fit all 5 candidates on fit, select by tune match-balanced Brier, calibrate on calibrate (never touches test)
.\.venv\Scripts\python.exe -m deadlock_live.v2.training fit `
  --dataset-dir "live-v2\cohort-500\matches" `
  --semantics-manifest "live-v2\audit\verified_semantics.json" `
  --version-dir "live-v2\models\v2-2026-11-prod1"

# 3. Evaluate frozen held-out final test ONCE (writes final_test_receipt.json + MODEL_CARD.md; reruns blocked)
.\.venv\Scripts\python.exe -m deadlock_live.v2.training finalize `
  --dataset-dir "live-v2\cohort-500\matches" `
  --version-dir "live-v2\models\v2-2026-11-prod1" `
  --n-bootstrap 1000

# 4. Deterministic hash + prediction parity reproduction (non-mutating verification)
.\.venv\Scripts\python.exe -m deadlock_live.v2.training reproduce `
  --dataset-dir "live-v2\cohort-500\matches" `
  --semantics-manifest "live-v2\audit\verified_semantics.json" `
  --version-dir "live-v2\models\v2-2026-11-prod1"
```

---

## 3. Schema Adapter & Feature Alignment (`load_dataset` & `assemble_causal_features`)

### Input directory & per-match JSON contract
`load_dataset(dataset_dir)` lists direct `*.json` files from `dataset_dir` (or direct `*.json` inside `dataset_dir/matches` if `dataset_dir` only holds top-level manifests). Recursive scanning is intentionally disabled.

Each per-match JSON file aligns directly with `PilotCollector` output in `deadlock_live/v2/historical.py`:
- Top-level keys: `match_id`, `metadata`, `samples`.
- `metadata` eligibility gates (fail-closed, NO `>20m` survival filter):
  - `match_mode == "Ranked"`, `game_mode == "Normal"`, `match_outcome == "TeamWin"`, `not_scored != True`
  - `winning_team in ("Team0", "Team1")` — label `team_a_win` is derived **only** from completed `winning_team` (`Team0 -> 1` Hidden King, `Team1 -> 0` The Archmother) and verified against `team_a_win` if present.
  - `duration_s > 0` (short `< 1200s` games explicitly retained).
  - `start_time_utc + duration_s <= retrieved_at_utc`.
  - 12 players (6 `Team0`, 6 `Team1`), 12 distinct non-negative `player_slot`s, `distinct_accounts is True`, zero PII keys (`account_id`, `steam_id`, `player_name`, `persona`).
- `samples` causality gates:
  - Strictly increasing `observed_seconds` with `0.0 <= observed_seconds < duration_s` (no post-game totals).
  - Shared `assemble_causal_features()` validates every sample against the explicit allowlist and denylist.

### Exact Allowlisted Feature Groups (80 features total)
1. **`time` (1):** `elapsed_seconds`
2. **`economy_kda_core` (50, 1:1 with `historical._compute_features`):**
   - `team_a_{souls,kills,deaths,assists}`, `team_b_{souls,kills,deaths,assists}`, `{souls,kills,deaths,assists}_difference`
   - `team_a_soul_spread`, `team_b_soul_spread`
   - `team_{a,b}_rank_{1..6}_{souls,soul_share,soul_growth_per_minute}` (growth is legitimately `None` before `180s`)
3. **`death_respawn` (11):**
   - `team_{a,b}_alive_count`, `alive_count_difference`, `team_{a,b}_dead_count`
   - `team_{a,b}_respawn_total_s`, `respawn_total_s_difference`
   - `team_{a,b}_dead_unavailable_souls`, `dead_unavailable_souls_difference`
4. **`inventory_unspent` (18):**
   - `team_{a,b}_owned_item_count`, `owned_item_count_difference`
   - `team_{a,b}_owned_item_value`, `owned_item_value_difference`
   - `team_{a,b}_owned_tier_{1..4}_count`, `owned_tier_3_plus_difference` (derived causally by `assemble_causal_features` from `sample["players"][*]["inventory"]["tier_counts"]` strictly when all 6 players on that side have `availability == "verified"` and `tier_counts is not None`)
   - `team_{a,b}_unspent_souls`, `unspent_souls_difference`

### Diagnostic Keys vs Hard Denylist
- Safe non-feature diagnostics from `historical._compute_features` (`is_paused`, `team_{a,b}_{unspent_souls,alive,inventory}_known_count`) are retained in `AssembledFeatureRow.diagnostics` and excluded from `X`.
- Explicit denylist fails closed (`FeatureValidationError`) on labels (`team_a_win`, `winning_team`, `winner`, `label`, `target`), IDs/PII (`match_id`, `account_id`, `steam_id`, `persona`, `player_name`), post-game/duration/future columns (`duration_s`, `remaining_duration`, `final_*`, `future_*`, `next_*`, `post_game`), manual roles (`manual_roles`, `role_tags`, `hero_roles`), coach item targets (`coach_item_targets`, `core_item_milestones`, `intended_items`), and legacy heuristic probabilities.
- If `players` shows unverified inventory/life/unspent for any player on a side while flat `features` supplies a fabricated value (e.g. `0`), `assemble_causal_features()` fails closed with a conflict error.

---

## 4. Required `verified_semantics.json` Contract

Production training refuses to start unless `--semantics-manifest` points to a JSON file matching `schema_version == "live-v2-semantics-1"` with `"synthetic_fixture": false` and `verified: true` + `verification_status: "verified"` + non-empty `source_reference` + non-empty `empirical_proof` (`proof_summary`, `verified_fields`) for all four groups (`time`, `economy_kda_core`, `death_respawn`, `inventory_unspent`), plus:
- `death_respawn.clock_basis` in `{"server_time_seconds", "paused_adjusted_server_time", "match_elapsed_seconds", "remaining_seconds"}` and non-empty `death_respawn.life_state_mapping`.
- `inventory_unspent.inventory_encoding` (non-empty dict) and explicit boolean `inventory_unspent.slot_positions_available`.

---

## 5. Modeling, Evaluation, and Serving Guarantees

- **Chronological splits:** Match-grouped 60% `fit` / 10% `tune` / 10% `calibrate` / 20% `test`, sorted by `(start_time_utc, match_id)`. Default `tie_policy="group_ties"` keeps equal-timestamp boundary tie groups wholly inside one split (falling back to documented `deterministic_order` only if needed to preserve class balance).
- **Sample weighting:** Exact `1 / n_frames_in_match` (`weights_match_balanced`) for fitting, tuning, calibration, and primary reporting, plus `row_weighted` reported alongside every metric; within each time band, match-balanced weights use `1 / n_frames_in_match_within_band`.
- **Candidates (exact 5):**
  - `lr_c_0.1`, `lr_c_1.0`, `lr_c_10.0`: `LogisticRegression(C=..., solver="lbfgs", max_iter=1000, random_state=42)` + fit-only weighted median imputation + `<col>__is_missing` indicators + fit-only weighted standardization.
  - `hgb_leaves_15`, `hgb_leaves_31`: `HistGradientBoostingClassifier(max_leaf_nodes=..., max_iter=200, learning_rate=0.05, l2_regularization=1.0, early_stopping=False, random_state=42)` + fit-only native `np.nan` pass-through + `<col>__is_missing` indicators.
- **Selection & Calibration:** Minimum match-balanced tuning Brier; ties within `1e-12` favor LR over HGB, then lower `C` (`0.1 < 1.0 < 10.0`) or fewer leaves (`15 < 31`). Monotonic logit-sigmoid `SigmoidCalibrator` fitted strictly on `calibrate` (never CV, never `test`).
- **Baselines & Ablations:** Fit-partition `class_prior`, zero-intercept `soul_lead_logistic` (exact `0.5` on tie), and non-parametric `soul_lead_sign` (`>0 -> 1.0, <0 -> 0.0, ==0 -> 0.5`). Fixed selected class/hyperparameters refit on `fit` and calibrated on `calibrate` for `without_death_respawn` and `without_inventory` with zero feedback into full-model selection. No manual death/item penalties.
- **Final Test Receipt & Model Card:** Evaluated once into `final_test_receipt.json` (storing all metrics, 10-bin calibration, 5 time bands `0-9`, `9-15`, `15-20`, `20-30`, `30+`, match-cluster bootstrap 95% CIs with `seed=42`, null coverage, negative results, and every test prediction) plus `MODEL_CARD.md`. Reruns blocked (`FinalTestAlreadyEvaluatedError`); deterministic verification runs via `reproduce` only when all frozen hashes match.
- **Serving Adapter (`LiveV2ModelAdapter`):** Verifies `bundle_sha256` against `model_manifest.json`, returns continuous `prob_team_a` (`Hidden King`) and exact complement `prob_team_b = 1.0 - prob_team_a` (`The Archmother`) with `coached_team` mapping, model version, `release_status`, coverage/staleness/extrapolation gates, and no legacy checkpoint class-threshold call.

---

## 6. Pending Real-Data Proof Required Before Real Training

1. Completed capability audit (`openapi.json`, `/v1/matches/demo/schema`, upstream `deadlock-api` parser inspection) proving exact wire shapes and column semantics.
2. Empirical death/respawn proof on completed-match and live-broadcast data verifying `m_lifeState` enum values, `m_flRespawnTime` clock basis, pause handling, and observer-pawn linkage stability (`TimingSemanticsSpec`).
3. Empirical inventory proof verifying `m_vecAbilityUpgradeState__m_ItemID` and `__m_nUpgradeInfo` packing/ownership bits against an official shop item catalog (`UpgradeInfoSpec` + `ItemCatalog`), distinguishing purchases, sales, upgrades, consumed components, and abilities, and verifying `unspent_souls` coverage.
4. Reviewed 20-match ranked pilot receipt confirming bytes-per-match within the 20 GB hard cap, `<20m` short-game inclusion, non-null coverage, and usable variation for all required groups.
5. Full `>= 500` unique completed ranked match cohort collected under the durable budget ledger, accompanied by a non-synthetic `verified_semantics.json` referencing the actual audit and pilot artifacts.
6. Live-broadcast feature parity verification showing the live SSE path feeds `assemble_causal_features()` with the same verified semantics as historical playback.

---

## 7. Precision-Contract Fix & Focused Source Review (Post Initial Codex Test Run)

### Root Cause Resolved (`max_abs_diff = 1.701e-10 > 1e-10`)
- Initial Codex run (`tests.test_v2_training`) passed 10/11 tests and failed reproduction parity at `1.701e-10 > 1.0e-10` because `SoulLeadLogisticBaseline.to_manifest_dict()` rounded `scale` to 6 decimals / `slope` to 8 decimals and `ClassPriorBaseline.to_manifest_dict()` rounded `fit_match_balanced_prior` to 8 decimals; `evaluate_final_test()` consumed those rounded manifest values while `reproduce_final_test()` evaluated unrounded in-memory fitted values.
- **Fixes applied (without loosening `REPRODUCTION_MAX_ABS_TOL = 1e-10`):**
  - Preserved exact IEEE-754 floats in `to_manifest_dict()` / `to_dict()` for all learned parameters across `ClassPriorBaseline`, `SoulLeadLogisticBaseline` (including `l2_reg` and `clip_eps`), `SigmoidCalibrator`, `FitOnlyPreprocessor`, and `CoveragePolicy`, as well as exact float `compute_point_metrics()` (so `TUNE_TIE_TOLERANCE = 1e-12` operates without 8-digit metric quantization) and `test_predictions.observed_seconds`. Display rounding remains isolated to `MODEL_CARD.md`.
  - Added `ClassPriorBaseline.from_manifest_dict()` and `SoulLeadLogisticBaseline.from_manifest_dict()` so both `evaluate_final_test()` and `reproduce_final_test()` execute baselines through the exact same frozen parameter contract.
  - Added per-key reproduction diagnostics (`max_abs_diff_by_key`, `worst_prediction_key`, `parameter_abs_diffs`) in `reproduce_final_test()` and tightened manifest/bundle cross-checks (`protocol_hash`, `dataset_files_hash`, `split_manifest_hash`, `feature_schema_hash`, `semantics_manifest_hash`) in `evaluate_final_test()` and `LiveV2ModelAdapter.load()`.
  - Added `test_baseline_and_manifest_roundtrip_preserve_exact_float_contract` in `tests/test_v2_training.py` (12 tests total) to catch manifest float truncation directly.

### Focused Source Review Summary
- **Data pipeline guards / split isolation / label leakage:** Verified non-recursive loader, strict Ranked+Normal+TeamWin+12-slot+12-account checks, `<20m` inclusion, `winning_team`-only labels, forbidden-key + zero-fabrication fail-closed checks, match-grouped chronological splits, and zero `test` access during `freeze`/`fit`.
- **Test-once state / LR-HGB params / calibration fit-only:** Verified `CheckpointReuseError` & `FinalTestAlreadyEvaluatedError`, exact 5-candidate LR/HGB grid (`seed=42`, LR-favored tie-break), fit-only preprocessing, and `calibrate`-only `SigmoidCalibrator`.
- **Feature availability / export-serving parity / 0 network:** Verified all-null new features remain strictly gated (`FeatureVerificationError` + `SemanticsVerificationError`), `LiveV2ModelAdapter` enforces bundle/manifest SHA+protocol parity and availability/time gates, and zero network calls (`0` download bytes) exist anywhere in Stage D modules.
- **Pending real-data gate:** Data-agent clock-offset and inventory semantic fixes remain in progress; current real all-null new features stay production-gated, with no real training/final test until `>= 500` verified matches exist.

### Codex Re-Verification Command
```powershell
.\.venv\Scripts\python.exe -m py_compile deadlock_live\v2\model.py deadlock_live\v2\training.py tests\test_v2_training.py
.\.venv\Scripts\python.exe -m unittest tests.test_v2_training -v
```

