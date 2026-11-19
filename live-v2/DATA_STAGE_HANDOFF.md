# Live v2 Stage A (Repair Pass) — Data Infrastructure Handoff for Codex

> **Sandbox execution receipt (18 November 2026):**
> - Read-only PowerShell workspace inspection succeeded (`coordinator-openapi.json`, `coordinator-schema.json`, `coordinator-small-status.json`, `coordinator-small-rows.ndjson`, `coordinator-older-ranked-metadata.json`, `live_probe_139677582_2026-11-18T151446408690+0000.json`, and existing `live-v2/budget/ledger.json`, which progressed externally from `21,500,190` bytes / 26 events to `36,035,243` bytes / 74 events and was preserved untouched).
> - **Command failure (recorded honestly, no permission bypass attempted):** Running `.\.venv\Scripts\python.exe` or `python --version` inside the sandbox failed with `did not find executable at 'C:\Python314\python.exe': Access is denied` / `UnauthorizedAccessException`. Therefore, the updated unit tests and live CLI commands below have **not** been executed in this turn and must be executed by Codex.
> - **Existing ledger & caches preserved untouched:** `live-v2/budget/ledger.json` (`36,035,243` bytes, 74 events), `ledger-events.jsonl`, `live-v2/cache/`, and all coordinator files under `live-v2/audit/` were preserved without reset.

---

## 1. Corrections Implemented in This Bounded Stage

### A. Budget Durability, Cross-Process Safety & True `Retry-After` ([budget.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/budget.py))
- **`CrossProcessFileLock` (`live-v2/budget/ledger.lock`)**: Exclusive OS file locking (`msvcrt.locking` on Windows, `fcntl.flock` fallback on POSIX) around every ledger load, reservation, settlement, and cooldown update. Reloads disk state under lock so multiple processes cannot double-spend the 20,000,000,000-byte hard cap.
- **Durable Pre-Request Reservations & Crash Safety**: `BudgetLedger.reserve()` durably fsyncs `event_type="reserve"` to `ledger-events.jsonl` and `active_reservations` to `ledger.json` BEFORE sending any HTTP request or SSE stream. `settle()` refunds unused reserved bytes ONLY after fsyncing the actual charge. If a process is hard-killed mid-transfer, its reserved bytes stay conservatively counted in `active_reserved_bytes` and recover identically from `ledger-events.jsonl` even if `ledger.json` is deleted.
- **`OwnerLease` (`live-v2/budget/owner.lease`)**: Single-owner cross-process lease acquired during `PilotCollector.collect()` to serialize historical collection safely.
- **Backward Compatibility**: Existing `schema_version: 1` `ledger.json` (`21,500,190` bytes) and 26 legacy events load cleanly without resetting totals.
- **True `Retry-After` Preservation**: Removed the 300s clamp from `parse_retry_after()`. `BoundedHttpClient` preserves true `retry_at = now + delay` in `cooldowns.json` and `RateLimitError.retry_at`. If a 429 requests a delay exceeding `max_retry_sleep_seconds` (default 60s), the client persists the true `retry_at` and fails fast with `RateLimitError` instead of sleeping too short and retrying early.

### B. Actual `.ndjson.zst` + `result_url` Wire Compatibility ([historical.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/historical.py))
- Added bounded zstd decompression (`_safe_unzstd`) using Python 3.14 stdlib `compression.zstd.open` (with `zstandard` fallback) checking zstd magic bytes `\x28\xb5\x2f\xfd` and enforcing `max_decompressed_bytes` (default 100 MB) to guard against decompression bombs.
- `HistoricalQueryClient` handles actual `status: "done"`, `format: "ndjson"`, `estimated_wait_seconds`, and `result_url` (`https://demo-extracts.deadlock-api.com/<job_id>.ndjson.zst`), caches compressed artifacts under `live-v2/cache/` at 0 bytes on reuse, and records both `compressed_bytes` and `decompressed_bytes`. Never treats `status: "done"` without fetching/decoding `result_url` as success.

### C. Same-Host Assets Catalog & Real Schema Coverage ([schema.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/schema.py), [decoding.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/decoding.py))
- Fixed `DEFAULT_ASSETS_BASE` to default to **same host** (`https://api.deadlock-api.com`) instead of broken `assets.deadlock-api.com`.
- `OpenApiWireAdapter.resolve_assets_catalog_paths()` resolves `/v1/assets/items`, `/v1/assets/heroes`, `/v1/assets/client-versions`, and `/v2/patches` directly from the SAME captured `openapi.json`.
- `CapabilityAuditor` automatically reuses existing `live-v2/audit/coordinator-openapi.json` and `coordinator-schema.json` at 0 bytes (unless `--refresh` or `--no-reuse-coordinator-files`), fetches `/v1/assets/items` + `/v1/assets/heroes` + `/v1/assets/client-versions`, filters `Upgrade` vs `Ability`/`Weapon`/`disabled`, and writes reloadable `live-v2/audit/item_catalog.json` and `heroes_catalog.json`.
- Added newly confirmed schema candidate columns: `controller_alive_raw` (`m_PlayerDataGlobal__m_bAlive`), `controller_upgrades_raw` (`m_PlayerDataGlobal__m_vecUpgrades`), `pawn_default_controller_handle` (`m_hDefaultController`), `pawn_hero_id` (`m_nHeroID`), `pawn_consumed_component_ids` (`m_CCitadelAbilityComponent__m_vecConsumedComponents__m_unComponentID`).

