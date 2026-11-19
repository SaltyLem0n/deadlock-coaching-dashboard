# Live v2 reproducible verification

Verified 2026-11-18T22:53:22.437490+00:00 (19 November 2026 Bangkok). Full scope: [approved plan](../LIVE_V2_PLAN.md). Result: implemented, evaluated **experimental local prototype**, with a disclosed negative accuracy finding. No production approval or public deployment is claimed.

## Acceptance evidence

| Requirement | Verification |
| --- | --- |
| Current API/schema/real semantics | Hash-bound [verified semantics](../live-v2/audit/verified_semantics.json), upstream/OpenAPI/schema audit, real pause/death/item/gold-event receipts. Global live schema uses no completed-match query; fields require received-row proof. |
| Causal shared 80-feature extraction | Frozen source hashes; causal/pause/identity/unknown/reconnect tests; real captured runtime/batch parity is 59/59 shared finalized ticks with zero differences and one explained deferred pawn-only tail. |
| Pilot then 500 ranked histories | Reviewed 20-match pilot; complete 500-match cohort manifest, including seven short games. 458,305 valid / 468,344 raw frames; 10,039 stale-core exclusions, 93 retained acquisition failures. |
| Frozen grouped model protocol | Chronological 300/50/50/100; approved LR/HGB grid, fit-only transforms, match-balanced weights, separate calibration, final test once. Exact refit/reproduction probability and parameter difference 0.0. |
| Comparative evaluation and uncertainty | Independent numerical recomputation, baselines/ablations, match-cluster paired interval, time coverage and negative findings; [model card](../live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md) and [review](../live-v2/FINAL_MODEL_REVIEW.md). |
| Continuous actual live output | [Verified receipt](../live-v2/audit/actual-live-model-validation.json): current Ranked/Normal 139861791, 12 distinct players, all three receiving streams, all life/inventory/currency/pawn links verified, 87 changing complementary predictions from 1698.0625 to 1877.3125 observed seconds. |
| Beyond 20 minutes / recorded distinction | Separate actual completed match 139652900 through 2360.765625 seconds (39:20), labelled recorded. [Recorded receipt](../live-v2/audit/recorded-model-validation.json), final desktop/mobile images. No future checkpoint backfill. |
| Stale/incomplete data | Real missing-schema attempt stayed gated. Deliberate finite-stream limit gated prediction/calls and labelled inventory historical; [stale receipt](../live-v2/audit/actual-live-stale-validation.json). Unknown/paused/disconnected cases covered by tests. |
| Names / roles / coaching / items | Stable team identities and old aliases, all 14 roles and rule use, keyboard/failure/race/scope tests, optional item deadlines, saving distinct from ownership, dead-task exclusion and verified team readiness. Desktop/mobile recorded/current screenshots and stage receipts. |
| Research preservation | All 16 protected artifact hashes and four new frozen source hashes unchanged; all 600 original predictions exact; 3,000 refined rows / 150,000 feature values match. [Integrity receipt](../live-v2/audit/final-integrity-validation.json). |
| Download cap / reproduction / docs | Durable ledger includes failed/retried bytes, real HTTP/process/crash tests, final settled reservations; README/HANDOFF/wiki/model card and this report supply commands/evidence. |

## Final checks

The implementation now also has a Codex-authored [code-and-evidence notebook](../ICT336%20Deadlock%20Code%20and%20Evidence.ipynb), with [standalone HTML](notebook/ICT336%20Deadlock%20Code%20and%20Evidence.html). Its 23 code cells execute offline with saved outputs; [notebook verification](notebook/NOTEBOOK_VERIFICATION.md) records preservation and render checks. This companion does not repeat training or final-test evaluation. Section 19 separately reads a new [development-only 20-minute comparison](../experiments/comeback-20m/README.md); the original model/result artifacts remain unchanged.

