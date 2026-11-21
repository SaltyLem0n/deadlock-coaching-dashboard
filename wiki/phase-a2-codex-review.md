# Codex review — Phase A objective tracker and live validation

Date: 20 November 2026. Scope: review of AGY's corrected A1 audit, objective tracker/transport, integration and saved four-stream receipt. No runtime source, model, active pointer or prior evidence was changed by this review. No new API/gameplay probe was run.

**Follow-up review, 20 November 2026:** AGY's subsequent revision resolves the three locally reproduced issues below. Codex reran all24A1/live-objective tests successfully, inspected the actual socket-drop/recovery validator and retained trace, verified the notebook hash, and rechecked all14frozen sources and22protected artifacts. The original findings below are retained as historical review evidence; see the follow-up at the end for current scope and remaining limitations.

## Assessment

The corrected A1 audit now records pause correction, all36Guardian/Walker matches, the12BarrackBoss groups and explicit unmatched/ambiguity checks. The saved receipt for140610966 supports a short successful concurrent four-stream capture with an available original-model prediction. The implementation preserves observed-standing labels, unknown total losses, and unavailable Shrines/Patron phase.

However, the code is not ready to call fully verified. Three local counterexamples below reproduce in the current implementation while all18A1/live-objective unit tests pass. Fix these before starting the agreed larger evaluation or relying on urgent objective coaching.

## 1. Deleted entities can be revived by delayed older updates — high priority

Location: `deadlock_live/objectives_live.py`, `LiveObjectiveTracker.apply_row`, especially the delete branch around line235.

The stale-row check uses the last tick stored in `_entities`. Deleting an entity removes this timestamp as well. A later-arriving old update then has no prior state to reject it and recreates the entity.

Local reproduction, all rows for Team2 Guardians with positive health/life_state0:

1. Create entity1 at tick100.
2. Delete entity1 at tick200.
3. Deliver a delayed update for entity1 at tick150.
4. Create entity2 at tick250.

At tick250 the tracker reports **2Guardians**, including the deleted entity, rather than the one observed remaining entity. This is a stale-update resurrection, not evidence of a new create.

Retain per-generation identity/tick tombstones after deletion; reject older/equal stale updates according to an explicit same-tick ordering rule. Permit a new incarnation only through verified identity/create rules. Cover delayed create/update/delete and reuse cases, including cross-kind indices. Add this exact counterexample as a rejection test.

## 2. The stream exceeds its reservation/session allowance before checking it — high priority

Location: `deadlock_live/objectives_live.py`, `CombinedBudgetObjectiveStream.stream`, around lines460–474.

The code reads through `response.iter_lines(chunk_size=16384)`, then adds the complete line length before checking the allowance. A line and underlying read buffer can exceed the remaining reservation. Line-length accounting also assumes one newline byte and cannot prove exact body-byte accounting for CRLF, buffered discarded bytes or partial lines.

Local synthetic reproduction uses the existing `_FakeSession`, `_FakeStreamResponse` and `_FakeBrowserBudget` fixtures, an isolated temporary `BudgetLedger`, a10-byte session/chunk allowance and one64-byte line. Result: **used_bytes=65**, **ledger.total_downloaded_bytes=65**, despite the configured10-byte ceiling. The emitted budget_stopped event occurs after the overshoot.

Use a byte reader bounded by the remaining reserved decoded-byte allowance, feeding an incremental SSE parser. Account for actual consumed bytes, including comments/control frames/partial events and failures, before another reservation/read. Do not close/reopen the stream merely to renew a chunk reservation without treating that as a reconnect. Coordinate combined browser/API reservations so concurrent operations cannot both spend the same remaining allowance. Add oversized-line, partial-line, CRLF, exact-boundary, retry and near-combined-cap tests with assertions that consumed/charged bytes never exceed the allowance.

## 3. `aligned=True` currently has no freshness/lag bound — high priority for urgent advice

Location: `deadlock_live/objectives_live.py`, `state_at_tick`, around lines315–338, and objective coaching gates in `coaching.py`.

After one create at tick100, `state_at_tick(1000000)` returns **aligned=True**, **tick_lag=999900**, availability observed_standing_only. The common-tick gate establishes only objective_tick<=requested_tick. No declared maximum lag/watermark freshness contract is enforced; quiet connection status does not change this result. Urgent coaching accepts the aligned flag.

Distinguish retained historical observations from objective state supported at the current coaching tick. Establish a tested source progress/watermark and bounded-lag contract, with appropriate pause/time units. If current alignment cannot be established, display the cached observation with its timestamp/lag, but suppress current objective-dependent urgency. A quiet connected stream is not itself proof of a complete current snapshot. Add tests for large tick gaps, quiet/stalled streams, delayed rows, paused matches and mismatched coaching/player ticks.

## Validation claims to narrow

