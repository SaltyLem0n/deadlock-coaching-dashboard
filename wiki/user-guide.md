# ICT 336 Deadlock Coaching Dashboard — User Guide

> **App Title:** ICT 336 · Predicting Comebacks in Ranked Deadlock (`Deadlock Coaching Dashboard · ICT 336`)  
> **Access Mode:** Local computer only (`http://127.0.0.1:8765/` by default — not a public website)  
> **Model Status:** Experimental local prototype (`live-v2-20261119-ranked500`, `production_approved: false`)  
> **UI Verified Against:** Local recorded walkthrough on **20–21 November 2026 (Asia/Bangkok)**

---

## 5-Minute Quick Start (No Live Match Required)

Want to try the dashboard right away without waiting for a live Deadlock game or downloading new data? Follow these six steps:

1. Open PowerShell in the project folder:
   ```powershell
   cd "D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard"
   ```
2. Start the local server (leave this PowerShell window open while using the desk):
   ```powershell
   .\Start.ps1
   ```
   *(If port `8765` is busy, run `.\Start.ps1 -Port 8770` and open `http://127.0.0.1:8770/` instead.)*
3. Open `http://127.0.0.1:8765/` in your browser (or use the tab `Start.ps1` opens automatically).
4. In the left **Match connection** panel, click **Try recorded live-model demo** (plays completed Match `139652900` offline).
5. Watch the clock pass `12:00`, click **Pause replay**, and inspect **Continuous Live v2 estimate (Primary)** and **Class demo: soul lead and live-v2** side by side. Change **Focus team for playbook** to see the perspective flip.
6. Click **Resume replay** and wait until the replay reaches `39:20` (`Replay finished`) to see **Actual match winner** reveal `Hidden King won` alongside all six captured checkpoint checks.

---

## Table of Contents

