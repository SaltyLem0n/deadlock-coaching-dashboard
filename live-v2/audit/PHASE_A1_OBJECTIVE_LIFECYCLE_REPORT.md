# Phase A1 (Corrected) — Clock-Corrected One-to-One Objective Lifecycle Audit

**Author:** Antigravity (AGY, Gemini 4 Neon)  
**Date:** 20 November 2026 (revised to address all findings in `wiki/phase-a1-codex-review.md`)  
**Machine-readable receipt:** `live-v2/audit/phase-a1-objective-lifecycle-audit.json`  
**Audit code:** `deadlock_live/phase_a1_audit.py`  
**Budget:** Re-analysis used `0` new network bytes (`cache=True` on all 3 completed demos). Combined incoming transfer charges/reservations: **`7,343,986,899 / 20,000,000,000` bytes** (`BrowserBudget().status()`, including `837,986,899` API component and `0` active API reservations). Zero frozen files modified.

---

## 1. Completed-Demo Lifecycle Audit (3 Ranked Matches, Full Denominators)

Audited 3 completed ranked matches (`139610047`, `139610073`, `139610281`) using cached 5-table `UNION ALL` lifecycle rows cross-checked against cached `metadata.objectives` and piecewise-exact clock/pause offsets (`ClockTransform.from_samples`) from cached `live-v2/cohort-500/matches/<mid>.json` samples (`tick_rate = 64.0`).

### A. Initial Map Inventory (`t <= 60s`, 3/3 matches identical)
- `t1` (`CNPC_TrooperBoss`, Guardians): `3` per team; `t2` (`CNPC_Boss_Tier2`, Walkers): `3` per team; `barrack` (`CNPC_BarrackBoss`, Base Guardians): `6` per team (`2` distinct statues per active lane); `t3` (`CNPC_Boss_Tier3`, Patron): `1` per team; `core` (`CNPC_Boss_Tier3Core`): `0` at match start.

### B. Death Signal vs Delayed Delete & 60s Keyframes
- **Verified death criterion:** Explicit `m_iHealth <= 0` or `m_lifeState != 0` (no silent fallback to unexplained `delete` events; `delete_without_death_signal` is tracked separately and was `0` across all 3 matches). `delta_type == 'delete'` fires `~10s` after death.
- **60-second baseline keyframes (observed in completed demos):** Standing entities re-emit `delta_type == 'create'` every `3,840` ticks (`60.0s`). This is a completed-demo observation, **not** proof of live inventory completeness or a live 60s wait rule. No cross-kind `entity_index` reuse occurred in the 3 demos.

### C. Clock-Corrected One-to-One Guardian & Walker Matching (**36 / 36**, `0` unmatched, `0` ambiguous)
Every one of the 36 Guardian/Walker metadata events (`12` per match) matched a unique dead entity one-to-one within `< 1.0s` after applying the actual cached clock pause offset:

| Match ID | Max Clock Pause Offset | Matched / Total | Unmatched | Ambiguous | Max `|corrected_delta_s|` | Explains Prior Raw Residual |
|---:|---:|---:|---:|---:|---:|---|
| `139610047` | `27.578s` | `12 / 12` | `0` | `0` | `0.969s` | Resolves prior `+27.969s` raw residual |
| `139610073` | `45.734s` | `12 / 12` | `0` | `0` | `0.953s` | Resolves prior `+45.812s` raw residual |
| `139610281` | `5.047s` | `12 / 12` | `0` | `0` | `0.922s` | Resolves prior `+5.3s` raw residual |

**Verified `m_iLane` → Metadata `Lane{N}` bijection (`36/36`, `0` mismatches):**
`m_iLane = 1 -> Lane1` (`12/12`), `m_iLane = 4 -> Lane3` (`12/12`), `m_iLane = 6 -> Lane4` (`12/12`).

### D. `CNPC_BarrackBoss` Two-Statue Check (**12 / 12** = `5 / 4 / 3`, Using Separately Established Lane Map)
Using the separately verified lane mapping (`{1: '1', 4: '3', 6: '4'}`) and strict one-to-one `(team, lane)` group consumption (never picking by nearest death time), all **12 / 12** destroyed `BarrackBossLane{L}` metadata events mapped to groups containing **exactly 2 distinct structures**, and all **12 / 12** matched the **2nd statue's pause-corrected death time** within `<= 0.828s` (`0.750s`, `0.828s`, `0.703s` max per match). Both 1st- and 2nd-statue raw and pause-corrected residuals are exported in the JSON receipt.

### E. Patron & Shrine Caveats Retained
- `CNPC_Boss_Tier3` (`t3`) stays `m_lifeState == 0` through Patron Stage 1 and only reaches `0 HP` at match-ending Core destruction.
- `CNPC_Boss_Tier3Core` (`core`) spawns late with `m_iTeamNum = 0` and `m_iHealth = 0`.
- **Therefore:** `shrines_available = False` and `patron_phase_available = False`. Do not claim `patron_stage1` or `patron_core_present` semantics in the live tracker; show only an observed Patron entity count where its own fields support it.

---

## 2. Live-Broadcast Caveats
Prior truncated 300-event probes (`140584095`, `140578584`, `140570609`) demonstrated live `t1`/`t2`/`barrack`/`t3` rows and identical observed-subset identity sets on one reconnect, while `140570609` returned 0 creates. They do **not** prove full-map live completeness; live standing counts must reconstruct unique current entities (`m_lifeState == 0 and m_iHealth > 0`) rather than counting raw `create` rows, and must keep `lost_counts = None` (`unknown`) until completeness is proven.
