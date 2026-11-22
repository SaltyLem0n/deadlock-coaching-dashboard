# ICT 336 — Study Notes, Model Status & Provenance Digest

Verified **22 November 2026 (Asia/Bangkok)**. This public-safe digest accompanies the ICT 336 static project showcase and summarizes the verified findings from the private ICT 336 repository (`SaltyLem0n/deadlock-coaching-dashboard`) and its companion ICT 324 research site (`https://saltylem0n.github.io/deadlock-early-game/`).

## 1. Local Application Boundary

- This website is a **static information showcase**. The interactive prediction and coaching desk runs strictly on local loopback (`http://127.0.0.1:8765/` when started via `.\Start.ps1`).
- Stable team identities: **Hidden King** (`team_a` / live team `2` / metadata `Team0`) and **The Archmother** (`team_b` / live team `3` / metadata `Team1`). Legacy *Amber Hand* / *Sapphire Flame* aliases map to these stable identities.
- Manual coach settings (focus team, 14 searchable hero role tags, and optional core-item milestones) drive rule-based comeback playbook cards only. They **never** alter machine-learning inputs or apply manual win-probability bonuses or penalties.

## 2. Separated Studies & Verified Metrics

1. **Frozen ICT 324 Checkpoints (`9:00`, `15:00`, `20:00`)**:
   - The local desk embeds the preserved 639-fitting / 161-validation / 200-test benchmark bundles (`models/checkpoint-9.joblib` Random Forest thr `0.45`: `127/200 = 63.5%` vs `62.0%` hard soul-lead rule; `checkpoint-15.joblib` Logistic Regression thr `0.50`: `136/200 = 68.0%` vs `64.0%`; `checkpoint-20.joblib` Random Forest + growth thr `0.50`: `136/200 = 68.0%` vs `72.5%`).
   - On 22 November 2026, ICT 324 promoted its chronological `5,879`-fitting / `1,961`-validation study (`10,616` unique eligible matches across `7,840` dev, `1,176` previously evaluated, and `1,600*` additional holdout matches present in prior `acquired_match_ids`) to the main ICT 324 study; all six paired 95% match-bootstrap intervals against the hard soul-lead rule include zero.
2. **Released ICT 336 12-Minute Comeback Model (`model/comeback_pipeline.joblib`)**:
   - Predicts `trailing_team_won` for whichever side trails on souls at `12:00`, using `soul_deficit` at 12:00 and `deficit_change_3min` (`9:00 -> 12:00`).
   - Selected Logistic Regression (`C = 10.0`) across five 40-match chronological validation folds (`400` development matches; validation Brier `0.1935` vs dummy `0.2169`).
   - Evaluated once on `100` reserved final-test matches (`42` comebacks, `58` losses): Brier **`0.216533`** vs dummy **`0.250825`** (**`13.67%` relative Brier reduction**, meeting the predeclared 10% target; ROC-AUC **`0.7196`** vs `0.5000`).
   - The separate exploratory `9/12/15/20m` comeback timing check (`experiments/comeback-20m/results.json`, `365` matched dev / `183` OOF validation games) is development-only (`20m` Brier `0.181278` vs `12m` `0.233263` and `20m` dummy `0.201749`; trailing side switched between 12m and 20m in `49/183` games).
3. **Experimental Continuous Model (`live-v2-20261119-ranked500`)**:
   - Uses 80 causal features (`1` time, `50` economy/KDA/rank/growth, `11` death/respawn, `18` inventory/unspent) across `500` completed ranked games from 18 Nov 2026 (`300` fit / `50` tune / `50` calibrate / `100` final test; `458,305` retained frames; `91,984` test frames).
   - On the 100-match final test, full calibrated Logistic Regression (`C = 0.1`) scored **`0.200224`** match-balanced Brier (`95% CI [0.170870, 0.231120]`), **worse** than the 1-feature soul-lead logistic baseline (**`0.173285`**, `95% CI [0.1574, 0.1912]`; paired difference **`+0.026939`**, `95% CI [+0.002772, +0.054120]`).
   - Sigmoid calibration worsened raw Brier (`0.182462 -> 0.200224`), and removing inventory/unspent slightly lowered Brier (`0.199796`). Active locally for experimental testing only (`production_approved: false`).
4. **Exploratory Late-Game Death & Objectives Study (`ldo-v1`)**:
   - `1,018` combined ranked matches across 9 UTC days (`612` fit / `102` tune / `102` calibrate / `202` final test from a 52-minute window on 19 Nov 2026; `190,332` final frames).
   - Overall (`0-40+m`), Step 4 Additive (`0.192216`) and Step 5 Products (`0.192653`) trailed soul-lead logistic (`0.191571`). While `30+m` (`0.10182` vs `0.11277`, `n=166`) and `40+m` (`0.09545` vs `0.13263`, `n=61`) point estimates favored Step 4, independent Codex review confirmed that **all listed paired 95% match-bootstrap intervals include zero**, development boundaries lacked outcome-availability purging, final metadata receipts predated protocol freeze, and `30+m` state strata are heavily confounded by economy (`both` mean soul diff `-17,815.9` vs `neither` `+18,263.8`). Offline-only.
5. **Multi-Date Browser-Bulk Candidate (`browser-bulk-v1-balanced8000`) & Post Hoc Cutoff Extension (`ict324-cached-extension-v1`)**:
   - `8,000` development games (`69,406` coarse snapshots across 4 UTC dates; `created_at`-purged `3,626` fit / `981` tune / `1,319` calibrate) and `1,200` availability-amended final games across 8 UTC start dates (`24 Oct-4 Nov 2026`, `10,314` snapshots; pre-scoring Part 130 replacement disclosed).
   - Additive (`+Death +Objectives`) calibrated Brier **`0.182127`** vs soul-lead logistic **`0.187988`** (paired difference **`-0.005861`**, match 95% CI **`[-0.008108, -0.003585]`**, start-day 95% CI **`[-0.008182, -0.003269]`**), with the largest reductions concentrated in `30+m` (`0.089191` vs `0.102726`, `n=956`) and `40+m` (`0.113400` vs `0.137323`, `n=291`) observations with historical objective features.
   - In the post hoc exact `9:00 / 15:00 / 20:00` cutoff check on the `1,180` common final games, all three paired 95% match CIs between additive and soul-lead logistic span zero (`9m: -0.003505 [-0.007497, +0.000253]`, `15m: -0.000242 [-0.003529, +0.002761]`, `20m: -0.000901 [-0.003497, +0.001514]`).
   - Remains **offline and not activated** because historical objectives include Shrine and Patron states unavailable in the verified live objective SSE contract.
