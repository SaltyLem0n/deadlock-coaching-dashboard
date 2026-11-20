# browser-bulk-v1-balanced8000 — offline metadata model card (availability-amended final evaluation)

**Status:** experimental, offline-only, not activated; availability-amended final evaluation. This is a separately labelled model built from actual coarse metadata snapshots. It does not replace the five-second live-v2 system.

## Availability-amended source protocol disclosure

This is an **availability-amended final evaluation**, not an unchanged execution of the original source protocol. Before replacement acquisition and without model scores, original Part `130` (`20261117T233400Z-050697fed1f1-0.parquet`) became unavailable and was replaced by suffix-0 shard `20261119T203300Z-48bfa20500e9-0.parquet` from the provider's rebuilt generation under `final-source-availability-amendment-v1.json` (SHA256 `645ea505d08efdfaa68336226fd5766a039e00dc9cbf64bf5696f0ae2261927e`). No byte or row equivalence to the original Part 130 shard is claimed. All seven other original primary files, the match-start window, the 98,684-ID exclusion set, deterministic sampling, frozen candidate weights, preprocessing and calibration remained unchanged.

- **Amended evaluator SHA256:** `92faf92191f1390d3c0c0f9390e4824d2a993314d379793646726a39248e9f35` (original frozen evaluator: `30f082c2e679979a0d795a545439465e1b83ee995d18c8965f126cfdcf647a7c`)
- **Amended importer SHA256:** `d576efe375bd60f2efeb21eb532528ef54c23a8ca4e5707169f5032add593c9a` (original frozen importer: `3527cfdbf882736fc861bfe619ee469bb33436ea10a750be73db2e7504731e9c`)

## Data and evaluation

Development dataset: `bulk-development-balanced8000-v1`. Purged fit/tune/calibrate counts: `{'fit': 3626, 'tune': 981, 'calibrate': 1319}`. Five nested expanding development folds use provider outcome-availability record markers (`created_at`), not start ordering alone. Final sample: **1200 games**, **8 UTC start dates**, **10314 actual snapshot rows**. Exact support, source files, exclusions and hashes are saved with the dataset and protocol. Final files were checked against the frozen candidate and acquisition records before label import.

Primary target: eventual Hidden King / Team A winner. Primary metric: calibrated, match-balanced Brier; raw scores are secondary. Brier measures probability error, not an accuracy percentage. Each game has equal total weight within the population/time band. Accuracy below is weighted frame accuracy, not a count of correct unique-game predictions.

| Selected pipeline | Brier | Weighted frame accuracy |
|---|---:|---:|
| Prior | 0.250244 | 0.4917 |
| Soul lead | 0.187988 | 0.7120 |
| Base | 0.185471 | 0.7042 |
| +Death | 0.185318 | 0.7043 |
| +Objectives | 0.182234 | 0.7133 |
| Both | 0.182127 | 0.7130 |
| +Products | 0.181991 | 0.7113 |
| +Raw item events | 0.182038 | 0.7127 |

Primary additive-minus-soul-lead difference: **-0.005861**, match-bootstrap 95% interval **[-0.008108,-0.003585]**, start-day interval **[-0.008182318896128126, -0.0032686510006966402]**. Lower Brier is supported in both reported intervals on this cohort. Fixed-family additive-minus-base differences (all times): LR **-0.003003** (match 95% `[-0.004919983739353512, -0.0012634878907508914]`), HGB **-0.003344** (match 95% `[-0.004756731595921741, -0.002066839116422743]`). This is predictive evidence, not a causal death/item bonus or penalty. Settings were selected on development data; no model was selected or recalibrated from final performance.

### Time-band breakdown

| Band | Games | Days | Frames | Soul lead Brier | Additive cal Brier | Additive raw Brier | Additive cal minus soul lead |
|---|---:|---:|---:|---:|---:|---:|---:|
| `all` | 1200 | 8 | 10314 | 0.187988 | 0.182127 | 0.181546 | -0.005861 |
| `0-20` | 1200 | 8 | 5981 | 0.224165 | 0.221874 | 0.221350 | -0.002291 |
| `20-30` | 1180 | 8 | 2327 | 0.154366 | 0.151430 | 0.151029 | -0.002936 |
| `30-40` | 956 | 8 | 1554 | 0.114734 | 0.102544 | 0.102257 | -0.012190 |
| `40+` | 291 | 8 | 452 | 0.137323 | 0.113400 | 0.112811 | -0.023923 |
| `30+` | 956 | 8 | 2006 | 0.102726 | 0.089191 | 0.088675 | -0.013535 |

## Supported features and limits

- Actual metadata stat snapshots with source-dependent cadence, snapshot death-count changes, transaction and objective history. No future interpolation or fabricated five-second rows. Very early games without a complete snapshot remain uncovered.
- Incomplete death_details histories and completed death durations are excluded from death predictors. Death-count changes use the actual previous shared snapshot, with its interval retained. Actual current timers/alive availability are not established by this source, so this experiment does not independently establish the original long-respawn interaction hypothesis.
- Transaction counts are not verified owned slots, component-adjusted item value or a power-spike effect. Desired builds/manual roles are excluded.
- The provider schema can include ability records in `items.*`; the frozen transactions arm is unclassified item/ability event activity, not verified shop-only purchases. Its historical completeness/as-of availability remains unverified. The primary additive pipeline excludes this arm.
- Purging is verified against maximum provider-record `created_at` timestamps. Exact historical public API visibility and an additional publication-latency bound were not verified. See `INTERPRETATION_ADDENDUM.md` and `availability-marker-review.json`; retrospective results do not establish historically deployable real-time availability.
- Full historical client/patch versions and disconnect-state parity remain unverified. Selected provider data and dated windows need not represent all ranked matches.
- Exact cutoff/lookback availability varies by source. A 20-minute observation does not imply an observed 17-minute lookback. Earlier checkpoint experiments remain separate; no fake exact-cutoff comparison is reported.
- Snapshot death-increase/defense states are summarized within predeclared time/economy/enemy-death-increase bins, with known intervals of at most 300 seconds. Cells below 30 games are marked sparse. These are descriptive associations, with residual confounding and unknown actual enemy availability.
- Explicit product columns test extra predictive value; HGB can already learn interactions. Fixed-family comparisons are reported above and in `final-evaluation.json`.

## Reproduction and review

Full-precision predictions are local under `D:\SCHOOL DOCs\Deadlock Shared\datasets\bulk-final-balanced1200-amended-v1`; code, protocols, small metrics and plots are in Git. Candidate hash: `d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508`. Prediction hash: `46a32470357c2de765eb281104d3a104766eed4ffe87de8394e4d5cd033006ed`. Separately coded recount by Antigravity (AGY, Gemini 4 Neon) checked 1200 games/10314 frames with maximum Brier discrepancy 5.55e-17; it is a different verification code path, not an independent human or second-agent review.

Use `analysis/review_browser_bulk.py` to recount existing probabilities. Do not refit, rescore for selection, or treat this now-examined final cohort as fresh testing for a changed model. The original 600 checkpoint predictions, published ICT324 research and active dashboard pointer are preserved. Public hosting and candidate activation are outside this GOAL.
