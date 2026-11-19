# Live v2 final implementation status

Updated 2026-11-18T22:53:22.438659+00:00 (19 November 2026 Bangkok). The full approved implementation is complete as an evaluated **experimental local prototype**, with no claim of improved or production-ready accuracy. The negative baseline comparison remains visible. [Final verification](../validation/LIVE_V2_VERIFICATION.md) and [handoff](../HANDOFF.md) supersede all intermediate status below.

- 195 tests pass; all 600 original predictions, 3,000 refined rows, 16 protected hashes and four frozen source hashes pass.
- Real 500-match training/evaluation and exact reproduction are complete. Full Brier 0.2002 is worse than soul-lead 0.1733; no test-driven changes or production promotion.
- Current ranked broadcast 139861791 produced 87 changing complementary estimates at 28:18–31:17 with all 12 life/inventory/currency/pawn links verified. A deliberate transport limit gated prediction/coaching correctly. Separate actual recorded example reaches 39:20.
- Final role, inventory, milestone, team-readiness and desktop/mobile checks pass. Normal app remains local on 8765; temporary QA server 8770 is stopped.
- Additional payload bytes 582,869,954 / 20,000,000,000, zero reserved; generated 500-match JSON 12,770,617,826 bytes. Sources/quotas/failed acquisitions/patch/time/short-game limits are disclosed.

## Archived intermediate progress

# Live v2 implementation status

Updated 18 November 2026, 17:10 UTC (19 November, 00:10 Bangkok). The full objective in `LIVE_V2_PLAN.md` remains active. This is a progress receipt, not a completion or model-validation claim.

## Latest checkpoint — 17:10 UTC

- **176 tests pass** in 70.672 seconds (`runtime/v2-full-regression-pool.log`). The optional 1–4-worker collector also passes real-time concurrent submission-window checks, isolated-session/order/resume/cancellation/subcap tests, and a new single-POST-on-HTTP500 regression. Automatic POST retries are disabled so each remote submission consumes a pacing slot. An earlier virtual-clock test was corrected because independent threads could advance the shared fake clock by an hour between permit acquisition and request entry.
- The serial collector was deliberately stopped between persisted-job polls with zero active reservations, then resumed with four workers and the same files, ledger and scheduler. No reservations from the retired process remain. Current PID7064 holds the single collector lease. Progress: `cohort-500/cohort_progress.json`; output: `runtime/cohort500-pool-collection.log`. More than forty histories are saved; consult the live file for the count. A provider job that exceeded the poll window remains a recorded acquisition failure/pending ID, rather than a duplicate submission.
- The actual captured live replay now has **59/59 shared finalized timestamps with exact feature equality**, including verified currency, and one explicitly deferred pawn-only tail beyond the last controller observation. Full sequence parity is false for that explained tail; unexplained differences are zero. See `audit/live-causal-runtime-parity-diagnostics.json`.
- Desktop/mobile pending-model layouts were verified and screenshots saved in `validation/v2-pending-*.jpg`; no percentage is fabricated. The UI separates verified source capability from received telemetry and current ownership from future build intent. See `validation/V2_INTERIM_VERIFICATION.md`.
- A one-off supervised pipeline waits on the verified collector process handle, then requires successful exit, a completed exactly500-match manifest, default production-loader acceptance, short-game inclusion, unchanged protected artifacts/source hashes, verified semantics and the download-cap invariant. It queues `freeze`, `fit`, **one** `finalize` with1000 cluster draws, and `reproduce` into fresh `live-v2/models/live-v2-20261119-ranked500`. Status: `runtime/real-training-supervisor-status.json`; logs: `runtime/real500-*.log`. **It never activates a model and never retries a final-test evaluation automatically.** Current stage is waiting for collection, not training.
- Precommitted choices: `audit/coordinator_training_decisions.json` (`deterministic_order`, seed42, 60/10/10/20 partitions, approved candidate grid and separate calibration). Activation, recorded/current-live model-output demonstrations, final browser/receipt review and final documentation remain outstanding. Full goal is not complete.

The checkpoints below are retained as history and are superseded by newer evidence above.

## Latest checkpoint — 16:40 UTC

- All 40 data tests pass. The independent training/runtime/budget group passes 28 tests, including seven real local HTTP/process/crash tests. Sixteen protected hashes remain unchanged and all 600 ICT324 checkpoint predictions reproduce exactly.
- Canonical `audit/verified_semantics.json` is published with real proof hashes and passes the production trainer's contract validator. Codex aligned the publisher's respawn status with the strict trainer contract while retaining the separate verified timing scope and active-pause fail-closed rule.
- Verified cache reconstruction and the production data loader accept all 20 pilot matches (four short games), 14,308 valid frames from 14,844 raw frames. The 536 stale-core frames are excluded with reasons; the raw pilot remains intact. Direct unspent currency now has 100% non-null coverage and real variation in valid pilot frames. The cache CLI was corrected to enable published verified currency while retaining the constructor's manifest gate.
- `audit/pilot20_cohort_review_receipt.json` approves expansion after those checks. The 500-match collector is running, using `audit/cohort650-ready-metadata.json`, the durable global ledger and a 200-submission/hour scheduler. Its live status is `cohort-500/cohort_progress.json`; output is `runtime/cohort500-collection.log`. The latest 500 natural replay-ready ranked candidates contain six short games and span about 3h20m; temporal/patch generalization remains limited. Discovery and a failed bounded metadata response are charged; about 0.210 GB is currently used against 20 GB.
- A separate actual-capture streaming/batch comparison exposed two proof-helper issues: the batch comparator omitted verified currency and the final tick was absent from the tracker result (59 versus 60 frames). Agy is correcting that disjoint runtime proof and its regression tests. No live model output has been claimed.
- Still required: finish >=500 histories, freeze/train/tune/calibrate/final-test once, reproduce and activate an evaluated eligible model, validate recorded and separate actual live predictions and desktop/mobile layouts, run final regressions and update final documentation. No real v2 model is trained yet.

