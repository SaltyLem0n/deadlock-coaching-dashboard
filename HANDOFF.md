# ICT 336 live-v2 handoff

Updated 19 November 2026. Canonical app: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`. The original ICT 324 project at `D:\SCHOOL DOCs\ICT 324\Deadlock Project` remains read-only. The full approved scope is [LIVE_V2_PLAN.md](LIVE_V2_PLAN.md).

## 1. Delivered behavior

Continuous calibrated winner estimates now use the shared 80-feature causal historical/live adapter, including verified death/remaining respawn, current ownership and unspent souls. The primary UI updates from observed samples/transitions after 20 minutes. Missing required groups, stale data and disconnected frozen controller economy gate prediction and active coaching. Historical checkpoints and the separate 12-minute comeback model remain intact.

Hidden King / The Archmother are centralized display labels with original numeric team identities and old-session aliases preserved. All 14 nonexclusive manual roles feed appropriate coaching assignments and start unassigned. Core-item targets have optional deadlines and exact current ownership; saving is separate from ownership. Per-player inventory summaries do not require a configured target. Team readiness exposes verified life counts, total remaining respawn and souls held by dead heroes. No manual score penalties are applied.

Agy CLI implemented bounded coding stages. Original pinned review/implementation models exhausted quota; Gemini4HydrogenHigh completed the later stages. Codex independently ran Python/API/browser checks and metric reproduction because Agy's sandbox could not execute some checks. Receipts distinguish attempted, denied, synthetic, recorded and real-live actions.

## 2. Real experiment and qualification

The reviewed 20-ranked-match pilot preceded expansion. The completed cohort has 500 unique ranked histories (seven short), 458,305 valid frames, a chronological 300/50/50/100 split, and 93 disclosed acquisition failures. Exactly reproduced LR C=0.1 is active only for **local experimental testing**, with `production_approved:false` and `allow_partial_optional_groups:false`.

Calibrated full-model test Brier **0.2002235** is worse than soul-lead logistic **0.1732847**; raw Brier **0.1824621** was also worse. Separate calibration worsened the result. Without-inventory Brier **0.1997960** slightly beats the full model. These negative results remain in the UI, frozen receipt and model card. Do not switch models, calibration, splits or probabilities using this final test. Functional completion is not a claim of superior or production-ready accuracy.

The literal approved plan requires an implemented evaluated prototype and honest negative findings; it sets no numeric superiority target. Data/feature/time-band coverage requirements were met. The comparative-performance promotion gate remains failed. The explicit activation review and independent source/numerical review document this distinction.

The population spans only 18 November 2026, 11:04:48–14:55:17 UTC. All historical client versions are unknown; catalog version is 6861; only one test match is short. Exact numbered inventory positions are unverified. Active paused-dead timers remain unavailable. Broader temporal/patch/short-match generalization remains research work.

## 3. Evidence

- Additional exploratory timing check: `experiments/comeback-20m/README.md` and notebook Section 19 compare 9/12/15/20 on 365 matched new development histories with 183 forward-validation games. Twenty minutes scored best in this narrow experiment (deficit + trend Brier0.1813 vs12-minute0.2333), while the old final test and all released models were preserved. It is not a final-test or universal timing claim. `wiki/items-respawn-and-timing.md` explains the separate item/respawn ablations and model inputs.

- [ICT336 code-and-evidence notebook](ICT336%20Deadlock%20Code%20and%20Evidence.ipynb): authored and executed with Codex on 19 November 2026, with saved outputs, imported implementation, figures and verification assertions. [HTML reading copy](validation/notebook/ICT336%20Deadlock%20Code%20and%20Evidence.html); [execution receipt](validation/notebook/execution-receipt.json). Default execution is offline and does not retrain or reevaluate the final test. See `requirements-notebook.txt` and `scripts/execute_evidence_notebook.py`.

- [Final verification](validation/LIVE_V2_VERIFICATION.md): requirement matrix, tests, hashes, parity, model findings, current live and recorded proof, byte accounting and reproducible commands.
- `live-v2/models/live-v2-20261119-ranked500/`: frozen protocol, selection, bundle, manifest, final test and model card. **Do not repeat finalize.** Reproduce is permitted verification.
- `live-v2/audit/independent-real-model-verification.json`: independently recomputed metrics, chronology, weights and paired uncertainty. `live-v2/FINAL_MODEL_REVIEW.md`: independent methodology review.
- `live-v2/audit/verified_semantics.json`: canonical hash-bound empirical proof contract. Do not edit it to make missing fields appear verified.
- `live-v2/audit/actual-live-model-validation.json`: real current Ranked/Normal match 139861791, all three streams, all 12 life/inventory/currency/pawn links, 87 changing complementary predictions at 28:18–31:17. `actual-live-model-final-state.json` retains the source state; the transport-limit stale receipt confirms gating.
- `live-v2/audit/recorded-model-validation.json`: separate completed match 139652900 through 39:20. Desktop/mobile and owned-item screenshots live under `validation/`.
- `live-v2/audit/final-integrity-validation.json`: unchanged original/source hashes, historical parity and budget. `live-v2/budget/ledger.json` is durable and was never reset.

## 4. Continue from here

The approved implementation is complete as an evaluated **experimental local prototype**. No required implementation gate remains open. The normal app is available at [localhost:8765](http://127.0.0.1:8765/); the temporary finite QA server on 8770 has been stopped with zero reserved bytes. A completed recorded demo is left in the normal app. Enter a new current match ID to connect to friends' gameplay.

For future research, collect a broader time/patch population, strengthen short-game representation, investigate calibration drift and test whether the added groups help on a genuinely new final test. Those are disclosed limitations and follow-up experiments, not permission to tune the frozen final test. Public hosting is a separate task.

The specific live-schema lookup on the first attempt timed out. Live fetch now uses the global schema without completed-match parameters, then validates actual rows. Its 5.26 MB payload also exceeded an initial **validation-only** 4 MB cap; that harness cap is now 20 MB. Normal production requests never had that 4 MB cap. The final finite transport uses the production 50-second SSE read timeout within a 240-second overall run and 400 MB per-response budget. An initial clock reconnect temporarily gated pawn-dependent features until all causal links recovered; no values were invented.

## 5. Commands and preservation

Use the commands in the [README](README.md#reproduce-and-verify). Verify current HTTP state and the exact listener process before restarting anything; do not terminate unknown listeners or active user collectors. Preserve `models/`, `model/`, `data/`, `examples/` and the original ICT 324 project. Four new frozen source files (`v2/model.py`, `training.py`, `historical.py`, `decoding.py`) are hash-bound to the experiment. A new semantic/training change needs a new version and evaluation protocol.

No public deployment, Git push, Jarvis/memory update or skill change was performed. Earlier documents and intermediate findings are retained as dated history, superseded by the final verification report.
