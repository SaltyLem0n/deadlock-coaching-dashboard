# Browser data and the offline candidate

**Current status, 20 November 2026: final evaluation is complete, availability-amended, offline-only and not activated.** The 8,000-game candidate was evaluated once on 1,200 fresh games / eight UTC dates / 10,314 actual observations. Additive calibrated Brier is 0.182127 versus soul lead 0.187988, with paired game/day intervals favoring it on this cohort. All eight files are settled; no repeat download or final scoring is needed. [Results and limits](research-and-model-status.md#completed-browser-data-final-evaluation) · [Historical acquisition sheet](final-test-downloads-browser-bulk-v1.md).

The sections below retain the procedure and earlier feasibility datasets. Code/small evidence stay in ICT336; bulky data, model binaries and predictions stay in `D:\SCHOOL DOCs\Deadlock Shared`. The dashboard still uses its original live-v2 model.

## What has actually run

The received development part116 contains 3,053 complete Ranked/Normal rosters. `bulk-development-part116-v3` samples 1,000 games/8,549 actual snapshot rows, all from 13 October 2026 UTC. It supersedes the v2 feature policy while preserving that earlier local version. It is a feasibility dataset, not the required multi-week cohort. The small part138 pilot contributes three complete ranked games; the older part0 contributes none.

All four development parts108/112/116/120 are received and settled. Their UTC match dates are27 September,6October,13October and19October. The build date in a filename must never substitute for match date. The user-supplied files108/112/120 retain generic Windows internet marks without origin URLs; this is disclosed rather than described as direct origin verification.

Their combined import with part116 is `bulk-development-threeparts-v1`:3,000 sampled games/26,000actual rows on three UTC dates, from10,414 complete ranked rosters before sampling. It spans multiple weeks but remains below the4,000development-game minimum. The per-day cap is kept to avoid treating one dense date as broad temporal coverage.

That3,000-game version is historical feasibility evidence. The active development dataset is **`bulk-development-balanced8000-v1`**, with8,000games/69,406actual rows:2,000per UTC date across the four received files, spanning21.96days. The per-date cap was raised uniformly before any model fitting/final outcomes to use more already-acquired complete games without letting one date dominate. A60-game recount representing all four dates checked13,572values exactly. The pre-fit inventory finds0overlapping sampled IDs against existing non-browser sources. Main availability-purged fit/tune/calibrate counts are3,626/981/1,319; removed games and all nested folds remain recorded.

## Receive and import development data

Download into `D:\SCHOOL DOCs\Deadlock Shared\downloads`, retaining the original filename. For each received file, from the canonical ICT336 checkout:

```powershell
.\.venv\Scripts\python.exe scripts\receive_browser_part.py development-part108-user-browser-attempt1
# Substitute112 or120 for the other reserved parts.
```

The receipt command never downloads anything. It checks the Parquet header/footer, original selected URL, browser origin where retained, hash, size and actual start-date/mode coverage, then settles the existing reservation. An already settled attempt cannot be silently reused. Failed/uncertain transfer allowances remain charged. File checks are not roster or feature parity proof.

Import all validated development sources together into a **new** immutable dataset version:

```powershell
$sharedDownloads = 'D:\SCHOOL DOCs\Deadlock Shared\downloads'
$developmentFiles = @(
  "$sharedDownloads\20261115T123200Z-a2043691971d-0.parquet",
  "$sharedDownloads\20261117T091200Z-8dbf71daa478-0.parquet",
  "$sharedDownloads\20261117T121300Z-6a819b0846b3-0.parquet",
  "$sharedDownloads\20261118T103400Z-64f660266255-0.parquet"
)
.\.venv\Scripts\python.exe -m deadlock_live.bulk.importer --version bulk-development-multiday-v1 --per-day-cap 1000 @developmentFiles
```

The command above illustrates the earlier1,000/day pilot. The active candidate's actual import used `--version bulk-development-balanced8000-v1 --max-games 8000 --per-day-cap 2000` with the same four sources. Never overwrite an existing version. Check actual eligible counts, source dates, exclusions and availability after import. Training requires at least4,000 games spanning14 days, two outcome classes, and adequate support after purging in every main/inner partition. If support is insufficient, acquire another bounded development part; do not weaken the requirement or reuse the final pool.

## Freeze the experiment before final acquisition

`experiments/browser-bulk/final-source-pool-draft.json` records **catalogue metadata only** for the proposed later source pool. It was a pre-acquisition draft; the selected batch has since been acquired and evaluated. For a future experiment, after verifying development dates, choose and record an explicit later final start-date window, review the pool and its support-only fallback order, and pass that manifest into `python -m deadlock_live.bulk.training --help`'s required options. The completed candidate's window is documented below. Do not reuse this now-examined final cohort as untouched testing for a changed model.

The selected pre-fit manifest is now `experiments/browser-bulk/final-source-selection-v1.json`:24October2026UTC inclusive to14November2026UTC exclusive. It retains primary parts124–131 and ordered support-only fallback parts132–134. These were metadata-selected sources. Import established 1,200 eligible final games across eight dates. Part130 was replaced under an explicit pre-acquisition availability amendment; the original protocol remains preserved. The selected window is later than all development starts; conservative calibration-outcome availability is purged against its lower boundary.

The trainer saves source/data hashes, feature order, grids, main partitions, outer folds, nested partitions, calibration policy, final sampling rules and descriptive strata before fitting. Initial fit/tune/calibrate fractions are60/20/20, then availability purges apply. This was chosen before fitting because the earlier75/12.5/12.5 sketch left some nested tuning partitions with fewer than30eligible games in the received development data. Every earlier-stage outcome must be available before the next decision boundary. `created_at` is a provider-record marker used as a purge proxy, including reprocessing; historical public API visibility is unverified and it can remove many otherwise eligible older games. Fit-only preprocessing and separate calibration are checked explicitly. A candidate is frozen only after selection/calibration and immutable binary export finish. No active pointer is written.

Python and numerical-library versions are recorded and checked before final import. The optional bulk requirements include the plotting dependency. A synthetic end-to-end test exercises final import/scoring, independent numerical code, report generation and refusal to rescore, using generated data and dummy estimators in a temporary directory. It is code verification, not real-model performance evidence.

The [interpretation addendum](../experiments/browser-bulk/browser-bulk-v1-balanced8000/INTERPRETATION_ADDENDUM.md) clarifies two source limits: the purge marker is a database record time rather than verified public API visibility, and unfiltered raw item events can include abilities. The primary additive pipeline excludes the raw-item arm. These clarifications do not alter the frozen model or its source hashes.

Only after `candidate-freeze.json` exists may the selected final transfers be reserved and started through the browser. The final guard checks the candidate/source/protocol hashes, source-pool order, all previously acquired match IDs, filesystem timestamps and post-freeze browser receipts. These are auditable acquisition records, not cryptographic proof that a person has never seen an outcome. Mixed-window raw labels are treated as acquired even if their rows are not sampled.

Final eligibility is at least1,000 games across at least7 UTC start dates, sampled at most150 per day and1,200 total within the frozen date window. An insufficient final batch produces a support-shortfall receipt before any scoring. Only the next predeclared fallback source may then be added for support; performance must not guide acquisition. Preserve the frozen candidate throughout.

## Evaluate once and recount saved predictions

The final evaluator saves17-digit probabilities, all compared raw/calibrated pipelines, context features, observed timestamps, weights, source/model hashes and paired whole-game/start-day uncertainty. It refuses a second final evaluation for that candidate. Raw outputs remain secondary regardless of the observed result.

After a real final evaluation exists:

```powershell
.\.venv\Scripts\python.exe analysis\review_browser_bulk.py CANDIDATE_VERSION
.\.venv\Scripts\python.exe -m deadlock_live.bulk.reports CANDIDATE_VERSION
```

The recount uses different numerical code, checks all saved Brier metrics and paired intervals, split exclusions and main/outer/inner outcome availability. Codex authored the original numerical code; AGY completed the amendment-aware path and execution/recount. This is not independent human review. The report renderer does not fit or score a model. Its model card and figures still require review and notebook execution. Numerical review and report generation have now run on the actual final results. Saved outputs are in `experiments/browser-bulk/browser-bulk-v1-balanced8000/`; full-precision probabilities remain local in Shared. Notebook Section23 records this evidence. Do not rerun final scoring for selection.

## Feature limits

- Actual shared metadata snapshots vary by source. The checked part116 sample has180- and300-second intervals;19/20 games have a20-minute observation, while0/20 have a17-minute observation. There are no fabricated five-second rows, future interpolation or invented exact lookbacks.
- On the full3,000-game development dataset,2,964games have a20-minute observation within5seconds of the cutoff, but0have the required actual17-minute lookback. Thus0games support the exact matched9/12/15/20comparison. The9/12/15eligible counts are2,995/2,992/2,986. See `validation/bulk-development-threeparts-timing-coverage.json`; this is coverage evidence, not a timing-model accuracy comparison.
- The expanded8,000-game dataset confirms the same limit:7,871have20m observations,0have17m lookbacks. Eligible9/12/15counts are7,992/7,976/7,946. `validation/bulk-balanced8000-timing-coverage.json` records the actual support and IDs; no four-cutoff accuracy comparison is claimed.
- Death-event histories undercounted snapshot deaths in134/2,088 checked player observations. The predictor therefore uses cumulative death-count changes between actual shared snapshots and retains the interval; death_details/completed durations are excluded. Remaining respawn/current alive state stays unverified.
- The frozen raw-item arm counts unclassified item/ability events rather than verified shop-only purchases/sales. Current ownership, consumed components, occupied slots and power-spike values remain unverified.
- Objective losses use positive destruction timestamps by t and the lost structure's owner. Missing history remains unknown. They are not final-mask predictors.
- Snapshot death-increase/defense states use predeclared time/economy/enemy-death-increase bins with known intervals of at most300 seconds, and cells below30 games marked sparse. They describe association; remaining timers and actual enemy availability are unsupported, and residual confounding remains.
- Brier is a probability-error measure, not an accuracy percentage. A lower point estimate is insufficient evidence of an improvement without paired uncertainty and the same-cohort baselines.

The earlier ICT324 checkpoints, ICT336 comeback model, live-v2 bundle and LDO-v1 experiment retain their own provenance and findings. A cached-only post hoc exact 9/15/20-minute cutoff analysis (`experiments/ict324-cached-extension-v1/`, summarized in [ICT 324 research extension](ict324-research-extension.md) and notebook Section 25) confirms `0` games have `17:00` snapshots and that all three exact 9/15/20 whole-match 95% CIs on the common `1,180` final games span zero (while late-game `30+m`/`40+m` objectives drive the all-time Brier gain). This workflow does not deploy a website or activate a new live model.