The sections below retain the earlier 16:22 checkpoint for chronology; their pending checks may be superseded above.

## Implemented and checked

- Agy CLI implemented centralized Hidden King / The Archmother display labels, fourteen nonexclusive manual roles, searchable role controls, and coach-defined core-item milestones with optional deadlines. Frozen ICT324 and ICT336 bundles remain separate. Codex ran the initial 100 UI/core/pipeline tests successfully, including the existing frozen prediction checks, and inspected desktop/mobile role and milestone flows. See `validation/V2_UI_STAGE_RECEIPT.md` and its screenshots.
- Agy implemented causal replay/live extraction, source-clock handling, nullable life/inventory fields, a resumable download ledger, SQL cache and pending-job records, pilot/cohort collectors, and the continuous runtime/UI path. The latter shows pending training when an active trained bundle is absent; it cannot substitute the rolling 15-minute score or fabricate 50%.
- Agy implemented the five-candidate LR/HGB trainer, match-grouped chronological partitions, separate sigmoid calibration, baselines/ablations, final-test guard, model adapter and model-card generation. Codex ran all twelve training tests successfully on explicitly synthetic fixtures. No real live-v2 model has been trained or evaluated.
- Root fixed new runtime test assertions to use the actual existing API keys rather than adding incompatible response fields. The nine focused runtime tests pass. Final combined regression checks remain pending after the active data and budget corrections.

## Actual data evidence

- Hosted historical ticks are match-relative; live SSE ticks are server-absolute. The double subtraction of pregame time was corrected. Two paused ranked histories and 28 post-pause death edges verify pause-adjusted engine timestamps within 0.047 seconds. Currently paused dead timers remain explicitly unavailable when not proven.
- Connected controller `m_vecUpgrades` represents shop inventory; the ability-upgrade array represents hero abilities. Controller globals freeze for a non-connected player. A separate item-entity/owner/pawn-handle reconstruction matched all 2,989 stable ownership checks in one completed replay, including the frozen-controller case. Exact numbered inventory slots remain unverified.
- `coordinator-gold-event-proof.json` compares direct unspent currency to 126 matched purchase and two sale events. Passive income, component upgrades and stacking resale values prevent deriving cash from net worth minus nominal item value. Non-connected currency remains unavailable.
- An actual overlapping 95-second live capture of match 139698672 produced complete twelve-player frames, six deaths, seven respawns and twelve inventory changes. Five completed death/respawn pairs had maximum observed timer error 0.067125 seconds. This was telemetry verification, not a trained live-model prediction. See `audit/live-transition-139698672-1795017797/causal-proof.json` for the supported timing domain and limitations.
- The raw 20-match ranked pilot completed with zero download failures and four games shorter than twenty minutes. Cache-only reconstruction produced 14,844 frames with complete twelve-player rosters, increasing timestamps and valid end windows. Alive-count difference was available in 99.93% of frames, inventory-value difference in 96.39%; disconnected players and active paused timers account for explicit missingness. Gold remained disabled in the draft reconstruction pending controlled manifest publication.
- About 0.155 GB has been charged conservatively, including the live probes, against the hard 20,000,000,000-byte additional-download cap. Consult `budget/ledger.json` for the current durable amount. Generated JSON size is distinct from HTTP download accounting.

## Initial outstanding gates at 16:22 UTC (historical)

1. Finish and run the data-quality regressions: stale disconnected economy must remain visible as history but cannot enter fresh prediction/training frames. Correct newly introduced synthetic fixture errors without weakening causal/live-data checks.
2. Complete the independent bounded-read/process/crash budget tests; one current test uses an incorrect constructor keyword. Agy Argon reached quota; a fresh Hydrogen conversation is finishing the review. Preserve all charged bytes and reservations.
3. Review the corrected twenty-match pilot, publish the single canonical `audit/verified_semantics.json` with actual proof hashes and purchase-event evidence, and rebuild pilot features from cache with verified currency. Keep raw pilot evidence intact.
4. Collect at least 500 eligible ranked histories under the approved cap and durable provider-rate scheduler. This collection has not started. Do not substitute the mixed ranked/unranked frozen research cohort or its old survival filter.
5. Freeze the real dataset/protocol, fit/tune/calibrate, evaluate the held-out final test once, report negative results and match-level uncertainty, and reproduce the saved predictions.
6. Activate the explicitly selected local model, verify continuous inference beyond twenty minutes, run final recorded and separate actual live prediction demonstrations, desktop/mobile QA, frozen hashes and 600-prediction parity, and update the final README/wiki/model card/verification receipt.

Implementation receipts: `DATA_STAGE_HANDOFF.md`, `SEMANTICS_STAGE_RECEIPT.md`, `STAGE_G_RECEIPT.md`, `TRAINING_HANDOFF.md`, and `runtime/V2_RUNTIME_HANDOFF.md` in the project root's runtime folder. These include pending commands; they are not evidence that those commands passed.
