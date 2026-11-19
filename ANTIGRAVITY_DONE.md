# ANTIGRAVITY_DONE — ICT 336 Deadlock Coaching Dashboard Repair & Theme Pass

> **Codex follow-up, 18 November 2026:** Independent verification is now complete: 50 tests, exact 3,000-row / 150,000-value / 600-prediction parity, unchanged protected artifacts, setup/startup checks, and desktop/mobile browser QA. The pending items below describe the original Antigravity handoff state. Fresh live broadcast connectivity remains unverified. See [the final review and previews](validation/INTEGRATION_REVIEW.md).

**Completed (code/tests/docs edits):** 18 November 2026 (UTC+07:00)  
**Project root:** `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`  
**Environment interpreter:** `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard\.venv\Scripts\python.exe` (dedicated local `.venv` already provisioned by Codex; no shell commands were run by Antigravity)

---

## 1. Changed Files

### Core Python Backend
- `deadlock_live/state.py`
  - Added bounded rolling 5-second snapshot buffer `MatchState.recent_snapshots` (`deque(maxlen=120)`, sampled at `>=5.0s` intervals from complete validated frames) and `MatchState.snapshot_before(current_seconds, lookback_seconds=180.0, max_tolerance_seconds=5.0)` rejecting future frames and out-of-window intervals.
  - Preserved all ICT 324 checkpoint capture, `feature_row`, `validate_players`, and `PRIOR_SECONDS` behavior unchanged.
- `deadlock_live/coaching.py`
  - Hardened `ComebackModel.score_12m`: requires valid, complete 12-player `9:00` and `12:00` snapshots observed at or within `1.0s` before each cutoff (never after) and from the same match; missing/invalid/stale/future history returns `status: "unavailable"`, `available: False`, explicit `reason`, and `deficit_change_3min: None` (never zero-filled).
  - Equal souls at `12:00` returns `status: "not_applicable"`, `available: False`, `comeback_probability: None`, `predicted_comeback: None`, `deficit_change_3min: None` (no invented 50%).
  - Preserves the same `12:00` trailing side when computing `previous_deficit_same_team` and `deficit_change_3min` from `9:00` → `12:00`, including lead reversals (`lead_reversed: True`).
  - Added `ComebackModel.verify()` and `ComebackModel.unavailable(...)` without touching frozen files in `model/`.
  - Removed `default_roles_for_team` soul-rank inference and silent `pick_role` fallback; all slots start unassigned (`[]`), cleared tags stay cleared, missing roles render visibly as `Unassigned`, and manual tags remain non-exclusive.
  - Added strict `180–185s` trend validation (`_validate_trend_pair`) inside `build_coaching_advice`, exposing actual observation bounds/interval (`trend_from_seconds`, `trend_to_seconds`, `trend_interval_seconds`, `trend_available`, `trend_unavailable_reason`) and returning `None` for sparse jumps or future observations.
  - Removed all labeling of cumulative K/D/A as "recent momentum".
  - Enforced **at most ONE primary recommendation** (`recover_economy` first when its numeric rule applies; else `trade_map_pressure` when its rule applies), kept `fight_with_advantage` strictly `CONDITIONAL CALL` (`recommended: False`), added structured `observed_evidence` vs `unobserved_conditions` plus top-level `observed_scope` / `unobserved_scope`, removed unsupported `"wards"` / `"Vision Cover"` advice and guaranteed deficit-offset / causal-win claims.
  - Suppressed active actionable calls (`actionable_suppressed: True`, `historical_only: True`, zero recommended cards) on stale (`>20s`), `error`, `rate_limited`, `reconnecting`, `stopped`, and `ended` live feeds while preserving frozen checkpoint results; kept recorded playback explicitly labeled playback.
- `deadlock_live/runner.py`
  - Replaced arbitrary earlier-checkpoint lookup with `MatchState.snapshot_before(elapsed, 180.0, 5.0)`.
  - Recorded explicit `unavailable` `comeback_12m` when `720` is missed (`720 in self.state.missed`).
  - Scoped roles to `(match_id, mode)` and `(slot, team, hero_id)` identity (`_reconcile_role_identities`): preserved across same-match reconnects only when identities match, reset on new matches, mode switches, or slot identity changes.
  - Added `ConflictError`, `role_revision`, and optional `match_id` / `mode` / `hero_ids` validation in `configure_coaching`.
  - Added `APP_ID` (`ict336-deadlock-coaching-dashboard`), `APP_NAME`, `project_root`, and `role_revision` to `MatchRunner.snapshot()`.
- `deadlock_live/server.py`
  - Added `LocalThreadingHTTPServer` (`allow_reuse_address = False`) to prevent silent double-binding on Windows.
  - Added safe `/assets/<file>` serving (`resolve_static_asset`) with strict font/image MIME allowlist (`.woff2`, `.woff`, `.jpg`, `.jpeg`, `.png`, `.svg`, `.webp`), traversal/encoded-traversal/symlink rejection, and CSP including `font-src 'self'`.
  - Updated `POST /api/coaching` to pass scope guards, return HTTP `409 Conflict` on `ConflictError`, and return updated `role_revision` and `coaching` on `200 OK`.
  - Added `classify_port_occupant` / `inspect_occupied_port` in `serve()` to distinguish this integrated app, the legacy standalone predictor, or an unknown local process without opening an older app or killing processes.
