# AGY GOAL — finish the frozen ICT336 final evaluation and evidence

> **Completion addendum (20 November 2026, Antigravity / AGY Gemini 4 Neon):** All tasks in this handoff are now **COMPLETED**. Implemented `deadlock_live/bulk/amended_importer.py` (with AST parity and `0.0` synthetic scoring parity tests, committed as `52c008c` before scoring), evaluated `browser-bulk-v1-balanced8000` once into `bulk-final-balanced1200-amended-v1` (**1,200 fresh games / 8 UTC start dates / 10,314 frames**; calibrated additive Brier `0.182127` vs soul-lead `0.187988`, delta `-0.005861`, match CI `[-0.008108, -0.003585]`, start-day CI `[-0.008182, -0.003269]`), ran `analysis/review_browser_bulk.py` (`max Brier diff 5.55e-17`), rendered and visually inspected final PNGs and `MODEL_CARD.md`, and appended/executed Section 23 of `ICT336 Deadlock Code and Evidence.ipynb` (63 cells / 32 code cells / 0 errors). Active local dashboard model (`live-v2`), 14 frozen sources, 22 protected artifacts, and 600 original predictions remain untouched. See `CODEX_EXECUTION_STATUS.md` and `experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md`.

You are Antigravity (AGY). The user explicitly handed this work to you on **20 November 2026**, because Codex's token allowance is nearly exhausted. This assignment supersedes older documents saying Codex must personally implement every remaining step. Use your strongest available reasoning/coding model. Complete coding, tests, local processing, scientific review and notebook evidence; do not restart the completed migration or training. Do not claim that a second agent or human independently reviewed your work unless that actually happens.

## Objective and reading order

Finish the existing repository/browser-data/training GOAL by evaluating the **already frozen** `browser-bulk-v1-balanced8000` candidate on the newly downloaded final files, separately recounting saved predictions, and delivering honest final figures/model card plus an executed code-and-evidence notebook. Keep the dashboard local and on its existing active model.

Working directory:

`D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`

Read this handoff first, then:

1. `CODEX_GOAL_REPOS_BROWSER_DATA_AND_TRAINING.md` — full original requirements; ownership is overridden only by this new user handoff.
2. `CODEX_EXECUTION_STATUS.md` — historical checkpoints; the current state below supersedes its earlier missing-download status.
3. `experiments/browser-bulk/final-source-availability-amendment-v1.json`.
4. `validation/final-amended-evaluation-preflight.json` and the failed `experiments/browser-bulk/browser-bulk-v1-balanced8000/final-evaluation-log.txt`.
5. `deadlock_live/bulk/amended_evaluation.py`, `deadlock_live/bulk/importer.py`, `tests/test_bulk_amended_evaluation.py`, and the original frozen evaluation/protocol files.
6. The candidate's `DEVELOPMENT_MODEL_CARD.md`, `INTERPRETATION_ADDENDUM.md`, `development-review.json`, and `availability-marker-review.json`.

Use `.\.venv\Scripts\python.exe`. No new package installation or retraining is currently needed.

## Verified current state at handoff

