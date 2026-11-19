# Exploratory comeback checkpoint comparison: 9, 12, 15 and 20 minutes

Executed with Codex on **19 November 2026**, using cached full histories only. This is a new development experiment, not another evaluation of the released final-test models. The released 12-minute comeback model and continuous live-v2 model remain unchanged.

## Result

| Checkpoint | Dummy Brier | Deficit + trend Brier | Improvement over its dummy | AUROC | Comebacks / validation matches |
| --- | ---: | ---: | ---: | ---: | ---: |
| 9 minutes | 0.2488 | 0.2470 | 0.7% | 0.577 | 72 / 183 |
| 12 minutes | 0.2217 | 0.2333 | -5.2% | 0.539 | 60 / 183 |
| 15 minutes | 0.2084 | 0.1987 | 4.7% | 0.632 | 53 / 183 |
| **20 minutes** | **0.2017** | **0.1813** | **10.1%** | **0.713** | **51 / 183** |

Lower Brier is better. The 20-minute economy model was the strongest of these four checkpoints on this cohort. For deficit + trend, the paired 20-minus-12 Brier difference was **-0.05199**, with a game-bootstrap 95% interval **[-0.08156, -0.02184]**. Deficit-only LR also favored 20 minutes (Brier 0.1821 versus 0.2165 at 12 minutes).

This does **not** establish that 20 minutes is always preferable or justify automatically replacing the released 12-minute model. Twenty minutes is eight minutes later, giving a coach less time to intervene. The target changes with the side currently trailing: that side switched between 12 and 20 minutes in **49 of 183** validation games. Comeback prevalence also fell, so lower raw Brier alone would not be sufficient; the own-dummy skill and AUROC are reported as well.

## Why this differs from the original timing comparison

The old October–November comeback export intentionally retained only 6/9/12/15-minute snapshots; its saved captures do not contain 20-minute observations. The prior 12-minute selection was based on that older cohort. This experiment uses the newer live-v2 full histories from 18 November and tests **all four times on the same matched cohort**. Do not compare the old 12-minute Brier of 0.1937 directly with this new 20-minute score.

Only the existing live-v2 **400 development IDs** (fit + tune + calibration) were considered. The reserved 100 final-test histories were not opened or used. Of the 400, six ended at or before 20 minutes, and 29 lacked one of the required frames within five seconds. The common cohort therefore has **365 matches / 1,460 checkpoint rows**. The first 182 matches supply the initial training history; the remaining **183** are covered once by five forward-validation blocks (37/37/37/36/36 matches).

## Precommitted method

The protocol was written before extraction/model scoring; see `protocol.json` and its hash in `extraction-receipt.json`.

- At 9/12/15/20 minutes, take the latest valid observation at or before the cutoff, at most five seconds old. Use the same rule 180 seconds earlier: **6/9/12/17 minutes**. No future frame or interpolated 17-minute value is used.
- Inputs are current soul deficit and its change per actual observed minute, measured from the **currently trailing side's perspective at both frames**. The normalized trend avoids mislabelling 15→20 as a three-minute interval.
- Compare a training-fold class-prior dummy, standardized deficit-only LR, and standardized deficit + trend LR. LR uses fixed C=1, solver=lbfgs, max_iter=1000, seed=336. No hyperparameter or calibration search was performed.
- Every checkpoint uses the same match IDs and five expanding chronological folds. Training games whose estimated completion bound is not strictly before validation starts are purged. The bound uses metadata duration, observed pause offset and a precommitted 120-second buffer. Remaining training sizes are 79/114/152/214/249.
- Pooled out-of-fold Brier/AUROC, own-dummy skill, comeback rates and a paired game bootstrap (1,000 draws, seed=336) are reported. No models were promoted or saved over the released bundles.

## Limits

The cohort covers a narrow time window on one day and unknown historical client versions. It conditions on games reaching 20 minutes and having the required fresh observations, so it excludes short games. It does not establish broad patch/time generalization. Completion bounds are conservative metadata/clock estimates, not exact provider outcome-publication timestamps. Bootstrap uncertainty is conditional on the fitted folds and does not cover all future-training uncertainty.

This is an **economy-only timing comparison** for comeback probability. It is separate from the continuous 80-feature winner model and does not newly estimate item/respawn effects. New reserved data and a new version would be needed before changing the deployed comeback model. No network downloads were required.

## Evidence and commands

- `matched-checkpoints.csv`: causal as-of features, observation lags, labels and conservative completion bounds.
- `extraction-receipt.json`: 394 source-file hashes, eligibility/exclusions and protocol/CSV hashes.
- `folds.csv`: train/validation counts and purging bounds.
- `validation-predictions.csv`, `validation-scores.csv`, `results.json`: all out-of-fold probabilities and results.
- `verification.json`: independent arithmetic and preservation checks.
- Notebook Section 19 and its HTML copy display this result alongside the original experiments, explicitly labelled exploratory.

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_comeback_20m
```

`analysis/compare_comeback_20m.py` contains extraction and model fitting. It refuses to overwrite an existing result; use a new explicitly versioned experiment for changes. The saved notebook rechecks the result from CSV without refitting or reopening the full corpus. The first extraction completed successfully; an ISO8601 parser handling mixed timestamp precision was corrected before any model scores were produced. The corrected run reused the hash-checked extraction under the same frozen protocol.