- `deadlock_live/__main__.py`
  - Extended `verify-models` to also verify `ComebackModel().verify()` (frozen `model/comeback_pipeline.joblib` SHA-256 against `model/model_info.json`) while keeping JSON verification output compatible.

### Frontend & Deadlock Wiki Theme
- `web/index.html`
  - Adapted the layout to a readable Deadlock Wiki dark-brown coaching desk (`data-theme="brown" data-mode="dark"`) with wiki-inspired top navigation bar, sidebar portlets, `results.html`-inspired `.page-masthead` using self-hosted `/assets/f0110fb22ccb-280px-Map_Nav.png`, prominent latest-checkpoint readout, distinct 12:00 comeback model readout, Amber/Sapphire scoreboard, observed vs. not-observed scope strip, playbook cards, interactive role editor, soul-gap timeline SVG, and collapsed/off-by-default experimental preview drawer.
  - Preserved all existing DOM IDs and added semantic status/scope/badge containers.
- `web/style.css`
  - Replaced the light blue/white styling with the authentic Deadlock Wiki brown theme matching `runtime/theme-reference/research.css` and `03-site.css` (and read-only `results.html` / `02-gadgets.css`): `#241c16` layered panels, `#806446` muted bronze borders, `#f7eddf` / `#e8ddd0` / `#c4b5a4` warm pale text, `#60f8b3` jade accent, Amber `#e3a84b` / Sapphire `#68a8ea`, self-hosted `@font-face` declarations for `"Valve Occult"` (`/assets/667bcdf962fe-ValveOccult-SemiBold.woff2`) and `"Inter"` (`/assets/3767b5d0404c-Inter-latin.woff2`), and fixed Broadway city backdrop (`/assets/9e7bc6eec86a-Broadway_01.jpg`).
  - Built responsive rules for desktop (`1440×960`) and mobile (`390×844`) with `min-width: 0` grid children, `.table-scroll` wrappers, high-contrast colors, visible `:focus-visible` outlines, and `prefers-reduced-motion` support. No remote runtime URLs.
- `web/app.js`
  - Added distinct rendering for `comeback_12m` states (`available`, `not_applicable`, `unavailable`, `pending`).
  - Rendered observed vs. unobserved conditions, historical suppression banners, and explicit recorded-playback notices.
  - Replaced destructive `roleRoster.replaceChildren()` polling with stable slot ordering and keyed in-place DOM reconciliation so keyboard focus and `aria-pressed` persist across 1.5s refreshes.
  - Added per-slot serialized request queueing, `match_id`/`mode`/`hero_ids` conflict payloads, `role_revision` staleness guards, optimistic saving indicators, inline `#role-editor-status` errors, and rollback to server-confirmed state on failed/racing requests.
  - Updated `#soul-chart` and `#history` SVG strokes/fills for dark-brown legibility.

### Setup, Startup, Tests & Documentation
- `Setup.ps1` — Uses dedicated `.venv`, installs `requirements.txt`, and verifies existing frozen ICT 324 + ICT 336 bundles by default without overwriting artifacts; `-RebuildModels` and `-RebuildExample` are explicit opt-in switches.
- `Start.ps1` — Prefers dedicated `.venv`, probes an occupied target port before launch, distinguishes this app (`app_id: ict336-deadlock-coaching-dashboard`) from the legacy standalone app or an unknown process, and exits with actionable guidance without opening an older app or killing unknown processes.
- `tests/test_pipeline.py` — Preserved all existing tests and added focused regression suites (`ComebackModelTests`, `CoachingAdviceTests`, expanded `StateTests`, `ResearchIntegrationTests`, and `HttpTests`) covering missing/invalid/future/stale comeback history, ties, lead reversals, bounded 5s rolling buffer & sparse 3m coverage, unassigned/cleared/non-exclusive roles, different-match/mode/identity reset vs same-match reconnect preservation, single-primary & conditional fight, copy hygiene (no wards/recent-momentum/guaranteed-offset), stale/error/stopped suppression with preserved frozen checkpoints, safe `/assets/` MIME/CSP & traversal rejection, and port-occupancy/script preservation checks.
- `README.md`, `HANDOFF.md`, `wiki/live-coaching-integration.md`, `wiki/development-log.md` — Updated with implemented repairs and honest pending-Codex verification status.

### Protected Artifacts Preserved Untouched
- `D:\SCHOOL DOCs\ICT 324\Deadlock Project` (read-only)
- `models/`, `model/`, `data/`, `analysis/`, `validation/`, `examples/` (byte-for-byte unchanged)
- `D:\SCHOOL DOCs\ICT 336\Deadlock Live Predictor` (kept intact as rollback)
- `D:\Jarvis` and skill files (untouched)

