# Implementation task — ICT 336 Deadlock coaching integration

Implement now in this project: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.
The user explicitly requested Antigravity do the coding, with Codex independently reviewing and testing afterward.
Read HANDOFF.md and wiki/live-coaching-integration.md for background; their completion claims are not substitutes for verification.

## Protect existing research

ICT 324 source `D:\SCHOOL DOCs\ICT 324\Deadlock Project` is read-only. Preserve all frozen model/data artifacts under models/, model/, data/, and original research sources byte-for-byte. Do not refit models or alter final-test results. No deployment, deletion of the old standalone folder, Jarvis edits, skill edits, unrelated changes, or new paid/API services. Never read or expose API keys. Use existing `.venv` from the standalone folder until the dedicated project environment is ready. Do not stop unknown processes.

## Required behavior fixes

1. In ComebackModel, require valid complete 9:00 and 12:00 observations (observed at or within 1 second before each cutoff; never after). Missing/invalid history must yield unavailable with an explicit reason, not zero-filled change. Equal souls at12 is not applicable, without invented 50%. Keep same trailing side for the 9→12 deficit change, including lead reversals. Expose availability status/reason to UI while retaining valid result fields.
2. Replace arbitrary earlier-checkpoint selection with a bounded rolling buffer of complete player snapshots sampled every5 seconds. For coaching's 180-second trend select an observation at/before current−180 within5 seconds; absent coverage => null/unavailable. Sparse recorded playback must not call a5-minute change a3-minute change. No future data. Show actual observation interval. Do not label cumulative KDA as recent momentum.
3. Role tags start unassigned. Remove soul-rank role inference and silent fallback role selection. Cleared tags remain cleared; missing role is visibly unassigned, without inventing hero assignments. Manual tags are nonexclusive. Scope roles to match/mode/player-slot/hero identity; preserve same-match reconnects only when identities still match, reset on new match and identity changes.
4. At most ONE primary recommendation: economy recovery first when its existing numeric rule applies, otherwise map trade when its numeric rule applies. Fight is always conditional on coach-confirmed target isolation and available abilities. Clearly distinguish observed soul/KDA evidence from conditions not observed (positions, objectives, items, cooldowns, enemy rotations). No claims that an action is proven to cause wins or that a numeric deficit is guaranteed offset. Remove unsupported generic game advice such as wards. On stale/error/stopped live feeds suppress active actionable calls and label observations historical; frozen checkpoint results remain visible. Recorded playback remains explicitly playback.
5. Preserve keyboard focus/pressed state in role editor across the1.5-second refresh; do not rebuild focused buttons on every render. Handle failed/racing role requests clearly.

## Deadlock theme — explicit user requirement

Codex has already staged five required font/image assets in web/assets/ with their original hashed filenames and SOURCE-ATTRIBUTION.md. Read-only CSS and manifest copies are in runtime/theme-reference/. You can use these workspace-local copies without shell commands or access escalation.

Match `https://saltylem0n.github.io/deadlock-early-game/results.html`, NOT the current blue/white dashboard.
Use local read-only reference `D:\SCHOOL DOCs\ICT 324\Deadlock Project\website`: results.html, styles/research.css, styles/03-site.css, assets/, ATTRIBUTION.md and ui-asset-manifest.json. Reuse only necessary local font/background/art assets by copying into this project's web/assets; preserve attribution. The reference uses dark brown (#241c16) layered panels, muted bronze borders, warm pale text, Valve Occult headings, Inter body, and the Broadway city background. Inspect actual tokens/fonts and reference before coding. Adapt a readable coaching desk with wiki-inspired masthead/navigation, prominent latest-checkpoint result, distinct12-minute result, Amber/Sapphire scoreboard, playbook and role editor. Maintain existing functionality and IDs or update their bindings. Self-host assets; no remote runtime dependencies. Serve them safely with correct MIME and CSP including local fonts. Responsive desktop1440×960/mobile390×844, no horizontal page overflow, readable contrast, visible focus, reduced motion. Keep experimental estimate collapsed/off by default. Add a brief design rationale to completion notes.

## Setup/startup and documentation

Create a dedicated local .venv with the verified runtime dependencies; keep already exported model artifacts unchanged. Setup should install dependencies and verify existing bundles by default; re-export/rebuilding example must be explicit opt-in, not automatic. Detect occupied startup port with actionable guidance, distinguishing this app from old standalone; do not silently open an old app or kill unknown processes. Keep old folder as rollback. Update README, HANDOFF and integration wiki with changes and verified vs unverified status.

## Tests and completion receipt

Add focused regression tests for missing/invalid/future history, ties, lead reversals, sparse3-minute coverage, cleared/multiple roles, different-match reset/identity change/same-match reconnect, single-primary/conditional fight, stale feed suppression, asset serving/traversal, and startup/setup preservation as appropriate. Run existing and new tests and model integrity checks. Preserve ICT324600-prediction parity. Do not fabricate fresh-live validation; playback is not live evidence.

Write `ANTIGRAVITY_DONE.md` only when finished: changed files, exact commands/results, remaining limitations, environment interpreter, and any requested user action. Codex will review source, repeat parity checks, and perform browser QA. Do not declare UI verified without rendered evidence. Continue autonomously through implementation and failures within this scope.
