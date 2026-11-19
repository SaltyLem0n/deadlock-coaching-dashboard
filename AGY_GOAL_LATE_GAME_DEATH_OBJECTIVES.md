# GOAL — Test late-game death, respawn and defensive-objective interactions

## Objective and ownership

Use **Antigravity (Agy) for the API/data/ML coding and test implementation**, with Codex independently reviewing numerical/causal evidence and updating/executing the ICT 336 notebook. Determine whether long late-game respawns combined with fewer defensive objectives improve win/comeback prediction beyond economy, death state and objective state alone. Deliver a reproducible, honestly evaluated research result and an isolated versioned candidate if justified. **Do not promise positive results or force a probability decrease to match the hypothesis.**

This is a new testing GOAL, not permission to overwrite released models or publish the app. Keep the working local dashboard and its current active-model pointer unchanged. If this prompt is given directly to Agy, complete the owned work and write a compact handoff for Codex; explicitly mark independent review and notebook execution pending until actually performed.

Canonical project: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.
Read-only research: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`.

Use a currently available high-reasoning Agy model; record its exact identifier, tool limitations and task ownership. `gemini-4-hydrogen-high` worked in the earlier stages, but do not assume old quota/model availability. When coordinated through Codex, use bounded CLI tasks via the existing `runtime/run_agy.py`, avoiding duplicate agents editing the same files. Permission-denied or unrun commands are not verification passes. Do not change global permissions or bypass restrictions; give Codex exact commands to run when necessary. Send useful progress updates; do not repeatedly poll completed processes or restart a valid long job because an observation wait elapsed.

## 1. Read the evidence before changing code

Read `HANDOFF.md`, `LIVE_V2_PLAN.md`, `validation/LIVE_V2_VERIFICATION.md`, `experiments/late-game-death-objectives/RESEARCH_PREFLIGHT.md`, `experiments/comeback-20m/README.md`, `wiki/items-respawn-and-timing.md`, the continuous-model card and frozen protocol, and `live-v2/audit/verified_semantics.json`.

Consult the read-only ICT 324 `data-study/objective-verification/` and `objective-experiment/` reports/code/receipts. Reuse their verified event-owner/type mappings where compatible. Their objectives-alone result was not a reliable improvement; do not hide the negative finding or repeat an already answered isolated-count experiment as if novel.

Current state to preserve:

- The original 9/15/20-minute ICT 324 bundles and 12-minute ICT 336 comeback model; all600 saved ICT324 predictions; old model/data files and results.
- `live-v2/models/live-v2-20261119-ranked500/`, its final-test receipt, protocol, calibration, hash-bound sources and active pointer. Full calibrated Brier0.2002 was worse than soul-lead0.1733; the existing model remains experimental.
- The old20-minute exploratory comparison:365 matched development histories,183 out-of-fold games; economy-only20m Brier0.1813 vs12m0.2333. These are already seen development results, not new final-test evidence or a confirmed gain in overall accuracy.
- The original ICT324 notebook. Codex owns edits/re-execution of `ICT336 Deadlock Code and Evidence.ipynb`; Agy supplies code, artifacts and a suggested evidence section rather than silently rewriting that notebook.

Save all new data/protocols/results under `experiments/late-game-death-objectives/` or a fresh versioned child. New isolated implementation modules are permitted. Do not edit the frozen v2 `model.py`, `training.py`, `historical.py`, `decoding.py` merely to accommodate new features; extend separately and keep old hashes valid.

## 2. Freeze questions and define the states before looking at new outcomes

Primary hypothesis: at comparable economy/time and enemy availability, **our long remaining respawn burden × our defensive-objective deficit/base exposure** improves prediction and is associated with lower eventual win probability.

Primary late-game population: observed time>=30minutes. Also report20–30,30–40,40+ as prespecified bands, with match counts and missing coverage. Define long-remaining death as>=45seconds, with>=60seconds a declared sensitivity check. Keep remaining time continuous in the model; do not tune these cutoffs after seeing outcomes.

Represent BOTH teams symmetrically using stable IDs (team_a/live2/metadataTeam0=Hidden King; team_b/live3/metadataTeam1=The Archmother). Define "fewer towers" in two ways: relative per-type objective deficit versus the opponent, and absolute own-base exposure/lane defense where verified. Guardians, Walkers, base Guardians, Shrines and Patron stages are distinct. Do not sum all types into an arbitrary universal power score. Do not infer manual carry roles; an observed top-net-worth hero is an explicitly labelled proxy.

Keep two targets separate: continuous team_a eventual winner (primary), and the currently trailing team's eventual comeback at9/12/15/20 (secondary timing analysis). Timing/target changes and later-game prevalence must not be presented as identical-task accuracy gains.

## 3. Verify current respawn rules and actual timer values

Refresh primary Valve patch notes and cite dated URLs. Starting references are the Valve posts linked in the preflight and https://deadlock.wiki/Death. The published reference curve lists38s at20m,70s at30m,85s at40m and a90s cap, with wealth/non-hero penalties, revives and Patron-phase timer shortening. Verify current build, cap/modifier ordering and exceptions; do not encode a guessed formula as observed truth.

Use actual verified remaining timers from the current semantics path. Expand the cached timing audit across available development histories, including40+minute games. Compare first observed remaining time and genuinely observed completed death-to-respawn intervals; distinguish these quantities and their observation gaps. Handle pause-adjusted clocks, disconnects, identity replacement, revives, timer jumps and phase-triggered shortening. Do not delete short/unexpected timers just to match a curve. Unknown stays unknown.

The preflight found144 near-death observations at30–40m across9pilot matches, median first remaining74.364s. This is timing feasibility evidence, not outcome association or independent accuracy evaluation.

## 4. Audit and verify objective data, with a pilot before expansion

The old objective experiment's300 raw match IDs have zero overlap with the new live500. First build a match-ID coverage inventory; do not join unrelated games by time, hero or row order. Reuse hash-checked compatible caches. For missing IDs, collect narrow metadata with timestamped objective events through the existing bounded API client.

On at least20 representative completed ranked pilot matches, verify owner mapping (the event team owns the destroyed structure), structure type, positive destruction timestamp, time origin and map/build identity. A zero timestamp is not a genuine destruction. Missing event history is not zero objectives lost. Final masks, winner-dependent ending filters, final accumulated damage and future destruction must not become current predictors. Do not require losing-core destruction for cohort eligibility; retain unconventional endings with flags.

At time t only events with0<destroyed_time<=t may enter features. "Remaining" counts need an empirically verified initial map inventory; do not assume four lanes because an enum has four IDs. If inventory is unknown, report verified as-of losses/availability instead of fabricating standing counts. Health percentages are optional only if timestamped current health/max-health has been verified; never reconstruct earlier health from final damage.

Saved-schema candidates include `BossKilledEvent` (tick, objective_team, gametime, entity class, mask change, bosses_remaining) and `CNPC_TrooperBoss`, `CNPC_Boss_Tier2`, `CNPC_BarrackBoss`, `CNPC_Boss_Tier3`, `CNPC_Boss_Tier3Core`. These are candidates, not proven semantics. Verify class/type mapping, entity generations and side encodings against actual rows and completed metadata. Verify late-join initialization: a live stream starting mid-game may lack old destruction events. On reconnect/gaps, mark status unknown until a trustworthy as-of bootstrap is restored.

Existing live collection uses3streams with a4stream bound. Test a narrow fourth objective stream or another bounded verified method. No unbounded per-entity streams, SQL aggregation/order buffering, duplicate spectate requests or sacrificed death/inventory events. Include an actual current-broadcast parity demonstration before describing the candidate as live-capable. Without verified live objectives, report the model as offline-only and record the precise missing capability.

## 5. Budget and data expansion

Use `deadlock_live.v2.budget`/durable bounded transport for every new API/data request, including failures, retries and probes. Preserve the existing ledger; never reset it. The cumulative cap remains **20,000,000,000 decoded payload bytes**. This experiment additionally has a **2,000,000,000-byte subcap** from its starting ledger snapshot. Cache hits cost0. Bound responses, waits, retries and SSE reads before consuming beyond a reservation; respect Retry-After and submission pacing. No raw-demo bulk downloads or personal Steam identifiers.

Review the20-match pilot's semantics, missingness and byte/storage cost before expanding. Target at least1,000 unique completed ranked histories across at least7calendar days, with recorded build/patch coverage (unknown versions must stay unknown). Include short games in the full continuous cohort; ongoing late-game analyses necessarily condition on reaching the time band. Save all candidate/exclusion/failure counts and sampling rules. Do not preferentially select comebacks or interesting deaths.

If the subcap/data availability prevents the intended coverage, stop safely with exact counts/limitations and a useful partial research handoff; do not relabel a narrow or unverified sample as a completed broad validation. Old data can be reused for development, but every previously examined match must be excluded from the new untouched final holdout.

## 6. Leakage control and isolated comparisons

Create a new experiment protocol before fitting/scoring, with fixed cohort windows, feature definitions, folds, candidate grids, metric/uncertainty rules, subgroup thresholds and calibration policy. Source outcomes, future objectives, remaining match duration, player IDs, manual roles, desired items and split labels are excluded from input features. Duration/ending data may be used for explicit retrospective eligibility/splitting audits, never to fabricate a live state.

Use chronological match-grouped60/10/10/20 fitting/tuning/calibration/final-test partitions, targeting>=200 entirely unseen final matches. Exclude from that final set all prior ICT324 benchmark/objective experiments, old ICT336 development/test/pilots, the live500 and the20-minute exploratory IDs. Verify final games are later than completed development games, with pause/clock/publication-time limits disclosed. Acquire/score final outcomes only after all model/feature/calibration choices are frozen; no repeated final-test tuning.

For development uncertainty use expanding chronological folds with purging of games whose outcome would not yet be available. Fit preprocessing inside each training fold. All frames of each game stay together; use1/n_frames_in_match weights and bootstrap whole matches (and report time-window sensitivity), never independent-frame confidence intervals.

Run a controlled feature ladder with identical source rows, partitions, baseline settings and model-family/grid policy:

1. Elapsed-time + economy/KDA base.
2. Same base + verified death/respawn.
3. Same base + verified objective state.
4. Same base + both groups, additive.
5. Same base + both + explicitly declared interactions (respawn burden × defensive loss/exposure, with time and opponent availability controls).

Include the current80-feature pipeline and soul-lead/class-prior references as separately labelled comparisons. Keep item/currency features fixed in any paired death/objective comparison so a gain cannot be attributed to a changed inventory feature set. Use regularized LR and a compact fixed HGB grid; the prior LR C=[0.1,1,10] and HGB leaves=[15,31], max_iter200, learning_rate.05, L2=1, early_stopping=False, seed42 are a starting grid to predeclare. Do not expand grids after looking at final scores.

Use tuning Brier with ties favoring LR/lower complexity. Preserve a separate calibration partition; examine class-mix drift and calibration diagnostics on development. Precommit calibrated primary versus raw secondary reporting; never switch to raw or fit to final prevalence after observing final outcomes.

## 7. Test the user's combined-state hypothesis

Report eventual-win rates and model error for comparable late-game states: neither condition, long respawn only, objective deficit/exposure only, both. Give frames AND unique matches, propensity/confounding limitations, economy/time/opponent-alive distributions and missingness. Use descriptive stratification/matching on prespecified covariates and adequate support; do not call observational differences causal.

Check that interaction models respond sensibly to observed death/respawn transitions while separating simultaneously changed economy/objectives. Any controlled perturbations must be explicitly synthetic model-sensitivity checks, use feasible states, and never be described as causal effects. Consider counterexamples: our team has fewer buildings, but the entire enemy team is dead; or a Patron phase shortens our actual respawn timer. Investigate unsupported or opposite-direction effects instead of forcing a penalty/monotonicity rule to make the desired conclusion appear true.

Primary metric: match-balanced Brier with paired match-level uncertainty against the strongest same-cohort baseline. Also log loss, AUROC, calibration/reliability and threshold accuracy with explicit denominator. Report late-game/subgroup support and interactions/ablations, including null or harmful effects. Sparse subgroups (fewer than30unique games per comparison group) remain descriptive rather than strong effect claims. Any60s future objective-loss diagnostic is a separate outcome label, never an input.

Repeat the9/12/15/20 timing comparison only on a matched eligible development cohort with a fixed180s lookback (20m uses actual17m observations) and a declared as-of lag bound. Show own-dummy skill, changing trailing sides/base rates and the coach's loss of intervention time. Do not conflate this with continuous-winner final-test accuracy.

## 8. Verification, handoff and completion

Meaningful automated checks: owner/side/lane mapping, zero-time placeholders, missing-versus-zero, as-of boundaries/no future events, late join/reconnect/identity, pauses/timer modifiers, structure phase changes, match-grouped/purged partitions, fit-only preprocessing/calibration and feature use. Cover jointly weak defenses + long respawn and the counterexamples. Reproduce all600 original predictions and protected hashes after any integration-related edits.

Deliver versioned source, protocol, source manifests, coverage/failure/budget report, all frozen predictions, plots, feature-ladder/ablation results, match-level intervals, model card, and a concise `HANDOFF.md` inside the new experiment. Preserve existing reports. Provide Codex a notebook-ready summary and exact reproduction commands. Codex independently recounts metrics/splits/hashes, appends the new evidence to the ICT336 notebook, executes it, and checks its HTML/figures.

The research GOAL can finish with a supported positive, null or negative conclusion. Completion requires valid data/method/evidence and an honest statement of whether the interaction helps—not a forced accuracy increase. A candidate may be called live-capable only after actual objective/live parity proof. Do not activate, overwrite or publicly deploy a new model as part of this testing goal. If data/semantics/coverage are insufficient, report the unfulfilled requirements explicitly rather than declaring full success.
