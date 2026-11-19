# Live v2 Stage E — Shared Live/Historical Semantics & Pilot-Readiness Receipt

> **Execution Environment & Integrity Receipt (18 November 2026):**
> - **Sandbox constraint:** Python execution inside Agy's sandbox is denied; no Python tests or network probes were run by Agy in this turn (no permission bypass, global approvals, or subagents used). All code edits and cached-data inspections were performed with file tools and read-only PowerShell.
> - **Cached evidence inspected directly:** `live-v2/COORDINATOR_PROBE_FEEDBACK.md`, `live-v2/audit/coordinator-replay-semantics-proof.json`, `live-v2/audit/match_probe_139660720.json`, `live-v2/audit/coordinator-cached-replay-rows.json`, `live-v2/audit/coordinator-ranked-ready-metadata-full.json`, `live-v2/audit/coordinator-schema.json`, `live-v2/audit/coordinator-ranked-replay-candidates.json`, `live-v2/audit/coordinator-lake-tables.json`, `live-v2/audit/coordinator-lake-match_player_latest-schema.json`, `live-v2/audit/coordinator-lake-match_salts-schema.json`, `live-v2/audit/live_probe_139677582_2026-11-18T151446408690+0000.json`, `live-v2/catalog/items.json`.
> - **Protected artifacts & ownership preserved:** All 16 accessible hashes in `live-v2/protected-hashes.json` verified intact via SHA-256; `deadlock_live/v2/{training,model}.py`, `tests/test_v2_training.py`, `deadlock_live/core_items.py`, old core/web, frozen ICT 324, and `live-v2/budget/ledger.json` (`44,171,444` bytes, `0` active reservations, `116` events) were left untouched.

---

## 1. Empirical Findings Verified from Cached Replay & Live Data

1. **Clock Origin Bug Confirmed & Fixed (`match_relative` vs `server_absolute`)**:
   - In hosted historical SQL (`139660720`), `tick` is normalized so `tick=0` is at `game_start_time` (`74.8125s`): Hero 81's first death at raw `tick=8790` (`8790/64 = 137.34375s`) matches metadata `game_time_s=137`, while `pawn_death_time=212.10938` and `pawn_respawn_time=220.10938` equal `game_start_time + elapsed`. The previous `_clock_context()` subtracted `game_start_time` a second time (`62.53s` wrong, dropping the first ~75s).
   - In live SSE (`139677582`), `tick` is `server_absolute` (`tick=71136` -> `1111.50s`, `game_start_time=55.765625`, `pawn_death_time=1110.1719`, `pawn_respawn_time=1143.3187`).
   - `clock_tick` / `clock_seconds` stayed stale (`2867 / -30.0`) until `tick=77714` (`clock_tick=82500`, `clock_seconds=1214.25`), so row timestamps must never extrapolate from `clock_tick`.
   - `m_pGameRules__m_eGameState` (`game_state`) transitions causally: `6` (pre-game, `tick=1`), `7` (in-progress, `tick=2..77713` and active live `139677582`), `8` (post-game, `tick=77714`, `1214.28s`), `11` (`0b`, ended/shutdown `tick=78355..79392`). Ended frames are now excluded causally via `game_state`, not future `duration_s`.

2. **Death/Respawn Alignment & 3-Tick Controller Lag / Disconnect Freeze**:
   - Across `3,486` matched controller/pawn rows in `139660720`, while `connected_state == 0` (`"0000000000000000"`), `controller_alive_raw` (`m_bAlive`) agreed with `pawn_life_state` (`0=alive, 2=dead`) on `3,325/3,364` rows; all `39` disagreements (`19` death, `20` respawn) were `3-4` tick controller lag at transitions.
   - When Hero 60 disconnected (`connected_state=8` `"0800000000000000"` at `tick=50879`, `794.98s`), `CCitadelPlayerController.m_PlayerDataGlobal` (`souls=7632`, `gold=2032`, `m_bAlive=False`, `controller_respawn_time=874.21094`, `m_vecUpgrades`) froze completely for the rest of the match (`122` stale dead controller rows), whereas `CCitadelPlayerPawn` (`entity_index=94`) respawned at `tick=51167` (`life=0, hp=1382, pawn_respawn_time=0.0`) and continued updating (`abil_cnt` `24 -> 25 -> 26`, `hp=1513`).

3. **Inventory (`m_vecUpgrades` vs `m_vecAbilityUpgradeState`) & `m_iGold` Findings**:
   - `m_vecAbilityUpgradeState` holds hero abilities and must not drive shop inventory.
   - `m_PlayerDataGlobal__m_vecUpgrades` matched metadata shop item ownership on **`2,895 / 2,895` (100%)** of stable rows across all 11 connected heroes (`connected_state == 0`). All `89` mismatches in `coordinator-replay-semantics-proof.json` occurred exclusively on Hero 60 **after** `connected_state=8` froze `m_PlayerDataGlobal` at `794.98s`.
   - Same-count upgrades (e.g., Hero 60 `t=40639` swapping 4 -> 4 items) were missed by `ARRAY_LENGTH` transition detection; `schema.py` now supports `CAST("col" AS VARCHAR)` (`list_transition_mode="cast_varchar"`).
   - `m_iGold` deltas matched `delta(souls - m_iGold) == delta(catalog_cost)` on `112 / 128` inventory changes in `139660720`; the remaining `16` were Hero 79's `Golden Goose Egg` (`2462046703`) passive accumulation (`+2..+7` souls) and Hero 25's sale refund (`-1628` vs `-800`). Direct purchase/sale event verification remains pending probe.

