# Current research and model status

Checked **19 November 2026 (Asia/Bangkok)** against saved artifacts. This is a status snapshot, not a new training run, final-test evaluation or current live-match demonstration. Follow the linked receipts for exact methods and provenance. Experiment results must stay attached to their own target, cohort and metric.

## Features implemented in ICT 336

- Live spectator telemetry with causal clock/controller/pawn alignment, stale/disconnect/pause gates and saved sessions; preserved ICT 324 checkpoint results and an experimental continuous estimate.
- Stable teams **Hidden King** (`team_a`, live team 2, metadata team 0) and **The Archmother** (`team_b`, live team 3, metadata team 1).
- Coach-selected focus team, 14 nonexclusive character role tags, owned-item display, coach-defined item targets and team-readiness advice. Manual roles/targets are coaching inputs, not learned predictors.
- Verified owned shop-item IDs, count, nominal catalog value, tiers and unspent souls. Exact numbered inventory slots and hero-specific build synergy are not established model inputs.
- Verified alive/dead counts, remaining respawn time and net worth held by dead heroes. Death does not apply a fixed manual percentage penalty.

See [live integration](live-coaching-integration.md), [items and respawn](items-respawn-and-timing.md), [live-v2 verification](../validation/LIVE_V2_VERIFICATION.md) and [final UI receipt](../validation/V2_FINAL_UI_RECEIPT.md). Recorded playback and saved live-capture receipts are distinct evidence. They do not establish private-scrim access, game-to-feed latency or a broadcast that is still live now. The integrated app is local; current public deployment is not established.

## Models and completed experiments

| Model/study | Target and evaluation population | Current evidence and interpretation |
| --- | --- | --- |
| Preserved ICT 324 checkpoints, 9/15/20 minutes | Fixed-side match winner; original research cohort | Reuses refined features and frozen model choices. All 600 saved test predictions were reproduced; this is continuity verification, not new validation of live performance. |
| Released ICT 336 12-minute model | Whether the side trailing on souls at 12 minutes eventually wins; older 500-match comeback study | Logistic regression with deficit and three-minute trend. Original 100-match final test: Brier 0.2165 versus dummy 0.2508. Remains the released comeback model. |
| Continuous `live-v2-20261119-ranked500` | Fixed-side match winner over repeated observations; separate 500 completed Ranked/Normal matches | 80 features; 300 fit / 50 tune / 50 calibration / 100 final test. Full calibrated Brier **0.200224**, raw full **0.182462**, soul-lead logistic **0.173285**. Full model did not beat that baseline. |
| Exploratory comeback timing, 9/12/15/20 minutes | Trailing side at each cutoff; same 365 eligible development games from live-v2, five forward folds covering 183 validation games | Deficit + trend Brier at 20 minutes **0.181278**, versus 12 minutes **0.233263** and its own 20-minute dummy **0.201749**. Development evidence only; narrow one-day cohort, later decision and sometimes a different trailing side. No model replacement. |

Sources: [original comeback model](comeback-model.md), [continuous model card](../live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md), [final-test receipt](../live-v2/models/live-v2-20261119-ranked500/final_test_receipt.json), and [20-minute experiment](../experiments/comeback-20m/README.md).

The continuous final test has **91,984 correlated frames from 100 matches**. Its match-balanced frame accuracy is not a count of correct one-off match predictions. Removing death/respawn gave Brier **0.201064**, a small deterioration; removing inventory/unspent gave **0.199796**, a small improvement. These do not establish causal item/death effects or robust incremental benefit. Lower Brier is better; Brier is not classification accuracy.

A separate [post hoc snapshot check](winner-snapshot-timing.md) selects one saved observation per game at 9/15/20 minutes on the same 96 eligible games. Calibrated continuous-model winner-call accuracy rises from **54.2% → 64.6% → 69.8%**. The 20-versus-15 uncertainty interval includes zero; the soul-lead baseline is still stronger at 20 minutes (77.1%). The original ICT 324 primary checkpoints tie at 68.0% for 15 and 20 minutes on their different 200-game cohort. This is descriptive reuse of saved test probabilities, not a new final test or universal 20-minute guarantee.

The [active-model configuration](../live-v2/active-model.json) allows the continuous bundle for **local experimental testing** and explicitly sets `production_approved: false`. A historical review may show the earlier inactive state; the current pointer is the authority for configuration, not evidence of a running server.

## Extra data and late-game death × objectives: LDO-v1

**Status at this check: data collected and protocol frozen; evaluation not evidenced as complete.** No `RESULTS_SUMMARY.json`, final predictions or completed model card was present in this version directory. No performance improvement is claimed and no new model was activated by this documentation update.

