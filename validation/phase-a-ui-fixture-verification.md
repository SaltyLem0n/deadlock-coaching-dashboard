# Phase A UI Fixture Visual Verification

Date: 2026-11-20  
Server: `scripts/preview_ui_fixtures.py` (`http://127.0.0.1:8791/`, serving unmodified production `web/index.html`, `web/app.js`, and `web/style.css` against real `LiveObjectiveTracker.state_at_tick()` and `build_coaching_advice()` outputs for explicitly labelled synthetic local fixtures — not live matches).

## Defects Found & Fixed During Visual Verification

1. **Team-card DOM ID slug mismatch (`web/app.js`)**: `web/index.html` used hyphenated IDs (`live-objectives-team-a-*`, `live-objectives-team-b-*`) while `renderLiveObjectives` initially queried underscored IDs (`team_a`, `team_b`), leaving standing counts stuck at `—`. Fixed via `sideSlug = side.replace("_", "-")` and locked with a DOM-ID contract test in `tests/test_live_objectives.py`.
2. **Mobile sticky header anchor overlap (`web/style.css`)**: Added `scroll-margin-top: 96px` (desktop) and `144px` (`@media (max-width: 760px)`) on `#live-objectives-panel` so `/#live-objectives-panel` leaves the heading cleanly visible below the wrapped `126px` mobile topbar.
3. **Urgent-alert singular/plural copy (`deadlock_live/coaching.py`)**: Updated urgent message to conjugate `"remains"`/`"remain"` and `"hero is"`/`"heroes are"` accurately.

## Verified Results (Post-Fix)

- **Console errors:** `0` across all desktop (`1440×900`) and mobile (`390×844`) views.
- **Horizontal overflow:** `0` (`1424.7px <= 1440px` desktop; `375.3px <= 390px` mobile).

| Fixture Route | Viewport | Status Badge | Hidden King Card | The Archmother Card | Structural Warning | Urgent Defense Banner |
|---|---|---|---|---|---|---|
| `/fixture/active` | `1440×900` | `Observed standing · Aligned (tick 19968, 0.5s lag)` | `Observed standing` · `2 / 2 / 6 / Present` | `Observed standing` · `3 / 2 / 6 / Present` | Hidden | Hidden |
| `/fixture/retained` | `1440×900` | Amber `Retained · Not current (tick 7000, 203.1s lag)` | `Base defenses weakened (retained)` · `0 / 0 / 4 / Present` | `Retained (not current)` · `0 / 0 / 5 / Present` | Visible (labelled retained, tick `7000`, lag `203.1s`) | Strictly hidden (suppressed) |
| `/fixture/urgent` | `1440×900` | `Observed standing · Aligned (tick 19920, 1.3s lag)` | `Base defenses weakened` · `0 / 0 / 4 / Present` | `Observed standing` · `0 / 2 / 6 / Present` | Visible (`Base defenses weakened`) | Visible (`Urgent base defense check`, separated by `21px` gap) |
| `/fixture/urgent` | `390×844` | `Observed standing · Aligned (tick 19920, 1.3s lag)` | `Base defenses weakened` · `0 / 0 / 4 / Present` | `Observed standing` · `0 / 2 / 6 / Present` | Visible, stacked cleanly | Visible, stacked cleanly (`21px` gap; heading visible below sticky header) |
