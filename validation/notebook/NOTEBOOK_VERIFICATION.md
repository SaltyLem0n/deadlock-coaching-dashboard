# ICT 336 notebook verification

Created and checked with **Codex**, 19 November 2026 (Asia/Bangkok), as requested. Agy was not used to author this notebook.

## Deliverables

- `ICT336 Deadlock Code and Evidence.ipynb` in the dashboard project root: **46 cells**, including **23 executed code cells with saved outputs**.
- `validation/notebook/ICT336 Deadlock Code and Evidence.html`: standalone reading copy, with all eleven images embedded (eight generated charts and three existing dashboard screenshots); no external scripts.
- `validation/notebook/figures/`: eight standalone PNG figures generated with Matplotlib.
- `scripts/build_evidence_notebook.py` and `scripts/execute_evidence_notebook.py`: reproducible generation, fresh-kernel execution and HTML export.
- `requirements-notebook.txt`: optional pinned notebook tools, retaining the application's frozen requirements.

## Executed checks

Run All passed with **zero cell errors** using the project's `.venv` interpreter. All code cells have sequential execution counts 1–23. Saved outputs include original checkpoint parity, the separate 12-minute comeback result, empirical API semantics, cohort counts, chronological disjoint partitions, 80 feature inputs, imported training/calibration/serving source excerpts, tuning selection, recomputed frozen final-test metrics, paired whole-match bootstrap, time coverage and calibration, fresh recorded inference, stale/unknown gates, team readiness, all 14 roles, item ownership/saving/milestones, saved actual-live/stream-stop receipts, and the additional development-only 20-minute comparison.

The notebook labels synthetic diagnostic modifications, recorded inference, saved actual-live evidence and held-out evaluation separately. It reports the negative baseline comparison and does not claim improved accuracy, causal item effects or that all course deliverables are complete.

Execution made no API requests, downloaded no new match data, refitted no model and did not repeat final-test evaluation. The final-test section recalculates metrics from already frozen probabilities. The expensive reproduction commands are Markdown instructions, not Run All actions.

The 500-match duration histogram uses data-driven bins and asserts that every match is counted, including the longest 63.47-minute game. All seven metric sets match the frozen receipt within 1e-10; paired bootstrap bounds match within 1e-7. The recorded model output matches the prior saved prediction within 1e-12. Original/source/bundle hash checks pass.

Before/after hashes confirm **22 existing files unchanged**, including the original ICT 324 notebook, 16 protected original artifacts, four new frozen source files and the continuous model bundle. Baseline: `protected-before.json`. Execution details and notebook hash: `execution-receipt.json`. `pip check` reports no broken requirements. New optional notebook tools were installed under constraints that preserve the frozen model packages.

## Render review

The original HTML was opened in the browser and inspected: all ten original images loaded, with no broken images or scripts. The extended export has nineteen numbered sections and eleven embedded images. Its additional 20-minute figure was inspected directly and the new saved metrics were rechecked during execution. The metric chart and explanation were checked together; the duration and time-band plots were also inspected directly for readable axes, full coverage and untruncated labels. Original render screenshots: `rendered-introduction.jpg` and `rendered-metrics.jpg`.

## Additional 20-minute comparison

Section 19 reads the saved exploratory result from `experiments/comeback-20m/`. The separate analysis script fits temporary development-fold models; **notebook execution does not refit them**. There are 365 matched development games, 183 forward-validation games and no reserved final-test histories used. All twelve saved Brier scores are independently recomputed in this section. The new analysis has five passing causal-frame/target/purge tests, distinct from the earlier saved 195-test application receipt. Released models and the ICT 324 notebook remain unchanged.

The temporary localhost HTML-review server was stopped after review. No dashboard application code, model weights, training protocol, original research notebook, or live session was changed. The notebook requires the existing project artifacts to rerun; the HTML and saved notebook outputs can be read without Jupyter execution.