---

## 2. Files Implemented / Updated

- **Created [semantics.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/semantics.py)**:
  - Explicit `SourceTimeOriginSpec` (`HISTORICAL_TIME_ORIGIN = "match_relative"`, `LIVE_TIME_ORIGIN = "server_absolute"`), `build_clock_context()`, `is_causal_in_progress_clock()`.
  - Fail-closed `build_unpaused_life_semantics_spec()` (`require_unpaused=True`), `build_connected_upgrades_spec()` (`require_connected=True`), and `CausalFeatureAdapter` producing normalized players (`alive`, `respawn_remaining_s`, `connected_state`, `controller_stale`, `inventory: {available, availability, owned_item_ids, ...}`, `unspent_souls`) plus all 80 allowlisted features + diagnostics matching `model.py` and `core_items.py`.
  - `verify_cached_replay_semantics()` and `build_semantics_status_report()`.
- **Updated [decoding.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/decoding.py)**:
  - Added `TIME_ORIGIN_MATCH_RELATIVE`, `TIME_ORIGIN_SERVER_ABSOLUTE`, `decode_game_state()`, `decode_connected_state()`, `ItemCatalog.from_catalog_file()`, `ControllerUpgradesSpec`, `decode_controller_upgrades_inventory()` (connection-guarded), `PlayerInventoryState.available` property in `to_dict()`, `ClockContext` origin-aware properties + `game_state`, `TimingSemanticsSpec.require_unpaused` / `allow_controller_alive_fallback`, and `LifeStateDecoder` pawn-first respawn preference to eliminate false conflicts on 3-tick controller lag and disconnected controller freezes.
- **Updated [schema.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/schema.py)**:
  - Added `"connected_state"` to `CONTROLLER_SCALAR_TRANSITION_ALIASES`.
  - Added `list_transition_mode="cast_varchar"` (full serialized list `CAST(... AS VARCHAR)` `LAG` comparison catching same-length swaps) alongside `"array_length"` fallback.
  - Added `discover_item_entity_tables()`, `build_item_entities_union_sql()`, and `build_game_event_sql()` for `ItemPurchaseNotificationEvent` / `ItemAcquiredEvent` / item-entity probes.
- **Updated [historical.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/historical.py)**:
  - Integrated `semantics.py` into `CausalMatchReconstructor` (adding `time_origin`, incremental `apply_event()`/`flush()`, causal `game_state` filtering, `connected_state` staleness guard, and `CausalFeatureAdapter`).
  - Added `LakeDiscoveryClient` (`GET /v1/sql`, `match_player INNER JOIN match_salts`, `31s` spacing for `2 req/min`, `cooldown_scope="lake_sql"`, `<1200s` short-game stratum) and `load_ranked_candidates_file()`.
  - Wired `list_transition_mode`, `candidates_file`, `discover_lake`, `include_short`, and `min_short_matches` into `MatchProbeRunner` and `PilotCollector`.
- **Updated [live_probe.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/live_probe.py)**:
  - Added incremental `CausalMatchReconstructor(..., time_origin="server_absolute")` and `diagnose_death_transitions(..., time_origin="server_absolute")` over captured live SSE streams (`live_causal_parity`).
- **Updated [cli.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/cli.py)**:
  - Added `verify-cached-semantics`, `discover-ranked-candidates`, `probe-events`, and new flags on `probe-match` / `collect-pilot`.
- **Updated [test_v2_data.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/tests/test_v2_data.py)**:
  - Added `SemanticsTimeOriginAndLakeTests` covering historical vs live time-origin parity, causal `game_state` exclusion, controller 3-tick lag, disconnected freeze, pause fail-closed, same-length inventory swap, `model.assemble_causal_features()` + `core_items.evaluate_player_core_items()` integration, and `LakeDiscoveryClient` / event SQL builders.

---

## 3. Unresolved Gates (Must Remain Unblessed Until Codex Probes Verify)