### D. Semantic Guards, Intra-Bucket Transitions & 1-Job `UNION ALL` Optimization
- **`m_iGold` guarded (`controller_gold_raw`)**: Renamed projected alias from `unspent_souls` to `controller_gold_raw` and gated `CausalMatchReconstructor` with `gold_is_verified_unspent=False` by default. `unspent_souls` and `team_*_unspent_souls` remain `None` (`raw_unverified`) until purchase events prove `m_iGold` represents unspent currency.
- **Intra-bucket transition preservation & truthful timing**:
  - `build_historical_asof_sql` and `build_historical_unified_sql` keep `delta_type <> 'update'`, bucket-end `ROW_NUMBER() = 1`, AND intra-bucket state changes via `LAG(...) IS DISTINCT FROM` on scalar death/respawn/life/pawn-handle fields plus `ARRAY_LENGTH(...)` on upgrade lists.
  - `CausalMatchReconstructor` emits snapshots on `"initial"`, `"periodic_5s"`, and prompt `"transition"` events with truthful `observed_seconds`, `seconds_since_previous_sample`, `transition_reasons`, and per-snapshot `feature_coverage`.
- **Single-job `UNION ALL` historical SQL (`--query-mode unified`)**: `build_historical_unified_sql` combines `controller`, `pawn`, and `clock` projections into ONE hosted SQL job per match tagged by `_src` (no SQL join across time; client splits via `split_unified_rows`), cutting 500-match job quota from 1,500 (~7.5h at 200/hr) to 500 (~2.5h).

### E. Replay-Ready Completed Ranked Discovery & Failure Taxonomy
- Explicitly distinguishes `NoReplayAvailableError` (HTTP 404 "No demo / salts available") from `SchemaContractError` (HTTP 400 invalid SQL/column).
- Added `ReplayAvailabilityStore` (`live-v2/cache/replay-availability.json`) and `ReplayAvailabilityChecker` using cheap `GET /v1/matches/{match_id}/salts?disable_steam=true` (skips the 3 req/hr Steam fallback!), persisting both positives and negatives so unavailable IDs are never repeatedly flooded.
- `load_seed_match_ids(..., ranked_only=True)` strictly filters `match_mode == "Ranked"` whenever labeled (preventing contamination from the 832 Unranked matches in frozen ICT 324 CSVs).
- `sanitize_match_metadata` / `check_ranked_completed_eligibility` now handle pre-sanitized coordinator ranked files (`allow_pre_sanitized=True`) without accepting Unranked or uncompleted matches.

---

## 2. Exact Commands for Codex (Run in Order)

