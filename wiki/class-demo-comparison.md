# Class demo: soul lead and live-v2

Added locally on 20 November 2026. The continuous prediction card now compares the saved soul-lead logistic baseline with the existing experimental live-v2 model on the same observation and coached team. This is a display addition, with no refitting or model promotion.

## Run the comparison

1. Start a fresh dashboard process with this project's `Start.ps1`. If another instance is already running, restart it yourself or use `Start.ps1 -Port 8766`; refreshing an older process does not load the new Python code.
2. Select **Try recorded live-model demo**. This uses the saved completed-match pilot, requires no current live match and is explicitly labelled recorded playback.
3. Find **Class demo: soul lead and live-v2** inside the continuous estimate card. Select a focus team to compare that team's estimates.
4. Explain the difference between the current observation's estimates and the original test Brier scores. Lower Brier means smaller probability error across the test cohort. One demonstration game cannot establish accuracy.

| Predictor | Original 100-match held-out Brier |
| --- | ---: |
| Soul lead (logistic) | 0.1732846952 |
| Full calibrated live-v2 | 0.2002235167 |

The baseline performed better in that original experiment. These scores do not come from the browser 8,000-game experiment and should not be compared directly with scores from another cohort. The original ICT 324 checkpoint soul-leader rule is a separate, simpler baseline; this table uses the continuous experiment's saved logistic baseline.

The comparison uses parameters in the hash-verified original `live-v2-20261119-ranked500` manifest. Both current estimates are withheld if the model is unavailable, stale, from another version, or attached to a different observation time. Historical test scores remain visible as context. Future candidate versions require a separate reviewed comparison.

## Status and evidence

- This is a local experimental class demonstration. `production_approved` remains false.
- Recorded pilot playback was checked through a real local server and browser at desktop and 390px viewport widths. This is not evidence from a new live broadcast.
- Regression and preservation results are recorded in `validation/demo-comparison-verification.json`.
- The larger-evaluation draft review is in `experiments/phase-b-larger-eval/CODEX_PROTOCOL_REVIEW.md`. Its acquisition and training stages have not started under this review.