1. [What the Dashboard Does](#1-what-the-dashboard-does)
2. [Start and Open the App](#2-start-and-open-the-app)
3. [Five-Minute Recorded Quick Start (Step by Step)](#3-five-minute-recorded-quick-start-step-by-step)
4. [All Three Recorded Playback Options](#4-all-three-recorded-playback-options)
5. [Connect a Live Match](#5-connect-a-live-match)
6. [Team Selection, Roles, and Coaching Playbook](#6-team-selection-roles-and-coaching-playbook)
7. [Read the Prediction Panels](#7-read-the-prediction-panels)
8. [Understand Evaluation Labels and Brier Scores](#8-understand-evaluation-labels-and-brier-scores)
9. [Read the Other Telemetry Panels](#9-read-the-other-telemetry-panels)
10. [Actual Match Winner and Captured Calls](#10-actual-match-winner-and-captured-calls)
11. [Troubleshooting Guide](#11-troubleshooting-guide)
12. [ICT 324 Classroom Presentation Checklist](#12-ict-324-classroom-presentation-checklist)
13. [Appendix: Optional Researcher and Developer Notes](#13-appendix-optional-researcher-and-developer-notes)

---

## 1. What the Dashboard Does

The **ICT 336 Deadlock Coaching Dashboard** is a local desktop web application built for a Deadlock coach, shot-caller, or class presenter. It turns match telemetry into live or replayed win-estimate readouts, frozen historical checkpoint calls, team readiness summaries, and explainable comeback prompts.

### Key Terms in Plain English

- **Souls:** Deadlock's in-game currency (recorded in the API as player net worth). Players spend souls on items and upgrades to grow stronger.
- **Local-only access:** The dashboard runs on your own computer at `127.0.0.1` (`localhost`). No other computer on the internet can connect to it, and it is **not** deployed as a public service.
- **Delayed live spectator broadcast vs. recorded playback:**
  - **Live mode** connects to a delayed Valve spectator broadcast for an ongoing match. Because broadcasts lag behind real-time gameplay, the displayed clock always shows the **received broadcast time**, not the exact instant inside the players' game client.
  - **Recorded playback** replays saved observations from completed matches already stored on your computer. It requires no live broadcast and makes zero new match downloads.
- **Local ICT 336 Coaching App vs. Public ICT 324 Research Website:**
  - This **local ICT 336 app** is the interactive coaching and live-prediction desk.
  - The separate **public ICT 324 research website** (`https://saltylem0n.github.io/deadlock-early-game/`) is a static academic showcase hosting our ICT 324 research paper, slides, technical supplement, and anonymized reproducibility packages.

![Standby overview of the local ICT 336 Deadlock Coaching Dashboard showing navigation tabs, Match connection controls, Coach focus selector, and Actual match winner table.](../docs/user-guide/screenshots/01-standby-overview.png)
*Figure 1: Standby screen (`http://127.0.0.1:<port>/`) right after launch. Notice the three recorded playback buttons on the left, including **Play random recorded match** with its loaded local library count (`394 saved matches`, checked 20 November 2026).*

---

## 2. Start and Open the App

### Prerequisites

- Windows with PowerShell and the existing project virtual environment (`.venv`) already installed inside the canonical project folder.
- **Canonical project folder:** `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`
- Existing local shared models/data configured in `shared-config.json` (`D:\SCHOOL DOCs\Deadlock Shared`).

### Normal Everyday Startup

1. Open a PowerShell terminal.
2. Change into the canonical project folder:
   ```powershell
   cd "D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard"
   ```
3. Launch the dashboard on the default port (`8765`):
   ```powershell
   .\Start.ps1
   ```
4. Wait for the terminal to print:
   ```text
   ICT 336 Deadlock Coaching Dashboard: http://127.0.0.1:8765/
   ```
5. **Keep that PowerShell window open** the entire time you use the dashboard. Closing the terminal stops the local server (`Ctrl + C` stops it cleanly when you are finished).

### When Port `8765` Is Already Occupied

`Start.ps1` automatically checks whether port `8765` is in use and **refuses to kill existing processes**. If another app or an earlier session already uses `8765` (or `8766`), launch a fresh instance on any free alternate port such as `8770`:

```powershell
.\Start.ps1 -Port 8770
```

To start the server without automatically opening a browser tab (helpful when preparing a clean presentation window):

```powershell
.\Start.ps1 -Port 8770 -NoOpen
```

Then open `http://127.0.0.1:8770/` manually in your browser.

> **Direct Python alternative** (uses the exact same tested virtual environment):
> ```powershell
> .\.venv\Scripts\python.exe -m deadlock_live serve --port 8765
> ```

### One-Time First-Machine Setup (Skip During Normal Use)

Only run `Setup.ps1` if `.venv` does not exist yet on a brand-new setup. By default, `.\Setup.ps1` creates `.venv`, installs `requirements.txt`, and verifies existing frozen bundles in place **without** overwriting frozen models or examples. Do **not** run `Setup.ps1` just to open the app for coaching or class presentations.

---

## 3. Five-Minute Recorded Quick Start (Step by Step)

This walkthrough uses the fixed **Try recorded live-model demo** fixture (completed Match `139652900`, `39:20` total duration) with zero live API calls.

1. **Start playback:** In the left **Match connection** panel, click **Try recorded live-model demo**.
   - The top-right status pill changes from `Ready` to `Recorded playback`.
   - The Match ID box displays `139652900`, and the **Observed match time** clock begins advancing rapidly through saved frames.
2. **Pause mid-match:** Wait until the clock passes `12:00` (for example, `13:44`), then click **Pause replay**.
   - The button changes to **Resume replay**, and the status reads `Replay paused — clock and observations are frozen`.
3. **Inspect both probability estimates at the same timestamp:**
   - Look at **Continuous Live v2 estimate (Primary)** (`Experimental` badge). In our verified capture paused at `13:44`, it shows **`Hidden King 42.4% · The Archmother 57.6%`** with the amber warning: *Experimental: held-out testing did not outperform the soul-lead baseline; use these estimates for testing.*
   - Directly below inside **Class demo: soul lead and live-v2** (`Same observed time 13:44 · Recorded playback (not live)`), compare:
     - **Soul lead (logistic):** `38.1%` (`Original test Brier ↓: 0.1733`)
     - **Live-v2 (experimental):** `42.4%` (`Original test Brier ↓: 0.2002`)
   - Check the two historical cards directly beneath: **Latest evaluated checkpoint · 9:00 (Random Forest)** (`The Archmother favored`, observed `8:59`) and **12:00 Comeback model (ICT 336)** (`Hidden King: 18.5% comeback`, deficit `3,038` souls at `11:59`).
4. **Flip the focus team:** Under **Coach focus** → **Focus team for playbook**, switch from `Auto (trailing team on souls)` to `The Archmother (Team B)`.
   - Notice the continuous bar and **Class demo: soul lead and live-v2** immediately re-orient to `The Archmother` with exact complement probabilities (`Soul lead 61.9%`, `Live-v2 57.6%` at `13:44`).
   - Switch **Focus team for playbook** back to `Auto (trailing team on souls)`.
5. **Confirm no early winner spoiler:** Scroll to **Actual match winner**. While playing or paused, it reads **`Winner hidden until playback finishes`**.
6. **Resume to completion:** Click **Resume replay** and let playback finish naturally at `39:20`.
   - The button changes to disabled **Replay finished** and the top-right status reads `Finished`.
   - **Actual match winner** now reveals **`Hidden King won`** and grades all six captured checkpoint rows (`9:00`, `15:00`, `20:00` for both ICT 324 and Continuous · experimental).

![Recorded live-model demo (Match 139652900) paused at 13:44 showing Continuous Live v2 estimate, amber experimental warning, Class demo soul-lead vs live-v2 table, 9:00 checkpoint card, and 12:00 comeback card.](../docs/user-guide/screenshots/02-recorded-demo-paused.png)
*Figure 2: **Try recorded live-model demo** paused at `13:44` (Match `139652900`, Auto focus on Hidden King). Both predictors in **Class demo: soul lead and live-v2** evaluate the exact same `13:44` observation (`38.1%` vs. `42.4%`).*

---

## 4. All Three Recorded Playback Options

The **Match connection** sidebar provides three distinct local playback buttons. None of them connects to a live broadcast or downloads new data.

| Button Label | Fixture & Cadence | Best Used For | Required Local Files | What Happens If Missing / Incomplete |
| --- | --- | --- | --- | --- |
| **Try recorded research match** | Fixed sparse ICT 324 research example (`examples/research-match.json`), ends at `20:00` | Showing classic ICT 324 `9:00 / 15:00 / 20:00` checkpoint calls | `examples/research-match.json` & `examples/recorded-results.json` | Continuous `live-v2` rows legitimately stay **`Not captured`** because this sparse example has no life/respawn/item feeds. |
| **Try recorded live-model demo** | Fixed dense completed ranked match (`live-v2/pilot-demo-match.json`, Match `139652900`, `39:20`) | **Quick Start & Classroom Demo** — exercises all panels (continuous, class demo, 9/15/20 checkpoints, 12:00 comeback, readiness, inventory) | `live-v2/pilot-demo-match.json` & `examples/recorded-results.json` | Displays an error message if the pilot file is missing (`Pilot recorded demo match is not available yet.`). |
| **Play random recorded match** | Shuffled local development library (`live-v2/cohort-500/matches/`, **`394 saved matches`** lasting `>20m` observed on 20 Nov 2026; excludes all 100 `live-v2` final-test IDs) | Exploring varied mid/late-game states without repeating the same single game | Local normalized development match JSON files | Button stays disabled with an unavailable hint if local library files are absent; fixed demos remain usable. |

### Important Rules for **Play random recorded match**

- **Development demonstration only — NOT an accuracy test:** These recordings come from the local development cohort (excluding the 100 held-out final-test IDs). Do not treat a winning streak or losing streak across random replays as new model evaluation evidence.
- **No forced alternation:** Shuffling avoids picking the exact match currently loaded when alternatives exist, but consecutive random draws can still share the same winning team or similar model outcomes.
- **Why some random matches show `Not captured` for ICT 324 checkpoints:** Look at Figure 3 below (random Match `139624486`, paused at `27:32`). Its saved 5-second frames landed at `8:57`, `14:57`, and `19:57`—more than `1.0` second before the exact `9:00 / 15:00 / 20:00` ICT 324 cutoff window—so the three **ICT 324 checkpoint** rows honestly show **`Not captured`** while **Continuous · experimental** (which accepts fresh predictions within 5 seconds of each cutoff) captured all three calls (`Awaiting result`). **`Not captured` never counts as an incorrect prediction.**
- **Pause/Resume & Hidden Winners:** Works identically to the fixed demos—the winner stays hidden until natural completion, and stopping early keeps it hidden.

![Random recorded Match 139624486 paused at 27:32 showing Winner hidden until playback finishes, Not captured badges for ICT 324 checkpoints, and Awaiting result badges for Continuous experimental calls.](../docs/user-guide/screenshots/08-random-recorded-match.png)
*Figure 3: **Play random recorded match** running Match `139624486` paused at `27:32`. Outcome remains hidden until completion; ICT 324 checkpoints honestly show `Not captured` when no frame falls within 1.0s before the exact cutoff.*

---

## 5. Connect a Live Match

Use live mode only when you have a real, currently active Deadlock match with a public spectator broadcast available. *(Note: No live probe or provider lookup was executed while writing this guide; steps below are verified from `web/index.html`, `deadlock_live/server.py`, and existing live-mode documentation.)*

1. In the left **Match connection** panel, type the numeric match ID from Deadlock into the **Match ID** box (digits only).
2. *(Optional)* Open **Connection options** if you need either advanced setting:
   - **Existing broadcast URL:** Paste a Valve broadcast URL if the match is already being spectated elsewhere.
   - **Deadlock API key:** Enter an optional API key and click **Use key for this session**. The key stays in server memory only—it is never written to disk or printed in logs.
3. Click **Connect live match**.
   - The local server resolves one broadcast URL and subscribes to narrow player-controller, player-pawn, game-clock, and isolated objective streams (respecting provider `Retry-After` headers and the combined 20 GB local download cap).
4. Monitor the **Observed match time** and freshness indicator in the header:
   - **Broadcast delay:** Spectator streams always trail live in-game action. Read every estimate at the **observed match time** shown on screen.
   - **Late joins & missed checkpoints:** If you connect after `9:00`, `12:00`, `15:00`, or `20:00`, earlier checkpoints cannot be backfilled from future data and will remain **`Not captured`** (or pending/unavailable).
   - **Private or unavailable matches:** Not every match (especially private lobbies or expired matches) publishes an accessible spectator broadcast. If no broadcast is available, the desk reports a notice rather than fabricating numbers.
5. Click **Stop collecting** when you want to end live streaming cleanly. Remember that stopping or losing the stream **never** determines who won the match (see Section 10).

---

## 6. Team Selection, Roles, and Coaching Playbook

### Stable Team Names & Focus Orientation

Deadlock displays teams as **Hidden King** (`team_a`, live team `2`, metadata `Team0`) and **The Archmother** (`team_b`, live team `3`, metadata `Team1`). Older ICT 324 papers called the same sides *Amber Hand* and *Sapphire Flame*—only the display names changed, never the underlying sides or scores.

Under **Coach focus** → **Focus team for playbook**, choose one of three options:

- **Auto (trailing team on souls):** Automatically focuses coaching prompts and probability bars on whichever team currently trails in total souls.
- **Hidden King (Team A):** Locks the desk perspective to Hidden King.
- **The Archmother (Team B):** Locks the desk perspective to The Archmother.

Switching the focus team flips the top **Continuous Live v2** bar, the **Class demo: soul lead and live-v2** estimate column, the **Team readiness summary** (`Coached` vs. `Opponent`), and the **Explainable comeback playbook** cards to the selected team's viewpoint.

![Focus team switched to The Archmother (Team B) while paused at 13:44, flipping Continuous Live v2 to 57.6% and Class demo Soul lead to 61.9% and Live-v2 to 57.6%.](../docs/user-guide/screenshots/03-focus-team-flipped.png)
*Figure 4: Switching **Focus team for playbook** to **The Archmother (Team B)** at the exact same `13:44` paused timestamp cleanly flips both estimates to exact complements (`61.9%` vs. `57.6%`, compared to `38.1%` vs. `42.4%` for Hidden King in Figure 2).*

### Hero Role Tags & Core-Item Milestones

Open **Coach role assignments & core-item milestones (14 searchable role tags)** inside the playbook section:

1. Find a hero on your coached team (every hero starts **`Unassigned`**).
2. Click **Edit roles** to open the searchable list of 14 non-exclusive tags: *M1 Carry, Spirit Damage, Initiator, Support, Split Pusher, Frontline, Healer, Peel, Crowd Control, Assassin/Flanker, Poke, Wave Clear, Objective Damage,* and *Roamer*.
3. Type to filter (for example, `front` or `heal`) and tick as many tags as fit that hero. Remove any tag by clicking its **`×`** button, or click **Clear all roles**.
4. *(Optional)* Click **Add core-item milestone** to track a target item with an optional `mm:ss` deadline:
   - A blank deadline means **incomplete (never late)**.
   - **Saving unspent souls ≠ owned item:** Having enough unspent currency does not mark an item owned until the hero actually purchases it.
   - Targets match exact current item IDs; they do not guess component substitutions.

> **Critical rule:** Manual role tags and core-item milestones customize the **coaching playbook desk only**. They are **never** fed into machine-learning models and **never** add or subtract manual win-probability bonuses. Dead heroes keep their role tags but receive no active playbook tasks until they respawn. Always confirm hero positions, lane waves, ability cooldowns, and enemy rotations in-game before calling any suggested play.

![Hero coaching card for Warden showing assigned Frontline role tag pill, Dead 16s status, observed inventory and unspent souls, searchable role editor, and Core-item milestones section.](../docs/user-guide/screenshots/06-roles-items-and-timeline.png)
*Figure 5: Hero card for **Warden** (paused at `13:44`) with assigned `Frontline ×` pill, `Dead · 16s` badge, `Owned: 7 items (Nominal value: 8,800 souls)` separated from `Unspent (not owned): 1,419 souls`, searchable 14-role chooser, and **Core-item milestones**.*

---

## 7. Read the Prediction Panels

The dashboard intentionally keeps **four different outputs** separate because they answer different questions, use different features, and run on different schedules:

| Panel in UI | Target & Who It Refers To | Timing | Important Interpretation Rule |
| --- | --- | --- | --- |
| **Continuous Live v2 estimate (Primary)** | Eventual match winner for both teams (`Coached team % · Opponent %`) | Continuous (~5s cadence + semantic updates) | **Experimental (`production_approved: false`)**. Uses 80 features (elapsed time, economy/KDA/growth, death/respawn, inventory/unspent). Suppressed whenever required live data is missing or stale—never invents a fallback `50%`. |
| **Class demo: soul lead and live-v2** | Same coached team's win estimate at the **exact same observed timestamp** | Synchronized to Continuous Live v2 | Compares the saved 1-feature **Soul lead (logistic)** baseline against **Live-v2 (experimental)** alongside their original 100-game test Brier scores (`0.1733` vs. `0.2002`). Both estimates withhold if data is stale/mismatched. |
| **Historical comparison · Latest checkpoint (ICT 324)** & **Evaluated checkpoint predictions** | Eventual match winner (Team A / Hidden King reference) | Frozen snapshots at `9:00` (Random Forest, thr `0.45`), `15:00` (Logistic Regression, thr `0.50`), and `20:00` (Random Forest + growth, thr `0.50`) | **Uncalibrated model scores — NOT calibrated win probabilities.** Always shown next to ICT 324's hard **Soul-lead rule**. Once captured at a cutoff, a call is permanently frozen. |
| **12:00 Comeback model (ICT 336)** | **Trailing team's recovery probability** (different target from fixed-side winner!) | Evaluated once at `12:00` (requires complete `9:00` & `12:00` frames within `1.0s` before each cutoff) | Scores only the team behind on souls at `12:00` using deficit and `9:00→12:00` change. Not graded inside the 6-row fixed-side winner table. |

### Advanced Experimental Preview (Off by Default)

At the bottom of the page sits a collapsed drawer: **Advanced: Experimental rolling 15-minute score preview (off by default)**. Turning on **Show experimental estimate** applies the ICT 324 15-minute Logistic Regression model to the current scoreboard outside `15:00`. Because timings outside `15:00` were never evaluated in the ICT 324 benchmark, leave this drawer off during standard coaching and classroom demos; it never supplies Continuous Live v2 numbers.

---

## 8. Understand Evaluation Labels and Brier Scores

- **This match's estimate vs. historical test Brier:**
  - The percentages inside **Class demo: soul lead and live-v2** (e.g., `38.1%` and `42.4%` at `13:44`) are forecasts for the **single match currently on screen**.
  - The right column (**Original test Brier ↓**) shows **historical probability error** measured across the 100 held-out matches in the original `live-v2` evaluation.
- **What Brier score means:** Brier score is **mean squared probability error**—**lower is better** (`0.000` is perfect; `0.250` equals an uninformative 50/50 coin flip).
- **Why the amber experimental warning appears:** In `live-v2`'s original 100-game held-out test, **Soul lead (logistic)** achieved **`0.1733`** Brier while full calibrated **Live-v2 (experimental)** scored **`0.2002`** (worse probability error). Therefore, `live-v2` remains strictly experimental (`production_approved: false`).
- **One game never proves accuracy:** Even if a model calls a single displayed match right—or gets all six checkpoint calls wrong, as happens in Match `139652900` (Figure 8)—a single game is an illustration of dashboard behavior, not a statistical benchmark.
- **Separate offline multi-date historical study (NOT active in this dashboard):** Our companion ICT 324/336 offline browser-bulk study (`1,200` disjoint multi-date historical games) showed lower calibrated Brier (`0.1821` vs. `0.1880`), driven by late-game (`30+m` / `40+m`) objective state that includes Shrines and Patron progress currently unavailable in live streams. That offline model is **not** silently active here. See [ICT 324 research extension](ict324-research-extension.md) for details.

---

## 9. Read the Other Telemetry Panels

### Observed Scoreboard & Evaluated Checkpoints

**Observed scoreboard** shows team total souls, cumulative match `K / D / A`, and all 12 heroes sorted by souls from complete 12-player frames. Directly below, **Evaluated checkpoint predictions** displays the three ICT 324 cards (`9:00`, `15:00`, `20:00`), clearly stating `Waiting for 15:00` or `Waiting for 20:00` until those timestamps arrive.

![Observed scoreboard for Match 139652900 paused at 13:44 showing Hidden King 69,267 souls vs The Archmother 73,719 souls and Evaluated checkpoint predictions with 9:00 captured.](../docs/user-guide/screenshots/04-scoreboard-and-checkpoints.png)
*Figure 6: **Observed scoreboard** and **Evaluated checkpoint predictions** paused at `13:44`. The `9:00` checkpoint is frozen from `8:59`; `15:00` and `20:00` wait until the clock reaches those cutoffs.*

### Team Readiness, Live Objectives & Conditional Playbook Warnings

- **Observed vs. Not observed scope boxes:** Always remind yourself what the feed can see (souls, cumulative K/D/A, verified life/respawn, unordered owned items, unspent souls) vs. what the coach must confirm in-game (hero map positions, wave locations, cooldowns, rotations).
- **Team readiness summary** (labelled `Recorded team readiness (last observed · not live)` during playback): Displays verified **`Alive`** count (`5/6`), **`Dead respawn total`** (`16s`), and **`Souls held by dead heroes`** (`10,219`). Dead heroes' souls are **temporarily unavailable combat economy**, not lost currency, and never apply a fixed percentage penalty. Missing telemetry stays **`Unavailable`** rather than showing `0`.
- **Owned items vs. unspent souls (in hero cards):** Owned items show count, nominal catalog value, and tier counts (`T1`–`T4`), unordered (numbered slot positions are unavailable). Nominal item value or ownership is **not** proof of a guaranteed power spike, and unspent souls are savings, not owned combat stats.
- **Live objectives (observed standing):**
  - During **recorded playback**, this panel legitimately displays **`Unavailable`** because saved player replay fixtures do not contain live objective SSE rows (`Core player freshness and model predictions are unaffected`).
  - During **live matches**, the isolated fourth objective stream reports **observed standing** Guardians, Walkers, Base Guardian statues, and Patron entity only. **Total losses stay unknown** (`Losses: unknown (completeness unverified)`) until full-map completeness is proven, and **Shrines** and **Patron phase** remain explicitly **`unavailable live`**.
  - **Conditional coaching warnings:** A structural warning (`Base defenses weakened`) appears only after a confirmed in-session Base Guardian destruction—it does **not** imply the Patron is vulnerable. Urgent defense advice is kept separate and fires only when objectives are tick-supported, player data is fresh and unpaused, an ally has `45s+` respawn left, and at least one verified enemy is alive.
- **Observed soul-gap timeline:** Plots `Hidden King − The Archmother` soul difference over observed match time (at `13:44` in Match `139652900`: `69,267` vs. `73,719`, gap `-4,452`).

![Explainable comeback playbook, Recorded team readiness showing Warden dead 16s with 10,219 souls, Live objectives showing legitimate Unavailable state in recorded mode, and playbook call cards.](../docs/user-guide/screenshots/05-readiness-objectives-playbook.png)
*Figure 7: **Explainable comeback playbook** paused at `13:44` showing dead-hero banner (`Warden (16s respawn)`), **Team readiness**, legitimately **`Unavailable`** **Live objectives** in recorded mode, and Primary/Secondary/Conditional call cards.*

---

## 10. Actual Match Winner and Captured Calls

The **Actual match winner** panel near the top of the desk separates **what the models predicted** from **who actually won**:

- **Six frozen calls compared:** Both **ICT 324 checkpoint** and **Continuous · experimental** are tracked at `9:00`, `15:00`, and `20:00`. Each call is permanently frozen when the clock crosses its cutoff—later frames never overwrite it.
- **Result badge meanings:**
  - `Waiting for checkpoint` — match clock has not reached this cutoff yet.
  - `Awaiting result` — prediction was captured, waiting for a verified final match winner.
  - `Not captured` — cutoff passed without complete/fresh required data (for example, late join, sparse research fixture lacking life/item feeds, or a 5s frame outside the 1.0s ICT 324 window). **Not captured is never scored as `Incorrect`.**
  - `Correct` / `Incorrect` — graded only once a verified final winner is confirmed.
- **Recorded playback rules:**
  - The recorded winner stays **hidden until natural playback completion** (`Winner hidden until playback finishes`). There is no early spoiler button.
  - **Pause replay** / **Resume replay** freezes and resumes the clock without clearing captured calls or coaching roles.
  - **Stop collecting** ends playback early and keeps the winner hidden; clicking any playback button starts a fresh session.
- **Live match rules & `Check result` button:**
  - Stopping or losing a live broadcast **never** establishes a winner.
  - The local server checks provider completed-match metadata automatically every 60 seconds for up to two hours (bounded to 65,536 decoded bytes per request under the shared download cap).
  - After automatic polling ends—or on a stopped live session—the **Check result** button lets you trigger a manual verification check, subject to provider cooldowns. Once a consistent completed `TeamWin` record is verified, live collection stops automatically while all captured calls remain visible.

![Completed recorded replay of Match 139652900 at 39:20 revealing Actual match winner: Hidden King won and grading all 6 frozen checkpoint calls as Incorrect.](../docs/user-guide/screenshots/07-completed-winner-reveal.png)
*Figure 8: Natural completion of Match `139652900` at `39:20` (`Replay finished`). **Actual match winner** reveals `Hidden King won`, transparently grading all six frozen early/mid-game calls (`The Archmother`) as `Incorrect`—illustrating a real comeback and why one game is not an accuracy metric.*

---

## 11. Troubleshooting Guide

Always respect unknown states, provider cooldowns, and download budgets. **Never** bypass API rate limits, reset download ledgers, disable safety checks, delete evidence receipts, or fabricate missing inputs.

| Symptom / Message | Likely Cause | Practical Next Step |
| --- | --- | --- |
| `Port 8765 is already occupied…` | An older predictor, another dashboard session, or another local service is listening on `8765`. | Open the existing URL only if `Start.ps1` confirms it is this integrated app, or launch a fresh instance on a free port: `.\Start.ps1 -Port 8770`. Do not kill unknown processes. |
| **Play random recorded match** is disabled | Local development match files under `live-v2/cohort-500/matches/` are missing or unreadable. | Use **Try recorded live-model demo** or **Try recorded research match**; verify `shared-config.json` and local folder paths. |
| `Pilot recorded demo match is not available yet.` | `live-v2/pilot-demo-match.json` is absent. | Use **Try recorded research match** or restore the local file from your project checkout (do not download new matches during a demo). |
| No live broadcast / `Connection failed` | Match ID is invalid, already ended, private, or has no published spectator stream. | Double-check the numeric Match ID; if you already have a Valve spectator URL, paste it under **Connection options → Existing broadcast URL**. Otherwise use recorded playback. |
| `Live continuous estimate unavailable` / stale banner | Missing required life/respawn/inventory fields, disconnected player controller, or paused/stale stream. | Wait for a complete fresh 12-player frame. The desk intentionally suppresses estimates rather than inventing `50%` or falling back to the 15-minute model. |
| `Not captured` on 9:00 / 15:00 / 20:00 rows | Joined live match late, sparse fixture lacks life/item inputs, or recorded frame fell outside the `1.0s` ICT 324 window. | Expected behavior—`Not captured` is honest missingness, not an error or incorrect call. |
| Clock appears frozen | Replay is paused (**Resume replay** visible) or the live match itself is paused / stream quiet. | Click **Resume replay** in recorded mode; in live mode wait for unpaused ticks (stale predictions stay gated automatically). |
| **Live objectives** shows `Unavailable` | You are in recorded playback (no live objective SSE rows), or the live objective stream hit lag/error/50 MB session allowance. | Normal in recorded mode. In live mode, core player predictions stay unaffected; total losses and Shrines/Patron phase remain unknown/unavailable. |
| Winner stuck on `Awaiting result` / `Pending` | Live match is still running, provider has not published final metadata yet, or the result provider returned a cooldown (`Retry-After` / HTTP 429). | Wait until after the displayed retry/cooldown window, then click **Check result** once the match finishes. Stopping collection never reveals a winner. |

---

## 12. ICT 324 Classroom Presentation Checklist

Use this compact checklist for **Slide 8 (`110 seconds`)** of the ICT 324 presentation (see ICT 324's `presentation-source/SPEAKING_NOTES.md` and `presentation-source/LOCAL_DEMO_RUNBOOK.md` for full narration cues).

### Before Class

- [ ] Confirm your speaker assignment and rehearse once with a physical timer (the 10-minute slide budget includes the demo).
- [ ] Launch a dedicated local dashboard port before your slot (`.\Start.ps1 -Port 8770 -NoOpen`) and open `http://127.0.0.1:8770/` in a clean browser window with no personal tabs or bookmarks visible.
- [ ] Confirm **Try recorded live-model demo** loads cleanly offline—make **zero** live broadcast lookups during the talk.
- [ ] Keep the slide deck's real-UI fallback captures ready (ICT 324 Slide 8 and Backup Slide B6) in case projector switching stalls.

### Live Classroom Walkthrough (~90–110s)

1. Click **Try recorded live-model demo** (Match `139652900`, offline recorded fixture).
2. Point out the amber **`Experimental`** warning (`production_approved: false`) and the **Class demo: soul lead and live-v2** table comparing both models at the **exact same observed timestamp** alongside their original 100-game test Brier scores (`0.1733` vs. `0.2002`).
3. Click **Pause replay** past `12:00`, toggle **Focus team for playbook** to show exact complement orientation, and point out **Actual match winner** staying hidden (`Winner hidden until playback finishes`).
4. State clearly that **role tags and core-item milestones** are coaching settings, not learned probability bonuses, and that **Live objectives** is legitimately `Unavailable` in recorded mode.
5. Click **Resume replay** through `39:20` (`Replay finished`) to reveal **`Hidden King won`** and explain why one comeback match demonstrates **application functionality**, not statistical validation or production model approval.

![Mobile 390x844 view of the local coaching dashboard showing zero horizontal page overflow and readable Match connection controls including Play random recorded match.](../docs/user-guide/screenshots/09-mobile-390px.png)
*Figure 9: Narrow-screen (`390×844`) responsive check of the latest UI (20–21 November 2026) confirming zero page-level horizontal overflow and clear vertical stacking.*

---

## 13. Appendix: Optional Researcher and Developer Notes

*(Skip this section during normal coaching or classroom operation.)*

- **Active experimental model pointer:** `live-v2/active-model.json` → `live-v2-20261119-ranked500` (`production_approved: false`, `activation_scope: "local_experimental_testing"`).
- **Local HTTP endpoints (same-origin loopback only, `127.0.0.1`):**
  - `GET /api/state`, `GET /api/recordings`, `GET /api/catalog`, `GET /api/item-catalog`
  - `POST /api/connect`, `POST /api/stop`, `POST /api/playback` (`fixture`: `"research"`, `"pilot"`, or `"random"`), `POST /api/playback/control` (`pause`/`resume`), `POST /api/result/check`, `POST /api/coaching`, `POST /api/experimental`, `POST /api/key`
- **Combined download budget:** Live result checks (max `65,536` decoded bytes/request) and live objective streams (default `50,000,000`-byte session allowance) coordinate with the durable combined 20 GB incoming-byte ledger.
- **Related documentation in this repo & ICT 324:**
  - [Project Wiki Home](Home.md) · [Winner checks and replay controls](winner-results-and-replay.md) · [Class demo comparison](class-demo-comparison.md)
  - [Live objectives](live-objectives.md) · [Items, respawn and timing](items-respawn-and-timing.md) · [ICT 324 research extension](ict324-research-extension.md)
  - Printable HTML & PDF copies of this guide: [docs/user-guide/index.html](../docs/user-guide/index.html) · [Deadlock Coaching Dashboard User Guide.pdf](../docs/user-guide/Deadlock%20Coaching%20Dashboard%20User%20Guide.pdf)
  - Verification receipt & source hashes: [docs/user-guide/verification.json](../docs/user-guide/verification.json)
