# GOAL 1 Handoff (`ict324-cached-extension-v1`) -> GOAL 2

**Completed:** 2026-11-20 (Asia/Bangkok)  
**Scope:** Cached-only post hoc evaluation of frozen `browser-bulk-v1-balanced8000` predictions. **Zero** new downloads, **zero** live probes, **zero** refits/recalibration/threshold tuning, **zero** model activation, **zero** edits to coaching UI or frozen artifacts.

## 1. Authoritative Outputs & Provenance
- **Protocol (declared before cutoff computation):**
  - `experiments/ict324-cached-extension-v1/protocol.json`
  - `experiments/ict324-cached-extension-v1/PROTOCOL.md`
- **Reusable offline analysis command:** `python analysis/ict324_cached_extension.py` (reads Shared root from `shared-config.json`, zero network/inference).
- **Aggregate reviewable artifacts (Git-safe):**
  - `experiments/ict324-cached-extension-v1/summary.json`
  - `experiments/ict324-cached-extension-v1/RESULTS.md`
  - `experiments/ict324-cached-extension-v1/support_and_missingness.csv`
  - `experiments/ict324-cached-extension-v1/feature_capability_matrix.json` & `feature_capability_matrix.md`
  - `experiments/ict324-cached-extension-v1/plots/cached_extension_brier_and_cutoffs.png`
- **Per-game common-cutoff extracts & bootstrap arrays (local Shared storage, outside Git):**
  - `D:\SCHOOL DOCs\Deadlock Shared\datasets\ict324-cached-extension-v1\manifest.json`
  - `final-common-9-15-20-predictions.csv.gz`, `dev-oof-common-9-15-20-predictions.csv.gz`, `final-common-bootstrap-replicates.npz`, `dev-oof-common-bootstrap-replicates.npz`
- **Unit tests:** `tests/test_ict324_cached_extension.py` (4/4 passed).

## 2. Verified Key Numbers & Approved Factual Wording (Claim-to-Source)

1. **Unchanged Primary All-Time & Late-Game Recount (`summary.json -> all_time_and_band_recount`, max diff `5.55e-17` vs. `final-evaluation.json`):**
   - Availability-amended final cohort (`1,200` ranked/normal games, `8` UTC start dates `2026-10-24`–`2026-11-04`, `10,314` actual snapshots; Part 130 replacement documented in `final-source-availability-amendment-v1.json`):
   - **All timestamps (`n=1,200`):** `p_additive_cal` Brier `0.182127` vs. `p_soul_lead` (`SoulLeadLogisticBaseline`) `0.187988`, delta `-0.005861` (saved whole-match 95% CI `[-0.008108, -0.003585]`, saved 8-day cluster CI `[-0.008182, -0.003269]`).
   - **Late game `30+m` (`n=956` games, `2,006` frames):** `0.089191` vs. `0.102726`, delta `-0.013535` (match CI `[-0.018462, -0.009045]`); `+Objectives` (`0.090280`) drives almost all of the gain over `Base` (`0.103662`).
   - **Late game `40+m` (`n=291` games, `452` frames):** `0.113400` vs. `0.137323`, delta `-0.023923` (match CI `[-0.036950, -0.012474]`).
2. **Post Hoc Exact 9:00 / 15:00 / 20:00 Cutoffs (`summary.json -> final_cutoff_analysis`, fixed `0.5` threshold with `p >= 0.5` tie rule, zero interpolation/backfill):**
   - Exact availability: `1,198` (9:00), `1,189` (15:00), `1,180` (20:00); **common intersection: `1,180` identical games**; exact `17:00` (`1020s`): **`0` games**.
   - **9:00 (`n=1,180`):** `p_additive_cal` Brier `0.225415` (`63.90%` acc, F1 `0.6321`, AUROC `0.6825`) vs. `p_soul_lead` `0.228920` (`63.22%` acc, F1 `0.6371`, AUROC `0.6775`); paired Brier delta `-0.003505`, exploratory 95% match CI `[-0.007497, +0.000253]` (spans zero), 8-date CI `[-0.006052, -0.000879]`.
   - **15:00 (`n=1,180`):** `p_additive_cal` Brier `0.198477` (`69.83%` acc, F1 `0.6931`, AUROC `0.7629`) vs. `p_soul_lead` `0.198719` (`68.98%` acc, F1 `0.6914`, AUROC `0.7650`); paired Brier delta `-0.000242`, match CI `[-0.003529, +0.002761]` (spans zero).
   - **20:00 (`n=1,180`):** `p_additive_cal` Brier `0.168484` (`74.92%` acc, F1 `0.7508`, AUROC `0.8308`) vs. `p_soul_lead` `0.169385` (`74.58%` acc, F1 `0.7483`, AUROC `0.8292`); paired Brier delta `-0.000901`, match CI `[-0.003497, +0.001514]` (spans zero).
   - Incremental `+Death delta - Base` spans zero at every cutoff (`9:00 -0.000109`, `15:00 -0.000284`, `20:00 +0.000581`).
