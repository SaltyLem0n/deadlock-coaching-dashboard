# Deadlock Live v2 — Stage G Receipt

Generated: 2026-11-18T23:12:30+07:00
Task file: `runtime/agy_v2_verified_collector_task.md`

## 1. Files Modified / Created

1. `deadlock_live/v2/decoding.py`
   - Added `TimingSemanticsSpec.fail_closed_dead_while_paused: bool = False`.
   - Updated `LifeStateDecoder.decode()` so that when `clock.paused` is `True` and `fail_closed_dead_while_paused=True`, clearly alive players (`m_lifeState == 0` with no active respawn timer) decode as `availability="verified", alive=True`, while dead or active-timer players during an active pause fail closed (`availability="raw_unverified", alive=None, respawn_remaining_s=None`). Post-pause rows (`not clock.paused` with `total_paused_ticks > 0`) use `paused_adjusted_server_time`.
   - Active pause freeze uses `min(tick, pause_start_tick)` rather than wall countdown.

2. `deadlock_live/v2/semantics.py`
   - Updated `is_causal_in_progress_clock()` so offline `duration_s` (`elapsed_seconds < float(duration_s)`) is enforced strictly as a filter even when `game_state == 7` (e.g. integer-floored `duration_s=1214` vs `1214.078` in `139660720`), never as a feature.
   - Added `build_verified_life_semantics_spec()` (`respawn_time_basis="paused_adjusted_server_time"`, `require_unpaused=False`, `fail_closed_dead_while_paused=True`).
   - Added `SemanticsStatusContract`, `build_semantics_draft_manifest()`, `load_semantics_contract()`, `evaluate_semantics_publish_readiness()`, and `publish_verified_semantics()` aligned with `training.load_and_validate_semantics_manifest()` (`schema_version="live-v2-semantics-1"`).
   - Guardrails: `gold_is_verified_unspent` remains `False` until real on-disk gold purchase-event proof + SHA-256 verification + `>= 20`-match pilot review receipt pass; bare boolean overrides are rejected.

3. `deadlock_live/v2/historical.py`
   - Updated `sanitize_match_metadata()` to retain `client_version`, `match_version`, and `version` inside `version_info` when present.
   - Updated `CausalMatchReconstructor._commit_tick()` to coalesce duplicate `observed_seconds` (`abs(obs - last_obs) <= 1e-6`) in place and skip non-increasing timestamps so `samples[i]["observed_seconds"] > samples[i - 1]["observed_seconds"]` always holds for `training.load_dataset()`.
   - Updated `HistoricalQueryResult` & `HistoricalQueryClient` to persist `cache_key`, `sql_sha256`, and durable pending job state (`pending-jobs/{match_id}_{role}_{sql_hash}.json` holding `job_id` / `result_url`) so interrupted polls/downloads resume without re-submitting `POST /v1/matches/demo/query`, plus optional `submission_pacing_callback` invoked only before new POST submissions.
   - Updated `PilotCollector` to persist `cache_refs`, `semantics_status`, `gold_is_verified_unspent`, and `patch_catalog_match` via shared `_execute_match_query_and_reconstruct()`.
   - Added `CacheOnlyReconstructor` (`offline_cache_only=True`, `bytes_charged=0`): resolves raw `.ndjson.zst` blobs from `cache_refs` OR scanning `live-v2/cache/hist_sql_*.meta.json` by `(match_id, role)`, reconstructs via the shared causal adapter + semantics contract + `duration_s` filter, and reports feature non-null rates, variation (`distinct_values`, `min`, `max`, `pstdev`), all-12-player coverage, and disconnected (`controller_stale`) counts.
   - Added `HourlySubmissionScheduler`, `validate_pilot_review_receipt()`, and `CohortCollector` (resumable under `live-v2/cohort-500/matches`, gated by explicit `--pilot-review-receipt`, reuses pilot caches cleanly, 1 unified job/match, durable `<= 200 submissions/hour` pacing + real `Retry-After`, natural chronological Ranked+Normal+TeamWin window without short-game over-sampling or `>20m` filter, winner-independent `excluded_reasons`, honest `version_info` catalog matching without fabricating `6861`, per-match + hourly-wait checkpoint flushes).

4. `deadlock_live/v2/live_probe.py`
   - Enabled concurrent `ThreadPoolExecutor` streaming for `clock` + `controller` + `pawn` (bounded strictly `<= 16` streams; never issues 118-table GET UNION ALL which triggers HTTP 431).
   - Fixed clock/controller duration asymmetry so `clock` runs for the full `max_seconds_per_stream` concurrently with `controller` and `pawn` rather than stopping early sequentially.
   - Default `max_events_per_stream=None` maps cleanly to `DEFAULT_UNBOUNDED_LIVE_EVENTS=250_000` inside `BoundedHttpClient.stream_sse()` so `--max-seconds 95` probes actually span `> 90s` instead of stopping at ~6,000 events.
   - Records `started_at_utc`, `completed_at_utc`, `stream_tick_overlap`, `item_transitions`, `death_transitions`, and `retained_lifecycle_rows_sanitized`, failing closed if `clock` is missing or streams produce zero overlapping causal frames.

