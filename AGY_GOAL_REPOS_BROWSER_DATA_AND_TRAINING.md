> Superseded execution ownership: the user assigned this entire GOAL to **Codex**. See [the current Codex execution prompt](CODEX_GOAL_REPOS_BROWSER_DATA_AND_TRAINING.md). This file preserves the earlier Agy planning context.

# GOAL — Organize ICT 324 / ICT 336, import browser data, and evaluate a larger-data candidate

## Objective, authorization and ownership

Deliver two understandable course repositories, a shared versioned local data/model store **inside SCHOOL DOCs**, and an isolated, reproducible ICT 336 training experiment using **5,000–10,000 eligible unique ranked matches across multiple weeks**, if the approved 20 GB budget and available data permit it. Keep the ICT 336 dashboard **local**. Public hosting, deployment, tunnels and automatic activation of a new model are outside this GOAL.

Use **Antigravity (Agy)** for repository preparation, import/configuration code, browser downloads, local data processing and ML implementation/tests. **Codex** independently reviews the migration, data/causal/numerical evidence, and appends/executes `ICT336 Deadlock Code and Evidence.ipynb`. Record the exact available Agy model identifier and actual tool capabilities; prefer a capable reasoning model for migration/data semantics and ML. Do not claim another agent's unperformed review. Do not launch competing writers against the same files. Follow applicable project instructions and preserve unrelated changes.

The user has approved GitHub containing code, documentation, small results, split IDs and artifact manifests, with bulky data/caches/recordings local. They explicitly chose **browser downloads of selected parts** to avoid long per-match API acquisition waits. Implement that workflow; a script that fetches every match through the API does not satisfy it. Local DuckDB/Python processing after browser download is expected.

This file is an execution prompt, not evidence that execution has happened. Agy should finish its owned work and supply a handoff; the overall GOAL remains pending until Codex's required independent review/notebook checks are complete.

## 1. Read current state and freeze preservation receipts

Canonical paths:

- ICT 324: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`.
- Existing ICT 324 Git checkout: its `website` child; origin `https://github.com/SaltyLem0n/deadlock-early-game.git`.
- ICT 336: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.
- **Approved shared root: `D:\SCHOOL DOCs\Deadlock Shared`**. Do not use the previously proposed `D:\Deadlock Shared`.

Read `NEXT_STEPS_REPO_AND_DATA_PLAN.md`, `HANDOFF.md`, the current README/wiki model status, `models/manifest.json`, `validation/LIVE_V2_VERIFICATION.md`, the live-v2 manifest/protocol and `experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md` plus `audit.json`. Consult the earlier LDO GOAL for tested semantics, not as permission to repeat its methodological mistakes. The Buildlocker review is optional background; its numbers are not our benchmark.

Reinspect Git roots, worktrees, remotes, branches, dirty state, file sizes and active processes. Inventory absolute-path dependencies and protected hashes before mutation. Preserve ICT 324's accepted 9/15/20-minute benchmark, source files, notebook, paper and published results; the ICT 336 12-minute model; live-v2's frozen source/bundle/protocol and active pointer; all 600 original predictions; LDO-v1's frozen artifacts and Codex review; and the existing durable budget. Original frozen sources must not be edited merely to add new configuration. Add adapters separately.

`D:\ICT 324` and `D:\ICT 336` contain other coursework; they are not cleanup targets. Never infer that a similarly named folder is disposable. Verify resolved absolute targets remain within the intended project/shared directories before any recursive move. Use one shell end-to-end for file operations. Prefer verified copies and reversible staging; do not delete originals or rewrite history to make the layout look clean.

## 2. Establish exactly two first-party project repositories

**ICT 324 repository:** reuse the existing `deadlock-early-game` history. Its scope should clearly include research/reproduction source, the authoritative notebook, reports, small evidence and the existing website. **ICT 336 repository:** establish a repository for the current dashboard, named `deadlock-coaching-dashboard` unless the inventory identifies an existing intended repository. Do not create competing copies/remotes or a third shared-data repository. Third-party dependency checkouts are dependencies, not additional first-party course repositories.

Create a written source-to-destination map before changing Git roots/layout. Preserve commit history, website asset/download URLs, launch commands and evidence provenance. A migration branch or temporary staging checkout is acceptable during the move; the final documentation must identify one canonical checkout per course and distinguish temporary/archive folders. Do not leave nested first-party `.git` directories or ambiguous parallel copies. Do not break the existing published ICT 324 website to reorganize its local source. If changing publication configuration would be necessary, keep that change separate and leave the existing publication intact in this GOAL.

