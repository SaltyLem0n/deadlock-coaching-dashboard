# Live objectives: verified scope and next steps

Status snapshot: **20 November 2026 (Asia/Bangkok)**. Phase A adds telemetry and coaching. The active prediction model remains `live-v2-20261119-ranked500`, for local experimental testing.

## Available observations

The fourth optional SSE stream queries `CNPC_TrooperBoss`, `CNPC_Boss_Tier2`, `CNPC_BarrackBoss` and `CNPC_Boss_Tier3` after schema checks pass. `CNPC_Boss_Tier3Core` is excluded because its audited fields did not establish a usable team/phase signal.

| Display / capability | Meaning and limit |
|---|---|
| Guardians, Walkers, Base Guardian statues | Unique observed standing entities by team, using health/life fields; not an exhaustive inventory. |
| Patron entity | Observed entity; no Stage 1/2 transition or vulnerability claim. |
| Total losses | Unknown: `lost_counts=None`, `completeness_verified=false`. Missing entities are not automatically destroyed. |
| Shrines and Patron phase | Explicitly unavailable live. |
| Base defenses weakened | A confirmed in-session Base Guardian destruction observation. It does not imply Patron vulnerability. |
| Urgent defense check | Separate coaching rule requiring current tick-supported objectives, fresh/unpaused verified player life data, an ally on 45s+ remaining respawn and at least one verified living enemy. No ML probability adjustment. |

Hidden King maps to stable `team_a`; The Archmother maps to `team_b`. Manual roles and item intentions stay outside learned model inputs.

## Lifecycle and timing

The corrected three-demo audit records 36/36 one-to-one Guardian/Walker matches and 12 two-statue Base Guardian groups after clock/pause correction. The observed lane mapping is 1→Lane1, 4→Lane3, 6→Lane4. These are sample-scoped findings, not guarantees across every patch or map.

Repeated creates are idempotent upserts. Per-generation deletion tombstones and same-tick ordering reject stale post-delete rows. Objective reconnects reset only objective state; player generations, freshness and prediction availability remain independent.

Coaching queries objectives at the player/coaching tick. The declared operational bounds are 75s observation lag and 20s wall-clock quiet, with pause/tick-mismatch gates. Unsupported observations remain labelled retained history and suppress urgency. A future five-second model must validate its own feature timing, completeness and missingness contract.

[Audit code](../deadlock_live/phase_a1_audit.py) · [Audit report](../live-v2/audit/PHASE_A1_OBJECTIVE_LIFECYCLE_REPORT.md) · [Tracker/transport](../deadlock_live/objectives_live.py) · [A1 review](phase-a1-codex-review.md) · [A2 review and resolved findings](phase-a2-codex-review.md).

## Budget and failure isolation

The objective stream has a default 50,000,000-byte session allowance. Bounded reads feed an incremental SSE parser; chunk reservations renew on the same connection. API reservations coordinate with browser allowances under the combined 20 GB cap. Exhaustion stops only objectives. Objective traffic cannot refresh player timestamps, un-stale player predictions or change model probabilities.

The saved validator discloses legacy core/control traffic separately from ledger-metered objective bytes. Logged JSONL sizes are storage measurements, not exact transfer totals. Do not call an objective-only ledger delta the complete four-stream network cost.

## Evidence and remaining work

- Saved match 140616360 validation: all four streams receiving, deliberate objective TCP socket drop, two HTTP connections, objective generation 0→1, and identical observed standing structures after recovery. The 12-player roster/generation and existing prediction remained available. Runtime was 12.39s; post-recovery lag was 20.953s under the declared 75s bound.
- That run settled 131,072 objective bytes. Control bytes and core log sizes are separately disclosed.
- Codex reran 24 focused A1/objective tests and rehashed all 14 frozen sources plus 22 protected artifacts. AGY separately reports 261 full regression tests, JS syntax, 600 original predictions and migration checks passing. These are distinct verification scopes.
- Notebook Section 24 contains saved evidence. Run All performs no network requests, refits or new final evaluations.

[Four-stream receipt](../live-v2/audit/live-objectives-4stream-validation.json) · [Retained redacted reconnect trace](../live-v2/audit/live-objectives-reconnect-trace.json) · [Tests](../tests/test_live_objectives.py) · [Notebook receipt](../validation/notebook/execution-receipt.json). Some capture artifacts are local rather than Git assets.

**Completed follow-up (20 November 2026):** Active, retained (203.1s lag, urgent suppressed), and urgent-alert UI states were visually verified on desktop (`1440×900`) and mobile (`390×844`) using labelled local fixtures (`scripts/preview_ui_fixtures.py`, `validation/phase-a-ui-fixture-verification.md`), fixing a team-card DOM-ID slug mismatch, mobile sticky-header scroll margin, and singular/plural alert copy. Phase A changes and the draft larger-evaluation protocol (`experiments/phase-b-larger-eval/`) were committed locally/pushed (`519cbf0`, `066ac5d`). The cached-only ICT 324 extension ([ict324-research-extension.md](ict324-research-extension.md)) keeps Shrines, Patron phase, and live inventory completeness explicitly unverified.

The agreed sequence is **verify live features → evaluate across more varied games/dates → consider a separately controlled new candidate**. Existing final cohorts are now examined data. A changed model needs newly frozen choices and an untouched holdout. Protocol preparation grants no Phase B training, model activation or public hosting approval.
