# Current research and model status

Checked **20 November 2026 (Asia/Bangkok)** against saved artifacts, Codex reviews, and completed cached-only extension checks (`ict324-cached-extension-v1`). No new data download, model training/refit, production activation, or public hosting occurred. Phase A UI fixture verification, Phase A commit/push, draft larger-evaluation protocol preparation, and the ICT 324 cached extension (paper/supplement/notebooks) have completed locally; Phase B downloads/training remain unauthorized. See [ICT 324 research extension](ict324-research-extension.md) and [Class demo: soul lead and live-v2](class-demo-comparison.md).

## Active local application

The [active pointer](../live-v2/active-model.json) still selects **live-v2-20261119-ranked500**, with `production_approved:false`. The better-scoring browser candidate is **offline and not activated**. Run `Start.ps1` in the canonical ICT336 checkout and open `http://127.0.0.1:8765/`; that launch address does not prove a server is currently running. No public hosting is enabled.

The app retains Hidden King / The Archmother stable identities, coach focus, 14 nonexclusive role tags, verified life/respawn and owned-item information, manual targets and team readiness. Manual intentions do not alter learned probabilities. Exact numbered inventory positions and hero-specific item synergy remain unsupported model inputs.

Phase A adds an isolated fourth stream for **observed standing** Guardians, Walkers, Base Guardian statues and Patron entities. Total losses stay unknown; Shrines and Patron phase stay unavailable. Objective coaching does not alter ML scores. [Capabilities and remaining work](live-objectives.md).

## Studies remain separate

| Study | Target and population | Result / status |
|---|---|---|
| ICT324 9/15/20m checkpoints | Fixed-side winner; original accepted study | Original 600 saved scores/decisions exactly reproduced. Continuity evidence, not new live accuracy validation. |
| Released ICT336 12m comeback | Whether the side trailing at 12m eventually wins; older 500-game study | Deficit + three-minute trend logistic model. Original 100-game final Brier 0.2165 versus dummy 0.2508. Remains released. |
| Continuous live-v2 | Fixed-side winner over repeated observations; separate 500 ranked games | Full calibrated Brier 0.200224; raw 0.182462; soul lead 0.173285. Full model did not beat the baseline. Active locally for experimental use. |
| Exploratory 9/12/15/20m comeback timing | 365 eligible development games / 183 forward-validation games | 20m Brier 0.181278 versus 12m 0.233263 and own 20m dummy 0.201749. Development-only; changing target side and less intervention time. |
| LDO-v1 | Fixed-side winner; 1,018 combined histories / 202 designated final games | Completed, separately recounted, exploratory/offline-only. Late-time point gains have paired intervals including zero and protocol caveats. |
| Browser candidate | Fixed-side winner; 8,000 development / 1,200 availability-amended fresh final games | Completed offline evaluation. Additive Brier 0.182127 versus soul lead 0.187988; paired match/day intervals favor additive on this cohort. Not activated. |
| Phase A objectives | Operational telemetry/coaching, no new predictor | Short four-stream capture and actual objective reconnect/recovery recorded; completeness limits remain explicit. |

[Comeback model](comeback-model.md) · [Continuous model card](../live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md) · [Timing experiment](../experiments/comeback-20m/README.md) · [LDO review](../experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md) · [Browser model card](../experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md).

## Completed browser-data final evaluation

Development: 8,000 complete ranked games / 69,406 actual snapshots on four UTC dates spanning 21.96 days. Provider-record-marker-purged fit/tune/calibrate counts: 3,626/981/1,319. Five nested forward folds cover 4,000 validation games on only two dates.

Final acquisition followed selection/calibration and candidate freeze. Original Part130 became unavailable; an explicit **availability amendment** selected suffix0 of a rebuilt generation before acquisition. No shard equivalence is claimed. Original protocol and all 14 frozen source/dependency files are preserved; versioned adapters validate the changed source.

Final dataset `bulk-final-balanced1200-amended-v1`: **1,200 games / 8 UTC dates / 10,314 observations**, 150 games per date, 24 October–4 November 2026. All 98,684 previously acquired IDs were excluded. Evaluation happened once; this final cohort is now examined data for a redesign.

| Population | Games | Additive calibrated Brier | Soul-lead Brier | Paired difference |
|---|---:|---:|---:|---:|
| All observed times | 1,200 | 0.182127 | 0.187988 | -0.005861 |
| 30+ minutes | 956 | 0.089191 | 0.102726 | -0.013535 |
| 40+ minutes | 291 | 0.113400 | 0.137323 | -0.023923 |

Overall paired 95% intervals: whole-match **[-0.008108, -0.003585]**; start-day **[-0.008182, -0.003269]**. Brier is squared probability error, not an accuracy percentage. Games receive equal total weight within each band; frames are correlated. Eight dates do not establish future-patch robustness.

