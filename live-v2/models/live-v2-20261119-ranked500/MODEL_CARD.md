# Live v2 Time-Aware Model Card — `live-v2-20261119-ranked500`

- **Release status:** `evaluated_experimental`
- **Selected candidate:** `lr_c_0.1` (`logistic_regression`)
- **Hyperparameters:** `{"C": 0.1, "max_iter": 1000, "seed": 42, "solver": "lbfgs"}`
- **Target:** `team_a_win` (`1` = `Hidden King` / `Team0`, `0` = `The Archmother` / `Team1`)
- **Protocol hash:** `4b8b1793bceef6e0533e5dde4e688b41753d5f38b25ef01751268b4df1e3110c`
- **Dataset files hash:** `f7a7160ff083630512f2dedd9f5c8ebe8ae0c4e00fd3967013433e58ca616bba`
- **Semantics manifest hash:** `748fb75cc60f64c59fa58af663d48ccee81aa460780f3cfb26bb3ac74060d0e9`
- **Bundle SHA-256:** `69304d36a5615d3340e07c1e08b64f13421db07b868a18db23f146b516e443da`
- **Evaluated at (UTC):** `2026-11-18T21:31:42.939925+00:00`

## Provenance & Cohort Coverage

- **Total eligible unique completed ranked matches:** 500
- **Short games (<20m) included:** 7 (no >20m survival filter)
- **Games >=20m included:** 493
- **Source patches / game versions observed:** `{"unknown": 500}`
- **Chronological split (unique matches):** `{"fit": 300, "tune": 50, "calibrate": 50, "test": 100}`
- **Boundary tie policy applied:** `deterministic_order`
- **Sample weighting:** `1 / n_frames_in_match` (match-balanced primary; row-weighted also reported)

## Final Test Results (Evaluated Once on Frozen Held-Out Partition)

| Model | Match-Bal Brier (95% CI) | Row-Wt Brier | Match-Bal LogLoss | Match-Bal AUROC | Match-Bal Acc |
| --- | --- | --- | --- | --- | --- |
| Full calibrated | 0.2002 [0.1709, 0.2311] | 0.2027 | 0.5741 | 0.7936 | 0.6740 |
| Full uncalibrated | 0.1825 [0.1615, 0.2042] | 0.1887 | 0.5278 | 0.7936 | 0.6967 |
| Baseline: class prior | 0.2509 [0.2449, 0.2569] | 0.2515 | 0.6950 | 0.5000 | 0.5000 |
| Baseline: soul lead (logistic, tie=0.5) | 0.1733 [0.1574, 0.1912] | 0.1770 | 0.5064 | 0.8179 | 0.7233 |
| Baseline: soul lead (sign, tie=0.5) | 0.2748 [0.2333, 0.3191] | 0.2841 | 9.4294 | 0.7250 | 0.7233 |
| Ablation: without death/respawn | 0.2011 [0.1713, 0.2321] | 0.2035 | 0.5762 | 0.7919 | 0.6722 |
| Ablation: without inventory/unspent | 0.1998 [0.1719, 0.2299] | 0.2021 | 0.5734 | 0.7962 | 0.6716 |

## Final Test Performance & Null Coverage by Time Band

| Time Band | Unique Matches | Rows | Match-Bal Brier (95% CI) | Row-Wt Brier | Match-Bal AUROC | Death/Respawn Null Rate | Inventory Null Rate |
| --- | ---: | ---: | --- | --- | --- | ---: | ---: |
| `0-9` | 100 | 22160 | 0.2799 [0.2443, 0.3168] | 0.2778 | 0.5491 | 0.0002 | 0.0000 |
| `9-15` | 99 | 16135 | 0.2444 [0.2078, 0.2851] | 0.2486 | 0.6717 | 0.0004 | 0.0000 |
| `15-20` | 98 | 13047 | 0.2071 [0.1662, 0.2474] | 0.2099 | 0.7771 | 0.0002 | 0.0000 |
| `20-30` | 98 | 24316 | 0.1528 [0.1175, 0.1888] | 0.1564 | 0.8755 | 0.0005 | 0.0000 |
| `30+` | 84 | 16326 | 0.0832 [0.0545, 0.1146] | 0.1185 | 0.9632 | 0.0003 | 0.0000 |

## Feature-Group Coverage & Missingness on Final Test

| Feature Group | Feature Count | All-Non-Null Rate | Min Feature Non-Null Rate | Unique Matches Fully Covered |
| --- | ---: | ---: | ---: | ---: |
| `time` | 1 | 1.0000 | 1.0000 | 100 |
| `economy_kda_core` | 50 | 0.9324 | 0.9324 | 100 |
| `death_respawn` | 11 | 0.9996 | 0.9996 | 100 |
| `inventory_unspent` | 18 | 1.0000 | 1.0000 | 100 |

## Limitations, Blocking Reasons & Negative Results

- Match count alone never certifies model validity; all measured test metrics, null rates, and time-band coverage must be reviewed.
- Unknown inventory or unspent souls are never imputed as zero.
- Manual coaching role tags and coach item milestones are excluded from ML inputs.
- Historical ICT 324 frozen artifacts (`models/`, `model/`, `data/`, `examples/`) are untouched.

### Blocking Reasons Preventing Production Promotion
- Calibrated full model match-balanced test Brier (0.200223516722519) did not improve over soul_lead_logistic (0.17328469519816386).

### Observed Negative Results & Caveats
- Sigmoid calibration slightly worsened match-balanced test Brier (0.200224 vs uncalibrated 0.182462).
- Negative ablation result: without_inventory matched or beat full model on match-balanced test Brier (0.199796 vs full 0.200224).
