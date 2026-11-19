# LDO-v1 Model Card — Late-Game Death, Respawn & Defensive-Objective Interactions

- **Experiment version:** `ldo-v1` (isolated under `experiments/late-game-death-objectives/ldo-v1/` and `deadlock_live/ldo/`)
- **Release / live status:** `research_only_offline_only` (not promoted; local dashboard `live-v2/active-model.json` untouched)
- **Protocol hash:** See [protocol.json](protocol.json)
- **Target:** `team_a_win` (`1` = `Hidden King` / `Team0`, `0` = `The Archmother` / `Team1`)
- **Primary metric:** Match-balanced calibrated Brier (`1 / n_frames_in_match` weights); raw (uncalibrated) reported as secondary.

## 1. Cohort & Chronological Partitions

- **Total unique completed ranked matches:** `1,018` across **9 calendar days** (`2026-11-11` to `2026-11-19` UTC)
  - Reused from `live-v2/cohort-500`: `500` (`2026-11-18 11:04–14:55Z`, development only)
  - Newly collected across `2026-11-11..17`: `316` (`46/day` target, `6` acquisition failures, development only)
  - Newly collected untouched holdout (`> 2026-11-18T14:55:17Z`): `202` (`230` candidates, `28` acquisition failures; `0` overlap with all `1,800` prior ICT 324 / `live-v2` / `comeback-20m` IDs)
- **Chronological splits:** `612` fit / `102` tune / `102` calibrate / `202` final test (`190,332` final-test frames)
- **Patch / client versions:** Unknown in historical metadata (`version_info: {}`).
- **Experiment download budget:** `254,261,610` / `2,000,000,000` subcap bytes (`12.7%` used; shared durable `live-v2` ledger preserved).

## 2. Controlled Feature Ladder Results (Untouched 202-Match Final Test)

All ladder steps `1..5` exclude item/currency features so the paired death/objective comparison is strictly controlled.

| Model / Step | Selected Candidate | Calibrated Brier | Raw Brier | Calibrated AUROC | Calibrated LogLoss | 30+m Brier (`n=166m`) | 40+m Brier (`n=61m`) |
|---|---|---:|---:|---:|---:|---:|---:|
| `class_prior` | — | 0.24939 | — | 0.5000 | 0.6919 | — | — |
| `soul_lead_logistic` | — | **0.19157** | — | 0.7779 | 0.5652 | 0.11277 | — |
| `step1_base` (Time + Econ/KDA) | `lr_c_1.0` | 0.19523 | 0.19304 | 0.7719 | 0.5754 | 0.11679 | 0.13875 |
| `step2_death` (+ Respawn & >=45/60s) | `lr_c_10.0` | 0.19460 | 0.19244 | 0.7732 | 0.5737 | 0.11270 | 0.12974 |
| `step3_objectives` (+ As-of Obj) | `hgb_leaves_15` | 0.19396 | 0.19309 | 0.7755 | 0.5682 | 0.10667 | 0.10433 |
| `step4_additive` (+ Death + Obj) | `hgb_leaves_15` | **0.19222** | 0.19132 | **0.7790** | **0.5626** | **0.10182** | **0.09545** |
| `step5_interactions` (+ Respawn × Obj) | `hgb_leaves_15` | 0.19265 | 0.19180 | 0.7780 | 0.5642 | 0.10219 | 0.09593 |
| `v2_full_80` (separate 80-feat ref) | `lr_c_0.1` | 0.19199 | 0.19055 | 0.7781 | 0.5629 | 0.10920 | 0.12040 |

- **Match-cluster 95% CIs (`B=1000, seed=42`):**
  - `step5_interactions` overall Brier: `0.19265` `[0.17435, 0.21122]`, paired delta vs `step4_additive`: `+0.00044`, vs `step1_base`: `-0.00258`, vs `soul_lead_logistic`: `+0.00108`.
  - At `30+m` (`166` matches): `step4_additive` Brier `0.10182` `[0.07666, 0.13036]` (`-0.01096` vs `soul_lead_logistic` `0.11277`); `step5_interactions` `0.10219` `[0.07699, 0.13068]`.

## 3. Honest Scientific Conclusion

1. **Additive death + objective features help in late game (`30+m` and `40+m`):** `step4_additive` (`hgb_leaves_15`) reduces `30+m` Brier from `0.11679` (`step1_base`) and `0.11277` (`soul_lead_logistic`) down to `0.10182` (and `0.13875 -> 0.09545` at `40+m`).
2. **Explicit `respawn × objective` interaction terms (`step5_interactions`) do NOT beat `step4_additive`:** `step5_interactions` slightly worsened Brier (`0.19265` vs `0.19222` overall; `0.10219` vs `0.10182` at `30+m`), likely because `HistGradientBoostingClassifier` already captures non-linear combinations from the additive features.
3. **Overall (`0–40+m`), neither `step4` nor `step5` beats `soul_lead_logistic` (`0.19157`)** on calibrated Brier, and separate sigmoid calibration slightly worsened raw Brier (`0.19132 -> 0.19222` for `step4`).

## 4. Combined-State Stratification (`30+m`, Descriptive / Non-Causal)

| State (`>= 45s` cutoff) | Frames | Unique Matches | Team A Win Rate | Step5 Brier | Mean Souls Diff | Mean Opp Alive |
|---|---:|---:|---:|---:|---:|---:|
| `neither` | 8,672 | 88 | 71.59% | 0.1616 | +18,263.8 | 4.40 |
| `long_respawn_only` | 4,952 | 79 | 67.09% | 0.1582 | +12,163.7 | 4.33 |
| `objective_deficit_only` | 13,557 | 121 | 32.23% | 0.1099 | -5,859.6 | 4.61 |
| `both` | 10,254 | 119 | 31.09% | 0.1087 | -17,815.9 | 4.77 |

**Confounding caveat:** `both` coincides with a mean `-17,815.9` soul deficit (vs `+18,263.8` in `neither`). These stratified win rates are descriptive associations, **not** causal effects. The `>= 60s` sensitivity check shows the same pattern (`both`: `118` matches, `30.51%` win rate, `-18,763.5` mean soul diff).

## 5. Synthetic Counterexample & Live Capability Checks

- **Synthetic sensitivity (`step5_interactions`, median `30+m` template, `souls_diff=0`):**
  - Balanced alive, no exposure: `0.6501`
  - Team A long dead (`140s`) + base exposed, 6 enemies alive: `0.2258`
  - Counterexample (Team A base exposed, **all 6 enemies dead**): `0.5684`
  - Counterexample (Patron-phase shortened timer `18s` max): `0.2939`
- **Live capability (`audits/live_objective_capability.json`):** Tested narrow 4th-stream `UNION ALL` on active broadcast `140094168` (`40,630` bytes, `250` events). `CNPC_TrooperBoss`, `CNPC_Boss_Tier2`, `CNPC_BarrackBoss`, `CNPC_Boss_Tier3`, `CNPC_Boss_Tier3Core` stream live, **but Shrines (`TitanShieldGenerator1/2`) are not exposed**, and `BossKilledEvent`/`ObjectiveMaskEvent` emit `0` initial rows on mid-game join. Therefore `ldo-v1` is **offline-only**.
