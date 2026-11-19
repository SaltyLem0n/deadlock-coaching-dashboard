# Deadlock Live v2 — Stage G Data & Validation Fix Receipt

Generated: 2026-11-18T23:24:15+07:00
Task file: `runtime/agy_v2_data_validation_fix_task.md`

## 1. Fixes Completed

1. **`tests/test_v2_data.py` (Fixed 1 FAIL + 5 ERRORS from `runtime/v2-stage-g-tests.log`)**
   - Added `encode_u64_hex()` and `make_12_player_tick_rows()` delegating cleanly to existing `make_synthetic_roster_rows()`.
   - Fixed `OpenApiWireAdapter.from_spec(...)` -> direct constructor `OpenApiWireAdapter(...)`.
   - Fixed `LiveProbeSafetyTests.test_live_probe_active_stream_and_empty_end_distinction` fixture to emit 2 overlapping advancing clock ticks (`1024, 1088`, `game_state=7`) with `max_concurrent=4` on `http2` without weakening any live-proof gate.
   - Added assertions verifying `causal_core_fresh=False` / `core_complete=False` / `invalid_reasons=["mandatory_core_stale"]`, `stale_disconnected` inventory unavailability, label-independent `filter_valid_training_samples`, safe separate `reviewed_matches` output dir guard, `coordinator-gold-event-proof.json` schema (`purchase_events_checked=126`, `sale_events_checked=2`), and canonical `audit/live-transition-139698672-1795017797/causal-proof.json`.

2. **`deadlock_live/v2/semantics.py`**
   - Added `CausalFeatureAdapter.evaluate_players_freshness()`, `CausalFeatureAdapter.evaluate_sample_validity()`, and `CausalFeatureAdapter.filter_valid_training_samples()` (outside `model.py` `FULL_FEATURE_ORDER`, without touching the model allowlist):
     - Retains all 12 players in raw telemetry snapshots.
     - Marks any frame with `connected_state != 0` / `controller_stale=True` as `causal_core_fresh=False`, `core_complete=False`, `valid_for_ml=False`, `invalid_reasons=["mandatory_core_stale"]`.
     - Provides one deterministic, label-independent frame filter returning `valid_samples`, `raw_proof_trace`, `excluded_counts_by_reason`, and `excluded_time_coverage_by_reason`.
   - Updated `build_semantics_draft_manifest()`, `evaluate_semantics_publish_readiness()`, and `publish_verified_semantics()`:
     - Default `live_probe` points to canonical `audit/live-transition-139698672-1795017797/causal-proof.json` (`sha256=a6c52c742c1369150895938135009573e5222de12d96d2cf9e72c60e9550e131`, preserves truthful non-paused capture domain alongside completed `28/28` post-pause proof and active-pause dead fail-closed policy).
     - `publish_verified_semantics()` resolves paths relative to either `live_v2_root` or CWD cleanly, validates `coordinator-gold-event-proof.json` (`verified=true`, `purchase_events_checked=126`, `sale_events_checked=2`, `ItemAcquiredEvent` empty), and writes canonical `audit/verified_semantics.json` (no duplicated root file).

3. **`deadlock_live/v2/historical.py` & `deadlock_live/v2/cli.py`**
   - `CausalMatchReconstructor._build_snapshot()`: populates `core_complete`, `core_structurally_complete`, `causal_core_fresh`, `valid_for_ml`, `invalid_reasons`, and `disconnected_slots` from `CausalFeatureAdapter.evaluate_players_freshness()`.
   - `CacheOnlyReconstructor`: uses `CausalFeatureAdapter.filter_valid_training_samples()`, fixes `disconnected_inventory_unavailable_rows` to count both `"unavailable"` and `"stale_disconnected"`, computes `feature_variation_and_null_rates` over training-valid frames while keeping raw proof trace + exclusion counts/time coverage by reason, and refuses overwriting raw `matches_dir` in place (`--write-output-dir` must target a new dir such as `live-v2/pilot-20/reviewed_matches`).
   - `CohortCollector` / `_execute_match_query_and_reconstruct()`: uses `exclude_invalid_training_frames=True` consistently for saved cohort match JSONs (`samples = valid_samples` + `raw_proof_trace`), keeps all match histories and short games (`<= 1200s`), and preserves durable `pending-jobs`, `submission_window.json` (`<= 200/hr`), and `DiskCache`.

4. **`live-v2/audit/semantics_status_draft.json`**
   - Updated `proof_artifacts.live_probe` to `audit/live-transition-139698672-1795017797/causal-proof.json` (`a6c52c742c1369150895938135009573e5222de12d96d2cf9e72c60e9550e131`, 3064 bytes) and `death_respawn` proof summary truthfully.

## 2. Verification Status

- Workspace entries in `live-v2/protected-hashes.json` (12/12 files) verified `OK` via PowerShell SHA-256; raw `live-v2/pilot-20/matches` still holds 20 files untouched.
- `budget.py`, `training.py`, `model.py`, `tests/test_v2_training.py`, `live_runtime`, `core_items.py`, and legacy web files were NOT edited.
- **Pending root verification (not yet executed in this sandbox because Python execution is denied here)**:
  - Unit & training test run (`tests/test_v2_data.py`, `tests/test_v2_training.py`)
  - Pilot-20 review rebuild (`reconstruct-cache` into `live-v2/pilot-20/reviewed_matches`)
  - `publish-semantics` -> `live-v2/audit/verified_semantics.json`
  - Post-publish verified Pilot-20 rebuild + variation audit (confirming no all-null new groups)

## 3. Exact Root Commands to Run Next

```powershell
# 1. Run v2 data & training unit tests
python -m unittest tests.test_v2_data tests.test_v2_training -v

# 2. Refresh draft manifest & re-audit Pilot-20 cleanly into a NEW reviewed directory (never overwrites raw pilot-20/matches)
python -m deadlock_live.v2 build-semantics-draft
python -m deadlock_live.v2 reconstruct-cache --semantics-manifest live-v2/audit/semantics_status_draft.json --write-output-dir live-v2/pilot-20/reviewed_matches_draft --output live-v2/audit/pilot20_cache_reconstruction_report.json

# 3. After inspecting pilot20 report & saving approved pilot20_review_receipt.json, publish canonical audit/verified_semantics.json:
python -m deadlock_live.v2 publish-semantics --gold-proof live-v2/audit/coordinator-gold-event-proof.json --pilot-review-receipt live-v2/audit/pilot20_review_receipt.json

# 4. Rebuild Pilot-20 with verified gold semantics into NEW dir (verify no all-null groups before training/500)
python -m deadlock_live.v2 reconstruct-cache --semantics-manifest live-v2/audit/verified_semantics.json --write-output-dir live-v2/pilot-20/reviewed_matches_verified --output live-v2/audit/pilot20_verified_reconstruction_report.json

# 5. Bounded 500-match dry-run check only (actual 500 collection remains gated until root approves pilot)
python -m deadlock_live.v2 collect-cohort --pilot-review-receipt live-v2/audit/pilot20_review_receipt.json --semantics-manifest live-v2/audit/verified_semantics.json --target-matches 500 --dry-run
```