Run from `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.

### Step 1 — Compile Check, Unit Tests (28 Tests) & Existing Ledger Preservation Check (Offline, 0 Bytes)

```powershell
.\.venv\Scripts\python.exe -m py_compile deadlock_live\v2\budget.py deadlock_live\v2\decoding.py deadlock_live\v2\schema.py deadlock_live\v2\historical.py deadlock_live\v2\live_probe.py deadlock_live\v2\cli.py tests\test_v2_data.py
.\.venv\Scripts\python.exe -m unittest tests.test_v2_data -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m deadlock_live verify-models
.\.venv\Scripts\python.exe -m deadlock_live.v2 budget-status
```

Verify `budget-status` preserves the existing `total_downloaded_bytes` (`>= 36,035,243`) and reports `active_reserved_bytes == 0`.

### Step 2 — Corrected Capability Audit with Same-Host `/v1/assets/*` Catalog

Reuses existing `live-v2/audit/coordinator-openapi.json` and `coordinator-schema.json` at 0 bytes, and fetches same-host `/v1/assets/items`, `/v1/assets/heroes`, and `/v1/assets/client-versions`:

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 capability-audit --include-assets
```

Expected outputs:
- `live-v2/audit/openapi_summary.json` (now includes `/v1/assets/items`, `/v1/assets/heroes`, `/v1/assets/client-versions`, `/v1/matches/{match_id}/salts`)
- `live-v2/audit/demo_schema_report.json` & `live-v2/audit/CAPABILITY_AUDIT_RECEIPT.md`
- `live-v2/audit/item_catalog.json`, `live-v2/audit/heroes_catalog.json`, `live-v2/audit/item_catalog_summary.json`

### Step 3 — Bounded Completed Ranked Replay Availability Checks (No Flooding, Persists Negatives)

Check (a) original read-only research ranked IDs, (b) the 20 already-downloaded older ranked matches in `coordinator-older-ranked-metadata.json`, and (c) if still 0 available, a small targeted older ranked API window (e.g., 48 hours old, short games included):

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 check-ranked-replays --match-ids 119201386,119201388,119201398,119506629 --max-checks 4
.\.venv\Scripts\python.exe -m deadlock_live.v2 check-ranked-replays --seed-file live-v2\audit\coordinator-older-ranked-metadata.json --max-checks 10 --stop-after-available 3
```

If both return `available_count: 0`, try ONE bounded older window (48h+ old ranked normal matches, still including short games) and read-only `models\clean_matches.csv` (automatically filtered to the 168 Ranked matches only):

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 check-ranked-replays --seed-file models\clean_matches.csv --max-checks 10 --stop-after-available 3
.\.venv\Scripts\python.exe -m deadlock_live.v2 check-ranked-replays --discover-older-hours 48 --discover-limit 20 --max-checks 10 --stop-after-available 3
```

> **Honesty rule:** If all bounded ranked availability checks return 0 available replays, **STOP and report the exact blocker**. Do **NOT** substitute Unranked matches (like `137794175`) into ranked training without an explicit user decision.

### Step 4 — Single Completed Ranked Match Probe (Separate + 1-Job Unified `UNION ALL` Verification)

Once Step 3 yields at least one replay-ready completed **Ranked** match ID (`<RANKED_MATCH_ID>`):

```powershell
# 1. Verify separate as-of + transition queries end-to-end (.ndjson.zst decode + causal reconstruction)
.\.venv\Scripts\python.exe -m deadlock_live.v2 probe-match --match-id <RANKED_MATCH_ID> --query-mode separate --strategy asof

# 2. Verify 1-job UNION ALL optimization (for eventual 500-match quota efficiency)
.\.venv\Scripts\python.exe -m deadlock_live.v2 probe-match --match-id <RANKED_MATCH_ID> --query-mode unified --bucket-ticks 320
```

If DataFusion rejects `ARRAY_LENGTH` or `UNION ALL` `NULL` coercion with HTTP 400 (`SchemaContractError`), capture the exact 400 error body from stderr so we can adjust the SQL cast cleanly, and keep `--query-mode separate` working.

### Step 5 — Pilot Dry-Run & 20-Match Pilot (Only After Step 4 Receipt Passes Review)

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 collect-pilot --metadata-file live-v2\audit\coordinator-older-ranked-metadata.json --target-matches 20 --dry-run
```

Then (after verifying replay availability, byte cost per match, and `unified` vs `separate` mode from Step 4):

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 collect-pilot --target-matches 20 --candidate-limit 50 --query-mode unified --pilot-budget-bytes 500000000
.\.venv\Scripts\python.exe -m deadlock_live.v2 budget-status
```

Do **NOT** collect 500 matches or train a model until the 20-match pilot receipt is reviewed.

---

## 3. Updated Empirical Status & Remaining Gates

| Item | Status (18 Nov 2026) | Evidence / Blocker |
|---|---|---|
| Live SSE advancing stream & v2 non-null columns | **Verified** | `live_probe_139677582_...json`: `live_feature_proof: true`, 400 controller rows across 28 ticks, all candidate fields non-null; `m_hController` & `m_hHeroPawn` use 14-bit mask `0x3FFF`. |
| Live pawn death/respawn observation | **Partially observed** | Live match `139677582` pawn 80: `m_lifeState=2`, `m_iHealth=0`, `m_flDeathTime=1110.17` vs `tick/64=1111.50`, `m_flRespawnTime=1143.32` (server time). Pause behavior + `m_bAlive` still need completed-match death transition verification. |
| Hosted `.ndjson.zst` wire & Python 3.14 zstd decode | **Code fixed, pending Codex run** | `coordinator-small-status.json` confirmed `result_url` + `.ndjson.zst`; `historical.py` now decodes with bounded `compression.zstd`. |
| Same-host `/v1/assets/items`, `/v1/assets/heroes`, `/v1/assets/client-versions` | **Code fixed, pending Codex run** | Confirmed in `coordinator-openapi.json`; obsolete `assets.deadlock-api.com` default removed. |
| `m_PlayerDataGlobal__m_iGold` semantic meaning | **Guarded (`controller_gold_raw`)** | Live `139677582` showed `souls - m_iGold` matching clean 800-soul multiples, while initial row of `139655632` showed `22400 == 22400`; stays `unspent_souls=None` until purchase-event deltas verify. |
| Owned shop items (`m_vecUpgrades` vs `m_vecAbilityUpgradeState`) | **Guarded (`raw_unverified`)** | Live `139677582` showed `m_vecAbilityUpgradeState__m_ItemID` has 4–7 entries (hero abilities); `m_vecUpgrades` added to probe projections to check alongside `/v1/assets/items` catalog. |
| Completed Ranked replay availability | **Pending Step 3 bounded salts check** | Newest and 4h-old ranked IDs gave 404; bounded `check-ranked-replays` added with `disable_steam=true` and persistent negative cache. |
