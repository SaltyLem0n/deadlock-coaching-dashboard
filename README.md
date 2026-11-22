# ICT 336 · Predicting Comebacks in Ranked Deadlock

A local coaching dashboard that reuses the refined ICT 324 features and frozen checkpoints, preserves the ICT 336 12-minute comeback model, and adds continuous prediction using elapsed time, economy/KDA, death/respawn, inventory and unspent souls.

**The continuous model is experimental.** On 100 held-out ranked matches, its match-balanced Brier score was **0.2002**, worse than the soul-lead logistic baseline's **0.1733**; lower is better. Calibration also worsened the raw model's Brier of 0.1825. These negative findings remain visible in the UI and model card. Functional implementation does not establish improved accuracy or production readiness.

The implemented system has passed recorded and separate current-broadcast demonstrations, including changing estimates after 20 minutes. See the [verification report](validation/LIVE_V2_VERIFICATION.md), [model card](live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md), and [handoff](HANDOFF.md).

## Repository and shared artifacts

Canonical checkout: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`. ICT324 research has its own repository at `D:\SCHOOL DOCs\ICT 324\Deadlock Project`. See [shared artifact setup](SHARED_ARTIFACTS.md) and [migration evidence](REPOSITORY_MIGRATION.md). `shared-config.json` selects exact byte-identical frozen checkpoint/comeback exports under `D:\SCHOOL DOCs\Deadlock Shared`. Raw data, caches, model binaries and sessions stay local. New bulk-data experiments are separate from the active live-v2 model; [Codex execution status](CODEX_EXECUTION_STATUS.md) records actual progress.

The [browser-data workflow](wiki/browser-bulk-workflow.md) covers browser acquisition, the combined 20 GB ledger and frozen-candidate safeguards. The separate 8,000-game historical candidate has a completed availability-amended 1,200-game final evaluation: match-balanced Brier 0.182127 versus soul-lead logistic 0.187988. The [model card](experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md) records the source amendment and limits; the [cached extension analysis](experiments/ict324-cached-extension-v1/RESULTS.md) adds explicitly post hoc 9/15/20-minute comparisons. The candidate remains offline and has not replaced local live-v2.

## Code and evidence notebook

Open [ICT336 Deadlock Code and Evidence.ipynb](ICT336%20Deadlock%20Code%20and%20Evidence.ipynb) in VS Code and select the project's `.venv` Python kernel. It contains explanations, imported application code, assertions, saved tables and charts, recorded inference and separately labelled saved live evidence. Run All works offline and does not refit models or repeat final-test evaluation. Optional notebook tools are pinned in `requirements-notebook.txt`.

A standalone HTML reading copy is generated locally at `validation/notebook/ICT336 Deadlock Code and Evidence.html`. Notebook execution and preservation checks are recorded in [its execution receipt](validation/notebook/execution-receipt.json). The original ICT 324 notebook remains unchanged.

## User guide

Read the illustrated beginner guide in [Markdown](wiki/user-guide.md), [offline HTML](docs/user-guide/index.html), or [printable PDF](docs/user-guide/Deadlock%20Coaching%20Dashboard%20User%20Guide.pdf). Its [verification receipt](docs/user-guide/verification.json) identifies the recorded UI revision. The subsequent desktop scrolling, mobile Controls drawer and floating replay controls are documented in [dashboard usability](wiki/ui-usability.md).

## Static project showcase (`public-site/`)

Explore the [ICT 336 project showcase](https://saltylem0n.github.io/deadlock-coaching-dashboard/), a static information website reusing the ICT 324 visual theme. Its isolated publishable files are in [public-site/](public-site/index.html). Source templates, portable release checks, and local preview instructions are in [site-src/README.md](site-src/README.md). The live prediction and coaching application remains local on loopback (`127.0.0.1`).

## Run locally

From `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`:

```powershell
.\Start.ps1
# Direct alternative in the existing tested environment:
.\.venv\Scripts\python.exe -m deadlock_live serve --port 8765
```

Open [the local dashboard](http://127.0.0.1:8765/). This app is hosted locally. `Start.ps1 -Port 8766` selects another port and does not terminate an unknown listener. `Setup.ps1` verifies the frozen bundles by default; rebuilding requires explicit switches. The tested extraction environment uses Python 3.14 and its standard-library Zstandard decoder. Preserve the environment recorded in the frozen protocol for reproduction.

## Use the desk

1. Enter the current match ID and connect. One resolved broadcast URL is shared by narrow controller, pawn and clock streams. Live connections use the global wire-schema definition, with availability confirmed from received rows. Published broadcasts are preferred; provider Retry-After and spectate limits are respected. Credentials stay in the local environment/process.
2. Select **Hidden King**, **The Archmother**, or **Auto (trailing team on souls)** under Coach focus. Hidden King is `team_a` / live team 2 / metadata team 0. The Archmother is `team_b` / live team 3 / metadata team 1. Display names do not change model identities; old saved labels remain supported through aliases.
3. Read the top continuous estimate with its observed time, freshness, model version and coverage. This is a delayed spectator broadcast. Unknown, stale, incomplete or unsupported required data suppresses prediction. There is no invented 50% or rolling-15-minute fallback. Team readiness shows verified life counts, remaining respawn totals and souls held by dead heroes; this economy is not lost currency.
4. Open the coached heroes' role/inventory cards. Owned item names, count, nominal catalog value, tiers and unspent souls are shown separately from intended builds. Exact numbered inventory positions are unavailable. Unknown does not mean empty or zero. Disconnected controller data freezes and is treated as stale.
5. Add nonexclusive manual roles and optional core-item targets. Blank deadline means incomplete, never late. Saving enough currency is not ownership. Targets check exact current item IDs; they do not infer component equivalence or a fixed win-rate increase. Dead heroes keep their role tags but receive no active tasks. Positions, objectives, cooldowns and rotations require coach confirmation.
6. **Try recorded live-model demo** plays an actual completed ranked history through 39:20, explicitly labelled recorded. **Try recorded research match** retains the original research example. **Play random recorded match** shuffles eligible saved development recordings without immediate repeats (394 available at the 20 November check). It uses local files, preserves Pause/Resume, and reveals the winner only at playback completion. These demos are not an accuracy test or a current live connection.
7. Scroll the desktop sidebar independently, or open **Controls** on a narrow screen. Active recordings also have a bottom-right Pause/Resume control. The header retains match mode/time/status, and Connect provides loading, waiting and error feedback. See the [usability guide and checks](wiki/ui-usability.md).

The 14 searchable roles are M1 Carry, Spirit Damage, Initiator, Support, Split Pusher, Frontline, Healer, Peel, Crowd Control, Assassin/Flanker, Poke, Wave Clear, Objective Damage and Roamer. They start unassigned and support multiple tags, removable pills, keyboard use, failure handling and match/hero scoping. Manual roles and targets inform coaching rules, never ML inputs.

## Models and research continuity

| Output | Meaning |
| --- | --- |
| Continuous v2 | 80 causal features: elapsed time (1), economy/KDA/ranks/growth (50), death/respawn (11), inventory/unspent souls (18). Nominal five-second observations plus verified semantic transitions, with honest gaps and gating. Calibrated LR C=0.1, experimental. |
| ICT 324 at 9:00 | Frozen Random Forest, decision threshold 0.45; 127/200 reference calls correct. |
| ICT 324 at 15:00 | Frozen Logistic Regression, threshold 0.50; 136/200 correct. |
| ICT 324 at 20:00 | Frozen Random Forest with 15→20 minute growth, threshold 0.50; 136/200 correct. |
| ICT 336 at 12:00 | Separate comeback model for the team trailing at 12 minutes, requiring valid 9/12 minute history. Original reserved-test Brier 0.2165 versus dummy 0.2508. |

The frozen checkpoint scores are historical comparisons, not calibrated win probabilities. The 12-minute comeback target differs from the continuous winner target. Late connections can miss checkpoints; future data never backfills them. The old rolling-15-minute preview remains off by default and does not supply continuous v2 estimates.

## Experiment and limits

- 500 unique completed Ranked/Normal/TeamWin histories include seven games shorter than 20 minutes. There are 458,305 retained frames from 468,344 raw frames. A label-independent rule excluded 10,039 disconnected stale-core frames; raw evidence retains all 12 players.
- Chronological match-grouped split: 300 fitting, 50 tuning, 50 calibration, 100 final-test matches. Three specified LR and two HGB candidates were compared by tuning Brier; ties favor LR. Sigmoid calibration used its separate partition. Final evaluation occurred once; deterministic reproduction matches every saved probability exactly (maximum difference 0.0).
- The report includes match-balanced frame Brier/log loss/discrimination/calibration, time bands, match-cluster uncertainty, baselines and ablations. The 67.4% result is weighted **frame accuracy across 100 test matches**, not 67 correct unique-match predictions.
- Data covers only 18 November 2026, 11:04:48–14:55:17 UTC. Historical client versions are unknown; the official catalog used client version 6861. There were 93 acquisition failures. Only one final-test game was shorter than 20 minutes. Broad patch/time and short-game generalization is unverified.
- Calibration's team-0 class mix was 64% versus 50% in test; the observed prediction bias is consistent with that shift, without establishing it as the sole cause. The inventory ablation slightly beat the full model. There was no test-driven recalibration, switch to raw probabilities, or manual death/item penalty.
- Active paused-dead timers remain unavailable; post-pause timing and connected ownership/currency were empirically verified. Current owned items are unordered. Catalog prices are nominal values, not a proven measure of combat power.

Local experimental activation is explicit in `live-v2/active-model.json`; `production_approved` remains false. The original ICT 324 sources and frozen bundles remain unchanged. No public deployment was performed.

## Reproduce and verify

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m deadlock_live verify-models
.\.venv\Scripts\python.exe scripts\verify_research.py
# Deterministic verification only; do not repeat finalize on this version:
.\.venv\Scripts\python.exe -m deadlock_live.v2.training reproduce --dataset-dir live-v2\cohort-500\matches --semantics-manifest live-v2\audit\verified_semantics.json --version-dir live-v2\models\live-v2-20261119-ranked500
.\.venv\Scripts\python.exe -m scripts.verify_actual_live_receipt
```

Additional downloads are capped at 20,000,000,000 decoded HTTP payload bytes, including failed/retried/probe bodies and excluding cache hits. Response reads and durable reservations are bounded. This is conservative payload accounting, not packet-level TCP/prefetch measurement. Generated match JSON and cached/compressed downloads have different sizes; see the verification report and [budget review](live-v2/BUDGET_REVIEW.md). Normal local live use continues contacting the provider; the finite, accounted QA demonstration is documented separately.

More: [integration wiki](wiki/live-coaching-integration.md), [model review](live-v2/FINAL_MODEL_REVIEW.md), [progress](live-v2/PROGRESS.md), [asset attribution](web/assets/SOURCE-ATTRIBUTION.md). Earlier documents are archived under `live-v2/archive/`.