5. `deadlock_live/v2/cli.py`
   - Added CLI commands: `build-semantics-draft`, `publish-semantics`, `reconstruct-cache`, and `collect-cohort` (gated behind `--pilot-review-receipt`).
   - Updated `probe-live` (`--max-seconds` default `95.0`, `--max-events` default `0`, `--max-bytes` default `8_000_000`, `--sequential` opt-out, `--max-concurrent` clamped `1..16` passed into `BoundedHttpClient(max_concurrent=...)`).
   - Note on `budget.py` interface: `BoundedHttpClient` concurrency is controlled solely at initialization (`max_concurrent`), and `budget.py` was left untouched; only `cli.py`'s `probe-live` path raises `max_concurrent` from `1` up to `min(16, args.max_concurrent)`.

6. `live-v2/audit/semantics_status_draft.json`
   - Generated draft semantics manifest (`schema_version="live-v2-semantics-1"`, `status="draft_pending_gold_and_pilot_review"`, `ready_for_training=false`) with verified SHA-256 hashes of `live-v2/catalog/items.json`, `live-v2/audit/item_catalog.json`, `coordinator-replay-semantics-proof.json`, `coordinator-paused-timing-proof.json`, `coordinator-item-entity-ownership-proof.json`, `coordinator-live-item-union-probe.json`, and `live_probe_139677582_...json`.
   - `live-v2/audit/verified_semantics.json` was intentionally NOT created yet because `m_iGold` verification and pilot-20 review are pending.

7. `tests/test_v2_data.py`
   - Added `StageGVerifiedSemanticsAndCohortTests` covering paused-adjusted alignment + active-pause dead fail-closed + duplicate `observed_seconds` coalescing + `duration_s` window filter, DC controller freeze + same-slot item swap, semantics draft/publish guard rejection & acceptance, offline `CacheOnlyReconstructor` without SQL hash match, `CohortCollector` pilot-receipt gate + durable pending-job resume without resubmit + `HourlySubmissionScheduler` pacing, and concurrent `probe-live` overlap + missing-clock fail-closed behavior.

## 2. Integrity & Safety Verification (Observed in Agy Environment)

- Python execution is disabled in this sandbox (`Access is denied` on Python interpreter), so `unittest` execution must be run from Codex/unsandboxed terminal using the commands below.
- Verified via PowerShell `[System.Security.Cryptography.SHA256]` against `live-v2/protected-hashes.json`:
  - All 12 workspace entries (`models/*`, `model/*`, `examples/research-match.json`) returned `OK`.
  - The 4 `D:\SCHOOL DOCs\ICT 324\...` entries were skipped in sandbox check (outside workspace boundary).
- Confirmed `live-v2/pilot-20/matches/` currently has `20` match JSON files untouched, and no 500-match run or training run was started.

## 3. Exact Codex Commands to Run Next

```powershell
# 1. Run full v2 unit & training regression suites (zero network)
python -m unittest tests/test_v2_data.py tests/test_v2_training.py -v

# 2. Refresh/verify draft semantics manifest from real disk files (zero network)
python -m deadlock_live.v2 build-semantics-draft

# 3. Cache-only offline reconstruction & evaluation of the collected Pilot-20 matches (zero network, 0 bytes)
python -m deadlock_live.v2 reconstruct-cache --semantics-manifest live-v2/audit/semantics_status_draft.json --output live-v2/audit/pilot20_cache_reconstruction_report.json

# 4. Bounded game-event probe on 1 match to verify m_iGold vs purchases/sales
python -m deadlock_live.v2 probe-events --match-id 139660720 --tables ItemPurchaseNotificationEvent,ItemAcquiredEvent --output live-v2/audit/gold_events_probe_139660720.json

# 5. Live >=90s concurrent transition probe (only when an active match is live; <=16 streams, no spectate)
python -m deadlock_live.v2 probe-live --discover-published --max-seconds 95 --max-events 0 --max-bytes 8000000

# 6. Only AFTER gold proof JSON & reviewed pilot20 receipt JSON exist on disk:
# python -m deadlock_live.v2 publish-semantics --gold-proof live-v2/audit/gold_proof.json --pilot-review-receipt live-v2/audit/pilot20_review_receipt.json
# python -m deadlock_live.v2 collect-cohort --pilot-review-receipt live-v2/audit/pilot20_review_receipt.json --semantics-manifest live-v2/audit/verified_semantics.json --target-matches 500 --dry-run
```
