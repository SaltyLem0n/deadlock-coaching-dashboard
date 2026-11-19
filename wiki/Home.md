# ICT 336 Deadlock Coaching Dashboard

The project supports a competitive Deadlock coach or shot-caller reviewing how their team can recover from a soul deficit. The professor approved the esports topic and suggested an F1-style ML dashboard, as reported by the project owner.

**Current status, checked 19 November 2026:** the integrated application includes live telemetry, item and respawn displays, 14 coaching roles, preserved checkpoint models and an experimental continuous winner model. The newer death × remaining-objectives experiment has collected data and frozen a protocol; no completed results were present at this check. See the [research and model status](research-and-model-status.md) for the evidence, separate datasets and limitations, and the [ICT 324 paper-review handoff](ict324-paper-review-handoff.md) before transferring findings into the research paper.

## Project pages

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
- Keep new death/objective research versioned separately, verify live feature parity before activation, and preserve the original paper's benchmark. Use the existing Deadlock Wiki extraction for the theme and verify asset terms before public deployment.

## Course milestones

- **18 November 2026** — One-page proposal, numeric success criterion, cited dataset and AI-use statement. Start the AI-use log.
- **25 November 2026** — EDA, dummy baseline, at least three models compared with five-fold cross-validation, and the ethics check.
- **2 December 2026** — Final notebook, data, exported model files, deployed website, report, slides and presentation.

[Course brief](../../ICT336_Project_Brief_EN.pdf) · [Proposal template](../../ICT336_Proposal_Template_1page_EN.docx)
