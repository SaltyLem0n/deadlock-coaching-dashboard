# Revised Plan — Live Objective Integration & Shrine-Free Live-Parity Model (Post-Codex Review)

**Author:** Antigravity (AGY, Gemini 4 Neon)  
**Revised:** 20 November 2026 (incorporating all 6 Codex architectural/methodology review points + Codex scope/mapping decisions)  
**Status:** Approved Phase A scope — ready to execute Phase A1 upon user go-ahead.

---

## 1. Motivation & Accurate Empirical Baseline

The availability-amended final evaluation of `browser-bulk-v1-balanced8000` (1,200 fresh games / 8 UTC dates) established that **defensive objective losses drive almost the entire predictive gain over soul lead**:
- `+Objectives` minus `Base`: **`-0.003237`** overall (`[-0.004664, -0.001926]`), **`-0.013382`** at `30+m` (`[-0.017591, -0.009587]`), confirmed in both fixed LR and fixed HGB.
- The current local dashboard (`live-v2-20261119-ranked500`) streams only 3 tables (`clock`, `controller`, `pawn`) and has **no live objective state**.
- **Corrected live probe baseline (`experiments/late-game-death-objectives/ldo-v1/audits/live_objective_capability.json`, match `140094168`, 40,630 bytes / 250 events):**
  - The 5-table `UNION ALL` query included `CNPC_TrooperBoss`, `CNPC_Boss_Tier2`, `CNPC_BarrackBoss`, `CNPC_Boss_Tier3`, and `CNPC_Boss_Tier3Core`.
  - **Actual rows observed in that probe contained ONLY `CNPC_BarrackBoss` (`barrack:create`), `CNPC_Boss_Tier2` (`t2:create`/`update`), and `CNPC_Boss_Tier3` (`t3:create`/`update`).**
  - **`CNPC_TrooperBoss` (Guardians) and `CNPC_Boss_Tier3Core` (Patron Core) had 0 rows in that probe, so their live lifecycle behavior was NOT demonstrated.**
  - **Shrines (`TitanShieldGenerator1/2`) are NOT exposed** by those 5 entity tables, and `BossKilledEvent`/`ObjectiveMaskEvent` emitted 0 initial rows on mid-game SSE join.

---

## 2. Hard Preservation Boundaries (Non-Negotiable)

- **Zero edits to any frozen files:**
  - All 14 frozen `bulk` / `v2` source & dependency files (`deadlock_live/bulk/features.py`, `importer.py`, `protocol.py`, `training.py`, `exclusions.py`, `evaluation.py`, `selection.py`, `strata.py`, `timing.py`, `deadlock_live/shared.py`, `deadlock_live/v2/model.py`, `deadlock_live/v2/training.py`, `requirements.txt`, `requirements-bulk.txt`) plus `deadlock_live/v2/historical.py` and `decoding.py`.
  - Original 600 ICT 324 predictions, 22 protected artifacts, 284 ICT 324 static website files, and `live-v2/active-model.json` remain untouched until an explicit post-evaluation promotion decision.
- **No silent model activation or public hosting.** Local dashboard only.
- **Concrete budget enforcement:** Every new probe and the new `objectives` dashboard stream (including retries and partial/error bodies) must use durable pre-request reservations and exact byte settlement against `deadlock_live.v2.budget.BudgetLedger` (`live-v2/budget/ledger.json`), with a per-session byte allowance and enforced stop when exhausted — never relying on the unbudgeted default `api.stream()` path.

---

## 3. Staged Architecture (Two Decoupled Phases)

### Phase A — Live Objective Tracker & Coaching Integration (4th SSE Stream)

