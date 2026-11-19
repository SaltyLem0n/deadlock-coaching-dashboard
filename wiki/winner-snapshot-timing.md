# Is the 20-minute winner prediction more accurate?

Checked **19 November 2026** using previously saved predictions and scores. No training, new model predictions, API downloads or model changes were performed.

**Conclusion: the continuous model performed better at 20 minutes than at 9 or 15 minutes in this matched sample. However, the advantage over 15 minutes is uncertain, and the original checkpoint benchmark tied at 15 and 20 minutes. Twenty minutes does not guarantee the winner.**

## Continuous model: one prediction per game at each cutoff

I used the frozen calibrated `live-v2-20261119-ranked500` model's saved final-test probabilities. At each of 9, 15 and 20 minutes, I selected the latest saved observation at or before the cutoff, no more than five seconds old. The analysis uses the **same 96 games** with an eligible observation at all three cutoffs, from the original 100-game continuous-model test cohort. It makes one higher-probability winner call per game/cutoff, with Team A selected at probability >= 0.5.

| Snapshot | Correct winner calls / same games | Accuracy | Brier (lower is better) |
| --- | ---: | ---: | ---: |
| 9 minutes | 52 / 96 | 54.2% | 0.2756 |
| 15 minutes | 62 / 96 | 64.6% | 0.2200 |
| 20 minutes | 67 / 96 | 69.8% | 0.1931 |

Twenty minutes gained **15 correct calls versus 9 minutes**, and **5 versus 15 minutes**, but was wrong in **29 of 96 games**. Eleven games changed from wrong at 15 minutes to correct at 20; six changed in the opposite direction. A later snapshot can therefore reverse a correct earlier call.

Paired resampling of whole games gives an exploratory 95% interval of **+6.25 to +26.04 percentage points** for 20-minus-9 accuracy, and **−3.13 to +13.54 points** for 20-minus-15. The second interval includes zero: this cohort does not establish a reliable population improvement over 15 minutes. The 20-minus-15 Brier interval also includes zero (approximately −0.0581 to +0.0035).

The simple soul-lead logistic baseline scored **74/96 (77.1%)** at 20 minutes, with Brier 0.1689. Thus the richer continuous model did not beat that baseline at this cutoff. The raw, uncalibrated version also shows why accuracy and probability error differ: its 20-minute accuracy was slightly lower than its 15-minute accuracy (68/96 versus 69/96), despite better Brier at 20 minutes. Neither observation authorizes changing the selected model after seeing the test data.

## Original ICT 324 checkpoints: separate 200-game cohort

These are the saved primary selections, which change model family/features/threshold by time. They do not isolate time alone, and this cohort is different from the 96 games above.

| Snapshot | Selected checkpoint model | Primary correct / 200 | Primary accuracy | Soul-lead rule accuracy |
| --- | --- | ---: | ---: | ---: |
| 9 minutes | Random Forest, threshold 0.45 | 127 | 63.5% | 62.0% |
| 15 minutes | Logistic Regression, threshold 0.50 | 136 | 68.0% | 64.0% |
| 20 minutes | Random Forest with growth, threshold 0.50 | 136 | 68.0% | 72.5% |

The 20-minute primary checkpoint tied the 15-minute primary on correct calls. Its AUROC was higher (0.7567 versus 0.7197), so ranking and thresholded winner-call accuracy tell different stories. Do not choose a different primary family by inspecting test scores.

## Interpreting live observations

Your observation is consistent with the continuous model's descriptive results: a later game state can be more informative about the eventual winner. That is an interpretation of these results, not a universal rule that 20 minutes is optimal. Correct predictions in a few live matches do not establish a live success rate. The displayed estimate can still be wrong, and winner-call accuracy does not establish that displayed probability values are well calibrated.

The original **20:00 checkpoint card**, the **continuous experimental winner estimate around 20 minutes**, and the **trailing-team comeback model** are different outputs. The separate [20-minute comeback study](../experiments/comeback-20m/README.md) supports an exploratory timing finding for a different target; its Brier score is not a correct-winner percentage.

These results condition on reaching 20 minutes and having fresh observations at every cutoff. The continuous cohort covers a narrow one-day window, and the test set was already evaluated and examined before this question. This is a **post hoc descriptive analysis**, not a fresh prospective test or proof of current-patch live accuracy. The bootstrap is conditional on the frozen model and does not cover new-model training uncertainty. Multiple comparisons are exploratory. A prospective check would predefine the exact output/decision rule, record every eligible match's timestamped 9/15/20 predictions before its outcome, and compare the same matches including wrong calls.

## Reproducible evidence

- [Analysis script](../analysis/check_winner_snapshot_timing.py): reads saved predictions/scores only.
- [Machine-readable result](../validation/snapshot-timing-check-2026-11-19.json): exact metrics, common match IDs, source hashes, observation ages and paired intervals.
- [Saved continuous-model final-test receipt](../live-v2/models/live-v2-20261119-ranked500/final_test_receipt.json).
- [Original ICT 324 scores](../../../../ICT%20324/Deadlock%20Project/data-study/final-comparison/test_scores.csv).

Run from the canonical ICT 336 project:

```powershell
.\.venv\Scripts\python.exe analysis\check_winner_snapshot_timing.py
```

The command recalculates the descriptive summary from frozen saved probabilities. It does not invoke a model or create a new held-out evaluation.
