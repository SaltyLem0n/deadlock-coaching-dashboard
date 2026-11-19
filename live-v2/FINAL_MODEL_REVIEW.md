# Independent Real-Model Review — `live-v2-20261119-ranked500`

**Reviewer mode:** Read-only code, protocol, manifest, receipt, and test-log audit (no edits to code/data/models/manifests, no Python execution, no network calls, no final-test rerun).  
**Release status observed:** `evaluated_experimental` (`production_approved: false`; `live-v2/active-model.json` currently `active: false`, `allow_experimental: false`).  
**Goal status:** **Not declared complete here.** Per [LIVE_V2_PLAN.md](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/LIVE_V2_PLAN.md), the root coordinator makes the final scope/completion decision.

---

## 1. Executive Verdict

- **Pipeline correctness:** **No concrete implementation defect was found** in the data-splitting, fit-only preprocessing, candidate selection, separate calibration, match-balanced weighting, cluster bootstrap, ablation isolation, or test-once guard logic across [deadlock_live/v2/training.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py), [deadlock_live/v2/model.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/model.py), and [deadlock_live/v2/semantics.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/semantics.py).
- **Why the model failed the production gate (`0.2002` vs `0.1733`):** The negative result reflects **ordinary small-partition calibration variance + linear over-parameterization on 300 matches**, not a software bug:
  1. **Calibration intercept drift (`+0.8909`):** `SigmoidCalibrator` was fitted strictly on the 50-match `calibrate` split, which happened to have `team_a_win_rate = 0.64` (vs `0.47` in `fit`, `0.58` in `tune`, `0.50` in `test`). Fitting an unconstrained intercept on 50 matches shifted every log-odds upward toward `Hidden King` (`Team0`), increasing 10-bin ECE from `0.0383` (uncalibrated) to `0.1301` (calibrated) and test Brier from `0.182462` to `0.200224`.
  2. **Uncalibrated 80-feature LR (`0.182462`) also trailed `soul_lead_logistic` (`0.173285`):** Even before calibration, the selected `lr_c_0.1` model (160 preprocessed columns, asymmetric side weights, non-zero intercept) had lower AUROC (`0.7936` vs `0.8179`) and worse Brier across all five time bands (`0-9` through `30+`) than the symmetric zero-intercept 1-feature `soul_lead_logistic` baseline.
  3. **Negative/null ablations:** `without_inventory` (`0.199796`) slightly beat `full_calibrated` (`0.200224`; paired 95% CI `[-0.005439, +0.004436]`), and `without_death_respawn` (`0.201064`) differed by `+0.000841` (95% CI `[+0.000315, +0.001395]`).

---

## 2. Protocol & Implementation Verification