#### A1. Empirical Lifecycle & Completeness Audit (Gate before UI/runtime code)
Before reporting any structure type as "destroyed" or "complete", run bounded probes (through `BudgetLedger` / `BoundedHttpClient`) across both completed demos (`/v1/matches/demo/query`) and active live broadcasts (`/v1/matches/demo/live/query`) to verify:
1. **All 5 entity types' actual lifecycles:** Specifically capture and verify `CNPC_TrooperBoss` (early-game live/demo Guardians) and `CNPC_Boss_Tier3Core` (late-game Patron Core), in addition to `CNPC_Boss_Tier2`, `CNPC_BarrackBoss`, and `CNPC_Boss_Tier3`. Confirm exact death/removal signals (`delta_type == 'delete'` vs `m_lifeState != 0` vs `m_iHealth == 0`) and whether `entity_index` can be reused across entities or generations.
2. **Inventory completeness proof (no naive subtraction):** Confirm whether a mid-game SSE join reliably emits every standing structure across all 5 tables or can miss/truncate entities. **Rule:** A `create` burst or quiet interval does **NOT** establish a complete map inventory. Until completeness is empirically demonstrated, the tracker and UI must display **"observed standing structures"** and keep **losses = `unknown` (`None`)** — **never** computing `destroyed = expected_total - observed_entities`.
3. **Lane ID mapping & BarrackBoss grouping:** Verify the exact `m_iLane` mapping (`{1, 4, 6}` observed in live `CNPC_Boss_Tier2` vs `Lane1/3/4` in metadata) and verify whether `CNPC_BarrackBoss` (`2` statues/lane) corresponds to metadata `BarrackBossLane{L}` when both statues in that lane are removed.
4. **Shrine disclosure:** Explicitly mark `shrines_available: false`; never fabricate Shrine state or infer Patron vulnerability while Shrine state is unknown.

#### A2. New Isolated Module: `deadlock_live/objectives_live.py`
- `build_live_objective_query(schema_payload) -> str | None`: Narrow 5-table `UNION ALL` projection (`kind`, `tick`, `entity_index`, `delta_type`, `"m_iTeamNum"`, `"m_iHealth"`, `"m_iMaxHealth"`, `"m_lifeState"`, `"m_iLane"`, with `CAST(NULL AS INT)` for `CNPC_Boss_Tier3Core`), fail-closed (`None`) if any required table/column is missing.
- `LiveObjectiveTracker`:
  - **Generation & entity-index isolation:** Tracks a monotonically increasing `stream_generation` incremented on every `objectives` reconnect; tracks entities by `(stream_generation, kind, entity_index)` so reconnects never mix stale entities with new ones, and explicitly handles `entity_index` reuse on `create`/`delete` cycles within the same generation.
  - **Tick-indexed causal history (as-of alignment):** Retains tick-ordered state snapshots so coaching and evaluation can query `state_at_tick(target_tick)` — returning the latest objective state at `objective_tick <= target_tick` (and reporting `tick_lag` / `unavailable` if no objective state is aligned within a declared staleness bound, or if delayed/out-of-order events arrive).
  - **Honest standing vs loss reporting:**
    - Always reports `observed_standing` counts per team and entity type (`guardians`, `walkers`, `barrack_statues`, `patron_stage1`, `patron_core_present`) plus `shrines_available: False`.
    - Keeps `lost_counts = None` (`unknown`) unless inventory completeness is explicitly proven and enabled by a verified contract flag; **never** computes `expected_total - observed_standing` as a default.
    - Tracks `last_event_tick`, `last_received_at_utc`, `stream_generation`, `connected_quiet: bool` (distinguishing connected-but-quiet streams with no recent boss damage/deaths from disconnected/errored streams), and `availability: 'observed_standing_only' | 'verified_complete' | 'bootstrapping' | 'unavailable'`.
  - `reset_on_reconnect()`: Resets **only** objective tracker state (clears current generation entities, increments `stream_generation`, sets `availability = 'bootstrapping'`).

