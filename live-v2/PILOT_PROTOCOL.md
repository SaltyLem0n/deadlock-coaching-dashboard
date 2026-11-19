# Live v2 Data Acquisition & Pilot Protocol (Stage A Draft)

## 1. Objective & Phasing

1. **Capability Audit (`capability-audit`)**: Capture live `https://api.deadlock-api.com/openapi.json`, `/v1/matches/demo/schema`, and optional official assets item catalog under `live-v2/audit/`. Verify actual documented wire shapes before sending historical SQL jobs.
2. **Single-Match Empirical Probe (`probe-match`)**: Extract narrow projections for one completed ranked match (`CCitadelGameRulesProxy`, `CCitadelPlayerController`, `CCitadelPlayerPawn`), verify row counts, byte cost, DataFusion SQL compatibility (`asof` vs `full`), null/type coverage, binary array packing, controller-to-hero-pawn linkage during deaths/observer swaps, and death/respawn timestamp clock basis.
3. **Live Broadcast Probe (`probe-live`)**: Safely inspect one currently active already-published broadcast from `GET /v1/matches/live/urls` (zero calls to `/v1/matches/{id}/live/url`), narrow projections only (no `JOIN`, `GROUP BY`, `ORDER BY`, or tick-modulo `WHERE`), bounded by duration, row count, and bytes. Ended streams (such as the local app's historical cached match `139649815`) and HTTP 200 on `/v1/matches/demo/schema` are never treated as live feature proof.
4. **20-Match Completed Ranked Pilot (`collect-pilot`)**: Acquire 20 completed standard ranked matches sequentially (`concurrency=1`) under a default 500 MB pilot ceiling (within the global 20,000,000,000-byte hard cap), including short games (`duration_s <= 1200`). Review pilot cost, field coverage, and semantics before expanding to the 500-match target cohort.
5. **Eventual 500-Match Target Cohort (Future Stage — Do Not Run Yet)**: At least 500 unique completed ranked matches, including short games, sampled approximately every 5 observed seconds while ongoing (`0 <= observed_seconds < duration_s`), partitioned wholly by `match_id` in chronological `(start_time_utc, match_id)` order: **60% fit / 10% tune / 10% calibrate / 20% final test**.

## 2. Budget & Byte Accounting Rules

- **Hard Global Cap**: `20,000,000,000` bytes (exact decimal 20 GB) across all `live-v2` downloads, enforced in [`budget.py`](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/budget.py) via `live-v2/budget/ledger.json` and append-only `live-v2/budget/ledger-events.jsonl`.
- **Accounting Basis (`decoded_payload_bytes_conservative`)**: Counts decoded HTTP response payload bytes yielded by streaming `requests` reads. For `gzip`/`deflate`-compressed transfers, decoded payload bytes are greater than or equal to compressed wire bytes, making this accounting strictly conservative against the cap. Both `content_length_header` (when supplied) and `on_disk_bytes` (cached artifact sizes) are tracked separately.
- **What Counts**:
  - Successful response payloads (`schema_audit`, `catalog`, `metadata`, `historical_job`, `live_probe`): charged exact decoded bytes.
  - Failed HTTP 4xx/5xx and retried 429/5xx error response bodies (bounded): charged exact bytes read.
  - Mid-stream network errors and cap/oversize aborts: charged exact partial bytes received before socket close; never cached.
  - Cache hits (`live-v2/cache/`): **0 bytes** charged (`cache_hits` incremented).
- **Pre-cap Enforcement**: Requests abort pre-flight if remaining budget is exhausted, abort pre-read if `Content-Length` exceeds remaining budget or `max_response_bytes`, and abort mid-stream immediately if chunk accumulation would cross either ceiling.

## 3. Existing Caches & Short-Game Requirement

- Existing frozen artifacts under `models/`, `model/`, `data/`, `examples/`, and `D:\SCHOOL DOCs\ICT 324\Deadlock Project` are strictly **read-only**.
- Example raw archive `D:\SCHOOL DOCs\ICT 324\Deadlock Project\data-study\raw\expansion_20261115T06_25.json` contains 25 matches with sparse `player.stats` checkpoints (`180s, 360s, 540s, ...`) and lacks 5-second death/respawn/inventory timelines. Its match IDs (or read-only `data/ranked-500/` match IDs) may optionally be passed via `--seed-match-ids-file` to check whether hosted replays remain available, without editing any original file.
- **No >20-minute survival bias**: Both discovery (`MatchMetadataClient`) and eligibility (`check_ranked_completed_eligibility`) accept any valid completed standard ranked match with `duration_s > 0`, explicitly preserving short games.

## 4. Causal & Non-Fabrication Invariants

- All 12 players (6 `team_a` / live `2` / `Team0` / `Hidden King`, 6 `team_b` / live `3` / `Team1` / `The Archmother`) are preserved in every committed snapshot; dead players and observer-pawn swaps must never drop a player from the roster.
- Only observations at or before `tick` enter a snapshot. Post-game frames (`elapsed_seconds >= duration_s`) and final totals are excluded. Completed outcome labels (`team_a_win`) come from verified match metadata and never enter feature columns.
- Unknown or unverified telemetry (`alive`, `respawn_remaining_s`, `unspent_souls`, `owned_item_ids`, `owned_item_value`, numbered item slots) stays `None` / `unavailable` / `raw_unverified` — never zero-filled or synthesized as alive or empty inventory.
