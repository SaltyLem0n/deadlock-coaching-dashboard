# LDO-v1 Handoff for Codex

**Prepared by:** Antigravity (`Gemini 4 Hydrogen (Medium)`)  
**Timestamp (UTC):** `2026-11-19T14:55:00Z`  
**Status:** Agy-owned API/data/ML coding, collection, evaluation, and unit tests complete. **Independent Codex numerical/causal review and `ICT336 Deadlock Code and Evidence.ipynb` update/execution remain PENDING.**

## 1. Preserved State
- Local dashboard (`live-v2/active-model.json`), frozen `live-v2` files (`model.py`, `training.py`, `historical.py`, `decoding.py`), `live-v2/models/live-v2-20261119-ranked500/`, `live-v2/budget/ledger.json`, and all 600 original ICT 324 predictions are **untouched**.
- New code lives exclusively under `deadlock_live/ldo/` and `tests/test_ldo_experiment.py`.
- New artifacts live exclusively under `experiments/late-game-death-objectives/ldo-v1/`.

## 2. Key Empirical Receipts
- **Respawn rules & 400-match dev timing audit:** `audits/dev_timing_audit.json` (`31,750` alive->dead edges, `29,751` completed; `30-40m` median first remaining `75.407s` across `315` matches; `40+m` median `84.969s` across `74` matches; `705` short `<20s` timers at `30+m` from revives/Last Stand).
- **20-match objective pilot:** `audits/objective_pilot_20.json` (verified `lane_ids_seen = {1, 3, 4}` — 3 active lanes, NOT 4; excluded `52` zero-time placeholders; retained `1` unconventional no-losing-core short match `139627949`; verified `BossKilledEvent` rows vs `metadata.objectives`).
- **Live 4th-stream check:** `audits/live_objective_capability.json` (`offline_only` — Shrines not exposed by `CNPC_*` entity tables; `BossKilledEvent`/`ObjectiveMaskEvent` emit `0` initial rows on mid-game join).
- **1,018-match evaluation:** `RESULTS_SUMMARY.json`, `protocol.json`, `final_test_predictions.csv.gz`, `MODEL_CARD.md`, and `plots/*.png`.
- **Headline finding:** Additive `step4_additive` (`hgb_leaves_15`) improves `30+m` Brier (`0.10182` vs `step1_base` `0.11679` and `soul_lead_logistic` `0.11277`) and `40+m` Brier (`0.09545` vs `0.13875`), **but explicit `respawn × objective` interaction terms (`step5_interactions`) do not improve over `step4_additive` (`0.19265` vs `0.19222` overall; `0.10219` vs `0.10182` at `30+m`)**, and neither beats `soul_lead_logistic` (`0.19157`) overall across `0–40+m`.

## 3. Exact Reproduction & Verification Commands for Codex

```powershell
# 1. Run LDO unit tests & verify original 600 ICT 324 predictions
.\.venv\Scripts\python.exe -m unittest tests.test_ldo_experiment -v
.\.venv\Scripts\python.exe -m deadlock_live verify-models

# 2. Verify live-v2 budget & protected files
.\.venv\Scripts\python.exe -m deadlock_live.v2 budget-status

# 3. Inspect LDO-v1 frozen results (offline, 0 bytes)
.\.venv\Scripts\python.exe -c "import json; r=json.load(open(r'experiments\late-game-death-objectives\ldo-v1\RESULTS_SUMMARY.json')); print(r['cohort_summary']); print({k: round(v['calibrated']['brier'],5) for k,v in r['final_test']['models'].items()})"
```

## 4. Pending Codex Tasks
1. Independently recount `RESULTS_SUMMARY.json` metrics, chronological splits, zero-overlap exclusion inventory (`manifests/prior_exclusion_inventory.json`), and `final_test_predictions.csv.gz`.
2. Append the new LDO-v1 evidence section and figures (`plots/ladder_brier.png`, `plots/combined_states_30p.png`) to `ICT336 Deadlock Code and Evidence.ipynb`, execute it, and verify HTML/figure rendering.