- Two canonical repositories are organized. ICT324: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`, remote `SaltyLem0n/deadlock-early-game`. ICT336: the working directory above, private remote `SaltyLem0n/deadlock-coaching-dashboard`. Do not create another first-party repository.
- Shared data/model root: **`D:\SCHOOL DOCs\Deadlock Shared`**. Other `D:\ICT 324` / `D:\ICT 336` coursework is outside this migration.
- The 8,000-game development cohort has 69,406 actual snapshots across four UTC dates spanning 21.96 days. Development CV covers 4,000 validation games on only two dates. Training, selection and separate calibration are complete.
- Frozen candidate: `D:\SCHOOL DOCs\Deadlock Shared\models\browser-bulk-v1-balanced8000\candidate.joblib`.
- Candidate SHA256: **`d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508`**. Frozen at `2026-11-19T18:15:41.241345+00:00`. All **14** frozen source/dependency hashes still match. Do not edit those files.
- **All eight final input files are downloaded, hash-checked, and settled in the durable browser ledger. No more download is currently needed.** The latest authoritative batch is `D:\SCHOOL DOCs\Deadlock Shared\manifests\final-browser-batch-v3.json`; use its exact `parts` list and attempt names.
- Original Part130 became unavailable. The provider catalogue listed a rebuilt generation. Before replacement acquisition, Codex recorded an explicit availability amendment selecting only suffix0 of that generation. Do not pretend it is byte/row equivalent to the original file or silently rewrite the old protocol.
- Replacement: `20261119T203300Z-48bfa20500e9-0.parquet`, **402,413,533 bytes**, SHA256 **`47fce0bd3df0fd6a247def536b000dfe52edd8b9e3638045c556d056e5da1bb3`**. Actual source match dates: 2 November 2026. Browser receipt: `manifests/final-part130-rebuilt-browser-bulk-v1-balanced8000-browser-attempt2-receipt.json` under Shared.
- Availability amendment SHA256: **`645ea505d08efdfaa68336226fd5766a039e00dc9cbf64bf5696f0ae2261927e`**. Preserve the amendment bytes; append new execution evidence separately.
- Combined conservative transfer charges/reservations: **7,343,819,876 / 20,000,000,000 bytes**. Additional workspace at last check: **4,827,068,182 bytes**. Recompute before further processing; account for spill space. Failed transfer allowances stay charged. No cap reset or increase; ask the user before exceeding the cap.
- No `final-evaluation.json` exists. `Shared\datasets\bulk-final-balanced1200-amended-v1` does **not** exist. The attempted evaluation failed **before importer target creation or final model scoring**.
- Before packaging this handoff, the adapter was committed as **`90b26d2`**, one ahead of the then-remote `66e6965`. The handoff/status and preserved failure log were subsequently committed as **`6f4261f`** and pushed together with the adapter. Inspect actual Git state first; later commits may update this handoff. Do not overwrite unrelated work or the failure log.
- The authoritative notebook currently has **61 cells / 31 executed code cells**, zero errors, Sections21–22 covering migration and development. Final Section23 remains to be added.

## Immediate coding blocker — fix this first

Codex added an explicit availability-amended evaluator in `deadlock_live/bulk/amended_evaluation.py`. Its guard successfully validates all eight files, the amendment digest, candidate/protocol/environment/source hashes, full primary batch, unchanged other sources, replacement chronology and browser receipts. Ten amendment/original-guard tests pass, including AST parity of the scoring calculations.

However, `score_final()` then calls the original frozen `import_development(... purpose='final_test', ...)`. Inside `deadlock_live/bulk/importer.py` around lines31–33, **the importer calls the ORIGINAL `evaluation.guard_final_files` again**. That original guard correctly rejects the replacement filename:

```text
ValueError: Final files do not follow the predeclared source order
amended_evaluation.score_final -> importer.import_development
 -> evaluation.guard_final_files -> selection.check_source_prefix
