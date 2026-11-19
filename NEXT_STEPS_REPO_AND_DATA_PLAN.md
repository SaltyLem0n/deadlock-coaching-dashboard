# Next steps: two repositories, shared local artifacts, browser-first data

Revised by Codex, 19 November 2026 (Asia/Bangkok), incorporating the user's approvals and corrections. This is a plan: no repository migration, bulk download, training or deployment has been performed. Execution prompt: [CODEX_GOAL_REPOS_BROWSER_DATA_AND_TRAINING.md](CODEX_GOAL_REPOS_BROWSER_DATA_AND_TRAINING.md).

## Decisions requested by the user

- Keep ICT 336 local. Public app hosting is deferred. Local live-match prediction is a separate capability and remains useful.
- Prefer browser downloads of official bulk data over per-match acquisition calls for the next training dataset.
- Maintain one ICT 324 repository and one ICT 336 repository. Share datasets/model artifacts locally without committing bulky data to GitHub.
- Shared storage must be **inside SCHOOL DOCs**: `D:\SCHOOL DOCs\Deadlock Shared`.
- Download selected parts through the browser, with a **20 GB cap** and an alert before more capacity is needed. Faster bulk acquisition is the reason for this choice; do not replace it with a per-match API collection job.
- Target **5,000–10,000 eligible unique ranked matches** across multiple weeks, subject to actual coverage and the cap.

## Current inventory

- ICT 324 project: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`.
- Its existing Git repository is the `website` child, with origin `https://github.com/SaltyLem0n/deadlock-early-game.git`, branch `main`. The inspected tracked working tree was clean. The project root is not itself a repository.
- ICT 336 project: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`. It has no `.git` directory. Current ignore rules exclude virtual environments, bytecode, environment secrets, sessions/runtime/logs, but not the bulky training collections.
- The coursework folders `D:\ICT 324` and `D:\ICT 336` exist and contain other course material. Their existence is not evidence of duplicate Deadlock applications; do not delete them as cleanup.

## 1. Establish clear ownership before relocating data

Reuse the existing ICT 324 Git history rather than creating a competing third repository. Expand its tracked scope to the research source, notebook, reports, reproducibility instructions and existing website. Plan any Git-root/layout migration explicitly so existing website URLs and history are preserved; keep the published ICT 324 site unchanged during this local organization stage.

Create the ICT 336 repository around the current canonical dashboard project, with a descriptive name such as `deadlock-coaching-dashboard`. It owns the coaching application, live adapters, new experiments, tests, notebook and project documentation. Creating a repository does not require deploying the website.

Each repository needs a short root README answering: purpose, run command, authoritative notebook, current model, data locations and relationship to the other course. Keep small metrics, split IDs, protocols, manifests and hashes in Git so results remain traceable. Inventory sizes and staged files before committing. Exclude raw histories, Parquet datasets, caches, environments, session recordings and large generated artifacts by directory; do not blanket-ignore JSON/CSV because many evidence files are small and necessary.

## 2. Share immutable local data/model versions

Approved shared storage: `D:\SCHOOL DOCs\Deadlock Shared` (not a third Git repository):

```text
D:\SCHOOL DOCs\Deadlock Shared\
  downloads\          # original browser downloads, receipt and checksums
  datasets\           # immutable validated dataset versions
  models\             # immutable ICT324/ICT336 model export versions
  manifests\          # source/schema/feature/protocol/hash provenance
