# Cached-Only Extension Results (`ict324-cached-extension-v1`)

> **Post Hoc Scope Disclosure:** This report analyzes already-frozen probabilities from the examined availability-amended final cohort (`1,200` games, `10,314` frames, 8 UTC start dates) and strictly out-of-fold development validation folds (`4,000` games, `34,548` frames, 5 expanding folds). Zero new downloads, zero refits, zero recalibration, zero threshold tuning, and zero arm re-selection occurred. The original selected primary arm (`p_additive_cal`) is preserved unchanged.

## 1. Unchanged Primary All-Time & Time-Band Recount (Final Cohort, 1,200 Games)

- Maximum absolute Brier discrepancy vs. saved `final-evaluation.json`: `5.551e-17`.
- **Baseline distinction:** `p_soul_lead` here is `SoulLeadLogisticBaseline` (1-feature logistic probability on `net_worth_diff`), distinct from the original ICT 324 hard soul-leader sign rule. These baselines are never merged.

| Band | Games | Frames | `p_soul_lead` Brier | `p_base_cal` Brier | `p_death_cal` Brier | `p_objectives_cal` Brier | `p_additive_cal` Brier | `Additive - Soul` | Saved Match 95% CI | Saved Start-Day 95% CI |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| `all` | 1200 | 10314 | 0.187988 | 0.185471 | 0.185318 | 0.182234 | 0.182127 | -0.005861 | [-0.008108, -0.003585] | [-0.008182, -0.003269] |
| `0-20` | 1200 | 5981 | 0.224165 | 0.221980 | 0.221950 | 0.221687 | 0.221874 | -0.002291 | [-0.005054, +0.000498] | [-0.004793, +0.000409] |
| `20-30` | 1180 | 2327 | 0.154366 | 0.154692 | 0.154702 | 0.151523 | 0.151430 | -0.002936 | [-0.005602, -0.000401] | [-0.005361, -0.000726] |
| `30-40` | 956 | 1554 | 0.114734 | 0.114863 | 0.114233 | 0.103434 | 0.102544 | -0.012190 | [-0.016892, -0.007903] | [-0.017625, -0.007594] |
| `40+` | 291 | 452 | 0.137323 | 0.135713 | 0.134269 | 0.114496 | 0.113400 | -0.023923 | [-0.039152, -0.008706] | [-0.038755, -0.010960] |
| `30+` | 956 | 2006 | 0.102726 | 0.103662 | 0.102873 | 0.090280 | 0.089191 | -0.013535 | [-0.018462, -0.009045] | [-0.018931, -0.008824] |

## 2. Post Hoc Exact 9:00 / 15:00 / 20:00 Cutoffs — Final Examined Cohort

- **Exact snapshot availability:** 9:00 (`540s`): `1198` games; 15:00 (`900s`): `1189` games; 20:00 (`1200s`): `1180` games; **common intersection across all three:** `1180` games; **exact 17:00 (`1020s`) snapshots:** `0` games (zero interpolation/backfill).
- Classification rule: declared `0.5` threshold (`p >= 0.5 -> team_a_win = 1`), no optimization.

### 2a. Common Intersection Across All Three Cutoffs (`n = 1,180` identical games) — Primary Calibrated Arms

