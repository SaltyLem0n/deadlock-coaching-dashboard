# Ranked Dataset and Checkpoint Validation

The 12:00 logistic model using the soul deficit and its three-minute change had the lowest pooled validation Brier score, 0.1937. This was a 10.7% reduction from the 12:00 dummy baseline. Use 12:00 as the provisional checkpoint for comparing the course's candidate classifiers.

## Dataset

We collected 500 distinct standard ranked matches from the community Deadlock API. Every retained match had all 12 players' exact 6:00, 9:00, 12:00 and 15:00 frames, a final winner, and an average rank badge. Dates and windows below are in Bangkok time.

| Cohort | Dates in 2026 | Matches | Checkpoint rows |
|---|---|---:|---:|
| Development | 28 October to 6 November | 400 | 1,200 |
| Reserved final test | 7 to 11 November | 100 | 300 |

For development we sampled 20 matches from the newest eligible records in each of two 12-hour windows per day. Five of 500 returned candidates ended at or before 15:00. For the final test we sampled ten matches per window from 00:00–06:00 and 12:00–18:00. Of the 150 candidates, one ended at or before 15:00 and two lacked a valid team winner. Both cohorts are samples of API-available matches within the chosen windows. The final test was checked against all 150 candidates from the earlier pilot and shares no matches with it or with development.

Each row describes the side trailing on souls at the chosen checkpoint. The label records whether that side eventually won. Earlier deficit uses the same side's perspective, so a lead change is represented by a negative previous deficit. The model used the current deficit and, where indicated, the change since the previous exact frame. Match identifiers, final totals, and the final winner were excluded from inputs. The development set had 128 comebacks at 9:00, 134 at 12:00, and 123 at 15:00.

## Validation Results

For each of the five days from 2–6 November, we trained on all earlier development dates and predicted that day's 40 matches. The checkpoints shared the same match IDs and dates in every fold. We verified that training matches had finished before the validation games started. The dummy predicted the comeback rate in its training fold. Both logistic variants standardized features inside the pipeline. Lower Brier is better.

| Checkpoint | Dummy Brier | Deficit only Brier | Deficit and change Brier | Reduction vs dummy | Deficit and change ROC-AUC |
|---|---:|---:|---:|---:|---:|
| 9:00 | 0.2048 | 0.2029 | 0.2022 | 1.2% | 0.603 |
| 12:00 | 0.2169 | 0.2019 | 0.1937 | 10.7% | 0.690 |
| 15:00 | 0.2186 | 0.2033 | 0.1992 | 8.9% | 0.691 |

Each score pools the 200 predictions from the five validation days. The model using both features scored better at 12:00 than 15:00 on two of the five days. Its aggregate advantage was 0.0055 Brier, with similar ROC-AUC at those times. The leading side can change between checkpoints, so each time has its own label distribution and dummy score. This comparison used the development cohort. The subsequent [model evaluation](comeback-model.md) records the reserved test result.

## Files and Reproduction

- [Development CSV](../data/ranked-500/development/checkpoint-data.csv) and [coverage](../data/ranked-500/development/coverage.json)
- [Reserved test CSV](../data/ranked-500/final-test/checkpoint-data.csv) and [coverage](../data/ranked-500/final-test/coverage.json)
- [Validation results by fold](../data/ranked-500/validation-results.json)

From the project folder, use the saved source captures to rebuild the datasets and rerun validation. The comparison used Python 3.14, pandas 3.1.1 and scikit-learn 1.9.1.

```powershell
python -B analysis/collect_ranked_pilot.py --days 10 --end-date 2026-11-06 --matches-per-window 20 --candidates-per-window 25 --output-dir data/ranked-500/development --offline
python -B analysis/collect_ranked_pilot.py --end-date 2026-11-11 --window-hours 6 --exclude-captures data/ranked-pilot-100/source --reserve --output-dir data/ranked-500/final-test --offline
python -B analysis/compare_checkpoints.py
```

[Deadlock API documentation](https://api.deadlock-api.com/docs/) · [Scikit-learn Brier score documentation](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.brier_score_loss.html)
