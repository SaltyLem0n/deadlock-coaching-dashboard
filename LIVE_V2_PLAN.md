# Approved GOAL — ICT 336 live win prediction v2

Implement the plan approved by Sutee on 18 November 2026. Main implementation and checking are delegated to Agy CLI. Codex coordinates commands where headless permissions prevent execution, independently checks receipts, and keeps the full objective intact.

## Protected sources and scope

Canonical application: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.
Read-only ICT 324 source: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`.
Preserve existing `models/`, `model/`, `data/`, `examples/` frozen artifacts and original research. New data, model versions, protocols, budgets and receipts go under `live-v2/`; new Python modules may live under `deadlock_live/v2/`. Do not retrain or overwrite the historical bundles. Reproduce all 600 saved ICT324 predictions exactly after integration. Preserve the brown Deadlock theme. Local application only; public deployment is separate. No Jarvis or skill edits. Never request API keys in chat, print credentials, or collect Steam names/IDs when hero/team/slot suffices.

## Delegation

Use `agy` CLI, explicitly pinning `gemini-4-argon-high` for API/ML implementation and `claude-sonnet-5-5-high` for independent methodology/code/browser review. The latter may implement a disjoint UI task and be cross-reviewed independently afterward. Give exact paths, bounded stages and compact handoffs. Use file tools and browser tools; do not loop on shell permission denial, change global permissions, or use blanket permission bypass. Codex may run scoped commands and return receipts for Agy to review. A successful CLI exit with denied actions is not successful implementation. Avoid repeating broad recursive searches or reading entire datasets into model context.

## API capability audit and feature support

Inspect current `https://api.deadlock-api.com/openapi.json`, `/v1/matches/demo/schema` (including relevant match-specific schemas), and upstream `deadlock-api/deadlock-api` parser code. Verify actual values against completed-match and current-broadcast data. Schema presence alone is not proof of functioning live fields.

Candidate fields observed during planning include controller global respawn time, health, unspent souls, item ID and packed upgrade arrays; pawn life state, death/respawn timestamps, health and ability handles. Controllers can point to observer pawns during death: use a verified stable controller-to-hero join and retain entity-generation/identity checks. Do not invent field names, packed bit layouts or timing units. Verify clock basis and pauses. Preserve six distinct players per side and existing game-clock semantics. Retain stream latency fixes: narrow projections, no live SQL aggregation/order buffering or sampling that loses state changes. Reuse one resolved broadcast URL across streams and respect 429 Retry-After/stream quotas.

Expose validated per-player alive/dead status and remaining respawn seconds; team alive count, respawn totals, and unavailable economy from dead players; current owned/equipped inventory, verified count/value/tiers and unspent souls. Track availability explicitly. Unknown is not zero, alive, or an empty inventory. Handle deaths, respawns, pawn replacement, pauses, reconnects, purchases, sales, upgrades and consumed components causally. If exact numbered inventory slots cannot be established, display verified owned inventory with slot positions unavailable. Document limitations rather than fabricating slots.

Share the same historical/live feature definition. Only observations at or before each timestamp may enter a feature row. No final totals, future events, remaining match duration, post-game information or final item loadouts in earlier rows.

## Data and model protocol

Reuse compatible caches first. Start with a 20-completed-ranked-match pilot to verify semantics, coverage, cost and storage. Then target at least 500 completed ranked histories, including short games, sampled approximately every 5 seconds while ongoing. Do not reuse the old >20-minute survival filter. Keep each match wholly in one chronological partition: 60% fitting, 10% tuning, 10% calibration, 20% final test. Freeze the protocol before final evaluation. Use unique match counts and match-level uncertainty, not independent-row confidence.

HARD CAP: at most 20,000,000,000 bytes of additional training-data downloads, tracked by a durable resumable ledger including failed/retried response bodies and excluding cache hits. Bound every network request/stream; stop before exhausting the cap. Record the accounting basis and both downloaded and on-disk sizes. Prefer hosted narrow historical SQL extraction over raw-demo downloads where correct and practical. Do not expand beyond the pilot before its evidence is reviewed. No hidden/background unaccounted downloads.

Compare regularized logistic regression (C=0.1,1,10) and histogram gradient boosting (max_leaf_nodes=15 or31, max_iter=200, learning_rate=.05, l2_regularization=1, early_stopping=False; fixed seed42 where applicable), plus class-prior and soul-lead baselines. Elapsed match time is a predictor alongside existing economy/KDA and verified death/respawn/inventory features. Select by tuning-set Brier score; ties favor logistic regression. Fit sigmoid calibration on the separate calibration partition. Evaluate final test once without test-driven tuning; deterministic reproduction later is allowed. Report Brier/log-loss/discrimination/calibration, unique matches and time-band coverage/uncertainty. Include death/respawn and inventory ablations and negative results. Keep models/protocols/features/manifests versioned under live-v2.

The original rolling 15-minute model is NOT a valid substitute. Do not manually subtract heuristic death/item penalties from frozen scores. Insufficient data/coverage must leave the new candidate explicitly experimental and the full goal incomplete, with the exact blocker recorded.

## UI, coaching, names and roles

The new time-aware estimate becomes the primary live display, updating every five observed seconds and promptly after verified death/respawn/inventory changes. Show the coached team's estimate and the opponent complement, names, observed timestamp, freshness, model version and coverage. Keep the old9/15/20 results as historical comparisons, and keep12-minute comeback separate. Suppress current actionable advice on stale/incomplete telemetry. Spectator delay remains explicit.

Centralize display labels: team_a/live2/metadataTeam0 = `Hidden King`; team_b/live3/metadataTeam1 = `The Archmother`. Preserve numeric IDs/targets and frozen artifact contents. Remove literal-name comparisons that could swap sides; support old saved-session labels through aliases without rewriting them.

Preserve existing role IDs `m1_carry`, `spirit_damage`, `initiator`, `support`, `split_pusher`. Add `frontline`, `healer`, `peel`, `crowd_control`, `assassin_flanker`, `poke`, `wave_clear`, `objective_damage`, `roamer`. Role labels: Frontline, Healer, Peel, Crowd Control, Assassin/Flanker, Poke, Wave Clear, Objective Damage, Roamer. Use accessible searchable selection and selected-role pills, nonexclusive assignments, clearing, stable keyboard focus, failure/race handling and match/hero identity scoping. New tags must inform appropriate coaching assignments, not be unused decoration. Do not infer roles from souls or put manual roles into ML without historical labels.

Coach-defined per-hero core-item milestones: coach selects intended items and an optional expected completion time; no deadline means incomplete, not late. Distinguish saving from ownership; item count alone is not a power spike. No claims that buying an item causes a fixed percentage win increase. Do not assign active tasks to dead players. Identify possible numbers-advantage windows, but require in-game confirmation for unobserved positions/objectives/cooldowns.

## Completion receipts

Tests must cover death/respawn/pause/identity transitions, missing data, reconnects, purchase/sale/upgrade/unknown items, milestone behavior, causal extraction, grouped partitions/calibration and feature use, >20-minute continuous inference, team mapping, all14 roles, keyboard/failed saves, staleness and desktop/mobile layout. Preserve600 historical prediction parity and frozen hashes. Provide a recorded example and a separate actual live-broadcast demonstration. Clearly distinguish unit tests, synthetic scenarios, recorded evidence and actual live evidence. Update README, HANDOFF, integration wiki, model card and reproducible verification report. Completion is the implemented evaluated new system, not scoreboard fields or relabeled experimental scores.