3. **Strictly Out-of-Fold Development Validation Cutoffs (`summary.json -> development_oof_cutoff_analysis`):**
   - Verified 100% validation-only lineage (`4,000` games across 5 expanding chronological folds; exact `3,995 / 3,964 / 3,919`; common `3,919`; exact 17:00 = `0`; only 2 UTC start dates so date-cluster CI omitted as degenerate).
   - On common `3,919` games, `p_additive_cal - p_soul_lead` is `-0.000499` at 9:00 (`[-0.002854, +0.001987]`), `+0.001159` at 15:00 (`[-0.000942, +0.003170]`), and `+0.001546` at 20:00 (`[-0.000426, +0.003537]`) — reinforcing that early/mid-game gains over soul lead are NOT established at 9/15/20, whereas late-game objective progression (`30+m`/`40+m`) drives the historical all-time gain.

## 3. Mandatory Limitations & Wording Rules for GOAL 2 & GOAL 3
- **Never merge baselines:** `p_soul_lead` in `browser-bulk-v1` is `SoulLeadLogisticBaseline`; original ICT 324 used a deterministic hard soul-leader sign rule.
- **Never pool or rank cross-study metrics:** Keep Original ICT 324 (`1,000` mixed-queue games, 200-game test accuracy `63.5%/68.0%/68.0%`), `live-v2-20261119-ranked500` (negative comparison on its own 100-game 5s demo test: Brier `0.200224` vs. `0.173285`), `LDO-v1` (exploratory offline-only; paired intervals span zero + protocol caveats), and `browser-bulk-v1-balanced8000` (`1,200` ranked/normal coarse-snapshot games) strictly separate.
- **No causal respawn/item claims:** Bulk data lacks remaining respawn timers, alive availability, and verified owned inventory slots (raw `items.*` includes ability records).
- **No live activation claim:** Full historical objectives arm includes Shrines and Patron phase (`shrines_available=False`, `patron_phase_available=False` live), and live SSE currently proves observed standing structures (`completeness_verified=False`).

## 4. Verification Checks Run & Files Changed in GOAL 1
- `python analysis/ict324_cached_extension.py`: passed (`max_abs_brier_diff_vs_saved = 5.55e-17`, 0 network/refits).
- `python -m unittest tests.test_ict324_cached_extension -v`: **4/4 passed**.
- `python handoffs/ict324-extension-20261120/verify_frozen_research.py`: **passed** (`exact_predictions=600`, `protected_artifacts_unchanged=22`, `frozen_source_files_unchanged=14`, `browser_candidate_unchanged=true`, `active_pointer_unchanged=true`).
- Pre-edit `scripts/verify_shared_migration.py`: **passed** (`284` static site files byte-identical, `600/600` exact predictions).
- **Changed/created files (local, uncommitted):**
  - `analysis/ict324_cached_extension.py`
  - `tests/test_ict324_cached_extension.py`
  - `experiments/ict324-cached-extension-v1/{protocol.json,PROTOCOL.md,summary.json,RESULTS.md,support_and_missingness.csv,feature_capability_matrix.json,feature_capability_matrix.md,plots/cached_extension_brier_and_cutoffs.png,HANDOFF.md}`
  - Shared local-only: `D:\SCHOOL DOCs\Deadlock Shared\datasets\ict324-cached-extension-v1\{manifest.json,final-common-9-15-20-predictions.csv.gz,dev-oof-common-9-15-20-predictions.csv.gz,final-common-bootstrap-replicates.npz,dev-oof-common-bootstrap-replicates.npz}`
