# ICT 336 Deadlock Coaching Dashboard

The project supports a competitive Deadlock coach or shot-caller reviewing how their team can recover from a soul deficit. The professor approved the esports topic and suggested an F1-style ML dashboard, as reported by the project owner.

**Current status, checked 20 November 2026:** the active local model remains experimental live-v2. The 8,000-game browser candidate has a completed availability-amended 1,200-game offline evaluation (Brier 0.182127 versus soul lead 0.187988; not activated) and a completed post hoc exact 9/15/20 cutoff extension (`ict324-cached-extension-v1`, common 1,180 final games all spanning zero; reconciled with late-game `30+m`/`40+m` objective gains). Phase A adds observed-standing objective telemetry, bounded real reconnect evidence, and visually verified desktop/mobile UI fixture states (losses, Shrines and Patron phase remain unknown/unavailable). The larger-evaluation protocol remains a draft awaiting review/authorization. A local class-demo comparison displays the frozen soul-lead baseline alongside live-v2. See [ICT 324 research extension](ict324-research-extension.md), [current research/model status](research-and-model-status.md), and [live objectives](live-objectives.md).

## Project pages

- [Public project showcase](https://saltylem0n.github.io/deadlock-coaching-dashboard/) ([local files](../public-site/index.html) · [build & preview guide](../site-src/README.md)) — research, features and recorded screenshots using the ICT 324 theme; the prediction/coaching app remains local.
- [Scrolling, floating replay controls and connection feedback](ui-usability.md) documents the 21 November usability update, including the mobile Controls drawer and verification evidence.

- [Illustrated User Guide](user-guide.md) ([offline HTML](../docs/user-guide/index.html) · [printable PDF](../docs/user-guide/Deadlock%20Coaching%20Dashboard%20User%20Guide.pdf)) — step-by-step beginner guide covering startup, recorded/random playback, live connections, focus teams, predictions, roles/items, objectives, winner checks, troubleshooting, and the ICT 324 classroom demo.
- [ICT 324 research extension & cross-course summary](ict324-research-extension.md) summarizes the cached 9/15/20 cutoff analysis, revised 6-page ICT 324 paper/supplement, extension notebooks, and local demo boundaries.
- [Winner checks and replay controls](winner-results-and-replay.md) documents the 20 November UI update: actual winners, correctness of captured calls, and recorded Pause/Resume.

- [Class demo: soul lead and live-v2](class-demo-comparison.md) explains the paired recorded/live display and its original held-out test scores.
- [Live objectives: capabilities, evidence and next steps](live-objectives.md) explains the fourth stream, lifecycle audit, resolved review findings and remaining gates.
- [Browser bulk data and completed offline evaluation](browser-bulk-workflow.md) separates historical acquisition from the now-examined final cohort.

- [Current research, models and extra-data status](research-and-model-status.md) is the current evidence index; older experiment pages retain their historical scope.
- [Is the 20-minute winner snapshot more accurate?](winner-snapshot-timing.md) checks one saved winner prediction per game/cutoff and distinguishes the continuous model from the original checkpoints.
- [ICT 324 paper-review handoff](ict324-paper-review-handoff.md) separates findings eligible for discussion from experiments still awaiting evaluation.

- [How items and respawn affect predictions](items-respawn-and-timing.md) explains actual inputs, measured ablations and the separate exploratory 20-minute timing comparison.

- [ICT336 code-and-evidence notebook](../ICT336%20Deadlock%20Code%20and%20Evidence.ipynb) consolidates the implementation, explanations and saved results. A [standalone HTML reading copy](../validation/notebook/ICT336%20Deadlock%20Code%20and%20Evidence.html) is also available. It explicitly distinguishes the 12-minute comeback model, the continuous experimental model, recorded playback and captured live evidence.

- [Snapshot timing](snapshot-timing.md) records the data, observed checkpoints, calculations and limitations.
- [100-match ranked pilot](ranked-pilot-100.md) records the sample, export, validation, and comeback counts.
- [Original 500-match comeback dataset and checkpoint validation](ranked-checkpoint-validation.md) records the older chronological cohorts and the comparison of 9:00, 12:00 and 15:00. This is separate from the newer continuous-model 500-match cohort.
- [12-minute model and final test](comeback-model.md) records classifier tuning, the frozen pipeline and the final scores.
- [Live predictor and explainable coaching integration](live-coaching-integration.md) records the integrated ICT 324 checkpoint models (9m, 15m, 20m), the 12:00 comeback model readout, and the explainable role-tagged coaching engine.
- [Proposal worksheet](proposal-worksheet.md) maps the verified project facts to the professor's nine sections.
- [Development log](development-log.md) records dated decisions, verification and open work.
- [Dashboard sketch](../dashboard/index.html) opens locally in a browser. Select a checkpoint to inspect the replay and the historical soul leader result.
- [BuildLocker reference and coaching preview](../buildlocker-ui-reference/README.md) records the captured layouts, interactions and desktop and mobile checks.

## Current project decisions

- Canonical application: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`. The obsolete duplicate `Deadlock Live Predictor` directory has been removed. Use this project's `Start.ps1` and virtual environment.
- The integrated app is local at `http://127.0.0.1:8765/` when started. GitHub/Render hosting was an earlier delivery plan; these pages do not establish a current public deployment.
- Preserve ICT 324's refined data and original 9/15/20-minute match-winner models. Keep the released ICT 336 12-minute trailing-team comeback model separate from the continuous winner experiment. The exploratory 20-minute comeback result has not replaced the released model.
- Hidden King and The Archmother are display names for stable team identities. Coach focus, 14 nonexclusive role tags and item milestones drive explainable coaching; manual settings do not alter ML inputs or add probability bonuses.
- Use only causally available observations. Unknown/stale required data suppresses a live estimate. Fixed-cutoff studies use match-level rows/splits; continuous studies contain correlated frames and report match-balanced metrics and match-cluster uncertainty.
- The current continuous model remains experimental: its full calibrated model did not beat the soul-lead logistic baseline. Extra features and later observations do not automatically mean better generalization.
- Verify live features first, then evaluate across more varied games/dates. Changed candidates require a new untouched holdout; Phase B training and activation remain separate decisions.
- Keep new death/objective research versioned separately, verify live feature parity before activation, and preserve the original paper's benchmark. Use the existing Deadlock Wiki extraction for the theme and verify asset terms before public deployment.

## Course milestones

- **18 November 2026** — One-page proposal, numeric success criterion, cited dataset and AI-use statement. Start the AI-use log.
- **25 November 2026** — EDA, dummy baseline, at least three models compared with five-fold cross-validation, and the ethics check.
- **2 December 2026** — Final notebook, data, exported model files, deployed website, report, slides and presentation.

[Course brief](../../ICT336_Project_Brief_EN.pdf) · [Proposal template](../../ICT336_Proposal_Template_1page_EN.docx)
