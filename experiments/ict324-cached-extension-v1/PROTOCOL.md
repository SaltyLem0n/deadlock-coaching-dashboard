# Cached-Only Extension Analysis Protocol (`ict324-cached-extension-v1`)

**Declared before computing new cutoff scores.**  
**Status:** Post hoc analysis of already examined frozen prediction cohorts. This is **not** a preregistration of the original `browser-bulk-v1-balanced8000` experiment, **not** a fresh untouched test, and **not** authorization for new match downloads, live probes, model training/refits, recalibration, threshold tuning, arm re-selection, or model activation. The separate Phase B larger-evaluation draft (`experiments/phase-b-larger-eval/protocol-draft-v1.json`) remains unchanged with all acquisition/training/activation flags set to `false`.

## 1. Frozen Inputs & Provenance
- **Frozen candidate:** `browser-bulk-v1-balanced8000` (`candidate.joblib` SHA256 `d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508`).
- **Final examined predictions:** `D:\SCHOOL DOCs\Deadlock Shared\datasets\bulk-final-balanced1200-amended-v1\frozen-final-predictions.csv.gz` (SHA256 `46a32470357c2de765eb281104d3a104766eed4ffe87de8394e4d5cd033006ed`; availability-amended Part 130 replacement documented in `final-source-availability-amendment-v1.json`).
- **Development out-of-fold predictions:** `D:\SCHOOL DOCs\Deadlock Shared\datasets\bulk-development-balanced8000-v1\browser-bulk-v1-balanced8000-development-predictions.csv.gz` (SHA256 `c018c7aafa29cc6e01acac57ab159db10055ffccb182daa39a76f775cc32c860`). Included **only** after verifying that 100% of rows belong strictly to the 5 expanding chronological validation folds (`validation_ids`, zero training/in-sample rows).

## 2. Exact Inclusion, Cutoff & Matching Rules
- Verify unique `(match_id, observed_seconds)` rows, constant `team_a_win` per `match_id`, finite probabilities in `[0, 1]`, manifest hashes, and zero overlap between selected development and final match IDs.
- Recount original all-time, `0-20`, `20-30`, `30-40`, `40+`, and `30+` match-balanced Brier directly from saved probabilities without estimator inference.
- **Exact checkpoint cuts:** `observed_seconds == 540` (9:00), `900` (15:00), and `1200` (20:00). **Zero interpolation, zero backfilling, zero lookahead**, and no labeling of earlier frames as exact.
- Report **both** available-case populations per cutoff and the exact **common-game intersection** across all three cutoffs, comparing all arms on identical rows within each population.

## 3. Frozen Arms, Baselines & Threshold Rule
- **Primary selected arm (preserved unchanged regardless of post hoc point estimates):** `p_additive_cal`.
- **Primary comparison arms:** `p_soul_lead`, `p_base_cal`, `p_death_cal`, `p_objectives_cal`, `p_additive_cal`.
- **Predeclared raw sensitivity table:** `p_base_raw`, `p_death_raw`, `p_objectives_raw`, `p_additive_raw` (never used to switch raw vs. calibrated).
- **Separate secondary optional table:** `p_products_cal`, `p_transactions_cal` (retaining raw unclassified item/ability event limitations).
- **Distinct baseline identity:** `p_soul_lead` in the continuous browser study is **`SoulLeadLogisticBaseline`** (1-feature logistic regression on `net_worth_diff`). The original ICT 324 study used a deterministic hard soul-leader sign rule. These are separate baselines on separate cohorts and are never merged.
- **Classification rule at single-cutoff rows:** Fixed `0.5` probability threshold with `p >= 0.5` predicting `team_a_win = 1`. No threshold optimization. Original ICT 324 frozen cutoffs/thresholds remain untouched.

## 4. Metrics & Exploratory Paired Uncertainty
- At each cutoff (1 row per game): Brier score, accuracy, confusion counts (`TP`, `FP`, `TN`, `FN`), F1, and AUROC (only when both outcome classes exist).
- **Joint game bootstrap (common cohort):** Seed `336`, `2,000` replicates resampling games jointly across `540s`, `900s`, and `1200s` for all six predeclared paired comparisons (`p_additive_cal - p_soul_lead`, `p_base_cal - p_soul_lead`, `p_death_cal - p_base_cal`, `p_objectives_cal - p_base_cal`, `p_additive_cal - p_base_cal`, `p_additive_cal - p_objectives_cal`).
- **Date-cluster sensitivity bootstrap:** Seed `336`, `2,000` replicates resampling UTC start-day clusters (`8` dates in final cohort; `23` dates in dev OOF cohort), explicitly disclosing the small 8-date support.
- All post hoc intervals are labelled **exploratory** with multiple comparisons disclosed, distinct from the unchanged original primary all-time evaluation.
