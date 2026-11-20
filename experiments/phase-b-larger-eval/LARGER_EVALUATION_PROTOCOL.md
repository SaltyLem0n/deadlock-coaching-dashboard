# Larger-Evaluation Protocol (Draft v1 — Pre-Registration Using Verified Historical/Live Feature Definitions)

**Status:** `draft_awaiting_codex_review_and_user_authorization`  
**Date:** 2026-11-20  
**Scope:** Planning and pre-registration only. **No new downloads, no Phase B model training, no refits, no holdout scoring, no model activation, and no public deployment are authorized by this document.**  
**Active Dashboard Model (Unchanged):** `live-v2-20261119-ranked500` (`production_approved: false`, local-only).

---

## 1. Purpose & Motivation

The availability-amended final evaluation of `browser-bulk-v1-balanced8000` (1,200 fresh games across 8 UTC start dates, 10,314 frames; Section 23) showed that objective history drove nearly all late-game Brier improvement (`+Objectives` minus `Base`: `-0.003237` overall, `-0.013382` at `30+m`, confirmed in both LR and HGB), while death-count change alone, explicit product terms, and unclassified raw item/ability events had 95% CIs spanning zero.

However, Phase A1–A5 empirically established **strict boundaries** between offline bulk metadata and live spectator SSE telemetry:
- `CNPC_TrooperBoss` (Guardians), `CNPC_Boss_Tier2` (Walkers), and `CNPC_BarrackBoss` (Base Guardian pairs) have verified entity lifecycles (36/36 Guardian/Walker 1-to-1 matches, 12/12 two-statue Base Guardian matches with pause correction `<= 0.969s`).
- **Shrines** (`shrines_available = False`) and **Patron phase** (`patron_phase_available = False`) are **unavailable live**.
- Live SSE streams currently prove **observed standing structures** (`completeness_verified = False`, `lost_counts = None`), not an exhaustive map inventory on mid-match join.

Therefore, following the agreed sequence (**verify live features → evaluate across more varied games/dates → consider a separately controlled new candidate**), this protocol pre-registers:
1. A **live-parity feature contract** restricting evaluated objective features strictly to structures verified in Phase A (excluding Shrines, Patron phase, and unclassified raw item/ability events).
2. A **broader multi-date / multi-regime offline evaluation** across newly acquired, strictly disjoint matches (zero overlap with all previously examined development and final-test cohorts) to measure whether the **live-feasible objective subset** retains late-game gains across varied patches, dates, and match durations.
3. A **bounded live completeness & cadence audit** across varied live matches to test whether live standing inventory completeness can be empirically established before any Phase B candidate training is considered.

---

## 2. Verified Historical-to-Live Feature Contract

Every feature proposed for evaluation MUST carry an explicit parity classification backed by Phase A and Section 21–23 evidence:

| Feature Group | Historical Bulk / Metadata Definition | Live SSE Definition (Phase A) | Parity Status | Included in Live-Feasible Arm? |
|---|---|---|---|---|
| **Core Economy & Combat** | `elapsed_seconds`, `net_worth_a/b/diff`, `kills_a/b/diff`, `deaths_a/b/diff`, `assists_a/b/diff`, `souls_std_a/b/diff`, `souls_growth_a/b/diff`, `previous_snapshot_available` | `CCitadelPlayerController` + `CCitadelGameRulesProxy` (verified 12-player complete tick) | **Exact parity** (subject to clock pause normalization) | **Yes (Base arm)** |
| **Death-Count Delta** | `death_increase_since_previous_a/b/diff`, `death_observation_interval_seconds` | Derived from cumulative `m_iDeaths` across prior snapshot | **Exact parity** (null incremental gain in Sec. 23; retained only as diagnostic ablation) | **Diagnostic only** |
| **Guardians (`t1`)** | Cumulative destroyed / standing count derived from metadata `TeamXCore/Lane` T1 timestamps (`3 - guardian_lost`) | Unique observed standing `CNPC_TrooperBoss` (`m_lifeState == 0 & m_iHealth > 0`) | **Conditional parity** — lifecycle 36/36 verified; requires **Stage 1 live completeness proof** before treating `3 - standing == lost` | **Yes (Live-Feasible Objectives arm)** |
| **Walkers (`t2`)** | Standing count derived from metadata T2 timestamps (`3 - walker_lost`) | Unique observed standing `CNPC_Boss_Tier2` (`m_lifeState == 0 & m_iHealth > 0`) | **Conditional parity** — lifecycle 36/36 verified; requires **Stage 1 live completeness proof** | **Yes (Live-Feasible Objectives arm)** |
| **Base Guardians (`barrack`)** | Lane-level `base_lost` (0–3 lanes breached; Phase A1 proved metadata fires on **2nd statue death** in lane pair within `<= 0.828s`) | Unique observed standing `CNPC_BarrackBoss` statues (0–6) grouped by verified `m_iLane` map `{1:1, 4:3, 6:4}` -> standing intact lanes (0–3) | **Conditional parity** — 12/12 2-statue groups verified; requires **Stage 1 live completeness + cross-patch lane-map check** | **Yes (Live-Feasible Objectives arm — lane-breach parity form)** |
| **Shrines** | `shrine_lost_a/b/diff` | **Unavailable live** (`shrines_available = False`) | **No live parity** | **NO — Excluded** (kept only in Offline-Oracle reference arm to quantify the exact ceiling gap) |
| **Patron Phase / Stage 1** | `patron_lost_a/b/diff`, Shrine-dependent `base_exposed` | **Unavailable live** (`patron_phase_available = False`; `Tier3Core` has `m_iTeamNum = 0, hp = 0`) | **No live parity** | **NO — Excluded** (Offline-Oracle reference arm only) |
| **Raw Item/Ability Events** | `purchases_last180`, `sales_last180` | Unclassified item/ability event array; not shop-only ownership | **No live parity** (and null gain in Sec. 23) | **NO — Excluded** |
| **Live Alive / Remaining Respawn** | **Unavailable in historical bulk parquet** | Verified in live `CCitadelPlayerPawn` + controller streams | **Live-only** (available for coaching rules & demo-cohort studies, not bulk parquet training) | **NO — Coaching / Demo-cohort only** |

### Explicit Missingness & Timing Contract (For Any Future Live Model)
- All live inputs must be aligned at a single common player tick (`objective_tick <= player_tick`).
- Operational bounds from Phase A: `max_current_lag_seconds = 75.0s` (covering 60s keyframe cadence), `max_urgent_quiet_seconds = 20.0s`, plus pause and player/objective tick-match checks.
- Any future 5-second continuous model must independently validate its own feature timing, completeness, and fallback behavior when objectives are `bootstrapping`, `stale_retained`, `quiet_retained`, `paused_retained`, `unavailable`, or `budget_stopped` (e.g., clean fallback to Base-only model or explicit availability indicator — never imputing unobserved structures as destroyed).

---

## 3. Two-Stage Evaluation Design

### Stage 1: Bounded Live Completeness & Cross-Match Lane-Mapping Audit (Pre-Gate)
Before relying on `3 - standing` (or lane-breach counts) as exact historical-to-live parity features:
- **Sample:** `12`–`20` varied live/recent completed matches spanning early (`<15m`), mid (`15–30m`), and late (`30+m`) states, including mid-match joins and at least `2` paused matches, across multiple UTC days.
- **Checks:**
  1. Do 60-second SSE keyframes emit **100% of standing** `CNPC_TrooperBoss`, `CNPC_Boss_Tier2`, and `CNPC_BarrackBoss` entities after a single keyframe cycle (`<= 75s`) on mid-match join (verified by joining mid-match and cross-checking against post-match metadata)?
  2. Does the lane bijection `{1 -> Lane1, 4 -> Lane3, 6 -> Lane4}` hold across `100%` of audited matches on the current patch (zero mismatches, zero unmapped lanes)?
  3. What fraction of live ticks satisfy `alignment_status == "current_aligned"` vs `stale_retained` / `quiet_retained` / `paused_retained`?
