# Development Log

## 19 November 2026 — current evidence index and research handoff

- Added the [current research/model/data status](research-and-model-status.md) and [ICT 324 paper-review handoff](ict324-paper-review-handoff.md). The earlier entries below are dated history; they do not describe the latest application state.
- Continuous live-v2, item/unspent decoding, verified life/respawn, Hidden King/The Archmother names, 14 roles, item intentions, team readiness and saved live/recorded demonstrations are now documented. Saved completion evidence includes 195 application tests; this documentation check did not rerun that suite. The model remains locally experimental and did not beat the soul-lead logistic baseline.
- The dedicated code-and-evidence notebook has 46 cells, 23 executed code cells and zero saved errors; Section 19 covers the separate development-only 20-minute comeback test. The released 12-minute model and original ICT 324 benchmark remain unchanged. See the status page for targets, cohorts and exact metrics.
- The newer `ldo-v1` collection reports 518 matches and a frozen combined 1,018-ID protocol (612/102/102/202). Completed evaluation results were not present at this check. Its full objective feature set is offline-only because the live probe did not establish Shrine state/history on a mid-game join. Data collection is not a successful-model claim.
- Consolidated project location remains `Final Projects\Deadlock Coaching Dashboard`; the obsolete duplicate folder has been removed. Earlier Render/GitHub entries describe the deployment plan, not current public hosting proof.
- ICT 324 completed the [paper-impact review](../../../../ICT%20324/Deadlock%20Project/ICT336%20Evidence%20Paper%20Review.md): it recommends a short Discussion/Limitations addition and optional feature-scope sentence, retaining the existing benchmark and separate ICT 336 studies. Its Guardian/Walker follow-up is already in the current paper. Proposed wording is saved in the review; no manuscript, model or data changes are part of this wiki update.

## 18 November 2026

- Integrated the **Deadlock Live Predictor** (`deadlock_live/`, `models/`, `web/`, `tests/`, `scripts/`) into `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard` so **Predicting Comebacks in Ranked Deadlock** combines the live spectator collector, the refined ICT 324 match-winner checkpoint models (9:00 RF @ 0.45, 15:00 LR @ 0.50, 20:00 RF+growth @ 0.50), the ICT 336 12:00 Logistic Regression comeback model (`model/comeback_pipeline.joblib`), and explainable role-tagged coaching advice (`deadlock_live/coaching.py`). [Integration details](live-coaching-integration.md)
- Completed the repair and Deadlock Wiki dark-brown theme pass: strict 9:00/12:00 comeback validation (explicit unavailable/not_applicable states, no zero-fill, no invented 50%, lead-reversal preservation), bounded 5-second rolling snapshot buffer for strict 180–185s trends, unassigned-by-default identity-scoped role tags, single-primary playbook priority with always-conditional fight and explicit observed vs. unobserved separation, stale/error/stopped live suppression with historical labeling, focus-preserving role editor with race/error handling, self-hosted Deadlock Wiki brown theme with safe `/assets/` serving and `font-src 'self'` CSP, non-destructive `Setup.ps1` verification defaults, and port-occupancy detection in `Start.ps1`/`server.py`.
- **Independent Codex review completed:** 50 tests passed; 3,000 rows / 150,000 feature values and all 600 saved ICT 324 predictions reproduced exactly; the 15 protected artifacts are unchanged. Setup/startup and desktop (`1440×960`) / mobile (`390×844`) browser checks passed, including keyboard focus, failed/rapid role updates, and synthetic late/tied/stale cases. Codex corrected late-join wording, wrapped mobile tabs, removed the obsolete default match ID, linked attribution, and pinned SciPy. The integrated app now runs on the normal port 8765 after retiring only the verified failed legacy listener. Fresh live streaming remains unverified. [Review evidence](../validation/INTEGRATION_REVIEW.md).

## 16 November 2026

- Recorded GitHub as the source repository and Render as the public host for the dashboard that runs the frozen 12:00 model. The ICT 336 deliverables include both URLs. [Course brief](../../ICT336_Project_Brief_EN.pdf)

## 12 November 2026

- The project owner confirmed the professor approved competitive Deadlock and recommended an F1-style ML dashboard. The first user is a coach or shot-caller practicing comeback decisions.
- The project owner approved coach-editable tags for M1 carry, spirit damage, initiator, support and split pusher.
- The live roster probe matched all 12 player slots in match 135942041 to hero names. A separate check of 12 recent completed ranked matches found 12 exact minute-15 frames, 12 final winners, 12 match rank values and two comebacks.
- The timing analysis found the largest early gain in the simple soul-leader rule between 9:00 and 12:00 on 45 matched games. [Timing results and limitations](snapshot-timing.md)
- Built a local interactive sketch with the extracted Deadlock Wiki brown theme, Inter, Valve Occult and its banner. The sketch includes a real match timeline, cohort leader results and three playbook examples. [Dashboard](../dashboard/index.html)
- Checked the dashboard in Chrome at desktop and phone widths. Snapshot changes updated the soul totals, chart and leader result. A checkpoint after the example ended showed a missing frame. Verified that the reused theme files match the extraction and that the wiki links resolve.
- Completed the 100-match ranked pilot requested in goal mode. The CSV contains 300 verified rows, and the offline rebuild reproduced it byte for byte. [Sampling and results](ranked-pilot-100.md)
- Collected 500 additional ranked matches with exact snapshots. Compared three checkpoints on five chronological validation days from the 400-match development cohort. At 12:00 the logistic model using the soul deficit and its recent change scored 0.1937 Brier, a 10.7% reduction from the dummy baseline. Reserved the newer 100-match cohort for final evaluation. [Dataset and validation](ranked-checkpoint-validation.md)
- Tuned logistic regression, random forest and histogram gradient boosting at 12:00. Selected logistic regression on development validation and froze the 10% relative Brier improvement target. Scored the frozen pipeline once on the 100 newer matches. It achieved 0.2165 Brier against 0.2508 for the dummy, a 13.7% reduction. [Model and final test](comeback-model.md)

## 11 November 2026

- Two community live spectator streams returned player souls, kills and deaths, with advancing ticks. The first rows arrived in roughly three seconds after connection and each probe ran for about 30 seconds. Gameplay-to-feed delay and private scrim access remain unmeasured.

## Open work

- Complete and independently review the versioned LDO-v1 experiment, including protocol/leakage checks, retained-frame eligibility, uncertainty and comparison with simple baselines. Add completed evidence to the notebook only after review. Do not activate an offline-only feature set for live use.
- Decide whether to apply the ICT 324 review's proposed short manuscript clarification; the review itself is complete, while paper edits are not part of this task. Preserve the original benchmark and keep the separate research populations explicit.
- Confirm current course deliverables and public deployment separately from the working local app and saved notebook. The original integration and evidence notebook are implemented; the dated 18 November open items are superseded.
- Have coaches review the playbook rules, abort conditions and role assignments. Verify the visibility and delay constraints for a private scrim before attempting live use.
- Keep new decisions and test results here, and update the matching wiki page when a project decision changes.