| Cutoff | Games | Arm | Brier | Accuracy | F1 | AUROC | TP | FP | TN | FN |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 9:00 | 1180 | `p_soul_lead` | 0.228920 | 63.22% | 0.6371 | 0.6775 | 381 | 214 | 365 | 220 |
| 9:00 | 1180 | `p_base_cal` | 0.225923 | 62.46% | 0.6236 | 0.6808 | 367 | 209 | 370 | 234 |
| 9:00 | 1180 | `p_death_cal` | 0.225814 | 62.37% | 0.6231 | 0.6814 | 367 | 210 | 369 | 234 |
| 9:00 | 1180 | `p_objectives_cal` | 0.225223 | 63.73% | 0.6323 | 0.6829 | 368 | 195 | 384 | 233 |
| 9:00 | 1180 | `p_additive_cal` | 0.225415 | 63.90% | 0.6321 | 0.6825 | 366 | 191 | 388 | 235 |
| 15:00 | 1180 | `p_soul_lead` | 0.198719 | 68.98% | 0.6914 | 0.7650 | 410 | 175 | 404 | 191 |
| 15:00 | 1180 | `p_base_cal` | 0.199343 | 69.41% | 0.6885 | 0.7613 | 399 | 159 | 420 | 202 |
| 15:00 | 1180 | `p_death_cal` | 0.199059 | 69.15% | 0.6873 | 0.7618 | 400 | 163 | 416 | 201 |
| 15:00 | 1180 | `p_objectives_cal` | 0.198286 | 70.00% | 0.6964 | 0.7629 | 406 | 159 | 420 | 195 |
| 15:00 | 1180 | `p_additive_cal` | 0.198477 | 69.83% | 0.6931 | 0.7629 | 402 | 157 | 422 | 199 |
| 20:00 | 1180 | `p_soul_lead` | 0.169385 | 74.58% | 0.7483 | 0.8292 | 446 | 145 | 434 | 155 |
| 20:00 | 1180 | `p_base_cal` | 0.169498 | 74.83% | 0.7494 | 0.8291 | 444 | 140 | 439 | 157 |
| 20:00 | 1180 | `p_death_cal` | 0.170079 | 74.49% | 0.7443 | 0.8275 | 438 | 138 | 441 | 163 |
| 20:00 | 1180 | `p_objectives_cal` | 0.168550 | 74.92% | 0.7492 | 0.8311 | 442 | 137 | 442 | 159 |
| 20:00 | 1180 | `p_additive_cal` | 0.168484 | 74.92% | 0.7508 | 0.8308 | 446 | 141 | 438 | 155 |

### 2b. Available-Case Per Cutoff (`1,198 / 1,189 / 1,180` games) — Primary Calibrated Arms

| Cutoff | Games | Arm | Brier | Accuracy | F1 | AUROC | TP | FP | TN | FN |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 9:00 | 1198 | `p_soul_lead` | 0.227680 | 63.61% | 0.6403 | 0.6835 | 388 | 215 | 374 | 221 |
| 9:00 | 1198 | `p_base_cal` | 0.224278 | 62.94% | 0.6275 | 0.6866 | 374 | 209 | 380 | 235 |
| 9:00 | 1198 | `p_death_cal` | 0.224152 | 62.85% | 0.6270 | 0.6873 | 374 | 210 | 379 | 235 |
| 9:00 | 1198 | `p_objectives_cal` | 0.223356 | 64.27% | 0.6373 | 0.6894 | 376 | 195 | 394 | 233 |
| 9:00 | 1198 | `p_additive_cal` | 0.223519 | 64.44% | 0.6371 | 0.6891 | 374 | 191 | 398 | 235 |
| 15:00 | 1189 | `p_soul_lead` | 0.197425 | 69.22% | 0.6935 | 0.7684 | 414 | 175 | 409 | 191 |
| 15:00 | 1189 | `p_base_cal` | 0.197983 | 69.64% | 0.6907 | 0.7647 | 403 | 159 | 425 | 202 |
| 15:00 | 1189 | `p_death_cal` | 0.197700 | 69.39% | 0.6894 | 0.7652 | 404 | 163 | 421 | 201 |
| 15:00 | 1189 | `p_objectives_cal` | 0.196919 | 70.23% | 0.6985 | 0.7664 | 410 | 159 | 425 | 195 |
| 15:00 | 1189 | `p_additive_cal` | 0.197108 | 70.06% | 0.6952 | 0.7664 | 406 | 157 | 427 | 199 |
| 20:00 | 1180 | `p_soul_lead` | 0.169385 | 74.58% | 0.7483 | 0.8292 | 446 | 145 | 434 | 155 |
| 20:00 | 1180 | `p_base_cal` | 0.169498 | 74.83% | 0.7494 | 0.8291 | 444 | 140 | 439 | 157 |
| 20:00 | 1180 | `p_death_cal` | 0.170079 | 74.49% | 0.7443 | 0.8275 | 438 | 138 | 441 | 163 |
| 20:00 | 1180 | `p_objectives_cal` | 0.168550 | 74.92% | 0.7492 | 0.8311 | 442 | 137 | 442 | 159 |
| 20:00 | 1180 | `p_additive_cal` | 0.168484 | 74.92% | 0.7508 | 0.8308 | 446 | 141 | 438 | 155 |

### 2c. Exploratory Paired Uncertainty on Common 1,180 Final Games (Seed 336, 2,000 Replicates; Multiple Comparisons Disclosed)

