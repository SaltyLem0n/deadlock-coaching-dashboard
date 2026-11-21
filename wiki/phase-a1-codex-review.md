# Phase A1 review and next research decision

Date: 20 November 2026. Reviewer: Codex. This review reads AGY's saved receipt and audit code and runs local checks; it makes no new gameplay/network observations and changes no runtime/model code.

## Recorded user decision

The user accepted this sequence: **verify the Phase A live-data features first, then use those verified feature definitions for a larger evaluation on more varied games/dates.** Larger evaluation keeps the existing candidate frozen. Any subsequent retraining requires separate development data and a new untouched final holdout. Browser acquisition stays within the existing combined 20 GB cap. Phase B/model activation/public hosting are not newly authorized by this note.

## Assessment: share with caveats; revise the strong mapping/timing claims

AGY made useful progress. The saved audit demonstrates objective rows, repeated create rows, initial inventories in three completed demos, and an important reason to keep Shrine and Patron-phase availability false. It supports implementing aggregate observed-entity tracking with explicit unknown states. It does not establish live inventory completeness, a universal lifecycle contract, or the claimed pause-corrected one-to-one lane/breach verification.

Sources:

- `live-v2/audit/PHASE_A1_OBJECTIVE_LIFECYCLE_REPORT.md`.
- `live-v2/audit/phase-a1-objective-lifecycle-audit.json`.
- `deadlock_live/phase_a1_audit.py` and `tests/test_phase_a1_audit.py`.
- `LIVE_OBJECTIVES_PLAN.md`.

## Required corrections before exposing verified lane breaches/losses

1. **Report all event denominators and enforce independent matching.** The receipt contains 36 Guardian/Walker comparisons: 12 per completed demo. Only 34 are within the selected 10-second tolerance. The two omitted residuals are +27.969s in139610047 and +45.812s in139610073. All recorded nearest-match lane pairs follow the proposed mapping, but a time-qualified subset is not a complete timing validation. The analyzer at line193 chooses the nearest death independently for every metadata event without consuming matched entities or reporting ambiguity. A local synthetic counterexample with one dead entity and two metadata lanes counts that entity twice as two mappings. Correct with a documented event identity/mapping strategy, one-to-one matches, unmatched/ambiguous outputs and negative tests. Investigate the27.969s discrepancy rather than assuming every residual is a pause.

2. **Make pause correction reproducible and correct the BarrackBoss denominator.** The JSON has12BarrackBoss comparisons (5/4/3), rather than the report's11. Of those,6 have an uncorrected second-statue residual below1s; the remaining residuals are approximately5.3–5.8s or45.9–46.6s. These may be compatible with pauses, but the script takes `tick/64` and does not apply a clock-derived pause correction. It also chooses a lane group by the nearest last-statue death time, without enforcing the separately established lane mapping or one-to-one use. Export the actual clock transform, offsets at each event, tick rate, raw and corrected times, every matched/unmatched event, and errors against BOTH first and second statue deaths. Validate groups have exactly two distinct structures. Do not label a manually fitted offset or nearest-time group as independent confirmation.

3. **Separate create observations from standing/completeness evidence.** Live `created_entity_counts` counts create rows, without health/life-state filtering or deduplication into current entity state. Repeated creates are already observed in completed demos, so create-row counts are not a general standing-count algorithm. Preserve bounded raw live rows with timestamps/hashes and reconstruct unique current entities before labelling counts as observed standing. The reconnect equality compares created identity sets across two truncated300-event probes in one match; it supports consistency of the observed subset, not full inventory completeness, destruction-transition recovery or simultaneous four-stream operation. Keep `lost_counts=None` and handle empty/quiet feeds as unknown. Characterize60s keyframes as observed in the audited completed demos; do not use an assumed60s live wait as proof of a complete snapshot.

The current two unit tests pass, but test mostly SQL shape and a happy-path synthetic example. Add pause, ambiguity, unmatched events, repeated creates, missing life fields, delayed deletes, partial initial states and identity-reuse cases. The analyzer currently falls back from zero HP to nonalive to delete to assign a death time; document this heuristic and avoid treating unexplained delete/leave events as verified destruction.

## Scope for A2–A6

- Aggregate observed standing counts may proceed with source-scoped semantics and null/unknown states. Per-lane verified breaches wait for the corrected mapping/both-statues audit. A recorded confirmed destruction transition can be shown as an observed event without claiming an exhaustive loss count.
- Keep `shrines_available=false` and `patron_phase_available=false`. The Patron findings invalidate the old assumption that Tier3 death means Stage1 loss. Remove `patron_stage1`/`patron_core_present` semantic claims from the current tracker contract; show an observed Patron entity only where its own fields support that label. Do not generate defense advice from unverified Patron-stage changes.
- Preserve stream-generation/tick alignment and all runner isolation fixes in the revised plan. A lost objective stream must not change player freshness, player generations, model availability or core-stream status. No adjustment to model probabilities.
- The urgent-advice condition must mean **all12players have verified life-state availability**; it must not accidentally require all12players to be alive, which would exclude the intended long-respawn cases. Unknown enemy availability suppresses urgency.
- Enforce the **combined** budget (API plus browser allowances/reservations), not only the API ledger's standalone20GB ceiling. At review:7,343,986,899bytes combined incoming charges/reservations,4,835,399,560bytes additional workspace,0active API reservations. The report's837,986,899bytes is the API component only. Budgeted streaming needs combined remaining allowance checks and bounded retry/stop behavior; preserve the existing ledgers.
- The current Phase B gate still requires Patron Core/full inventory completeness even though the narrowed proposal excludes unverifiable fields. Revise the future gate to exact parity/completeness for the features actually selected. This is a future plan correction, not authorization to start Phase B. More varied evaluation follows verification, using explicit match/date coverage, predeclared comparisons and untouched final data for changed models.

## Checks performed in this review

- Recounted the saved per-match lane and BarrackBoss denominators/residuals, and inspected the reconnect identity-set comparison.
- Reproduced the analyzer's one-entity/two-metadata-events ambiguity locally with synthetic rows; no API use.
- Ran `python -m unittest tests.test_phase_a1_audit -v`:2/2pass.
- Rehashed all14browser-candidate frozen source/dependency files and all22notebook-protected artifacts: unchanged.
- Recomputed combined budget status through `BrowserBudget().status()`.
- Did not rerun the full regression suite, recompute600model predictions, replay full raw demos, verify clock/pause transforms, or run a new live probe. Those are not completion claims of this review.

AGY should correct the audit/report and add the relevant rejection tests before declaring the lane/breach gate passed. Continue the isolated observed-state implementation within the limits above; retain the larger-evaluation decision as the next research milestone.