Objective-containing pipelines account for most incremental improvement. The historical group includes Shrine information; its benefit does not prove the Shrine-free live subset provides the same gain. Death changes alone, explicit products and raw item/ability events did not establish an extra overall gain in their paired intervals. These are predictive associations, not causal event penalties; HGB may learn interactions without explicit product columns.

Separate saved-probability recount: maximum Brier discrepancy 5.55e-17. Codex authored the original numerical code; AGY completed execution/adaptation. This is a different code path, not independent human review. [Final results](../experiments/browser-bulk/browser-bulk-v1-balanced8000/final-evaluation.json) · [Numerical review](../experiments/browser-bulk/browser-bulk-v1-balanced8000/numerical-review.json) · [Interpretation addendum](../experiments/browser-bulk/browser-bulk-v1-balanced8000/INTERPRETATION_ADDENDUM.md).

## LDO-v1: completed exploratory evidence

The study combines 500 older histories and 518 newly collected histories. Its 202-game designated final set has 190,332 frames. Additive Brier: overall 0.19222 versus soul lead 0.19157; 30+m 0.10182 versus 0.11277; 40+m 0.09545 versus 0.13263.

The [Codex review](../experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md) found all listed paired intervals include zero, final starts are on one day, main development boundaries lack outcome-availability purging, and final metadata acquisition predates freeze. Preserve these caveats with the late-time point estimates. Economic confounding prevents a causal death penalty claim. The separate 377-game timing aggregate lacks exported per-game probabilities for independent recount.

The full LDO model stays offline-only. Phase A does not provide Shrine/Patron-phase parity or activate it.

## Source and timing limits

- Verified live remaining respawn and shop ownership differ from browser death-count changes and unclassified raw item/ability events. Do not transfer capabilities between sources.
- Browser cadence varies (180/300s). 7,871 development games have 20m observations; none has the actual 17m lookback needed for the exact three-minute trend. No fabricated 5s histories or matched four-cutoff result is claimed.
- Provider `created_at` is a database-record purge marker; historical public API visibility/publication latency remains unverified.
- Objective histories use positive as-of destruction times and owner/type mapping, not final masks. Missing history stays unknown.
- No fixed death penalty, named-item bonus or manual coaching probability deduction is justified. [Items and respawn](items-respawn-and-timing.md).

## Notebook and verification

The [notebook](../ICT336%20Deadlock%20Code%20and%20Evidence.ipynb) and [offline HTML](../validation/notebook/ICT336%20Deadlock%20Code%20and%20Evidence.html) include Sections 20–24: LDO review, repository/shared data, browser development, browser final and live objectives. The saved [receipt](../validation/notebook/execution-receipt.json) records **65 cells / 33 executed code cells / 0 errors**, zero notebook network requests, refits or new final evaluations.

AGY reports 261 full regression tests, JS syntax, 600 original predictions and migration checks passing. Codex's focused follow-up reran 24 A1/objective tests and rehashed 14 frozen sources / 22 protected artifacts. These are distinct scopes. [Resolved review](phase-a2-codex-review.md).

The real reconnect receipt for 140616360 covers one short functional run. It establishes neither live accuracy nor exhaustive losses, private-scrim access or game-to-feed latency. Additional UI acceptance, synchronization and protocol preparation remain AGY work in progress at this snapshot. [Live objectives](live-objectives.md).

## Budget, shared artifacts and next research step

ICT324 foundation remains in its canonical checkout; ICT336 application/new research stays here. Bulk data, model binaries and full predictions remain in `D:\SCHOOL DOCs\Deadlock Shared`. Code, small evidence/manifests and split IDs belong in the two existing repositories. [Migration](../REPOSITORY_MIGRATION.md) · [Shared artifacts](../SHARED_ARTIFACTS.md).

Metered incoming charges/reservations at this check: **7,346,122,935 / 20,000,000,000 bytes**; additional accounted workspace **4,836,722,508 bytes**. Failed/reserved browser allowances stay charged. The reconnect receipt separately discloses unmetered legacy core/control traffic; log sizes are not exact network totals. Recompute scoped ledgers before acquisition and request approval before expanding the cap.

The accepted sequence is **verify live features first, then evaluate across varied games/dates using those definitions**. AGY is preparing the protocol. Frozen-model evaluation improves understanding; changed/retrained candidates need separate development and a new untouched holdout. Preparation does not authorize Phase B training, activation or public hosting.

## Transfer to ICT324

Preserve the accepted benchmark and its own Guardian/Walker follow-up. New ICT336 findings may inform an attributed discussion/limitations update or separate study; they do not replace original samples, targets or scores. [Paper-review handoff](ict324-paper-review-handoff.md). This wiki update edits no manuscript, public research site or ICT324 model.