- Exploratory post hoc paired bootstrap on examined predictions with multiple comparisons (6 arm pairs x 3 cutoffs = 18 intervals); not confirmatory proof.
- Small date-cluster support (8 UTC start dates); date-cluster intervals are coarse sensitivity bounds.

| Cutoff | Paired Comparison | Brier Delta | 95% Match Bootstrap CI | 95% Date-Cluster CI | Acc Delta |
|---|---|---:|---|---|---:|
| 9:00 | `p_additive_cal_minus_p_soul_lead` | -0.003505 | [-0.007497, +0.000253] | [-0.006052, -0.000879] | +0.68 pp |
| 9:00 | `p_base_cal_minus_p_soul_lead` | -0.002997 | [-0.006616, +0.000379] | [-0.005505, +0.000329] | -0.76 pp |
| 9:00 | `p_death_cal_minus_p_base_cal` | -0.000109 | [-0.000714, +0.000468] | [-0.000655, +0.000510] | -0.08 pp |
| 9:00 | `p_objectives_cal_minus_p_base_cal` | -0.000701 | [-0.002574, +0.001098] | [-0.003340, +0.002002] | +1.27 pp |
| 9:00 | `p_additive_cal_minus_p_base_cal` | -0.000508 | [-0.002358, +0.001376] | [-0.002718, +0.001747] | +1.44 pp |
| 9:00 | `p_additive_cal_minus_p_objectives_cal` | +0.000193 | [-0.000649, +0.001016] | [-0.000581, +0.000975] | +0.17 pp |
| 15:00 | `p_additive_cal_minus_p_soul_lead` | -0.000242 | [-0.003529, +0.002761] | [-0.003596, +0.003419] | +0.85 pp |
| 15:00 | `p_base_cal_minus_p_soul_lead` | +0.000624 | [-0.002339, +0.003606] | [-0.002602, +0.004666] | +0.42 pp |
| 15:00 | `p_death_cal_minus_p_base_cal` | -0.000284 | [-0.000934, +0.000346] | [-0.000969, +0.000381] | -0.25 pp |
| 15:00 | `p_objectives_cal_minus_p_base_cal` | -0.001057 | [-0.002923, +0.000726] | [-0.002038, -0.000050] | +0.59 pp |
| 15:00 | `p_additive_cal_minus_p_base_cal` | -0.000866 | [-0.002811, +0.000932] | [-0.001935, +0.000438] | +0.42 pp |
| 15:00 | `p_additive_cal_minus_p_objectives_cal` | +0.000190 | [-0.000609, +0.000947] | [-0.000699, +0.001129] | -0.17 pp |
| 20:00 | `p_additive_cal_minus_p_soul_lead` | -0.000901 | [-0.003497, +0.001514] | [-0.003929, +0.001550] | +0.34 pp |
| 20:00 | `p_base_cal_minus_p_soul_lead` | +0.000113 | [-0.001734, +0.002056] | [-0.002289, +0.002110] | +0.25 pp |
| 20:00 | `p_death_cal_minus_p_base_cal` | +0.000581 | [-0.000077, +0.001258] | [-0.000164, +0.001476] | -0.34 pp |
| 20:00 | `p_objectives_cal_minus_p_base_cal` | -0.000948 | [-0.003120, +0.001216] | [-0.002082, +0.000121] | +0.08 pp |
| 20:00 | `p_additive_cal_minus_p_base_cal` | -0.001014 | [-0.003147, +0.001089] | [-0.002230, +0.000430] | +0.08 pp |
| 20:00 | `p_additive_cal_minus_p_objectives_cal` | -0.000066 | [-0.000762, +0.000692] | [-0.000932, +0.000845] | +0.00 pp |

### 2d. Predeclared Raw Probability Sensitivity Table (Common 1,180 Final Games)