Start each root README with purpose, canonical path, run/reproduction command, authoritative notebook, current model/data versions and relationship to the other course. Add a compact migration/provenance record, an index of evidence and a shared configuration example. ICT 324 is the preserved foundation; new ICT 336 experiments do not silently replace its accepted study.

Use path-specific Git exclusions for bulk raw/processed data, caches, downloads/partials, virtual environments, credentials, sessions/recordings and oversized generated artifacts. Keep small protocols, split IDs, source manifests/checksums, metrics and necessary notebook evidence tracked. Do not blanket-ignore all JSON/CSV. Prefer local model exports plus tracked manifests for bulky binaries. Preserve already published reproduction artifacts; do not strip old history under the guise of size cleanup. Add a file-size/staging audit so new bulk files cannot accidentally enter a commit. Avoid Git LFS as a way to upload the full dataset.

Prepare and review the local commits before any remote action. Reuse the known ICT 324 remote; for a new ICT 336 GitHub remote use the user's authenticated account and default to private. Verify staged contents contain no bulky data, credentials or private identifiers. Code repository synchronization is distinct from website hosting: no Pages/Render/other deployment for ICT 336, no force pushes, no existing visibility changes and no unintended publication triggers. If authentication or a required capability is unavailable, preserve the completed local work and hand off exact remaining commands; do not claim remote synchronization happened. Codex reviews before the prepared repository migration is finalized/pushed.

## 3. Add shared immutable artifact storage without breaking old experiments

Use this root, not a third repository:

```text
D:\SCHOOL DOCs\Deadlock Shared\
  downloads\      # original downloaded parts and partials
  datasets\       # validated, immutable dataset versions
  models\         # versioned ICT324 and ICT336 exports
  manifests\      # acquisition/import, schema, provenance and checksums
```

Introduce configurable data/model roots (for example `DEADLOCK_SHARED_ROOT`) with a tracked example configuration and ignored machine settings. Avoid circular project imports. Every consumer selects explicit dataset/model IDs; no silently changing `latest` dataset during an experiment. Each export records feature order, preprocessing, model hash, originating project/version, training split/protocol and compatibility requirements. ICT 336 can consume a frozen ICT 324 export without refitting it.

Hash-check copies before switching readers. Test new configuration and original model parity before any relocation. Retain compatibility paths or explicit references for old frozen experiments rather than modifying their sources or historic receipts. Initially register existing histories at their original locations if copying them would waste space; all newly acquired data lives in the approved shared root. Do not duplicate large trees simply to fill a new layout. Git is not the backup for these artifacts; document a separate backup procedure.

## 4. Enforce the 20 GB limits and notify before expansion

Use decimal **20 GB = 20,000,000,000 bytes**. Make both transfer and disk accounting visible:

- New browser acquisition has a hard 20 GB cumulative incoming-byte ceiling, including partial/failed/retried transfers. Preserve the pre-existing cumulative API budget and apply any smaller remaining combined allowance. Capture an immutable start snapshot; do not reset or silently enlarge the original ledger. Register browser imports in a separate reconciled ledger/receipt without pretending they were API cache hits or double-counting the same transfer.
- Treat 20 GB as the maximum **additional bulk-data working footprint** for this GOAL: downloaded parts, partials, processed copies, temporary query spills and duplicate migration copies all count. Inventory existing historical artifacts separately; copying them into the new workspace consumes new disk allowance. Track file bytes and actual free-disk headroom, plus a peak-space estimate before transformations.
- Reserve each selected part's displayed/verified size and expected processing headroom before downloading. Use bounded sequential downloads or small batches with known reserved totals; never let automatic retries/parallel transfers run past the cap. Unknown file size is not permission for an unbounded transfer. Retain partials for resume and account for them.
- At 80% of either allowance, show used, reserved, remaining, eligible-game yield and forecast. **Stop before an operation would exceed a limit and notify the user** with the exact proposed additional GB and purpose. The user's request to be reminded is event-driven, not a request to create a scheduled reminder. Do not wait until the disk is full or delete unapproved data to continue.
- If browser tooling cannot establish or bound transfer usage, report that limitation and use conservative reservations; do not claim packet-exact accounting. Hashes/file sizes prove stored content, not every retransmitted byte.

If 5,000–10,000 suitable matches do not fit, deliver exact useful counts and a bounded partial result. Do not force the target by breaching the cap or including invalid/duplicate games.

## 5. Browser-first pilot, then a deliberate part selection

