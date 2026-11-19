# Independent Codex review of LDO-v1

Reviewed **19 November 2026 (Asia/Bangkok)**. Agy's original artifacts are preserved. Reproduction: `.venv\Scripts\python.exe analysis/review_ldo_v1.py` from the dashboard root. The script reads local evidence only; it does not train, collect, or generate new model predictions.

## Overall assessment: share with caveats; protocol-completion claim needs revision

Agy delivered useful isolated implementation and an honestly reported negative overall result. The saved main scores reproduce. However, **late-game improvement is a favorable point estimate, not an established improvement**, and the experiment did not satisfy all of the requested temporal/blinding safeguards. Retain this version as exploratory research; do not promote it or describe the full research protocol as satisfied.

## Independent numerical and data checks

- Recounted all **1,018 unique matches**, the **612/102/102/202** disjoint start-ordered partitions, and nine UTC start-date calendar days. The new final cohort is from **19 November, 05:07:00–05:59:45 UTC**, a narrow 52-minute start-time window; nine-day development coverage does not make this a nine-day final test. Historical patch versions remain unknown.
- Rebuilt the **1,800-ID exclusion union from its owning CSVs/manifests**, rather than trusting Agy's inventory count. Confirmed **zero final overlap**.
- Read all **202 final telemetry histories** and corresponding objective metadata. All **190,332** saved prediction rows match their underlying as-of timestamps (within the CSV's millisecond rounding), ranked labels, and pre-ending eligibility. Reconstructed the 45s/60s state groups independently from positive-time objective events and verified player life states. **30 late frames with unavailable life state** are excluded from state descriptions, consistent with Agy's report; their model rows remain, with missing-value processing.
- Recomputed match-balanced Brier from six-decimal saved probabilities. Overall differences from Agy's full-precision summary are below **0.000001**. Recomputed log loss/AUROC for the available calibrated columns. Raw step4 probabilities were not exported, so its raw Brier/calibration comparison is a reported result/code-path check, not an independent raw-prediction recount.
- The exported `weight` column is rounded to six decimals: the largest per-game sum error is **0.000603**. Our recount correctly uses exact **1 / frames in that match**, recalculated within each time band. Do not directly average all frames or trust rounded weights for exact reproduction.
- Independently resampled whole matches **1,000 times, seed 42**, using the same games for both predictions in every paired comparison. Individual frames are not independent evidence.

| Population | Games | Soul lead Brier | Base Brier | Death + objectives Brier | Explicit products Brier |
|---|---:|---:|---:|---:|---:|
| All observed times | 202 | 0.19157 | 0.19523 | 0.19222 | 0.19265 |
| 30+ minutes | 166 | 0.11277 | 0.11679 | 0.10182 | 0.10219 |
| 40+ minutes | 61 | 0.13263 | 0.13875 | 0.09545 | 0.09593 |

Brier is squared probability error, **not accuracy**; lower is better. Late-band metrics rebalance within each qualifying match, so the 30+ score is not a duration-weighted average of the 30–40 and 40+ scores.

| Paired comparison | Population | Brier difference | 95% match-bootstrap interval |
|---|---|---:|---|
| Death + objectives minus soul lead | All times | +0.00065 | [-0.00649, +0.00843] |
| Death + objectives minus soul lead | 30+ | -0.01096 | [-0.02783, +0.00702] |
| Death + objectives minus soul lead | 40+ | -0.03719 | [-0.08631, +0.00795] |
| Death + objectives minus base | 30+ | -0.01497 | [-0.03215, +0.00286] |
| Explicit products minus death + objectives | All times | +0.00044 | [-0.00009, +0.00097] |

Negative favors the first model. **Every listed paired interval includes zero.** Single-model confidence intervals alone cannot establish improvement against another model. No day-block interval is available: all final matches started on the same day, many concurrently. Match resampling does not establish robustness to future days or patches.

## Methodology findings and required interpretation

1. **High — main ladder partitions are not purged by outcome availability.** The runner sorts by start time and slices 612/102/102. Even using start + game duration without pauses (a conservative lower bound), **98 fit matches end at/after the first tuning start, and 81 tune matches end at/after the first calibration start**. No such lower-bound overlap occurs at the calibration/final boundary. These are not repeated IDs or evidence that final labels entered fitting, but the development results do not demonstrate the requested realistic forward decision process. The separate checkpoint timing function *does* implement purged expanding folds; that does not repair the main ladder. The main ladder also lacks the requested expanding-fold development uncertainty.
2. **High — final-outcome acquisition before freeze.** All **202 final metadata receipts** predate protocol freeze at **13:56:33 UTC**. `_gather_available_matches()` loads `team_a_win` before writing the protocol. Fit/tune/calibrate code paths use development data only and no final-dependent model-selection branch was found, but the stricter instruction to acquire final outcomes only after choices were frozen was not met. The timestamp and zero-ID overlap cannot prove historical human/agent label blinding. The protocol hash verifies its current contents, not an external immutable preregistration; source/data hashes were not bound into the original protocol. Our new hashes document the review-time state only.
3. **Medium — prediction gain is not a causal death penalty.** The four states have very different economies. At 30+ minutes, Team A's `both` group wins **31.09%** with frame-weighted mean soul difference **-17,815.9**, while `neither` wins **71.59%** with **+18,263.8**. Games can visit several groups; their unique-game counts must not be summed as disjoint cohorts. Our mirrored Team B recount also shows a losing-side association (`both` 28.70%), but this is the same set of games, not independent replication. No matched/economy-and-time-stratified effect estimate was delivered. The table cannot isolate the additional effect of a long respawn at comparable economy and enemy availability.
4. **Medium — interpret the feature ladder precisely.** Step4 uses HGB, which can already learn nonlinear interactions. Step5's lack of gain means **the declared explicit product columns did not improve the selected model's observed score**. It does not establish that death and objectives do not interact in gameplay. Comparing step4 with step1 also changes the selected family (HGB versus LR); this is a comparison of selected pipelines under a common grid, not a pure fixed-estimator feature effect. Steps1–5 hold inventory features out consistently. No new item-specific effectiveness claim follows.
5. **Medium — live evidence is incomplete, with some overstatement in the receipt.** The saved 250-event probe reports observed `barrack`, `t2`, and `t3` rows. Five tables were queried, but the counts do not independently demonstrate rows for `t1` or `core`; listing all five as `verified_live_entities` overstates this capture. The runner hard-codes the BossKilledEvent/ObjectiveMaskEvent zero-initial-row statement; that query is not performed by `live_parity.py`, and a separate raw live-event capture for it was not found among these experiment artifacts. Missing shrine/bootstrap/reconnect parity is sufficient to keep the candidate **offline-only**. This probe does not prove those fields are unavailable throughout the API.
6. **Medium — secondary timing evidence has less reproducibility than the main ladder.** The purged development timing code is inspectable and the saved aggregate reports 753 eligible / 377 validation games, 110 trailing-side switches, and 20m LDO Brier0.1776 versus own dummy0.1960. Its per-match predictions, eligible IDs and fold membership were not exported, so this review has **not independently recounted its 377-game metrics or fitted it again**. The reported 9.39% is relative Brier skill, not a 9.39-point accuracy increase. Later checkpoint targets and comeback prevalence differ, with eight minutes less intervention time than12m.
7. **Low — synthetic examples are illustrative only.** The code overwrites selected coordinates of a median feature vector while leaving other dependent economy/death variables unchanged. The resulting percentages are not verified feasible counterfactual states or measured event effects. Do not use them as a numerical recommendation or proof of a causal penalty.

## Checks, preserved state and artifacts

Codex reran `tests.test_ldo_experiment`: **6/6 pass**. `python -m deadlock_live verify-models` reproduced all **600/600** original checkpoint scores/decisions. All **22** previously protected artifacts are unchanged. The review also hashes the current active-model pointer, ledger, LDO sources, protocol, summary and predictions and checks they remain unchanged through its run. Global budget at review: **837,819,876 / 20,000,000,000 bytes**, zero active reservations. No extra network usage, model refits or model activation occurred during this review.

- Machine-readable recount, paired intervals and review-time hashes: `audit.json`.
- Reconstructed Team A and Team B state tables, including distinct frame/match weighting: `recounted-state-strata.csv`.
- Independent code: `analysis/review_ldo_v1.py` at project root.
- Notebook: `ICT336 Deadlock Code and Evidence.ipynb`, Section20; static HTML in `validation/notebook/`.

## Next experiment requirements

Keep LDO-v1 unchanged and treat its final outcomes as now examined. Before fitting a successor, freeze source/data/feature/calibration rules, use outcome-availability purging throughout the main ladder and expanding development folds, export full-precision probabilities/fold IDs (including timing), add comparable-economy/time/enemy-alive subgroup analysis, and collect a **fresh final cohort across multiple later days**. Reserve final labels until choices are frozen. A valid result may be null. Any live candidate still needs observed objective bootstrap, shrine/phase coverage, reconnect recovery and live/offline parity. No automatic model promotion is justified by this review.