| Cutoff | Games | Arm | Brier | Accuracy | F1 | AUROC | TP | FP | TN | FN |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 9:00 | 1180 | `p_base_raw` | 0.225418 | 62.80% | 0.6375 | 0.6808 | 386 | 224 | 355 | 215 |
| 9:00 | 1180 | `p_death_raw` | 0.225326 | 62.88% | 0.6386 | 0.6814 | 387 | 224 | 355 | 214 |
| 9:00 | 1180 | `p_objectives_raw` | 0.224686 | 64.41% | 0.6494 | 0.6829 | 389 | 208 | 371 | 212 |
| 9:00 | 1180 | `p_additive_raw` | 0.224940 | 64.32% | 0.6471 | 0.6825 | 386 | 206 | 373 | 215 |
| 15:00 | 1180 | `p_base_raw` | 0.198821 | 69.32% | 0.6917 | 0.7613 | 406 | 167 | 412 | 195 |
| 15:00 | 1180 | `p_death_raw` | 0.198550 | 69.15% | 0.6910 | 0.7618 | 407 | 170 | 409 | 194 |
| 15:00 | 1180 | `p_objectives_raw` | 0.197786 | 69.92% | 0.7019 | 0.7629 | 418 | 172 | 407 | 183 |
| 15:00 | 1180 | `p_additive_raw` | 0.197962 | 69.75% | 0.6977 | 0.7629 | 412 | 168 | 411 | 189 |
| 20:00 | 1180 | `p_base_raw` | 0.168976 | 74.41% | 0.7475 | 0.8291 | 447 | 148 | 431 | 154 |
| 20:00 | 1180 | `p_death_raw` | 0.169561 | 73.98% | 0.7440 | 0.8275 | 446 | 152 | 427 | 155 |
| 20:00 | 1180 | `p_objectives_raw` | 0.168090 | 75.00% | 0.7540 | 0.8311 | 452 | 146 | 433 | 149 |
| 20:00 | 1180 | `p_additive_raw` | 0.168082 | 75.00% | 0.7544 | 0.8308 | 453 | 147 | 432 | 148 |

### 2e. Secondary Optional Arms (Common 1,180 Final Games — Unclassified Item/Ability Event Limits Retained)

| Cutoff | Games | Arm | Brier | Accuracy | F1 | AUROC | TP | FP | TN | FN |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 9:00 | 1180 | `p_products_cal` | 0.225593 | 63.39% | 0.6289 | 0.6815 | 366 | 197 | 382 | 235 |
| 9:00 | 1180 | `p_transactions_cal` | 0.225499 | 63.73% | 0.6354 | 0.6821 | 373 | 200 | 379 | 228 |
| 15:00 | 1180 | `p_products_cal` | 0.198420 | 70.08% | 0.6954 | 0.7633 | 403 | 155 | 424 | 198 |
| 15:00 | 1180 | `p_transactions_cal` | 0.198413 | 70.00% | 0.6964 | 0.7630 | 406 | 159 | 420 | 195 |
| 20:00 | 1180 | `p_products_cal` | 0.168172 | 74.92% | 0.7500 | 0.8312 | 444 | 139 | 440 | 157 |
| 20:00 | 1180 | `p_transactions_cal` | 0.168239 | 75.08% | 0.7517 | 0.8309 | 445 | 138 | 441 | 156 |

## 3. Strictly Out-of-Fold Development Validation Cutoffs (5 Expanding Folds; Common `n = 3,919` Games)

- Verified 100% out-of-fold validation provenance (`4000` unique games matching expanding-fold `validation_ids`, zero training/in-sample rows). Available at 9:00/15:00/20:00: `3995 / 3964 / 3919`; common intersection: `3919`; exact 17:00 (`1020s`): `0`.
- Date-cluster bootstrap omitted: only 2 UTC start dates (<5 clusters is degenerate).

