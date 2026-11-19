# ICT 336 Proposal Worksheet

Use these notes to write the nine sections in the professor's one-page template in your team's own words. Confirm the LSS deadline. The team is aiming to submit on 17 November 2026, and the course template lists 18 November 2026. Export one page as `ICT336_G<group>_Proposal.pdf`.

[One-page submission PDF](../../ICT336_GCodePorDai_Proposal.pdf) · [Editable Word copy](../../ICT336_GCodePorDai_Proposal.docx)

1. **Title and team.** Suggested title is *Predicting Comebacks in Ranked Deadlock for Esports Coaches*. The confirmed team name is **CodePorDai**. Use it in the proposal. If LSS also lists a separate group number, use that number in the submission filename. All four members contribute to modelling.

   | Member | Student ID | Role |
   |---|---|---|
   | Sutee Fufuang | 6704917 | Data, website, and modelling |
   | Kawiwit Laowirakun | 6709003 | Data, reporting, and modelling |
   | Apisith Vongxay | 6708522 | Website and modelling |
   | Phollapat Rodchue | 6807558 | Reporting and modelling |

   CodePorDai is allowed to submit with four members, as confirmed by Sutee.

   Sutee and Kawiwit coordinate the match dataset and source notes, verify the 9:00 and 12:00 snapshots and win labels, and prepare the CSV for modelling.

2. **Background.** When a team falls behind, shot-callers check the soul gap and which heroes are ahead, then rely on experience, sometimes during respawn. An F1-inspired replay dashboard gives coaches a way to review those calls using soul trends, comeback estimates, and playbook options. The team is still assessing what existing Deadlock coaching tools offer.
3. **Problem and question.** Can a team's soul deficit at 12:00 and its change since 9:00 predict whether that team eventually wins, so a coach can prioritize replay moments for review? Binary classification with one row per completed match at 12:00.
4. **Objectives.** Evaluate whether the model achieves at least 10% lower Brier score than the class-prior dummy on the holdout. Build a dashboard showing the comeback probability and the replay's soul trend through 12:00.
5. **Dataset.** 500 standard ranked matches from 28 October to 11 November 2026, Bangkok time. The joined 12:00 slice has 500 rows and 12 columns, including two model features and the binary target `trailing_team_won`. The selected inputs and target have complete coverage. The source is the community Deadlock API. Its publisher states that the API data is free to use and identifies MIT as the source-code licence. [Dataset audit](ranked-checkpoint-validation.md)
6. **Method.** Chronological split with 400 development matches and 100 newer test matches. Compare a class-prior dummy, logistic regression, random forest and histogram gradient boosting. Tune on five chronological validation folds with grid search, fit the selected pipeline on development and score the newer cohort once. The website takes the deficit and recent change from a replay and shows the estimated comeback probability. Use GitHub for the source repository and Render for the public Python dashboard.
7. **Evaluation plan.** Use Brier score because the dashboard presents probabilities. Success means a relative reduction of at least 10% against the dummy. Compare Brier across match rank groups using the development median badge as the cutoff. Existing feasibility result if there is room is 0.2165 versus 0.2508 on the newer 100 matches, a 13.7% reduction. [Final test receipt](../model/model_info.json)
8. **Timeline, roles and risks.** Proposal and dataset review by 18 November, with Sutee and Kawiwit leading the data checks. Shared modelling and ethics review by 25 November. By 2 December, Sutee and Apisith handle the website, while Kawiwit and Phollapat handle reporting. Ranked public matches may differ from private scrims, so use saved ranked replays for the first demonstration.
9. **AI use and references.** The proposal describes the team's prompt revisions, Obsidian log, and the Codex-assisted verification of the saved evaluation.

   > We used ChatGPT and Codex for planning and analysis, refining prompts as the pilot grew. We log prompts and decisions in Obsidian, a Markdown notes app. Using Codex, we checked the saved evaluation and confirmed a Brier score of 0.2165 versus 0.2508 for the baseline, a 13.7% reduction.

## References

- [Community Deadlock API documentation](https://api.deadlock-api.com/docs/)
- [Deadlock API data usage statement](https://raw.githubusercontent.com/deadlock-api/deadlock-api/master/website/public/llms.txt)
- [Scikit-learn Brier score documentation](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.brier_score_loss.html)

[Professor's proposal template](../../ICT336_Proposal_Template_1page_EN.docx) · [ICT 336 project brief](../../ICT336_Project_Brief_EN.pdf)
