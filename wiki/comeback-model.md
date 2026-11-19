# Comeback Model and Final Test

The selected model is logistic regression at 12:00. On the 100-match final test, its Brier score was **0.2165**, compared with **0.2508** for the dummy baseline. The **13.7% relative reduction** met the 10% target recorded before evaluation. ROC-AUC was **0.720**.

## Classifier Selection

We compared the same two inputs across three classifiers. They were the trailing team's soul deficit at 12:00 and the change in its deficit from 9:00 to 12:00, measured from that team's perspective at both times. The target was whether the trailing team at 12:00 eventually won. Each grid search minimized Brier score on the same five chronological development folds. Every validation day had 40 matches, and preprocessing was fitted inside the logistic pipeline.

| Candidate | Grid settings tried | Best validation Brier |
|---|---:|---:|
| Dummy class prior | 1 | 0.2169 |
| Logistic regression | 4 | 0.1935 |
| Random forest | 9 | 0.2011 |
| Histogram gradient boosting | 16 | 0.1984 |

Logistic regression with `C=10` had the lowest validation error. The final pipeline was refitted on all 400 development matches. The selection file records the model hash, feature order, cutoff, hyperparameters, fixed classification threshold of 0.50 and the 10% relative Brier improvement criterion. The final cohort was newer than development and contained different matches from the initial pilot. [Dataset and fold design](ranked-checkpoint-validation.md)

## Final Test Details

The final cohort contained 42 comebacks and 58 losses. The dummy forecast the 33.5% comeback rate measured in development. The frozen model reached 0.720 ROC-AUC, compared with 0.500 for the constant dummy forecast.

At the 0.50 threshold, the classifier flagged 17 comebacks. Eleven were correct, six were false positives and 31 of the 42 actual comebacks fell below the threshold. The dashboard should show the probability because a hard win/loss label at 0.50 misses most observed comebacks.

| Average rank badge group | Matches | Brier |
|---|---:|---:|
| At or below 46 | 44 | 0.2341 |
| Above 46 | 56 | 0.2027 |

Badge code 46 is the development median, fixed before evaluation. The group comparison describes error by match rank in this cohort. Group sizes are small. The dataset contains ranked matches sampled in specific windows, so performance in future patches and private scrims remains to be verified.

## Artifacts

- [Trained pipeline](../model/comeback_pipeline.joblib)
- [Frozen selection and validation results](../model/selection.json)
- [Final scores and model metadata](../model/model_info.json)
- [Pinned package versions](../model/requirements.txt)
- [Training and evaluation script](../analysis/train_comeback_model.py)

To reproduce the development selection, use Python 3.14 with the pinned packages and run `python -B analysis/train_comeback_model.py fit --output-dir <new-folder>` from the project root. The completed final evaluation is recorded in `model_info.json`. The test command rejects another evaluation in that model folder.