---

## 2. Brief Design Rationale (Deadlock Wiki Theme)

- **Visual alignment with ICT 324 `results.html`:** Anchored surfaces to the Deadlock Wiki brown palette (`#241c16` base, stepped warm umber wells `#18120e` → `#46382c`, `#806446` muted bronze borders, `#f7eddf`/`#e8ddd0` warm parchment ink, and `#60f8b3` jade interactive accent) framed over the fixed veiled Broadway streetscape (`/assets/9e7bc6eec86a-Broadway_01.jpg`) with `Valve Occult` display headings, `Inter` body/tabular numerals, and the `results.html` subway-lane masthead illustration (`/assets/f0110fb22ccb-280px-Map_Nav.png`).
- **Coaching hierarchy:** Separated the two distinct research questions side-by-side directly beneath the masthead—**Latest Evaluated ICT 324 Checkpoint** (match winner, uncalibrated score + soul-lead baseline) on the left and **ICT 336 12:00 Comeback Model** (trailing-team recovery probability with explicit `Available` / `Not applicable` / `Unavailable` / `Pending` status chips) on the right—so neither result is conflated with the other or obscured between cutoffs.
- **Legibility & restraint:** Calibrated Amber Hand (`#e3a84b`) and Sapphire Flame (`#68a8ea`) for dark-brown contrast, moved the experimental 15-minute estimate into a collapsed/off-by-default drawer, kept role rows in stable slot order to prevent focus jumps during live polling, and made observed vs. unobserved epistemic boundaries visually distinct inside every playbook card.

---

## 3. Commands & Verification Status (Pending Codex Execution)

Per headless execution constraints, Antigravity did **not** run terminal commands, unit tests, parity scripts, PowerShell scripts, or browser QA. **All verification below is pending independent Codex execution:**

1. **Unit & regression test suite (PENDING CODEX):**
   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -v
   ```
2. **ICT 324 3,000-row / 150,000-cell / 600-prediction parity check (PENDING CODEX):**
   ```powershell
   .\.venv\Scripts\python.exe scripts\verify_research.py
   ```
3. **Frozen ICT 324 + ICT 336 model artifact hash verification (PENDING CODEX):**
   ```powershell
   .\.venv\Scripts\python.exe -m deadlock_live verify-models
   ```
4. **Setup / Startup script checks (PENDING CODEX):**
   - Confirm `.\Setup.ps1` preserves `models/`, `model/`, and `examples/research-match.json` hashes unchanged.
   - Confirm `.\Start.ps1` / `serve` detects an occupied port and distinguishes this app vs. legacy standalone vs. unknown process without killing processes or opening the legacy app.
5. **Browser & Visual QA (PENDING CODEX — UI NOT YET DECLARED VERIFIED):**
   - Serve locally via `.\.venv\Scripts\python.exe -m deadlock_live serve --port 8765` (or alternate port).
   - Inspect rendered screenshots at desktop `1440×960` and mobile `390×844` (confirm zero horizontal overflow, Deadlock dark-brown theme parity with `results.html`, self-hosted font/image HTTP 200 loading with zero console/CSP errors, collapsed/unchecked experimental preview, recorded playback flow, and 12:00 comeback readout).
   - Verify keyboard focus and `aria-pressed` persistence on `#role-roster` buttons across multiple 1.5-second refresh cycles, plus failed/racing role request rollback and inline error display.

---

## 4. Remaining Limitations & Honest Boundaries

- **No rendered browser evidence yet:** Visual contrast, font rendering, mobile `390×844` overflow, and interactive focus behavior across 1.5s polling have been carefully coded but are **unverified** until Codex runs browser QA.
- **No fresh live-broadcast validation:** Recorded research playback (`examples/research-match.json`) uses saved completed ICT 324 frames and is explicitly not proof of live Valve broadcast connectivity or live spectator latency.
- **Unobserved gameplay state:** The live spectator SQL feed only observes souls and cumulative kills/deaths/assists per player; hero positions, objective health, wave states, item builds, ability cooldowns, and enemy rotations remain unobserved and must be confirmed by the coach in-game.
- **Asset provenance:** Self-hosted Deadlock Wiki theme assets in `web/assets/` retain their original attribution notices in `web/assets/SOURCE-ATTRIBUTION.md`; separate asset licensing terms should be reviewed before any public deployment outside academic coursework.

---

## 5. Requested Next Action

- **For Codex:** Review the changed source files, run the pending test/parity/integrity commands using `.venv\Scripts\python.exe`, verify `Setup.ps1` / `Start.ps1` port-conflict behavior, and perform desktop (`1440×960`) and mobile (`390×844`) browser QA (including keyboard focus persistence across 1.5s polling).
- **For the user:** No manual action needed right now; keep `D:\SCHOOL DOCs\ICT 336\Deadlock Live Predictor` intact as rollback until Codex completes verification.
