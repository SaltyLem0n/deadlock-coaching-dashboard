# Dashboard scrolling and playback controls

Implemented and checked on **21 November 2026**. The dashboard keeps controls reachable while scrolling, adds a mobile Controls drawer, and provides connection feedback without changing the prediction models or backend APIs.

## Using the updated interface

- **Desktop:** scroll over the left controls panel to scroll it independently. Scrolling the main dashboard preserves the controls panel's scroll position. The panel fits below the actual sticky header, including when the header wraps.
- **Phones and narrow windows:** select **Controls** in the header to open the drawer. It scrolls internally and closes using Close controls, Escape or the backdrop. Background scrolling is locked while it is open. Typed values survive opening, closing and switching between mobile and desktop layouts.
- **Recorded playback:** the bottom-right Pause replay / Resume replay control stays available while browsing the dashboard. It uses the same session-scoped action as the sidebar control. Both labels and pending states stay synchronized. It is hidden for live matches and inactive/finished recordings.
- **Back to top:** appears after scrolling the main page beyond 300px and returns that page to the top without resetting sidebar scroll. Reduced-motion settings use an immediate scroll.
- **Persistent status:** the header shows the current match, actual observed game time, and live/recorded/paused/stale state. A paused recording is never labelled live because its data remains on screen.

## Connection feedback

Connect shows immediate loading feedback, followed by finding-broadcast, waiting-for-telemetry or reconnecting text from the existing server state. Duplicate Connect requests are prevented. Stop remains available, including while the initial POST acknowledgement is pending.

After 15 seconds the interface explains that provider data is still pending; this is not an artificial timeout. Rate limits show a static quota/retry message rather than an indefinite spinner. Errors remain visible near the controls. Receiving telemetry stops the connection spinner even if the continuous model remains gated. Switching to recorded playback clears obsolete connection feedback.

The spinner and status text do not invent progress percentages or imply that a prediction is available. The clock uses the observed match timestamp. Loading animations respect reduced-motion preferences, and clock updates are separate from polite status announcements.

## Implementation and verification

AGY Gemini 4 Neon supplied the HTML/CSS layout changes. Codex implemented the JavaScript integration, reviewed accessibility labels and asynchronous actions, and performed browser verification. The work uses the existing brown theme, typography and local assets. No packages, public deployment, data acquisition, training, model activation or research-paper edits were required.

**185 application tests passed**, including JavaScript behavior checks for presentation states, duplicate requests, delayed-POST cancellation, replay session races and reduced-motion scrolling. All **30 protected/current backend and research artifact hashes** matched the pre-change snapshot.

Browser checks covered 1440×960, 1280×720, 390×844 and the 920/921px breakpoint. The original sidebar wheel test moved the main page 720px while sidebar scroll stayed at zero. After the fix, it moved the sidebar approximately 533px while the main page remained at zero. Main scrolling preserved sidebar position. Drawer focus containment, dismissal, focus return, input preservation and background locking were checked. A background-scroll leak found during review was corrected by locking both root and body scrolling.

Floating pause/resume was checked on fixed and random recordings, including random match 139650165. The clock remained frozen while paused, and the actual winner remained hidden. Desktop/mobile buttons, persistent status, Back to top, visible errors and mode changes were checked without unexpected browser console errors.

Connection phases were verified using **offline synthetic fixtures**, not a live provider connection. Reduced-motion CSS was inspected and the immediate-scroll branch was exercised in Node; the user's OS/browser motion preference was not changed. These UI tests establish no new model-accuracy or live-latency result.

Evidence:

- [Verification receipt](../validation/ui-usability/verification.json)
- [Desktop overview and floating replay control](../validation/ui-usability/screenshots/desktop-controls-overview.jpg)
- [Mobile Controls drawer](../validation/ui-usability/screenshots/mobile-controls-drawer.jpg)
- [Mobile floating controls](../validation/ui-usability/screenshots/floating-replay-mobile.jpg)
- [Offline connection loading](../validation/ui-usability/screenshots/connection-loading-offline.jpg)
- [Before/after sidebar scroll measurements](../validation/ui-usability/screenshots/after-scroll.json)
- [Offline test server](../validation/ui-usability/preview_server.py), with fixture IDs 1001–1008

The existing app on `http://127.0.0.1:8766/` serves the updated HTML, CSS and JavaScript. Refresh an already-open tab to load the changes; no backend restart is required for this update.
