# Execution status — ICT 324 / ICT 336 GOAL

Goal: two clear course repositories, shared local artifacts under SCHOOL DOCs, browser bulk acquisition within 20 GB, and a corrected larger-data experiment. Codex implemented repository organization, shared storage, browser development acquisition, training/freeze, Sections 1–22 of the notebook, and the initial availability-amendment guard. On **20 November 2026**, the user explicitly handed completion to **Antigravity (AGY, Gemini 4 Neon)**, which implemented the nested amendment-aware import adapter, executed the one-shot availability-amended final evaluation, ran the separate numerical recount, generated final plots/model card, and appended/executed Section 23 of the evidence notebook. No independent human reviewer participated.

## Current state

**COMPLETED (availability-amended final evaluation delivered; local dashboard and active model unchanged).** All eight final files from `final-browser-batch-v3.json` (seven original primary parts 124–129, 131 plus rebuilt suffix-0 Part 130 under `final-source-availability-amendment-v1.json`) passed intake and were evaluated once against the frozen `browser-bulk-v1-balanced8000` candidate (`d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508`). All 14 frozen source/dependency files remain unchanged. The app remains local on its original `live-v2` active model (`production_approved: false`); no activation or public hosting occurred.

- [x] Two canonical repositories, preserved ICT324 history/website URLs, and no bulky Git uploads.
- [x] Three immutable shared model exports, tested configuration/restore helpers, and legacy-data registrations.
- [x] Browser pilot and 8,000 eligible ranked development games spanning 21.96 days, within budget.
- [x] Provider-record-marker-purged main/nested forward partitions (historical public API visibility unverified), fit-only preprocessing, separate calibration and frozen candidate before final acquisition.
- [x] Full-precision development predictions, development model card, separate numerical/source recount and executed notebook evidence.
- [x] Fresh **availability-amended** final sample of **1,200 games** across **8 UTC start dates** (`2026-10-24` to `2026-11-04`, 150/day, 10,314 actual frames), excluding all 98,684 previously acquired IDs (`bulk-final-balanced1200-amended-v1`).
- [x] Final calibrated/raw/fixed-family comparisons, paired whole-match & start-day uncertainty, descriptive context strata, separate numerical recount (`max Brier diff 5.55e-17`), final model card/plots, and executed notebook Section 23 with HTML/figure verification.
- [x] Original 600 predictions exact, 22 protected artifacts unchanged, 284 static ICT324 files byte-identical, active pointer unchanged, recorded runtime and read-only observation of an advancing existing live session.

## Canonical repositories and shared store

- ICT324: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`; https://github.com/SaltyLem0n/deadlock-early-game . Original Git history is preserved at the root, and284static files remain byte-identical after a site rebuild. The old website folder is an ignored compatibility snapshot without nested Git metadata. Migration commit5e9f5d1 is pushed.
- ICT336: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`; https://github.com/SaltyLem0n/deadlock-coaching-dashboard , private. The code/small-evidence source is synced through the pre-fit commits; subsequent experiment evidence is committed separately after review.
- Shared: **`D:\SCHOOL DOCs\Deadlock Shared`**. Checkpoint/comeback/continuous exports are byte copies, not refits. Both courses resolve the checkpoint export; a separate batched recount reproduces all600probabilities/decisions with maximum difference0.0. `validation/shared-migration-verification.json`.

## Current experiment

Candidate: **`browser-bulk-v1-balanced8000`**. Source commit with exact frozen bytes: `8360f7cf5422edb5490cb0b8cd8b91d540a569e3`. Frozen at19November2026 18:15:41UTC. Candidate hash/protocol/source verification: `validation/bulk-balanced8000-freeze-verification.json`.

The active dataset is `bulk-development-balanced8000-v1`:8,000games/69,406actual observations,2,000per UTC date on27September,6October,13October and19October. All four development transfers are settled. Earlier1,000/day and6,000-game versions remain immutable feasibility evidence. The uniform2,000/daycap was selected before fitting/final outcomes; four dates over nearly22days are still limited temporal coverage. Zero sampled games overlap4,484IDs inventoried from existing non-browser sources. Final exclusions cover all98,684known acquired IDs, including unsampled raw browser records.

Main purged fit/tune/calibrate support: **3,626/981/1,319games**. All five nested plans retain both classes. The main selected family is HGB with15leaves for each of the six feature ladders. Separate code verified the12serialized LR/HGB family pipelines' preprocessing/calibration row contracts. `experiments/browser-bulk/browser-bulk-v1-balanced8000/` contains the protocol, fold/split IDs, selection, hashes and development review. Model binaries and prediction CSVs stay local in Shared.

On4,000forward-validation games, calibrated additive Brier is **0.187236**, versus **0.190583** for the same-cohort soul-lead baseline. This is development evidence on only two validation dates; it is not final accuracy or broad patch/day validation. Objective-containing pipelines account for most of the difference. Calibration policy/settings remain frozen even though raw development Brier is slightly lower. See the development model card and plot.

