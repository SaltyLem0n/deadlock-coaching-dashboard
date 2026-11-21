# Winner checks and recorded replay controls

Implemented and checked on **20 November 2026**. The dashboard shows the actual match winner separately from the predicted winner, then grades the captured 9/15/20-minute calls. Recorded playback has Pause/Resume controls.

## Using the controls

Start either recorded demo, then select **Pause replay** to freeze the replay clock, observations, charts and checkpoint capture. **Resume replay** continues from the next unprocessed frame. Coaching settings and captured predictions remain intact. Stop collecting ends the replay; starting another demo creates a new session.

The recorded winner stays hidden until natural playback completion. Stopping early or encountering an error keeps it hidden. Playback completion is the end of the saved recording, not proof that the last displayed clock is the actual match-ending time: the sparse research demo ends at its saved 20-minute snapshot.

The **Actual match winner** panel compares six possible calls: the original ICT 324 checkpoint and the experimental continuous model at each of 9, 15 and 20 minutes. Correct/Incorrect requires a verified final winner. **Not captured** means that a cutoff was missed or required data was unavailable; it is not scored as an incorrect prediction. The sparse research demo lacks the life/item inputs required by the continuous model, so those three calls legitimately remain uncaptured.

## Random recorded matches

**Play random recorded match** adds a shuffled library alongside the two fixed demos. At the 20 November check it contains **394 saved development matches lasting beyond 20 minutes**, with wins for both teams. It excludes the continuous model's 100 final-test IDs and does not select by prediction success. Consecutive selections avoid the current match where alternatives exist. Random draws can still produce the same winning team; they do not force alternation or guarantee different model correctness.

The recordings play directly from the existing normalized local files; no extra downloads or duplicate full recordings are needed. Source metadata and its exact file hash verify each recording's final label. Invalid or inconsistent labels are rejected before replacing the current session. Pause/Resume, checkpoint freezing and result hiding work as for the original demos. Games with missing fresh frames may show Not captured.

These are development-data demonstrations, not independent performance evidence. The library's availability/count is exposed by `GET /api/recordings`; `POST /api/playback` accepts `fixture: "random"`. The API does not accept arbitrary fixture paths or reveal the selected winner before playback completion. If local recordings are unavailable, the fixed demos remain usable.

Original checkpoint decisions retain their saved thresholds, including 0.45 at 9 minutes. Continuous calls use the latest issued, available prediction at or before the cutoff, no more than five seconds old; Team A is selected at probability >= 0.5. Calls are frozen when the clock crosses the cutoff. Later frames cannot replace them. The 12-minute comeback model answers a different question and is not graded as a winner checkpoint here.

## Live results

Live matches remain pending until the provider returns a consistent completed team-win record for that match. A stopped or disconnected feed never establishes the winner. A single server worker checks every 60 seconds for up to two hours; **Check result** is available afterward or for a retained, stopped live session, subject to cooldowns. Once the outcome is verified, collection and further prediction capture stop while existing calls remain visible.

Each result request is bounded to 65,536 decoded bytes and uses the existing combined API/browser download cap and durable ledger. Verified results are cached; pending responses are not. Errors, conflicting records, rate limits and exhausted budgets leave the winner unverified. A late response cannot attach to a replacement session.

The two fixed recorded labels are stored in `examples/recorded-results.json`, bound to exact fixture hashes and saved source hashes. Random recordings use validated metadata from their canonical saved source file and hash those bytes at load time. Result labels and comparison receipts are separate from model inputs and the original prediction artifacts. Sessions save `winner-calls.json` and `winner-evaluation.json` as appropriate.

## Local interfaces

| Interface | Behavior |
| --- | --- |
| `GET /api/state` | Adds `session_id`, `playback`, `match_result`, `result_check` and `prediction_checks`. Hidden recorded outcomes are omitted. |
| `POST /api/playback/control` | Body: `session_id` and `action` (`pause` or `resume`). Recorded playback only. |
| `POST /api/result/check` | Body: `session_id`. Requests a live final-result check without changing model predictions. |

Stale session identifiers return 409. Invalid actions/modes and premature repeated checks return 400. Existing same-origin checks continue to apply.

## Verification evidence

- **173 application tests passed**, including 18 new winner/replay tests: all three replay formats, atomic pause, scoped API controls, session replacement, stopped/in-flight lookups, threshold decisions, missing results, byte caps, cooldowns and transient/persistent save failures.
- Desktop (1440×960) and mobile (390×844) browser checks verified hidden outcomes while paused, keyboard resume, result reveal, correctness badges and horizontal table access without page overflow. No browser console errors were observed.
- A real bounded lookup for completed match 139032895 verified Hidden King from provider metadata and consumed **127 decoded bytes**. This verifies a completed-match response, not the future publication delay for an ongoing match.
- Research playback showed incorrect 9/15-minute calls and a correct 20-minute call. The dense recorded comeback match captured all six calls and graded all six incorrect against its saved winner. These demonstrations are not an aggregate accuracy estimate.
- An initial zero-delay stress replay hit a Windows file lock. Bounded atomic-save retries and a clean error state were added; the repeated dense replay completed. Save errors do not reveal unfinished recorded results.

See the [verification receipt](../validation/winner-replay-qa/verification.json), [provider check](../validation/winner-replay-qa/provider-check.json), [dense replay result](../validation/winner-replay-qa/dense-final-state.json), and [desktop](../validation/winner-replay-qa/screenshots/finished-desktop.jpg) / [mobile](../validation/winner-replay-qa/screenshots/finished-mobile.jpg) screenshots.

The later [random-library verification](../validation/random-recordings-qa/verification.json) records **180 passing application tests**, two different browser-selected matches, inherited replay/result controls, and protected-artifact checks.

The updated instance for this session is available at `http://127.0.0.1:8766/`. The existing older instance on 8765 was left running after automatic approval review rejected stopping it. A future normal launch with `Start.ps1` loads the updated code once 8765 is free. No public deployment, model retraining or research-paper changes were made.
