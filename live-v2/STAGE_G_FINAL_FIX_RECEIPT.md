# Stage G Final Fixture Fix Receipt

## Scope & Guardrails
- Edited only `tests/test_v2_data.py` and created `live-v2/STAGE_G_FINAL_FIX_RECEIPT.md`.
- Did not modify `deadlock_live/v2/budget.py`, `deadlock_live/v2/training.py`, `deadlock_live/v2/model.py`, `deadlock_live/v2/historical.py`, `deadlock_live/v2/decoding.py`, `deadlock_live/v2/semantics.py`, or any protected models/data/audit artifacts.
- Did not execute Python, network collection, or semantics publishing (Codex runs test verification).

## Three Failing Tests Corrected (`tests/test_v2_data.py`)

1. **`test_paused_adjusted_alignment_active_pause_dead_fail_closed_and_coalescing`** (`L1763-L1774`)
   - **Root cause:** Post-pause tick `1920` (`game_start_time=100.0`, `total_paused_ticks=320`, `paused_adjusted_server_time=125.0`) set slot 1 `controller_respawn_time` and `pawn_respawn_time` to `40.0` instead of `140.0`, yielding `max(0.0, 40.0 - 125.0) = 0.0` instead of the expected `140.0 - 125.0 = 15.0`.
   - **Fix:** Updated post-pause `c2`/`p2` slot 1 `controller_respawn_time` and `pawn_respawn_time` to `140.0`; kept active-pause dead fail-closed assertions (`availability="raw_unverified"`, `alive=None`, `respawn_remaining_s=None`) intact.

2. **`test_cohort_collector_gate_resumption_and_hourly_scheduler`** (`L2091-L2098`)
   - **Root cause:** `HistoricalQueryClient.submit_and_fetch` polls `GET /v1/matches/demo/query/job-saved-99` (`PATH_DEMO_QUERY_JOB`), whereas `resume_handler` only accepted URLs containing `"/jobs/"`.
   - **Fix:** Matched `call["method"] == "GET" and call["url"].endswith("/v1/matches/demo/query/job-saved-99")` while preserving the rejection of any `POST /demo/query` or unexpected call and keeping the single-`GET` / no-resubmission assertions.

3. **`test_cache_only_reconstructor_without_sql_hash_match_or_network`** (`L1935-L2052`)
   - **Root cause:** The test's `audit/item_catalog.json` omitted `"verified": True` (unlike `live-v2/audit/item_catalog.json`), so `ItemCatalog.from_dict()` set `catalog.verified=False` and `decode_controller_upgrades_inventory()` returned `availability="raw_unverified"` for all rows instead of `stale_disconnected` on disconnected slot 0 (`connected_state=8`). No production defect was found in `CacheOnlyReconstructor` (`historical.py`) or `decode_controller_upgrades_inventory` (`decoding.py`).
   - **Fix:** Configured the synthetic fixture with `"verified": True` and `"source": FIXTURE_SOURCE_TAG` on `audit/item_catalog.json`, plus a synthetic draft manifest `audit/semantics_status_draft.json` (`"synthetic_fixture": True`, `"ready_for_training": False`, `"connected_inventory_verified": True`, `"gold_is_verified_unspent": False`) passed to `CacheOnlyReconstructor(root, semantics_manifest_path=draft_manifest_path)`. Added explicit assertions verifying `connected_inventory_verified=True`, `gold_is_verified_unspent=False`, `verified_for_training=False`, `disconnected_inventory_unavailable_rows=1`, `disconnected_inventory_other_rows=0`, and `connected_inventory_verified_rows=35`. Stale-core frame exclusion (`mandatory_core_stale`, 1 of 3 raw frames excluded) and unverified `team_a_unspent_souls` (`non_null_count=0`) remain strictly enforced.

## Verification Status
- Python test execution was intentionally not run in this session per task rules; ready for Codex to run `tests/test_v2_data.py`.