- **Gate outcome:**
  - If completeness is empirically verified (`100%` match after keyframe window): `standing_count` / `lost_count` parity is unlocked for Stage 2/Phase B candidate specification.
  - If completeness fails on any mid-match join: live features MUST remain strictly `observed_standing` with an explicit `completeness_verified=False` flag, and any offline evaluation MUST simulate realistic mid-match partial visibility rather than assuming complete inventories.

### Stage 2: Larger Multi-Date Offline Evaluation (Pre-Registered Holdout & Disjointness)
- **Strict Disjointness / Non-Reuse Rule:**
  - Previously examined data (MUST be **100% excluded** from any new evaluation or final holdout):
    - All `98,684` previously acquired match IDs recorded in `browser-bulk-v1-balanced8000/candidate-freeze.json`.
    - All `1,200` matches from the availability-amended final evaluation (`bulk-final-balanced1200-amended-v1`, `2026-10-24` to `2026-11-04`).
    - All matches from ICT 324 (`600` games), `live-v2` ranked500 cohort, and `ldo-v1`.
  - Any match ID appearing in any prior inventory hash is rejected at import time with a hard assertion (`overlap_count == 0`).
- **Target Breadth & Stratification:**
  - **Target evaluation cohort:** `2,400`–`3,000` fresh Ranked/Normal 12-player complete matches (2×–2.5× the 1,200-game final batch).
  - **Date diversity:** Minimum `14` distinct UTC start dates spanning at least `3` calendar weeks (strictly outside or after the examined `2026-10-24`–`2026-11-04` window where catalogue availability permits), capped at `<= 150`–`200` games per UTC start date so no single day dominates cluster variance.
  - **Regime coverage reporting (stratified metrics):**
    - Time bands: `all`, `0-20`, `20-30`, `30-40`, `40+`, `30+`
    - Match duration quartiles (short `<25m`, medium `25–35m`, long `35–45m`, marathon `45+m`)
    - Rank / MMR tier buckets (if present in bulk metadata; otherwise disclosed as unavailable)
    - Patch / `game_mode_version` strata (reported separately whenever multiple patch versions appear)
- **Pre-Acquisition Source Selection Rule:**
  - Exact candidate `match_player` parquet shard URLs (primary + ordered fallback) MUST be written and SHA-256 hashed in a frozen manifest **before** downloading any new shard, with zero model scores used in shard selection.
  - If a primary shard becomes unavailable on the catalogue before download, any replacement requires a pre-acquisition availability amendment (same discipline as `final-source-availability-amendment-v1.json`) and explicit disclosure that it is an availability-amended run.

---

## 4. Candidate Arms, Calibration & Statistical Evaluation Rules