```

Both projects should use configurable data/model roots and version IDs, with an example configuration in Git and machine-specific settings ignored. ICT 336 consumes an explicit frozen ICT 324 export including preprocessing, feature order, model and provenance; it does not silently read whichever mutable model was trained last. New ICT 336 results do not overwrite the completed ICT 324 benchmark/paper.

First configure the shared paths and verify copied artifacts against source hashes. Only then change readers and run parity checks; relocate originals or archive superseded folders only after all references, notebooks and launchers work. Preserve the original frozen hashes and old experiment receipts. Git exclusions do not provide a backup: maintain a separate backup of shared artifacts.

## 3. Use the official browser catalogue for a small data pilot

Verified browser catalogue: https://deadlock-api.com/data-dumps . Manifest: https://data.deadlock-api.com/v1/manifest.json . At the earlier 19 November 2026 inspection the page displayed manifest v1643, updated 14:40 UTC, and `match_player` was approximately 694 GB across 1,541 files. Refresh the catalogue before selecting files; these are an observation, not an execution-time guarantee. Use selected parts.

The expanded official column catalogue lists:

- `death_details.game_time_s` and `death_details.death_duration_s`;
- `items.game_time_s`, `items.item_id`, `items.sold_time_s`, flags and upgrade fields;
- `objectives.destroyed_time_s`, `objectives.team_objective`, `objectives.team`;
- `stats.time_stamp_s`, net worth and KDA histories, match mode, team and winner.

This verifies schema availability only, not populated fields, cadence, semantics, causal validity or live parity. The page warns that base/delta rows can repeat: retain the newest `created_at` per `(match_id, account_id)` when combining the chosen snapshot files. Account identifiers are only local join keys, not ML inputs or public evidence. Preserve complete games with 12 distinct players; a single shard may not supply complete games. File-build times are not necessarily match-date windows.

Download a small bounded selection through the browser, save original URLs/version/file sizes/checksums and import receipts, then use local DuckDB/Parquet processing. Establish coverage, cross-shard match completeness, time resolution, download-to-eligible-game yield and overlap with existing matches before scaling. Use 20 GB = 20,000,000,000 bytes as the maximum new bulk-data workspace, including raw/partial downloads, processed datasets and temporary copies. Track incoming bytes separately, with a 20 GB transfer ceiling as well; preserve the existing cumulative API budget and enforce any smaller remaining combined allowance. Browser transfers must be represented by external-import receipts, not silently treated as zero bytes or used to reset the existing ledger. Estimate peak disk use before each part or processing operation. Warn at 80% of a limit and stop before exceeding it; give the user the exact extra capacity needed before any expansion. Existing historical files are inventoried separately and must not be copied into the capped workspace without accounting for their size.

**Critical causal distinction:** a completed death's actual duration can include a later revive or phase change and is not automatically the respawn timer known at the instant of death. Likewise, final item sets, future sale times, final objective masks and final damage cannot become earlier predictors. Compare a sample against our verified telemetry; keep unsupported features unknown. Metadata histories may support a separate coarser-time model without reproducing the80-feature five-second live model. Do not rename a coarser experiment as live-v2 parity.

## 4. Train a corrected, isolated successor after the pilot

The approved target is 5,000–10,000 eligible unique ranked games over multiple weeks, subject to pilot coverage and byte costs; this is a target, not a guaranteed yield or improvement. Reuse existing data as development where appropriate. All previously evaluated games, including the 202 LDO-v1 final games, are excluded from a new untouched final test.

Freeze source/feature/cohort/metric/calibration rules before new testing. Purge outcomes unavailable at each development boundary, use expanding chronological development folds, and fix model/calibration choices before downloading/opening the later final-outcome cohort. Aim for a final cohort spanning multiple later days rather than one 52-minute window; choose its support target in the predeclared protocol. Export full-precision per-game predictions, fold IDs, provenance and paired match/day-aware uncertainty.

Retain economy, death, objectives, combined and explicit-product comparisons with consistent inventory treatment. Test item-history features separately where verified. Report Brier/calibration and paired uncertainty; do not require a positive result. Keep the candidate offline if live feature parity remains unverified. Codex reviews evidence and updates the notebook; Agy can own the isolated importer/training implementation when the user proceeds with that delegation.

## Recommended order

1. Prepare the two repository scopes, documentation and exclusions; preserve current canonical paths during this stage.
2. Add configurable shared artifact locations and hash-verified exports.
3. Validate one small browser-download pilot and produce an exact next-download list and cost estimate.
4. Freeze and execute the corrected larger-data experiment; integrate locally only when justified.

Public deployment is outside this plan.