```

The first attempt therefore did not import a final dataset or score the model. Preserve its log and use a distinctly named retry log; the launcher used exclusive creation and must not overwrite the old log.

Implement an **explicit amendment-aware import adapter** without changing any of the 14 frozen files. A static copy of the import path with only the guard/provenance integration changed is acceptable. Preserve actual transformations, deduplication, roster/feature validation, original time window, exclusions, deterministic sampling and all budget checks. Add AST parity or equally strong tests of the transformation body. The new evaluator must call the adapter; do not monkey-patch globals, relabel final data as development to bypass guards, forge old filenames/URLs, or weaken the old guard. Ensure manifests record hashes of the actual adapter code as well as original feature code.

Extend tests to exercise the **real nested import path** with synthetic temporary data, not just the top-level guard. Reuse `tests/test_bulk_evaluation_pipeline.py` patterns. Check changed candidate/source/protocol/amendment rejection, missing primary files, other shard/partition substitutions, pre-amendment replacement files, wrong receipts and changed sampling/exclusions. Preserve numeric scoring parity. Record the additional adapter source hashes and tested commit before running real final scoring. Handle Git line endings honestly: existing working-file hashes and Git blob hashes can differ where text normalization applies; avoid claiming byte-identical source checkout without checking it.

## Complete the final evaluation

1. Recheck all frozen hashes, ledger, amendment and absence of prior final scores. Obtain all input paths from Shared's batch-v3 manifest. No refit, model selection, recalibration or feature change.
2. Use the corrected `deadlock_live.bulk.amended_evaluation` entry point with:
   - candidate `browser-bulk-v1-balanced8000`;
   - dataset `bulk-final-balanced1200-amended-v1`, provided it still does not exist;
   - amendment `experiments/browser-bulk/final-source-availability-amendment-v1.json` and the pinned digest above;
   - the exact eight full paths from `batch['parts']`.
3. Keep the original final eligibility: UTC match starts **24 October inclusive to 14 November exclusive**, exclude all **98,684** previously acquired IDs, maximum1,200games, maximum150per UTC start date, minimum1,000eligible games across at least7UTCstart dates. Do not select by outcomes or performance. Report actual support.
4. If support is insufficient, stop **before scoring** and use only the original ordered support-only fallback pool. Reserve browser transfers first and ask the user for manual download if automated browser transfer remains blocked. Do not choose another rebuilt shard because of favorable labels/results.
5. Save full-precision raw/calibrated/fixed-family predictions locally. Evaluate the frozen primary comparison and all declared bands, metrics, reliability, match/day cluster intervals and descriptive strata. Preserve null or worse results. Never call Brier skill an accuracy-percentage gain.
6. Explicitly label final results as **availability-amended evaluation** and include amendment/source/adapter hashes in provenance. Never claim the exact original source protocol was followed unchanged.

## Recount, figures and notebook

- Run `analysis/review_browser_bulk.py` on saved predictions. Extend its provenance review for the availability amendment and adapter, without generating new predictions/refits. Recount metric denominators, paired game/day intervals, split exclusions, source hashes, chronology and main/outer/inner purge contracts through a separate code path. It is not independent human review.
- Generate final plots/card with `python -m deadlock_live.bulk.reports browser-bulk-v1-balanced8000`. First correct presentation text to disclose the availability amendment and existing interpretation limits; `reports.py` is not among the 14 frozen prediction-critical files. Inspect the actual generated PNGs.
- Preserve the limits: cumulative snapshot death-count changes are supported; actual remaining respawn/current alive availability is not. The raw item-event arm may contain abilities and does not establish owned slots/component-adjusted power spikes. The primary additive arm excludes it. `created_at` is a provider-record marker, not verified historical public API visibility. HGB may learn interactions without explicit product columns. Exact20m/17m-lookback comparison is unsupported by these source grids. No causal fixed death/item penalty is established.
- Add Section23 to `scripts/build_evidence_notebook.py`, then rebuild and execute **`ICT336 Deadlock Code and Evidence.ipynb`** using `scripts/execute_evidence_notebook.py`. Use saved results only; Run All must not refit, download or rerun final evaluation. Update execution-receipt scope/status. Preserve earlier evidence sections and original ICT324 notebook. Inspect final HTML and embedded figures; stop any temporary preview server you started, leaving the user's existing app alone.

## Final verification, synchronization and acceptance

- Run meaningful adapter/import/evaluation tests and the required existing checks. Recount original **600 predictions exactly**, recheck22protected artifacts, original284static files/history and active pointer with `scripts/verify_shared_migration.py`. Do not rebuild or replace the frozen models to make checks pass.
- Refresh budget/external workspace accounting with `scripts/account_bulk_external_workspace.py`. Keep bulk files/joblibs/prediction dumps local; commit code, documentation, small metrics/plots/manifests/split IDs only. No raw account/Steam identifiers or secrets in Git.
- Update `CODEX_EXECUTION_STATUS.md` (or an accurately linked AGY successor), the download sheet and handoff with completed versus unsupported/unrun checks. Do not retain stale missing-download or pre-final statements as current status.
- Audit **exact staged paths** using `scripts/audit_staged_files.py`, and audit the complete index before finalization. Avoid `git add .`, force pushes, history rewrites or deleting compatibility/source copies. Commit and push reviewed code/small evidence to the existing appropriate remotes; verify synchronization. No public hosting or candidate activation.
- Finish with a concise summary of actual final support, Brier/accuracy and uncertainty, supported incremental feature findings, methodological limits, notebook/test evidence, current budget and any remaining concrete blocker. Mark the GOAL complete only when all original applicable gates and final evidence checks are actually satisfied. A scientific null result is valid; a fabricated or unreviewed final result is not.

**Do the remaining work autonomously. Ask only for a genuinely missing input, a required new manual download, or a budget increase.**