### Arms to Evaluate (Using a Freshly Frozen Protocol if Any New Model Is Trained)
Because existing `browser-bulk-v1-balanced8000` included `shrine_lost`, `patron_lost`, and `base_exposed`, evaluating a **live-feasible objective subset** requires a **new candidate specification** with its own:
1. Fresh frozen training/calibration/validation split (strictly chronological, zero leakage, separate sigmoid calibration partition — never recalibrated on final data).
2. Fresh untouched final holdout (disjoint from both all prior cohorts AND the new candidate's training/calibration/validation data).

Pre-registered comparison arms:
1. **`p_class_prior`** — constant class prior baseline.
2. **`p_soul_lead`** — single-feature calibrated soul-difference baseline.
3. **`p_base_cal`** — verified core economy & combat features only (exact live parity).
4. **`p_live_feasible_obj_cal`** (PRIMARY CANDIDATE ARM) — `Base` + **only live-verifiable objectives** (`guardian_standing`, `walker_standing`, `base_guardian_lanes_intact` — NO Shrines, NO Patron phase, NO raw unclassified item/ability events).
5. **`p_offline_oracle_obj_cal`** (REFERENCE CEILING ONLY) — `Base` + full offline objectives including Shrines and Patron phase, solely to measure the exact Brier gap attributable to Shrines/Patron being unavailable live.

Both fixed model families (`Logistic Regression` and `HistGradientBoosting`) will be evaluated alongside the pre-selected primary family to verify family-invariant gains.

### Metrics & Uncertainty
- **Primary metric:** Match-balanced calibrated Brier score (lower is better; probability error, not accuracy percentage).
- **Secondary metrics:** Raw Brier, log-loss, Expected Calibration Error (ECE, 10 equal-mass/fixed bins), weighted frame accuracy, reliability curve, and time-band breakdowns (`0-20`, `20-30`, `30-40`, `40+`, `30+`).
- **Paired uncertainty (2,000 bootstrap replicates, fixed seed):**
  - Whole-match cluster bootstrap 95% CI.
  - UTC start-day cluster bootstrap 95% CI.
  - Primary hypothesis test: `delta = Brier(p_live_feasible_obj_cal) - Brier(p_base_cal)` and `Brier(p_live_feasible_obj_cal) - Brier(p_soul_lead)` overall and at `30+m`.
- **Independent Numerical Recount:** Separate script recomputing all metrics and bootstrap CIs from saved prediction parquets (`max_brier_diff < 1e-12`, `0` refits, `0` new predictions).
- **Honest Reporting:** Report actual findings verbatim, including null, worse, or degraded-regime results.

---

## 5. Combined 20 GB Budget Envelope & Preservation Rules

Current verified budget state (as of `2026-11-20T09:29Z`):
- **Combined incoming transfer used:** `7,346,122,935 / 20,000,000,000` bytes (`12,653,877,065` bytes / `~12.65 GB` remaining).
- **Additional workspace disk used:** `4,836,722,508 / 20,000,000,000` bytes (`15,163,277,492` bytes / `~15.16 GB` remaining).

Planned conservative envelope (NOT reserved or spent until explicit user + Codex authorization):
- **Stage 1 (Live completeness & cadence audit across 12–20 matches):** `<= 60 MB` total incoming (`<= 5 MB` per live/demo probe, strictly metered via `BudgetLedger` + `BrowserBudget`).
- **Stage 2 (Broader multi-date bulk shards, e.g. 12–16 parquet parts @ ~385 MB each):** `<= 6.5 GB` reserved transfer allowance and `<= 7.0 GB` workspace/processing headroom (keeping cumulative incoming `< 14.0 GB / 20.0 GB` and cumulative disk `< 12.0 GB / 20.0 GB`, staying below the 80% warning threshold).

### Non-Negotiable Preservation Invariants
1. Never modify any of the 14 frozen `browser-bulk-v1-balanced8000` source/dependency files or any of the 22 notebook-protected artifacts.
2. Keep `live-v2/active-model.json` (`live-v2-20261119-ranked500`, `production_approved: false`) untouched until a separate promotion review explicitly approves a replacement.
3. Keep all 600 original ICT 324 predictions byte-identical (`verify-models` 600/600).
4. Keep the dashboard local-only (no public hosting or deployment).

---

## 6. Go / No-Go Decision Gates (Awaiting Sign-Off)

1. **Gate 0 (Review & Authorization):** Codex review of this protocol + explicit user sign-off before reserving any Stage 1 or Stage 2 bytes.
2. **Gate 1 (Stage 1 Live Completeness Audit):** Pass/fail decision on whether live SSE 60s keyframes provide complete standing objective inventories on mid-match join and `100%` consistent lane mapping across patches.
3. **Gate 2 (Stage 2 Pre-Freeze & Disjointness):** Frozen candidate specification, pre-selected shard manifest, and verified `0`-overlap exclusion list against all `99,884+` previously examined match IDs before downloading any final holdout shard.
4. **Gate 3 (Phase B Promotion Consideration — Separate Future Decision):** Only if `p_live_feasible_obj_cal` achieves statistically significant calibrated Brier improvement (both whole-match and start-day 95% CIs strictly below `0`) on the untouched multi-week holdout, passes independent numerical recount, and passes end-to-end live parity verification with graceful fallback.