| Cutoff | Games | Arm | Brier | Accuracy | F1 | AUROC | TP | FP | TN | FN |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 9:00 | 3919 | `p_soul_lead` | 0.228390 | 62.52% | 0.6117 | 0.6788 | 1157 | 710 | 1293 | 759 |
| 9:00 | 3919 | `p_base_cal` | 0.228670 | 62.24% | 0.6152 | 0.6705 | 1183 | 747 | 1256 | 733 |
| 9:00 | 3919 | `p_death_cal` | 0.228831 | 62.06% | 0.6108 | 0.6696 | 1167 | 738 | 1265 | 749 |
| 9:00 | 3919 | `p_objectives_cal` | 0.227956 | 62.31% | 0.6132 | 0.6734 | 1171 | 732 | 1271 | 745 |
| 9:00 | 3919 | `p_additive_cal` | 0.227891 | 62.21% | 0.6100 | 0.6727 | 1158 | 723 | 1280 | 758 |
| 15:00 | 3919 | `p_soul_lead` | 0.206211 | 67.24% | 0.6644 | 0.7409 | 1271 | 639 | 1364 | 645 |
| 15:00 | 3919 | `p_base_cal` | 0.207375 | 67.16% | 0.6618 | 0.7389 | 1259 | 630 | 1373 | 657 |
| 15:00 | 3919 | `p_death_cal` | 0.207946 | 67.06% | 0.6595 | 0.7371 | 1250 | 625 | 1378 | 666 |
| 15:00 | 3919 | `p_objectives_cal` | 0.206386 | 67.49% | 0.6703 | 0.7412 | 1295 | 653 | 1350 | 621 |
| 15:00 | 3919 | `p_additive_cal` | 0.207370 | 67.08% | 0.6651 | 0.7381 | 1281 | 655 | 1348 | 635 |
| 20:00 | 3919 | `p_soul_lead` | 0.183500 | 71.34% | 0.7055 | 0.7970 | 1345 | 552 | 1451 | 571 |
| 20:00 | 3919 | `p_base_cal` | 0.186026 | 71.24% | 0.7055 | 0.7937 | 1350 | 561 | 1442 | 566 |
| 20:00 | 3919 | `p_death_cal` | 0.186138 | 71.04% | 0.7037 | 0.7928 | 1348 | 567 | 1436 | 568 |
| 20:00 | 3919 | `p_objectives_cal` | 0.185132 | 71.32% | 0.7087 | 0.7953 | 1367 | 575 | 1428 | 549 |
| 20:00 | 3919 | `p_additive_cal` | 0.185045 | 71.42% | 0.7085 | 0.7960 | 1361 | 565 | 1438 | 555 |

| Cutoff | Paired Comparison | Brier Delta | 95% Match Bootstrap CI | 95% Date-Cluster CI | Acc Delta |
|---|---|---:|---|---|---:|
| 9:00 | `p_additive_cal_minus_p_soul_lead` | -0.000499 | [-0.002854, +0.001987] | Omitted (<5 dates) | -0.31 pp |
| 9:00 | `p_base_cal_minus_p_soul_lead` | +0.000280 | [-0.002140, +0.002696] | Omitted (<5 dates) | -0.28 pp |
| 9:00 | `p_death_cal_minus_p_base_cal` | +0.000161 | [-0.000580, +0.000919] | Omitted (<5 dates) | -0.18 pp |
| 9:00 | `p_objectives_cal_minus_p_base_cal` | -0.000714 | [-0.002215, +0.000765] | Omitted (<5 dates) | +0.08 pp |
| 9:00 | `p_additive_cal_minus_p_base_cal` | -0.000780 | [-0.002747, +0.001041] | Omitted (<5 dates) | -0.03 pp |
| 9:00 | `p_additive_cal_minus_p_objectives_cal` | -0.000066 | [-0.001279, +0.001141] | Omitted (<5 dates) | -0.10 pp |
| 15:00 | `p_additive_cal_minus_p_soul_lead` | +0.001159 | [-0.000942, +0.003170] | Omitted (<5 dates) | -0.15 pp |
| 15:00 | `p_base_cal_minus_p_soul_lead` | +0.001164 | [-0.000834, +0.003138] | Omitted (<5 dates) | -0.08 pp |
| 15:00 | `p_death_cal_minus_p_base_cal` | +0.000572 | [-0.000176, +0.001332] | Omitted (<5 dates) | -0.10 pp |
| 15:00 | `p_objectives_cal_minus_p_base_cal` | -0.000988 | [-0.002294, +0.000373] | Omitted (<5 dates) | +0.33 pp |
| 15:00 | `p_additive_cal_minus_p_base_cal` | -0.000005 | [-0.001966, +0.001880] | Omitted (<5 dates) | -0.08 pp |
| 15:00 | `p_additive_cal_minus_p_objectives_cal` | +0.000983 | [-0.000304, +0.002188] | Omitted (<5 dates) | -0.41 pp |
| 20:00 | `p_additive_cal_minus_p_soul_lead` | +0.001546 | [-0.000426, +0.003537] | Omitted (<5 dates) | +0.08 pp |
| 20:00 | `p_base_cal_minus_p_soul_lead` | +0.002526 | [+0.001161, +0.003771] | Omitted (<5 dates) | -0.10 pp |
| 20:00 | `p_death_cal_minus_p_base_cal` | +0.000112 | [-0.000543, +0.000747] | Omitted (<5 dates) | -0.20 pp |
| 20:00 | `p_objectives_cal_minus_p_base_cal` | -0.000894 | [-0.002427, +0.000676] | Omitted (<5 dates) | +0.08 pp |
| 20:00 | `p_additive_cal_minus_p_base_cal` | -0.000981 | [-0.002819, +0.000967] | Omitted (<5 dates) | +0.18 pp |
| 20:00 | `p_additive_cal_minus_p_objectives_cal` | -0.000087 | [-0.001169, +0.001023] | Omitted (<5 dates) | +0.10 pp |

