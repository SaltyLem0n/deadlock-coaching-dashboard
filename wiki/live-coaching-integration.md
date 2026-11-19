# Live prediction and explainable coaching integration

The ICT 336 app reuses ICT 324's refined features and frozen 9/15/20-minute bundles, retains the separate ICT 336 12-minute comeback model, and adds an evaluated experimental continuous winner model. See the [README](../README.md) for operation and the [verification report](../validation/LIVE_V2_VERIFICATION.md) for evidence.

For the latest extra-data collection, exploratory 20-minute comeback comparison and offline-only LDO-v1 objective experiment, see [current research/model status](research-and-model-status.md). Those experiments have not replaced the models described here. See the [ICT 324 handoff](ict324-paper-review-handoff.md) before transferring results into the paper.

## Architecture

`api.py` resolves one broadcast, fetches global wire-schema definitions for live connections, and builds narrow controller/pawn/clock projections without SQL aggregation, ordering or server sampling. Actual rows establish availability. `runner.py` consumes SSE, preserves checkpoints, maintains `v2/live_runtime.py`'s causal tracker and bounded prediction history, and persists local sessions. `server.py` exposes the local UI/API. Historical extraction, verified decoding, durable budgets/cache/jobs and versioned training live under `deadlock_live/v2/` and `live-v2/`.

Clock/pawn events are buffered as-of each finalized controller tick. Future events cannot enter earlier features. Controller and pawn identities use verified handles/back-references, rather than accepting an observer pawn while dead. Historical time is match-relative; SSE engine timestamps are server-absolute. Direct controller `m_iGold` is unspent souls. Connected-controller packed `m_vecUpgrades` is verified current shop ownership, distinct from ability upgrade arrays. Purchases/sales/components and pause timing were checked against real events.

Disconnects freeze controller globals: mandatory stale-core frames are retained in raw evidence, excluded from training without using outcomes, and gated during live use. Active paused-dead timers remain unavailable; post-pause timing is verified. Unknown never becomes alive, zero currency, or empty inventory. Numbered inventory positions remain unavailable; item names/count/nominal value/tiers and saving are explicit. Catalog IDs are exact current targets, not inferred component trees.

## Stable identity and coaching

| Stable identity | Display |
| --- | --- |
| team_a / live team 2 / metadata team 0 | Hidden King |
| team_b / live team 3 / metadata team 1 | The Archmother |

Old Amber/Sapphire aliases still map to these identities. Names never determine labels. Coach focus is explicit or auto trailing on souls. Fourteen searchable, nonexclusive tags start unassigned, feed rule assignments, preserve keyboard/save behavior and are scoped by match/mode/slot/team/hero. Manual roles and core-item intentions never enter ML. Blank deadlines are incomplete, not late; saving is not ownership. Dead heroes receive no active task. Team readiness exposes verified alive count, respawn total and souls held by dead heroes. The latter is temporarily unavailable combat economy, not lost currency or a manual score deduction. Positions, objectives, ability cooldowns and rotations require coach confirmation.

## Versioned model

80 causal features include time (1), economy/KDA/rank/growth (50), death/respawn (11) and inventory/unspent (18). Observations are nominally five seconds plus semantic transitions, with honest source gaps. The real 500-match experiment uses chronological match-grouped 300/50/50/100 partitions, fit-only preprocessing, match-balanced frame weights, the approved LR/HGB grid, tuning Brier selection and separate sigmoid calibration. Final evaluation happened once; deterministic reproduction matches exactly.

LR C=0.1 remains experimental: full Brier 0.2002 is worse than soul-lead logistic 0.1733. Raw Brier 0.1825 is also worse; the inventory ablation slightly beats the full model. No test-driven changes were made. The UI shows qualification and gates stale/incomplete data. The original rolling-15-minute preview is not a continuous fallback. Historical checkpoint scores and the different 12-minute comeback target stay separate.

Coverage is one narrow day/time window, unknown historical client versions, one test short game and 93 acquisition failures. Functional current-live evidence is not accuracy validation. See the frozen [model card](../live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md), [independent arithmetic](../live-v2/audit/independent-real-model-verification.json) and [methodology review](../live-v2/FINAL_MODEL_REVIEW.md).

## Demonstrations and budget

Completed recorded match 139652900 reaches 39:20 with aligned legacy/v2 time and complete life/inventory/currency. A separate current Ranked/Normal broadcast, 139861791, produced 87 changing predictions at 28:18–31:17 with all 12 verified pawn/life/inventory/currency rows. A deliberate finite transport stop suppressed the prediction and coaching, labelling inventory historical. Desktop/mobile checks include owned item names, count, tiers, value, currency and responsive wrapping. Receipts/screenshots are linked from the verification report.

The additional-download cap is 20,000,000,000 decoded HTTP payload bytes, with failed/retried/aborted consumed bodies charged and cache hits free. Durable reservations, bounded reads, pacing, process locks and crash recovery are tested. This is conservative payload accounting, not packet-level TCP measurement. Generated JSON disk size differs from compressed network projections. Consult the current ledger and final verification; no raw-demo bulk download or public deployment occurred.

The normal app remains local on 8765. The finite, accounted QA server on 8770 is stopped. See [HANDOFF Section 4](../HANDOFF.md#4-continue-from-here) for status and future research limits. Earlier documents are archived under `live-v2/archive/`.