- The new [collection manifest](../experiments/late-game-death-objectives/ldo-v1/cohort/cohort_manifest.json) reports **518 collected matches of 552 targeted**, status `partial`, 34 acquisition failures, 500,048 raw observations and 492,963 retained after 7,085 stale-core exclusions. These are new-collection counts, not the combined study size.
- The [frozen protocol](../experiments/late-game-death-objectives/ldo-v1/protocol.json), timestamp `2026-11-19T13:56:33Z`, lists **1,018 combined unique match IDs** split **612 fit / 102 tune / 102 calibration / 202 final test**. The runner combines the previous 500-match continuous cohort with 518 collected matches. The previous live-v2 test data are therefore reused development evidence here, not a second untouched confirmation.
- Protocol time ranges span 11–18 November for development and 19 November for the designated newer final set. This broader span is progress beyond the earlier one-day cohort; collection span alone does not establish patch coverage or generalization. The final designation and code require independent leakage/protocol review before an untouched-test claim.
- Planned controlled feature ladder: base economy/time → death → objectives → additive death + objectives → interactions, with the previous 80-feature specification and simple baselines also compared. Primary late-game threshold is **30 minutes**, long remaining respawn threshold **45 seconds**, with **60-second** sensitivity analysis. The primary metric is calibrated match-balanced Brier.
- The [400-development-match timing audit](../experiments/late-game-death-objectives/ldo-v1/audits/dev_timing_audit.json) records 31,750 alive→dead transitions and 29,751 completed dead→alive transitions. It also flags timer jumps, gaps and pauses; these observations require filtering and do not define a universal death duration.
- The [20-match objective pilot](../experiments/late-game-death-objectives/ldo-v1/audits/objective_pilot_20.json) found positive-time Guardian, Walker, base-Guardian, Shrine and Patron events, excluded zero-time placeholders, and found a match without recorded losing-core destruction. Objective meaning and unusual endings remain explicit audit concerns.
- **Live parity limitation:** the [live capability probe](../experiments/late-game-death-objectives/ldo-v1/audits/live_objective_capability.json) marks `live_capable_for_full_ldo_model: false`. Shrine state was unavailable in the tested boss tables; event queries returned no initial historical rows on a mid-game join. The full planned feature set is currently **offline-only**. A separately validated live-compatible subset would be needed before live activation.

The [original research prompt](../AGY_GOAL_LATE_GAME_DEATH_OBJECTIVES.md) records requested work, not proof of completion. The [preflight](../experiments/late-game-death-objectives/RESEARCH_PREFLIGHT.md) predates this collection and should be read as historical. Main experiment source is under `deadlock_live/ldo/`; code presence does not establish successful evaluation or independent verification.

## Code and evidence notebook

[ICT 336 notebook](../ICT336%20Deadlock%20Code%20and%20Evidence.ipynb) and [standalone HTML](../validation/notebook/ICT336%20Deadlock%20Code%20and%20Evidence.html) cover the original models, continuous model, saved live/recorded evidence and the exploratory 20-minute comparison (Section 19). The saved [execution receipt](../validation/notebook/execution-receipt.json) records **46 cells, 23 executed code cells, zero errors and eight generated charts**. It records no API calls, refits or new final-test scoring by the notebook.

**The newer LDO-v1 collection and results are not yet a completed notebook study.** Add its protocol, exclusions, independently checked results and limitations only when that experiment has completed review. Do not relabel the existing notebook as evidence of new LDO accuracy.

## Transfer to ICT 324

ICT 324 already includes its own Guardian/Walker follow-up in the revised paper and notebook. That study is separate from this broader death/respawn/item/live-coaching work. Use the [paper-review handoff](ict324-paper-review-handoff.md) to decide whether a short limitations/future-work update or separate appendix is justified. Preserve original benchmark numbers and do not merge different targets, cohorts or metrics into an accuracy-improvement claim.

The [ICT 324 review dated 19 November](../../../../ICT%20324/Deadlock%20Project/ICT336%20Evidence%20Paper%20Review.md) recommends **a small Discussion/Limitations addition**, with an optional feature-scope sentence. It recommends keeping ICT 336 experiments separate, preserving the Abstract/Results/benchmark claims, and waiting for independently reviewed LDO results before making stronger claims. The report contains proposed wording; the manuscript was not edited.

[Wiki audit receipt](../validation/WIKI_STATUS_AUDIT_2026-11-19.json) records the documentation/link checks and protected-artifact comparison.