Refresh the official catalogue in the browser: `https://deadlock-api.com/data-dumps`; manifest shown there: `https://data.deadlock-api.com/v1/manifest.json`. Earlier inspection listed purchase/sale, death, timestamped stats and objective arrays in `match_player`, but verify the execution-time schema/files. Download via the actual visible file links/download controls; preserve original files, names/URLs, manifest version and retrieval times. No bulk raw demos, unrelated profile tables, personal identifiers in public outputs or per-match API acquisition loops. Existing local telemetry may be reused for checks.

Start with a small selection, normally 1–3 small parts within a **250 MB pilot download reservation** (also inside every overall cap), chosen from current visible sizes. This is a pilot budget, not a requirement to spend 250 MB or a guarantee of complete matches. Record all selected parts and why they cover the needed population. File build/partition labels do not necessarily equal match-date ranges. If complete games require more shards, document the join/completeness issue and plan the next bounded batch; do not pronounce the source unusable or fabricate 12-player games from unrelated rows.

Import locally with DuckDB/Parquet/Python using configured memory/spill limits. Pin one source snapshot. Reconcile base/delta duplicates according to the provider's documented newest-`created_at` rule per `(match_id, account_id)`; handle equal-version conflicts explicitly. Check complete six-per-side identities, source types, ranked/completed eligibility, winner labels, short games, missing arrays, timestamps/cadence, date/rank/build coverage, deduplication and overlap with all previously examined matches. Record download-to-valid-game yield before scaling. Unknown versions stay unknown. Sampling cannot select on comebacks or interesting deaths.

Validate against a small hash-identified set of our existing verified histories wherever IDs overlap. Schema columns alone are not proof of values or live compatibility. If they do not overlap, report that and use independently checked same-source event consistency rather than inventing parity.

Write a pilot report and exact part-selection manifest, projected bytes/space and attainable unique-match/date coverage. Continue autonomously within the approved budget once the data checks pass. Pause only a dependent stage with a concrete unsupported capability or limit; keep useful independent work moving.

## 6. Verify feature timing before training

Reconstruct each state using only observations/events available by time t; no future interpolation. Exclude match duration, winner, final masks/damage, future item sets, IDs, split labels and final rank changes from predictors. Outcomes may be retained separately for supervised labels and retrospective audits.

- **Death/respawn:** actual completed `death_duration_s` may reflect later revives/phase changes. It is not automatically the remaining timer known at death. Verified timestamped death and respawn transitions can update life state as those events occur; do not expose a future endpoint/duration as a current remaining-time feature. Compare semantics with existing verified telemetry. If initial/current timers cannot be established, use honestly named supported death features and keep remaining time unknown; do not claim the long-respawn hypothesis was tested from that source.
- **Items:** reconstruct ownership from purchases and sales effective by t; verify flags/components/upgrades and avoid double counting replaced components. Spending intent is not ownership. Nominal item value is not a proven current price or unspent-wallet balance; cumulative economy-source fields are not automatically spendable currency. Manual role tags and desired builds do not enter ML. Test inventory features separately from death/objectives.
- **Objectives:** use positive destruction times <=t, verified owner/type mappings and observed inventory. Ignore zero-time placeholders and distinguish missing history from zero losses. Preserve Guardians, Walkers, base groups, Shrines and Patron phases separately. Do not use final objective masks to infer earlier standing structures.

Freeze a supported-feature specification, timing resolution and missingness policy after the pilot. The bulk metadata may support a coarser-time model rather than the frozen 80-feature five-second live model. Label that model separately; do not stretch coarse histories into fake high-frequency evidence. A missing essential feature is a capability limitation, not a zero.

## 7. Corrected larger-data experiment

Use a new versioned experiment directory and candidate ID; leave LDO-v1/live-v2 unchanged. Target **5,000–10,000 unique eligible ranked games across multiple weeks**, reporting new versus reused matches and date/build support. Include short games in the overall winner cohort; late bands naturally condition on survival to the band. Treat every previously scored/inspected final game, including LDO-v1's 202, as already examined; never reuse it as a new untouched final test.

Before fitting or looking at new final outcomes, freeze code/source hashes, dataset manifests, exclusions, target/feature order, folds, grids, calibration policy, subgroup definitions, primary metrics, uncertainty and completion rules. Use chronological game-grouped fit/tune/calibrate/final partitions, with **purging by conservative outcome-availability time**, not just start order. Include observed pauses and a declared publication buffer where established; quantify unknown timing. Assert zero shared IDs and no earlier-stage outcome ending at/after the next decision boundary. Apply this throughout the main ladder, not only the secondary timing analysis. Use purged expanding development folds and fit-only preprocessing.