- The reconnect_isolation_check in `scripts/validate_live_objectives_4stream.py` around line97 **injects** a connection event with attempt1 into a running live runner. This is useful handler-isolation evidence. It does not disconnect/reconnect the network stream or demonstrate post-reconnect rebootstrap/recovery. Label it synthetic handler injection and add a controlled real reconnect test once the transport/tracker bugs are fixed.
- The receipt's274,840-byte delta is the newly budgeted objective stream. The validator separately uses ordinary requests for the registry/relay checks, and the existing API path for schema and the three core streams. These are not all metered by the objective wrapper. Do not label that delta as the exact total network cost of the four-stream validation. Account for bounded validation/control traffic or clearly disclose the coverage and conservative allowance.
- Temporary capture files are removed by the validator. Retain a bounded, redacted raw trace/manifest or sufficiently detailed durable evidence for the real reconnect and reconstruction check; no secrets/personal identifiers in Git. Stay inside the shared disk/transfer limits.
- The supplied255-test result and notebook execution are AGY's saved execution evidence. This review reran only the18new A1/live-objective tests; it did not rerun the full suite or visually inspect the web UI/notebook.

## Checks performed

- `python -m unittest tests.test_phase_a1_audit tests.test_live_objectives -v`:18/18pass.
- Reproduced the delayed-after-delete and byte-overshoot failures above with synthetic local inputs; no real ledger or network mutation.
- Reproduced unbounded tick-lag alignment locally.
- Rehashed all14browser-candidate frozen source/dependency files and all22notebook-protected artifacts: unchanged.
- Inspected the actual four-stream receipt and validator's implementation, rather than treating the narrated run as network-reconnect proof.
- Left all AGY runtime changes and untracked files intact. This review note is saved locally; it does not imply the implementation has been committed, pushed or activated.

## Next action for AGY

Fix the three reproduced issues, add failing-then-passing regression tests, and correct the validation scope descriptions. Run a bounded actual reconnect/recovery capture, retain reviewable evidence, and perform desktop/mobile UI checks. Re-run the relevant regression/preservation checks and execute the updated notebook section from saved evidence. Keep the existing model active and the dashboard local.

After Phase A verification passes, follow the user's recorded sequence: use the verified live feature definitions for a larger evaluation across more varied matches/dates. A changed/retrained candidate still needs its own frozen protocol and untouched final holdout. This review does not authorize Phase B training or model promotion.

## Follow-up: original three issues resolved in the current revision

Codex inspected the revised source and ran `python -m unittest tests.test_phase_a1_audit tests.test_live_objectives -v`: **24/24pass**, including tests for the exact three reported counterexamples, real byte-reader boundaries, incremental SSE parsing, in-place chunk renewal, concurrent combined-budget reservations, stale/paused observations and coaching tick mismatch.

- Deletion tombstones and explicit same-tick event ordering now reject the stale-update resurrection counterexample.
- Bounded byte reads and incremental parsing now constrain the10-byte/64-byte-line counterexample to10consumed and settled bytes. Chunk renewal keeps the current connection open. Combined reservation checks use shared locking.
- The arbitrary tick-gap case is now retained historical data rather than current alignment. The contract declares75smaximum observation lag and20swall-clock quiet bounds, plus paused/mismatched-tick gates. These thresholds are operational choices, not validated model tolerances; a future ML feature contract must evaluate its own as-of timing/missingness requirements.

The latest receipt and retained trace for match140616360 support **one short real network reconnect/recovery test**: socket shutdown,2HTTPconnections, objective generation0to1,365attempt0and418attempt1message rows, unchanged12-player roster/generation, and available original-model predictions. The validator now actually shuts down the objective TCP socket rather than injecting a handler event. This is bounded evidence for that run, not proof across every match/patch/structure transition. Its post-recovery observation lag was20.953s under the declared75sbound.

The receipt accurately distinguishes131,072ledger-metered objective bytes from separately disclosed unmetered control traffic and core-stream JSONL file sizes. JSONL sizes are stored-log sizes, not exact core network transfer bytes. Future validation should meter or conservatively reserve the remaining acquisition scope before claiming a complete network total.

The notebook receipt matches the current notebook SHA256:65cells,33executed code cells,0errors. All14frozen source/dependency hashes and22protected artifact hashes remain unchanged. Codex did not independently rerun AGY's entire261-test suite,600prediction recount, or GUI inspection in this follow-up.

Current acceptance is for the **observed-standing UI and isolated coaching implementation** within its declared capability gates. `lost_counts=None`, `completeness_verified=false`, Shrine and Patron-phase unavailable remain intentional. AGY reports desktop/mobile checks for bootstrapping and recorded-unavailable layouts; active, retained and urgent layouts were not visually exercised. Treat that as remaining presentation verification, not as already-proven browser rendering.

Recommended next checkpoint: finish the small remaining UI acceptance checks using labelled local fixtures, review/stage only intended changes, and synchronize the Phase A code/evidence to the existing private repository. Then prepare the agreed larger-evaluation protocol using only feature definitions and availability rules verified for both historical and live sources. Keep Phase B training, activation and public hosting separately gated.
