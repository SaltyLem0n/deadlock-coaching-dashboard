# browser-bulk-v1-balanced8000 — frozen development candidate

**Status: frozen, offline-only, final test pending.** The current local dashboard continues using its original live-v2 bundle. This candidate is not activated or production-approved.

## Source and protocol

The development cohort has8,000 completed Ranked/Normal games and69,406 actual observations:2,000games per UTC start date on27September,6October,13October and19October2026. The span is21.96days, with only four sampled dates. Main availability-purged fit/tune/calibrate counts are `{'fit': 3626, 'tune': 981, 'calibrate': 1319}`. The primary additive pipeline chose HGB with15leaves on the tuning partition, then separate sigmoid calibration. Preprocessing used31,436fitting rows; calibration used11,524rows from1,319games. The separately coded recount verified all12serialized family pipelines' fit/calibration row contracts.

The comparison target is eventual Team A / Hidden King win. Death inputs are cumulative snapshot death-count changes over the actual previous shared interval; incomplete death_details histories and completed durations are excluded. Actual remaining timers/current alive counts are unsupported. Purchases/sales describe transactions rather than verified owned slots or power-spike value. Objective losses are as-of positive destruction timestamps. No manual roles, desired builds, winner, final duration or future events enter predictors.

**Interpretation clarification:** `created_at` is a database-record marker; exact historical public API visibility is unverified. The frozen purge checks are verified against that marker. Raw `items.*` records can include abilities, so the frozen `transactions` arm measures unclassified item/ability event activity, not established shop-only purchases. The main additive pipeline excludes that arm. See [the pre-final interpretation addendum](INTERPRETATION_ADDENDUM.md) and recorded boundary-margin sensitivity.

## Development diagnostics, not final performance

Five nested, outcome-availability-purged forward folds exported full-precision predictions for4,000games on **only two validation dates** (13and19October). Brier is probability error, not an accuracy percentage. Accuracy below is game-balanced average frame accuracy, not a count of correct unique-game calls.

| Pipeline | Development Brier | Weighted frame accuracy |
|---|---:|---:|
| Prior | 0.249857 | 0.5115 |
| Soul lead | 0.190583 | 0.6998 |
| Base | 0.189669 | 0.6974 |
| +Death change | 0.190240 | 0.6966 |
| +Objectives | 0.187243 | 0.7012 |
| Both | 0.187236 | 0.7003 |
| +Products | 0.187260 | 0.7012 |
| +Raw item events | 0.187372 | 0.7000 |

Primary calibrated additive minus soul-lead Brier: `-0.003347`, paired whole-match95%interval `[-0.004488010511035121, -0.0018759298757672115]`. The difference is promising development evidence. The bootstrap conditions on saved fold models; it does not repeat model selection/training. The two-date cluster sensitivity is too limited to establish broad day/patch generalization. Objective-containing pipelines account for most of this development difference; death-change alone, explicit products and transaction counts do not show a clear overall incremental gain here. HGB can already learn interactions, so product-column results are not a test of whether gameplay interactions exist.

Calibrated outputs remain primary even though their raw development Brier is slightly lower. No setting, calibration policy or model choice is changed from these diagnostics. Earlier ICT324, live-v2 and LDO-v1 scores belong to different populations/timing and must not be used as direct improvement baselines for this candidate.

## Frozen next step

Candidate frozen at `2026-11-19T18:15:41.241345+00:00`; SHA256 `d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508`. Later final games must start in the predeclared24October–14NovemberUTC window (upper exclusive), exclude all98,684previously acquired IDs, and be acquired after the freeze. The initial final target is at least1,000games over at least7UTCstart dates, with fixed sampling/ordered support-only fallbacks. No final outcomes have been evaluated for this candidate. Source/game support, paired game/day intervals and numerical review must accompany eventual final results.

The exact matched9/12/15/20comeback comparison is unsupported by this source:7,871games have20m observations but0have the required actual17m lookback. No substitute observation is invented. Live objective bootstrap/reconnect parity and a live adapter for this coarse model remain unverified.

Code, protocols, split IDs and small evidence are in ICT336Git. Raw Parquet, derived features, full-precision CSVs and `candidate.joblib` are local under `D:\SCHOOL DOCs\Deadlock Shared`. Codex owns implementation and separate numerical code; this is not an independent human review.