- **195 tests pass in 78.596 seconds**: `runtime/v2-final-complete-tests.log`. Tests include synthetic scenarios and actual local HTTP/process checks; they are not all gameplay tests.
- `python -m deadlock_live verify-models`: all 600 exact reference predictions. `runtime/v2-final-model-parity.log`.
- `python scripts/verify_research.py`: all 3,000 refined rows and 150,000 values match. `validation/research-parity.json`.
- Exact new-model deterministic reproduction: all eight probability columns and fitted parameters match, maximum difference **0.0**; `runtime/real500-reproduce.log`.
- Independent saved-metric/chronology/weight/target/causal-window recomputation: `live-v2/audit/independent-real-model-verification.json`. Real live receipt can be rechecked offline with `python -m runtime.verify_actual_live_receipt`.
- `node --check web/app.js` passes. Agy receipts identify which checks were run by Agy versus independently by Codex; denied shell actions are not counted as passes.

## Model result and limits

| Final test, match-balanced frames | Brier (lower is better) |
| --- | ---: |
| Full calibrated LR C=0.1 | 0.2002235 |
| Same full model, uncalibrated | 0.1824621 |
| Soul-lead logistic baseline | 0.1732847 |
| Class-prior baseline | 0.2509000 |
| Soul-lead sign baseline | 0.2747889 |
| Without death/respawn | 0.2010644 |
| Without inventory/unspent | 0.1997960 |

There are 100 unique test matches / 91,984 test frames. Full-model Brier's match-bootstrap 95% interval is [0.17087, 0.23112]. Paired full minus soul-lead Brier is +0.02694, interval [0.00277, 0.05412], unfavorable to the full model. AUROC is 0.79358; 67.4% is weighted frame accuracy, not unique-match accuracy. The separate calibration partition had 64% team-0 winners versus 50% in test; calibration worsened Brier and introduced upward bias consistent with this mix shift. No final-test tuning, raw-model substitution or manual score penalties occurred.

Time-band test match coverage is 100 / 99 / 98 / 98 / 84 for 0–9 / 9–15 / 15–20 / 20–30 / 30+ minutes. Early Brier is weak (0–9: 0.2799); later performance must not be cherry-picked. Only one test match is shorter than 20 minutes. The whole source cohort spans about 3h50m on one day, with unknown historical client versions and 93 acquisition failures. Extra death/item features are implemented and evaluated; improved predictive value is **not established**.

Current live demonstration verifies integration, not forecasting quality. Observations lag actual gameplay. Exact numbered inventory slots, active paused-dead timers, positions, objectives and cooldowns remain unavailable or coach-confirmed. The application warns accordingly. Local experimental activation preserves `production_approved:false` and the failed performance-promotion finding.

## Network and storage

At cohort completion, 300,785,337 decoded payload bytes had been charged. After all API/live audits, **582,869,954 bytes** are charged against **20,000,000,000**, with **zero active reserved bytes**. The final four-minute current-live QA streams consumed 218,975,215 payload bytes, included in that total. Failed/retried/aborted bodies are charged; cache hits are zero. Read bounds are enforced before another payload read; transport-prefetch/packet-level bytes are not measured. See [budget review](../live-v2/BUDGET_REVIEW.md).

The 500 generated match JSON files occupy **12,770,617,826 bytes** on disk, distinct from the compressed projected network input; cache and other artifacts are separate. No bulk raw-demo download occurred. Temporary QA server 8770 is stopped; normal local app 8765 remains available.

## Browser evidence

- Actual current live model: [desktop](v2-actual-live-desktop.jpg); [current owned inventory](v2-actual-live-inventory-desktop.jpg).
- Recorded model: [desktop](v2-recorded-final-desktop.jpg), [390px mobile](v2-recorded-final-mobile.jpg); [owned item details on mobile](v2-inventory-final-mobile.jpg). Mobile viewport verified 390×844 with document width 375, no horizontal overflow.
- Role/milestone keyboard and failed-save checks: `V2_UI_STAGE_RECEIPT.md` and earlier screenshots. Team-readiness final browser checks are documented in `V2_FINAL_UI_RECEIPT.md`.
- `actual-live-model-final-state.json`, model trace, per-stream raw hero/team/slot events and settled transfer receipt distinguish current live evidence from saved playback. The initial schema fallback and shorter-timeout attempts remain separate failure receipts.

The live screenshot captures an earlier instant than the saved final probability; the changing values are expected. The completed 240-second QA run deliberately stops and suppresses live predictions. Screenshots are evidence from verification time, not a current claim that the old match is still active. Operational and reproducible commands are in the [README](../README.md#reproduce-and-verify).