## Evidence and capability limits

- 22 new importer/feature/purge/training/acquisition/timing/end-to-end/exclusion tests pass, plus the external-workspace accounting test. The end-to-end test uses1,000synthetic games and dummy estimators in a temporary directory; it is implementation evidence only. The existing206-test suite passed after shared-path changes.
- A separate raw-source recount on60games representing all four dates checked13,572input values exactly. Death_details histories undercount some cumulative snapshot deaths, so the candidate uses changes between actual observed death-count snapshots, retaining their interval. Remaining timers/current alive state are unsupported. Transaction counts do not establish owned slots/component-adjusted power spikes.
- Metadata cadence varies. At20m7,871games have observations but0have the actual17m lookback; the exact matched9/12/15/20comeback comparison is unsupported. No missing observation is fabricated. `validation/bulk-balanced8000-timing-coverage.json`.
- The original22protected artifacts, active pointer, ICT324 notebook and LDO-v1 experiment are unchanged. The stopped QA recorded demo reached39:20 with12players. Read-only inspection of the user's existing match140248287 confirmed an advancing live clock and changing original-model predictions; no connect/stop action or latency/reconnect/objective-parity claim was made.
- The evidence notebook currently includes Section21acquisition/preservation and Section22frozen development results. Run All stays offline, with no model refits or new final predictions. Final results require a later evidence section.

The source interpretation addendum qualifies the frozen protocol: `created_at` is a database-record marker rather than proven public-visibility time. Boundary margins are quantified separately. The optional raw item-event arm may include abilities and is not a verified shop-inventory experiment. The primary additive model excludes it. No frozen setting or source hash changed.

## Final availability-amended evaluation & budget (20 November 2026)

- **Nested import adapter:** Implemented `deadlock_live/bulk/amended_importer.py` (8 GB DuckDB spill cap with 8.5 GB disk headroom for the 8-file batch; AST parity verified against frozen `importer.py` and `evaluation.py`; bit-exact `0.0` synthetic scoring parity; tested adapter committed as `52c008c` before scoring; preflight saved in `validation/final-amended-evaluation-preflight-v2.json`). Prior failed logs (`final-evaluation-log.txt`, `final-evaluation-amended-retry-log.txt`) are preserved; successful execution log is `final-evaluation-amended-retry2-log.txt`.
- **Availability-amended final cohort (`bulk-final-balanced1200-amended-v1`):** **1,200 fresh games / 8 UTC start dates** (`2026-10-24`, `10-26`, `10-27`, `10-29`, `10-30`, `11-01`, `11-02`, `11-04`, 150 each) / **10,314 actual frames**, 0 overlap with 98,684 previously acquired IDs. Disclosed as **availability-amended** (rebuilt Part 130 suffix 0 `20261119T203300Z-48bfa20500e9-0.parquet`, amendment SHA256 `645ea505d08efdfaa68336226fd5766a039e00dc9cbf64bf5696f0ae2261927e`); no byte/row equivalence to original Part 130 claimed.
- **Headline final metrics:**
  - All times (`1,200g / 8d / 10,314f`): `p_additive_cal` Brier **0.182127** (raw `0.181546`, AUROC `0.8001`, weighted frame acc `71.30%`, ECE `0.02382`) vs `p_soul_lead` **0.187988** -> delta **-0.005861**, match 95% CI `[-0.008108, -0.003585]`, start-day 95% CI `[-0.008182, -0.003269]`.
  - Time bands: `0-20m` null (delta `-0.002291`, CIs span zero); `20-30m` `-0.002936`; `30+m` (`956g`) **0.089191 vs 0.102726** (`-0.013535`, match CI `[-0.018462, -0.009045]`); `40+m` (`291g`) **0.113400 vs 0.137323** (`-0.023923`).
  - Incremental features: objective history accounts for nearly the entire gain (`+Objectives - Base = -0.003237` overall, `-0.013382` at `30+m`), confirmed in both fixed LR (`-0.003003`) and fixed HGB (`-0.003344`). Overall incremental deltas for **death-change alone** (`-0.000153`), **explicit product columns** (`-0.000136`), and **unclassified raw item/ability events** (`-0.000089`) have 95% CIs spanning zero.
- **Recount, reports & notebook:** `analysis/review_browser_bulk.py` verified 1,200 games / 10,314 frames, all 14 frozen source hashes, amendment/adapter hashes, and purging (`max Brier diff 5.55e-17`). Final plots and `MODEL_CARD.md` generated and visually inspected. `ICT336 Deadlock Code and Evidence.ipynb` rebuilt & executed offline with Section 23 (**63 cells / 32 code cells / 0 errors / 14 embedded PNGs**, 22 protected artifacts unchanged).
- **Budget & disk:** Combined incoming API + browser charges/reservations **7.343819876 GB / 20.0 GB** (`12.656 GB` remaining); additional workspace **4.835399560 GB / 20.0 GB** (`15.165 GB` remaining, `warning_80_percent: false`). No candidate activation or public hosting occurred.
