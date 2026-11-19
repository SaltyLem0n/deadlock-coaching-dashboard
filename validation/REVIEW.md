# Verification review — 18 November 2026

## Assessment

The application is ready for live checkpoint inference on an available standard 6v6 broadcast. Access to the user's target match **139556099 remains unverified** because the anonymous provider spectate quota is cooling down. The main dashboard retains that target in its queue. Public-match results below are not presented as that match's predictions.

## Research reuse

- Exported the original three primary configurations on the original 639 fitting matches.
- Reproduced all 600 saved held-out scores and decisions: 127/200 at 9 minutes, 136/200 at 15 minutes, and 136/200 at 20 minutes.
- Independently checked the live feature adapter against reconstruction of 3,000 refined rows and 150,000 feature values from 1,000 original matches. All matched.
- Verified that original `clean_matches.csv`, `frozen_protocol.json`, `run_final.py`, and `final_data.py` hashes remain unchanged. The app's copied dataset and protocol match their sources.

Evidence: `models/manifest.json`, `validation/research-parity.json`, `validation/source-preservation.json`.

## Actual live operation

Public match **139563911** supplied a complete 12-player hosted stream. The original 15-minute model predicted Amber Hand with an Amber model score of 0.534019845593022; the 20-minute model predicted Sapphire Flame with an Amber model score of 0.31. Each checkpoint used an observation 0.09375 seconds before its target. The 20-minute primary model used the actual earlier 15-minute soul observation, including after reconnecting.

The raw player/clock events, captured snapshots, resumption sources, and prediction features remain in the corresponding `sessions/139563911-live-*` folders. `validation/live-network-139563911.json` records the two live checkpoint results.

Live testing exposed batching delays when tick sampling was performed inside the hosted SQL query. Sampling now takes place after reception. Subsequent dashboard health observations show advancing match time, 12 players, and receipt ages below one second during the recorded observation window; this is time since receiving a spectator update, not latency from the actual game. See `validation/ui-live-health.json`.

## Automated and interface checks

31 tests passed. They cover causal cutoffs, late joins, missing/duplicate player data, spectators, pause/time calculations, real elapsed growth intervals, frozen thresholds, recorded research prediction parity, safe checkpoint resumption, queued cancellation, SSE parsing, client sampling, provider limits, relay startup, and local HTTP controls. The reusable Codex skill passed its validator. JavaScript syntax and Python compilation checks passed.

The browser showed real player rows and live checkpoint calls without JavaScript errors. The interface distinguishes recorded playback, experimental current-time estimates, unavailable checkpoints, and stale data. It displays the uncalibrated-score note next to checkpoint results.

## Limits on interpretation

- These checks establish data processing and inference behavior, not a new estimate of live prediction accuracy.
- Scores remain uncalibrated. The original threshold-based call is preserved, including the 9-minute threshold of 0.45.
- Near-cutoff live observations are labelled with their actual timestamp and lag; they are not claimed to be exact historical frames.
- The optional continuous estimate applies the 15-minute model outside its evaluated timing. It remains labelled experimental.
- Provider availability, match coverage, quotas, and spectator delay affect live access. Missing earlier observations are not filled using future data.

## Outstanding live check

Confirm actual player/clock rows and an observed prediction for **139556099**, or a later match provided by the user if it ends before access becomes available. Use the running main dashboard's `/api/state` and actual worker/process state for progress; the queued status file alone is not proof that work is running. Do not mark the friend-specific check complete based on the public test or recorded playback.