| Check | Status | Code & Artifact Evidence |
| --- | --- | --- |
| **Chronological match-grouped split** | Verified | `assign_chronological_match_splits()` ([training.py#L845-L955](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L845-L955)) partitions 500 unique matches as `fit=300`, `tune=50`, `calibrate=50`, `test=100` ([frozen_protocol.json#L126-L173](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/frozen_protocol.json#L126-L173)). Precommitted `deterministic_order` applied with 1 documented `fit\|tune` timestamp tie (`2026-11-18T13:03:13+00:00`, `139640499` vs `139640502`) and zero match-ID overlap. |
| **Candidate selection only on `tune`** | Verified | `_fit_stage_in_memory()` ([training.py#L2001-L2031](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2001-L2031)) fits all 5 approved candidates (`lr_c_0.1`, `lr_c_1.0`, `lr_c_10.0`, `hgb_leaves_15`, `hgb_leaves_31`; `seed=42`) on `fit` and calls `select_best_candidate()` on `tune` match-balanced Brier (`0.213503` for `lr_c_0.1`, vs `0.216615`, `0.217810`, `0.224240`, `0.228961` in [candidate_selection.json#L41-L222](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/candidate_selection.json#L41-L222)). `test` is never constructed in `_fit_stage_in_memory()`. |
| **Calibration only on `calibrate` (50 matches)** | Verified | `SigmoidCalibrator` ([model.py#L929-L1024](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/model.py#L929-L1024)) fits strictly on `cal_raw` ([training.py#L2034-L2036](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2034-L2036)) using `weights_match_balanced`. [model_manifest.json#L928-L938](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/model_manifest.json#L928-L938) confirms `fit_row_count: 46354` and `fit_weight_sum: 50.0`. |
| **Test-once & reuse guards** | Verified | `evaluate_final_test()` ([training.py#L2632-L2637](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2632-L2637)) raises `FinalTestAlreadyEvaluatedError` if `final_test_receipt.json` exists; `fit_and_select()` and `freeze_protocol()` raise `CheckpointReuseError`; `_verify_frozen_protocol_consistency()` ([training.py#L1926-L1974](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L1926-L1974)) enforces dataset, schema, semantics, and code hashes. |
| **Per-match weighting & cluster bootstrap** | Verified | `build_split_data()` ([training.py#L476-L489](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L476-L489)) assigns `1 / n_frames_in_match`; within-band evaluations recompute `1 / n_frames_in_match_within_band` via `_within_slice_match_balanced_weights()` ([training.py#L1472-L1477](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L1472-L1477)). `compute_match_cluster_bootstrap()` ([training.py#L1480-L1665](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L1480-L1665)) resamples unique matches (`n_bootstrap=1000`, `seed=42`, `1000` valid replicates) and applies match multiplicity consistently to both match-balanced and row-weighted metrics, including `roc_auc_score` (`mult_sub * w_mb[mask]`). |
| **Comparison & ablation isolation** | Verified | `ClassPriorBaseline` (`0.47`) and zero-intercept `SoulLeadLogisticBaseline` (`scale=16721.55`, `slope=1.8197`, `0.5` on tie) fit strictly on `fit` ([training.py#L2051-L2055](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2051-L2055)). Ablations refit `lr_c_0.1` on `fit` and calibrate on `calibrate` ([training.py#L2059-L2079](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2059-L2079)) with zero feedback into candidate selection. |
| **Feature allowlist, denylist, & zero-fabrication** | Verified | `FULL_FEATURE_ORDER` contains 80 causal features (`time`: 1, `economy_kda_core`: 50, `death_respawn`: 11, `inventory_unspent`: 18; expanded to 160 LR columns via `<col>__is_missing` indicators in `FitOnlyPreprocessor`, [model.py#L774-L896](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/model.py#L774-L896)). `FORBIDDEN_FEATURE_KEYS` / `FORBIDDEN_FEATURE_PATTERNS` ([model.py#L191-L259](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/model.py#L191-L259)) strictly block labels, IDs, `duration_s`, `final_*`, all 14 manual coaching roles, and coach item milestones. Unknown inventory/unspent/life stays `NaN` (`zero_imputation_forbidden: true`). |

*(Informational note, non-defect: `evaluate_final_test()` loads ablation bundles with `verify_manifest=False` at [training.py#L2680](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2680), which is safe because lines `L2678-L2682` already verify exact SHA-256 against `model_manifest.json` and `protocol_hash` against `frozen_protocol.json`.)*

---

## 3. Held-Out Final Test Results & Interpretation (`100` Matches / `91,984` Frames)

### Overall Comparison ([MODEL_CARD.md](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md#L25-L33), [final_test_receipt.json#L847-L7841](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/final_test_receipt.json#L847-L866))

| Model | Match-Bal Brier (95% CI) | Row-Wt Brier | Match-Bal LogLoss | Match-Bal AUROC | Match-Bal Acc (Frame) | 10-Bin ECE (MB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| **Full calibrated (`lr_c_0.1`)** | `0.2002` `[0.1709, 0.2311]` | `0.2027` | `0.5741` | `0.7936` | `0.6740` | `0.1301` |
| **Full uncalibrated (`lr_c_0.1`)** | `0.1825` `[0.1615, 0.2042]` | `0.1887` | `0.5278` | `0.7936` | `0.6967` | `0.0383` |
| **Baseline: `class_prior` (`0.47`)** | `0.2509` `[0.2449, 0.2569]` | `0.2515` | `0.6950` | `0.5000` | `0.5000` | — |
| **Baseline: `soul_lead_logistic`** | `0.1733` `[0.1574, 0.1912]` | `0.1770` | `0.5064` | `0.8179` | `0.7233` | `0.0227` |
| **Baseline: `soul_lead_sign`** | `0.2748` `[0.2333, 0.3191]` | `0.2841` | `9.4294` | `0.7250` | `0.7233` | — |
| **Ablation: `without_death_respawn`** | `0.2011` `[0.1713, 0.2321]` | `0.2035` | `0.5762` | `0.7919` | `0.6722` | `0.1309` |
| **Ablation: `without_inventory`** | `0.1998` `[0.1719, 0.2299]` | `0.2021` | `0.5734` | `0.7962` | `0.6716` | `0.1294` |

### Key Analytical Findings

1. **Frame-level accuracy caveat:** `0.6740` is **match-balanced frame accuracy** across 91,984 frame rows (`1 / n_frames_in_match`), **not** single-decision winner accuracy over 100 unique matches.
2. **Paired Brier delta vs `soul_lead_logistic`:** `full_calibrated - soul_lead_logistic = +0.026939` match-balanced (95% CI `[+0.002772, +0.054120]`), excluding zero (`soul_lead_logistic` is significantly better on match-balanced Brier; row-weighted delta `+0.025691`, 95% CI `[-0.000746, +0.054106]`).
3. **Why calibration degraded performance (`0.182462` -> `0.200224`):**
   - In `calibrate` (`n=50` matches), `team_a_win_rate = 0.64`, so `SigmoidCalibrator` learned `slope = 1.004560`, `intercept = +0.890898` ([model_manifest.json#L931-L932](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/model_manifest.json#L931-L932)).
   - On `test` (`team_a_win_rate = 0.50`), every single decile bin (`0` through `9`) of `full_calibrated` over-predicted `Team0` win probability (`mean_predicted > empirical_win_rate` in all 10 bins; e.g., bin `[0.6, 0.7)` predicted `0.6548` vs empirical `0.4693`, bin `[0.7, 0.8)` predicted `0.7467` vs empirical `0.5566`; [final_test_receipt.json#L996-L1127](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/final_test_receipt.json#L996-L1127)).
4. **Why uncalibrated `lr_c_0.1` (`0.1825`) still trailed `soul_lead_logistic` (`0.1733`):**
   - Across every time band, `full_uncalibrated` had worse Brier and lower AUROC than `soul_lead_logistic`:
     - `0-9` (`100` matches): Brier `0.2483` vs `0.2434`, AUROC `0.5491` vs `0.5911`
     - `9-15` (`99` matches): Brier `0.2298` vs `0.2161`, AUROC `0.6717` vs `0.7226`
     - `15-20` (`98` matches): Brier `0.1949` vs `0.1765`, AUROC `0.7771` vs `0.8208`
     - `20-30` (`98` matches): Brier `0.1474` vs `0.1321`, AUROC `0.8755` vs `0.8966`
     - `30+` (`84` matches): Brier `0.0794` vs `0.0767`, AUROC `0.9632` vs `0.9651`
   - Fitting an unconstrained linear model across 160 collinear/indicator features on `300` effective matches (sum of weights `= 300.0`) introduced estimation variance and side-asymmetry noise compared with a symmetric, zero-intercept 1-feature logistic curve on `souls_difference` (whereas HGB overfit `fit` at `0.1456`/`0.1249` Brier and degraded to `0.2242`/`0.2290` on `tune`).
5. **Feature coverage & non-causal interpretation:**
   - Final-test coverage met expectations: `time` `100%`, `economy_kda_core` `93.24%` (`100%` outside the initial 180s lookback for `soul_growth_per_minute`), `death_respawn` `99.96%`, `inventory_unspent` `100%`.
   - **No causal claim:** Nothing in this evaluation supports claiming that buying an item or suffering a death causes a fixed probability change, nor that the 14 manual coaching role tags enter ML (`forbidden_feature_keys`).
   - Negative results must be preserved as-is; **do not** switch to raw predictions or `soul_lead_logistic` as the 80-feature model, and **do not** recommend post-hoc tuning from this held-out test.

---

## 4. Limitations & Scope of Result

1. **Extremely narrow temporal span (`~3h 50m` on one day):** All 500 matches started on `2026-11-18` between `11:04:48Z` and `14:55:17Z` (`fit`: `11:04:48Z–13:03:13Z`; `tune`: `13:03:13Z–13:28:40Z`; `calibrate`: `13:28:48Z–13:48:58Z`; `test`: `13:49:05Z–14:55:17Z`; [frozen_protocol.json#L139-L170](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/models/live-v2-20261119-ranked500/frozen_protocol.json#L139-L170)). There is zero cross-day or cross-patch evidence. *(Source-lake earliest window vs accepted cohort span is flagged for root extraction.)*
2. **Unknown match versions (`{"unknown": 500}`):** Match metadata lacked patch/version tags (`source_patches: {"unknown": 500}`), whereas [verified_semantics.json#L9](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/audit/verified_semantics.json#L9) pins `item_catalog.json` to patch `6861`.
3. **Acquisition & frame selection bias:** `93` attempted candidates failed acquisition (`job_or_http_error`, [cohort_manifest.json#L23-L25](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/cohort-500/cohort_manifest.json#L23-L25)), `10,039` frames (`468,344 -> 458,305`) were excluded for `mandatory_core_stale` (disconnected players), and `20` pilot histories were reused where naturally selected (`pilot_cache_reused_count: 20`). Downloaded budget was `300,785,337` decoded HTTP bytes against the `20,000,000,000` cap (`budget/ledger.json`), and generated dataset storage was `12,770,617,826` bytes.
4. **Heavily autocorrelated dense rows:** `CausalMatchReconstructor` (`emit_transitions=True` in [historical.py#L1390,L1681-L1704](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/historical.py#L1390)) produced `458,305` rows across `500` matches (`~917` frames/match; median spacing `1.8281s`, `p05=0.0312s`, `p95=5.0s`, `min=0.0156s`, `max=497.25s`). Effective independent sample size is strictly the match count (`300 / 50 / 50 / 100`), which explains both the wide bootstrap CIs and the high variance of the `n=50` calibration split.
5. **Semantics boundary:** `59/59` shared finalized live frames matched batch exactly with one deferred pawn-only tail (`44784` in [live-causal-runtime-parity-diagnostics.json](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/audit/live-causal-runtime-parity-diagnostics.json)); active-pause dead timers remain fail-closed.

---

## 5. Literal Reading of `LIVE_V2_PLAN.md`: Performance Gate vs Data/Coverage Insufficiency

- **What `LIVE_V2_PLAN.md` literally states:**
  - [LIVE_V2_PLAN.md#L31](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/LIVE_V2_PLAN.md#L31) requires comparing the 5 LR/HGB candidates against `class_prior` and `soul_lead` baselines, separate calibration, one-shot test evaluation, and **honestly reporting ablations and negative results**—it does **not** write a hard numeric rule requiring baseline superiority as a goal-completion condition, so a functioning `evaluated_experimental` system with preserved negative results is explicitly contemplated by the plan's reporting requirements.
  - [LIVE_V2_PLAN.md#L33](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/LIVE_V2_PLAN.md#L33) and [#L47](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/LIVE_V2_PLAN.md#L47) state: *"Insufficient data/coverage must leave the new candidate explicitly experimental and the full goal incomplete, with the exact blocker recorded"*, and *"Completion is the implemented evaluated new system, not scoreboard fields or relabeled experimental scores."*
- **Separating the two gates:**
  1. **Performance-based production promotion gate ([training.py#L2324-L2327,L2360-L2363](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/training.py#L2324-L2327)):** **Blocked** (`evaluated_experimental`, `production_approved: false`) because `full_calibrated` test Brier (`0.200224`) did not improve over `soul_lead_logistic` (`0.173285`).
  2. **Data/coverage assessment:** Nominal cohort thresholds (`500` unique matches, `7` short games `<20m`, all 4 feature groups populated with `99.96%` `death_respawn` and `100%` `inventory_unspent` on test, and `84–100` matches across all 5 time bands) **passed**, **but** the cohort has real breadth limitations (`<4h` single-day span on `2026-11-18`, `unknown` match patch versions, `93` acquisition failures, and `50`-match tune/cal variance).
- **Root decision:** Do not declare GOAL complete or alter acceptance criteria; root must decide whether an explicitly qualified `evaluated_experimental` release satisfies the course prototype scope once remaining runtime/UI/doc checks finish, or whether additional data/re-design (in a new versioned run, never mutating this frozen experiment) is required.

---

## 6. UI / Report Qualification Recommendations (If Enabled Locally for Friends' Testing)

Currently, [live_runtime.py#L590-L601,L637-L638](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/live_runtime.py#L590-L601) blocks `evaluated_experimental` unless `allow_experimental: true` in `live-v2/active-model.json`, and [web/app.js#L273-L303](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/web/app.js#L273-L303) renders an `Experimental` chip + `Experimental (not production-approved)`. If enabled locally for friends' testing:

1. **Demote "Primary" framing when experimental:** Replace or qualify `"Continuous Live v2 estimate (Primary)"` ([web/index.html#L198](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/web/index.html#L198)) with `"Continuous Live v2 estimate (Experimental · Not Production-Approved)"` when `release_status === "evaluated_experimental"`.
2. **Surface the exact benchmark and bias warning in the card/details:** Clearly state in UI detail/advanced summary and `README`/`MODEL_CARD` links:
   - Held-out Brier `0.2002` did **not** beat the `soul_lead_logistic` baseline (`0.1733`); frame-level AUROC `0.7936` / accuracy `0.6740` (frame-weighted, not 100-match call accuracy).
   - Known Platt calibration bias toward **Hidden King (`Team0`)** (`intercept = +0.8909` from a 50-match calibration slice with 64% `Team0` wins; `ECE = 0.1301`), so small soul leads can display an upward `Hidden King` lean.
   - Inventory and death features do **not** show causal or added Brier improvement (`without_inventory` `0.1998` vs full `0.2002`), and the 14 manual coaching roles / coach item milestones are **not** model inputs.
   - Trained on 500 ranked matches from a narrow `~3h 50m` window (`2026-11-18`) with `unknown` match patch versions; active-pause dead timers fail closed.
3. **Keep historical comparisons separate:** Keep ICT 324 `9/15/20` checkpoints and the `12:00` comeback model explicitly separated as historical references (`active` experimental v2 must not overwrite or masquerade as them).

---

## 7. Unrun / In-Progress Checks Explicitly Flagged

1. **Deterministic reproduction (`reproduce`):** `runtime/real-training-supervisor-status.json` was still at `"stage": "reproduce"` (`updated_at_utc: 2026-11-18T21:31:44.390271+00:00`), `runtime/real500-reproduce.log` is currently empty (0 bytes), and `reproduction_receipt.json` does not yet exist in `live-v2/models/live-v2-20261119-ranked500/`.
2. **Source-lake vs accepted-cohort exact time-span extraction:** Root must extract and document the exact start/end span of the upstream candidate lake vs the accepted 500-match cohort (`2026-11-18T11:04:48Z` to `14:55:17Z`).
3. **Post-training end-to-end demonstrations (with evaluated model active):**
   - `live-v2/active-model.json` currently has `"active": false`.
   - `live-causal-runtime-parity-diagnostics.json` records `"model_prediction_verified": false` (the 59-frame live capture proved telemetry parity, not active v2 model inference).
   - Recorded-match demonstration (e.g., `Try recorded live-model demo`) and separate **actual live-broadcast** continuous inference demonstration (including `>20m` continuous inference if applicable) with the evaluated v2 candidate have not yet been executed/captured.
4. **Final verification & documentation pass:** Existing `176` tests (`runtime/v2-full-regression-pool.log`) and `111` recorded-button focused tests (`runtime/v2-recorded-button-focused-tests.log`) passed **prior to** any post-evaluation UI qualification edits or activation; final browser desktop/mobile QA, protected-hash + 600-prediction parity check, and `README.md` / `HANDOFF` / wiki / verification report updates remain pending.