Reserve a later final cohort spanning multiple days, with an initial target of >=1,000 games across >=7 UTC start dates if source/budget support permits. Declare exact eligibility/support before scoring. **Finish model selection and calibration, hash/save the candidate, then acquire/open that final outcome cohort once.** Select development files separately first. Bulk files may mix windows; inspect their selection feasibility before promising acquisition blinding. If final labels arrive in a mixed file early, record the exposure and choose genuinely unacquired later final data; do not relabel a local quarantine as proof that acquisition occurred after freeze. If available parts cannot support the required separation, hand off the limitation before final scoring. Never rewrite the protocol after testing and call it preregistered.

Primary target: eventual Hidden King / Team A win. Keep the trailing-team comeback target at 9/12/15/20 minutes separate, with actual 180-second lookback observations and a declared lag bound. Use stable side IDs; never derive labels from display names. For timing, export matched eligible IDs, fold membership, trailing-side switches and own-dummy skill; acknowledge later targets/base rates and reduced intervention time.

Controlled comparisons: economy/time/KDA; +supported death; +objectives; +both; +declared explicit interactions, with inventory treatment identical across these steps. Compare inventory in a separate paired ablation. Use one compact predeclared LR/HGB grid and class-prior/soul-lead references on identical rows/partitions. Report fixed-family comparisons as well as selected-pipeline comparisons so a family change is not attributed purely to features. Calibration uses its own partition; calibrated primary/raw secondary is decided before final scoring.

Report match-balanced Brier primarily, plus log loss, AUROC, calibration and threshold accuracy. Give 20–30/30–40/40+ and 30+ support, paired whole-match intervals against the strongest baseline, and a declared start-day/block sensitivity where support allows. Do not infer significance from one model's interval. Analyze long-death/defense states at comparable economy/time/enemy availability using prespecified strata or matching with support counts; report residual confounding. Symmetric sides from one game are not independent observations. HGB may already learn interactions: no gain from product columns does not mean no gameplay interaction. Positive, null and negative results are all valid outcomes; never force a death penalty or promise improved accuracy.

## 8. Verification, evidence and handoff

Meaningful tests must cover importer/deduplication, incomplete games, array alignment, missing-versus-zero, causal boundary events, future duration/item/objective leakage, outcome-availability purging at every partition, split exclusion, fit-only preprocessing/calibration, correct bootstrap unit and configuration/path compatibility. Export full-precision predictions for every compared model, raw/calibrated outputs, observed timestamps, weights, game/split/fold IDs, selected settings, environment versions and source/data/model hashes. Do not round the only saved predictions/weights to six decimals.

Verify the original 600 checkpoint predictions exactly and all preservation hashes after migration. Check local dashboard launch/recorded-mode behavior and shared-model compatibility using the configured paths; distinguish recorded inference from an actual live test. Full live objective/bootstrap/reconnect parity is not a completion claim without actual proof; retain offline-only labels where needed. Do not activate the candidate or deploy publicly.

Deliver a root repository index, migration map, ignore/staged-size audit, shared configuration/export manifests, browser acquisition and disk/transfer ledgers, pilot/coverage reports, frozen experiment/model card, predictions/plots, tests and a compact Agy handoff listing verified versus unrun checks and remaining capabilities. Put code/small evidence in the appropriate course repository; bulky artifacts in the shared store, referenced by hashes.

Codex independently reviews the migration and numerical/causal evidence, checks all staged contents before remote finalization, appends the new notebook section, executes it and inspects HTML/figures. Agy supplies notebook-ready artifacts without modifying the Codex-owned notebook or claiming this review passed in advance.

## Completion gates

1. Two canonical first-party course repositories are understandable, Git history and working local behavior preserved; remote state and publication status are accurately reported.
2. Both projects can resolve their intended immutable shared exports under **`D:\SCHOOL DOCs\Deadlock Shared`**, with tested hashes/provenance and no bulky Git uploads.
3. Browser-imported data is validated and fully accounted within all 20 GB limits. Any capacity expansion was explicitly requested with actual numbers before crossing a cap.
4. A valid isolated experiment and independently reviewable evidence are delivered, or a concrete dataset/capability/budget shortfall is clearly marked **partial**, with exact support and no false success claim. Scientific null findings alone are not failure.
5. Codex's independent checks and notebook execution are actually completed before overall completion. Keep ICT 336 local and the current active model unchanged.