1. **Paused replay verification:** `m_nTotalPausedTicks`, `m_nPauseStartTick` origin (match-relative vs server-absolute), and `m_flRespawnTime` shift on unpause have not been empirically observed on a paused match (`require_unpaused=True` remains enforced).
2. **Disconnected inventory & item-entity fallback:** Confirm whether `CCitadel_*Upgrade*` item entities (`m_nSubclassID`, `m_hOwnerEntity`, `m_eAbilitySlot`, `m_nUpgradeInfo`) or `ItemPurchaseNotificationEvent` / `ItemAcquiredEvent` reconstruct Hero 60's purchases after `connected_state=8` (`794.98s+`) and verify `UNION ALL` SQL size / latency.
3. **`m_iGold` purchase/sale/refund & patch cost check:** Verify `m_iGold` deltas against `ItemPurchaseNotificationEvent` / `ItemAcquiredEvent` (including `Golden Goose Egg`, sales, upgrades, and patch client version vs `6861`) before setting `gold_is_verified_unspent=True`.
4. **Unified 1-job SQL (`CAST(... AS VARCHAR)` + `UNION ALL`) & live transition proof:** Confirm DataFusion accepts `CAST(List<Binary> AS VARCHAR)` on `139660720` with exact frame/clock parity vs `separate`, and run a `>=90s` live SSE probe capturing live death+respawn and item purchase/sale/upgrade transitions.
5. **20-match pilot review (including `<20m` short games):** Collect and review pilot20 before expanding to 500 matches or training any model.

---

## 4. Exact Codex Verification & Probe Commands (Run in Order)

Run from `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.

### Step 1 — Compile Check, Offline Unit Tests & Cached Semantics Verification (0 Network Bytes)

```powershell
.\.venv\Scripts\python.exe -m py_compile deadlock_live\v2\budget.py deadlock_live\v2\decoding.py deadlock_live\v2\schema.py deadlock_live\v2\semantics.py deadlock_live\v2\historical.py deadlock_live\v2\live_probe.py deadlock_live\v2\cli.py tests\test_v2_data.py
.\.venv\Scripts\python.exe -m unittest tests.test_v2_data tests.test_v2_training tests.test_core_items tests.test_pipeline -v
.\.venv\Scripts\python.exe -m deadlock_live.v2 verify-cached-semantics --output live-v2\audit\cached-semantics-verification.json
.\.venv\Scripts\python.exe -m deadlock_live.v2 budget-status
```

### Step 2 — Reconstruct `139660720` (`separate` from DiskCache at ~0 Bytes) + Test Unified `UNION ALL` (`CAST AS VARCHAR`) Parity

```powershell
# Reuses cached separate SQL results for 139660720 to verify new clock/game_state reconstruction without redownload:
.\.venv\Scripts\python.exe -m deadlock_live.v2 probe-match --match-id 139660720 --query-mode separate --strategy asof --list-transition-mode array_length

# Tests unified 1-job UNION ALL + CAST(... AS VARCHAR) same-length transition detection on 139660720:
.\.venv\Scripts\python.exe -m deadlock_live.v2 probe-match --match-id 139660720 --query-mode unified --bucket-ticks 320 --list-transition-mode cast_varchar
```

*(If DataFusion rejects `CAST(List<Binary> AS VARCHAR)` with HTTP 400 `SchemaContractError`, capture the exact error message and re-run with `--list-transition-mode array_length` or `--strategy full` for controller.)*

### Step 3 — Purchase/Acquired Game Events & Bounded Item-Entity Probe on `139660720`

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 probe-events --match-id 139660720 --tables ItemPurchaseNotificationEvent,ItemAcquiredEvent --item-entities-limit 20 --output live-v2\audit\events_probe_139660720.json
```

### Step 4 — Discover Short (`<20m`) + Ranked Candidates via `/v1/sql` (`2 req/min, 20/hr` Rate-Limited) & Locate a Paused Replay

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 discover-ranked-candidates --limit 50 --include-short --short-limit 20 --output live-v2\audit\lake-ranked-candidates.json
```

If none of the first few probed matches contain a pause (`paused_rows_count == 0`), inspect candidates from `lake-ranked-candidates.json` (or run a bounded `probe-match` on candidates where `clock` shows `total_paused_ticks > 0`) to verify pause behavior against official `death_details.game_time_s` and `stats` anchors before enabling `pause_verified=True`.

### Step 5 — Bounded Live SSE Transition Probe (`>=90s`, Zero Spectate Calls)

```powershell
.\.venv\Scripts\python.exe -m deadlock_live.v2 probe-live --discover-published --max-seconds 95 --max-events 6000 --max-bytes 4000000
```

Verify `live_causal_parity.sample_count > 0`, `all_samples_have_12_players == true`, non-empty death/respawn/upgrade transitions, and reasonable `observed_seconds`.

### Step 6 — Pilot-20 Dry-Run & 20-Match Collection (Only After Steps 1–5 Pass Review; No 500-Match Expansion or Training Yet)

```powershell
# Dry-run reusing lake-ranked-candidates.json (including <20m short stratum):
.\.venv\Scripts\python.exe -m deadlock_live.v2 collect-pilot --candidates-file live-v2\audit\lake-ranked-candidates.json --target-matches 20 --candidate-limit 40 --query-mode unified --list-transition-mode cast_varchar --include-short --min-short-matches 2 --dry-run

# Execute 20-match pilot after dry-run passes:
.\.venv\Scripts\python.exe -m deadlock_live.v2 collect-pilot --candidates-file live-v2\audit\lake-ranked-candidates.json --target-matches 20 --candidate-limit 40 --query-mode unified --list-transition-mode cast_varchar --include-short --min-short-matches 2 --pilot-budget-bytes 500000000
.\.venv\Scripts\python.exe -m deadlock_live.v2 budget-status
```