#### A3. Concrete Budget Enforcement for the New Stream
- The existing `deadlock_live/api.py` `stream()` path does **not** enforce `deadlock_live.v2.budget.BudgetLedger`.
- Add a dedicated budgeted stream wrapper (`BudgetedObjectiveStream` in `deadlock_live/objectives_live.py` or a dedicated helper calling `deadlock_live.v2.budget.BudgetLedger.reserve` / `settle`) used exclusively for the `objectives` stream:
  - Enforces a configurable per-session byte allowance (e.g., default `50_000_000` bytes / 50 MB) AND the global `20,000,000,000`-byte durable ledger cap.
  - Pre-reserves bounded chunks before connecting/retrying, settles exact decoded bytes read on every chunk/close/error/retry, and **hard-stops the `objectives` stream** (setting `objectives.availability = 'budget_stopped'`) if its session allowance or the durable ledger cap is reached — without interrupting the existing 3 core streams.

#### A4. Strict Failure & Timestamp Isolation in `deadlock_live/runner.py`
Audit and isolate **every** event branch for `kind == 'objectives'` in `deadlock_live/runner.py` (lines 369–462):
1. **`_consume` exception handler (line 384–393):** Catch `kind == 'objectives'` errors independently: set `self.stream_status['objectives'] = 'error'`, mark `objective_tracker.mark_unavailable(reason)`, log to `errors.json`, and **return** without calling `self._error(...)` or changing global `self.status`.
2. **`event == 'connection'` (line 397–412):** Branch `if kind == 'objectives':` explicitly — call **only** `self.objective_tracker.reset_on_reconnect()` on `attempt > 0` and return. **Never** clear `self.state.players`, increment `self.state.generation`, or call `self.v2_tracker.reset_on_reconnect()`.
3. **`event == 'message'` (line 413–431):** Branch `if kind == 'objectives':` explicitly — apply **only** to `self.objective_tracker`, update `self.last_received['objectives']`, and return. **Never** overwrite `self.state.latest['received_at_utc']`, **never** refresh `self.last_received['players']`/`['clock']`, and **never** mark stale player predictions as fresh or flip `self.status = 'live'` on objective traffic alone.
4. **`event in ('transport_error', 'reconnecting', 'interrupted', 'error')` (line 434–451):** Isolate `kind == 'objectives'` — update **only** `self.stream_status['objectives']` and `objective_tracker.mark_unavailable(...)`; **never** set global `self.status = 'reconnecting'` or `'error'` or call `self._error(...)`.
5. **`event == 'end'` (line 452–461):** Isolate `kind == 'objectives'` — mark `self.stream_status['objectives'] = 'ended'` and `objective_tracker.mark_unavailable('stream_ended')`; **never** call `self.state.commit()`, `self.v2_tracker.flush()`, or trigger global `self.status = 'ended'` (check core streams `('players', 'clock', 'pawn')` for broadcast end).

#### A5. Tick-Aligned Coaching & Precise UI Wording
- **Common-tick alignment (`deadlock_live/coaching.py` + `runner.py`):**
  - Combine objective, player, and respawn states **only** at a common supported observation tick (`player_tick` from `v2_tracker.latest_snapshot()` / `state.latest`, querying `objective_tracker.state_at_tick(player_tick)`).
  - If objective state at `player_tick` is missing, bootstrapping, from a mismatched generation, or unaligned, suppress objective-dependent coaching cards cleanly.
- **Separated structural vs urgent advice:**
  - **Structural warning** (e.g., `"Base defenses weakened — observed BarrackBoss/Tier3 state changed; Shrine status unavailable live"`): shown strictly from observed structural state; **never** implies the Patron is vulnerable while Shrine state is unknown.
  - **Urgent defense advice** (e.g., combining weakened base defenses with long ally respawns and enemy threat): gated on **both** tick-aligned objective state **and** fresh, verified player/respawn availability (`alive_verified_count == 12`, not stale, not paused), and explicitly suppressed in counterexamples (e.g., all enemies dead).
  - No heuristic probability penalties subtracted from ML scores.