## 4. Scientific Interpretation & Cross-Study Context

1. **Where more factors help relative to soul lead on this cohort:** Across all timestamps (`1,200` games), `p_additive_cal` reduces match-balanced Brier by `-0.005861` (`0.182127` vs. `0.187988`; match CI `[-0.008108, -0.003585]`, day CI `[-0.008182, -0.003269]`). That gain is concentrated in the **late game** (`30+m`: `-0.013535`, `n=956`; `40+m`: `-0.023923`, `n=291`). At the **exact early/mid cutoffs (9:00, 15:00, 20:00)** on the common `1,180` games, every whole-match 95% CI for `p_additive_cal - p_soul_lead` spans zero (9:00: `-0.003505` `[-0.007497, +0.000253]`; 15:00: `-0.000242` `[-0.003529, +0.002761]`; 20:00: `-0.000901` `[-0.003497, +0.001514]`), and on the `3,919` out-of-fold development games `p_additive_cal` has slightly higher Brier than `p_soul_lead` at 15:00 (`+0.001159`) and 20:00 (`+0.001546`).
2. **Incremental value of objectives vs. death-count changes:** Objective history drives nearly all of the overall and late-game gain (`30+m`: `+Objectives` `0.090280` vs. `Base` `0.103662`), whereas `death_increase_since_previous` alone has negligible/null incremental effect overall and at every cutoff (9:00 `-0.000109`, 15:00 `-0.000284`, 20:00 `+0.000581`, all CIs spanning zero).
3. **Why original ICT 324 Guardian/Walker findings and broader historical gains coexist:** Through 20 minutes, simple soul-lead baselines remained competitive—while ICT 324's original 15-minute Logistic Regression retained a point lead (68.0% vs. 64.0%), both the Guardian/Walker follow-up intervals and the post hoc 9/15/20 whole-match intervals on the 1,180 previously evaluated final-cohort games span zero (not proof of equivalence or zero possible benefit). Objective progression separates teams more clearly after 30 minutes when Base Guardians, Shrines, and Patron states diverge.
4. **What remains unsupported about true respawn and items:** Coarse bulk metadata has zero actual `17:00` snapshots, no actual remaining respawn timers or current alive availability, and unfiltered `items.*` arrays that can contain ability records (not verified owned inventory slots or power spikes). Therefore, these results do **not** validate a causal respawn-timer or item-power-spike effect.
5. **Why this historical result does NOT activate a live model:** First, the full historical objectives arm includes Shrine and Patron progression proven unavailable live (`shrines_available=False`, `patron_phase_available=False`), and live SSE currently provides observed standing structures (`completeness_verified=False`). Second, `created_at` purging is an operational provider-record marker rather than verified historical live API accessibility, and Part 130 used an availability-amended replacement.
6. **Why cross-study scores cannot rank models directly (separate negative/caveat evidence):** Original ICT 324 (`1,000` mixed-queue games, 200-game test accuracy `63.5%/68.0%/68.0%`), `live-v2-20261119-ranked500` (`100`-game 5s ranked demo final test where the full model **lost** to its own soul-lead logistic baseline: Brier `0.200224` vs. `0.173285`), `LDO-v1` (exploratory offline-only study whose paired intervals span zero with documented protocol caveats), and `browser-bulk-v1-balanced8000` (`1,200` ranked/normal coarse-snapshot games) use different cohorts, targets/cadences, feature sets, and evaluation units. They must be presented as distinct studies, never pooled or ranked head-to-head.

![Cached extension Brier and exact 9/15/20 cutoff deltas](plots/cached_extension_brier_and_cutoffs.png)