- **UI (`web/index.html`, `web/app.js`, `web/styles.css`):**
  - Compact **Live Objectives (Observed Standing)** panel preserving the brown Deadlock theme and 390px mobile layout.
  - Labels standing counts honestly as **"Observed standing"** (not inferred losses unless completeness is verified), uses **"Base defenses weakened"** wording, and displays explicit `"Shrines: unavailable live"` and objective-stream status/budget badges separate from core player freshness.

#### A6. Phase A Verification Gate
- **Unit tests (`tests/test_live_objectives.py`):**
  - `create`/`update`/`delete` transitions across all 5 entity kinds, `entity_index` reuse within a generation, reconnect generation bumps, delayed/out-of-order ticks, quiet-but-connected streams vs errored/disconnected streams.
  - Strict bootstrap gate: `create` burst or quiet interval leaves `lost_counts = None` (`unknown`) unless completeness is explicitly proven.
  - Runner isolation tests: `objectives` reconnect (`attempt > 0`), `transport_error`, `error`, `end`, and `message` events leave `state.players`, `state.generation`, `v2_tracker`, `state.latest['received_at_utc']`, and stale-prediction gating **completely untouched**.
  - Tick alignment tests: coaching combines player/respawn/objective state only at a common supported tick; structural warnings remain separate from urgent defense advice; urgent advice suppressed when player availability is stale/unverified or all enemies are dead.
  - Budget enforcement tests: `BudgetedObjectiveStream` pre-reserves, settles exact bytes on success/retry/error, and hard-stops at its session allowance or durable ledger cap without disrupting core streams.
- **Live broadcast validation receipt (`live-v2/audit/live-objectives-4stream-validation.json`):** Actual current-broadcast 4-stream capture verifying concurrent operation, tick alignment, and settled ledger bytes.
- **Full regression:** All existing `237+` tests + `verify-models` (`600/600`) + `verify_shared_migration.py` pass unchanged.

---

### Phase B — Shrine-Free Live-Parity 5-Second Model Candidate (Gated Follow-Up)

Proceed to Phase B **only** after Phase A1–A6 prove exact live-vs-historical parity and completeness for the **features actually selected** (excluding unverifiable fields such as Shrines and Patron Core/phase):
1. **Feature contract (`live-v3-objectives`, strictly Shrine-free):** Only features proven complete and tick-aligned in Phase A (`elapsed_seconds`, `economy_kda_core`, verified `death_respawn`, and proven live-verifiable non-Shrine objective features; **0 Shrine features**, **0 unverified inventory features**). Verified for `0.0` historical-vs-live parity.
2. **Dataset & leakage discipline:** Reuse existing 1,018 cached 5s histories strictly for development; freeze protocol/candidate/calibration first; collect a brand-new post-freeze untouched final holdout (`>= 250` completed ranked matches, `0` overlap with prior IDs) and evaluate once.
3. **Promotion gate:** Propose updating `live-v2/active-model.json` only if the frozen candidate beats `soul_lead_logistic` on the untouched final holdout in paired 95% CI AND passes live 4-stream parity/reconnect verification.

---

## 4. Locked Decisions from Codex Review

| Topic | Locked Decision |
|---|---|
| **Scope** | **Phase A only.** Review Phase A's actual capture evidence before authorizing Phase B. |
| **Lane mapping (`m_iLane`)** | Start with **verified aggregate observations** per team/structure type. Enable per-lane indicators only after empirical `m_iLane` → metadata lane mapping checks pass. |
| **Two statues per lane (`CNPC_BarrackBoss`)** | Treat *"both statues down means lane breached"* as a **hypothesis to verify** against replay and metadata during Phase A1 — do not hardcode it as proven truth beforehand. |
| **Per-session objective-stream budget** | Default `50 MB` (`50,000,000` bytes) bounded allowance enforced via `BudgetLedger` reservations/settlement, hard-stopping only the `objectives` stream at its limit. |
