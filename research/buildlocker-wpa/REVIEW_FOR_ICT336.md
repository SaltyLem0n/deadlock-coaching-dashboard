# Buildlocker / Statlocker WPA paper — relevance to ICT 336

Reviewed by Codex on **19 November 2026 (Asia/Bangkok)**. User question: can this research help Predicting Comebacks in Ranked Deadlock?

**Assessment: yes, as a source of testable ideas for contextual event analysis. It is not an independently reproduced benchmark or proof that a named item/death causes a fixed win-probability change.** Concrete reporting/reference issues mean its numerical claims need verification before academic reliance.

## Source and inspection

- Public source: https://buildlocker.gg/docs/WPA_METHODOLOGY_PAPER_PUBLIC.pdf
- Title: *Win Probability Added for Deadlock: Extending Esports Analytics Methodology to Measure Item Effectiveness in Valve's Third-Person MOBA*.
- Author shown: Statlocker Research Team; document date16January2026;14pages.
- The downloaded original is retained alongside `source-receipt.json` (URL, timestamp, bytes, SHA-256). All pages were text-extracted; methods/data pages3–4 and performance/calibration pages6–7 were also rendered and visually checked.
- This review did not fit a model, change the working dashboard, or independently reproduce the authors' dataset/results.

## Relevant concepts from the paper

WPA is the difference between predicted win probability after and before an observed purchase transition (Eq5,p3). The paper uses a LightGBM state model, match-grouped random partitions, contextual item analysis, lagged diagnostics and uncertainty. It reports90,732matches and focuses on the top two rank tiers. Features, tuning values and lag weights are partly proprietary. The limitations acknowledge confounding, coarse sampling and restricted generalization (pp11–12).

The mechanism is relevant to our goals; the paper's trained weights, proprietary definitions, ranked population and item ratings are not directly transferable to our current dataset/build.

## How it can help our project — proposed adaptation

| Our need | Practical adaptation to test |
| --- | --- |
| Explain a changing live estimate | Display an event-associated delta in percentage points, alongside the observed state/time and uncertainty. Label it model change, not causal impact. |
| Long respawn plus weak defenses | Extend the contextual event idea to verified death/respawn and Guardian/Walker/base-state transitions. Compare the four combinations and control for economy, time and enemy availability. |
| Saving versus a real item spike | Align observed purchases/upgrades with owned-ID changes and direct currency, rather than treating unspent money or item count as equivalent to combat power. |
| Hero-specific item relevance | Test inventory/item identity and hero context only with adequate independent-match support; our current aggregate count/value/tier features do not identify a named item's unique benefit. |
| Avoid misleading averages | Stratify ahead/even/behind and game phase, record concurrent fights/objectives, and report unique games plus match-level uncertainty. |
| Trustworthy coaching | Improve and verify base-model calibration on future held-out games before interpreting small event deltas as meaningful. |

An illustrative display could show40%before an event and34%after it as a **-6percentage-point model change**. Those numbers are an example, not a result from our data. It would not mean that the event always costs six points or that other simultaneous events had no role.

## Important limits and verification findings

1. **Association is not causal attribution.** A before/after score also reflects simultaneous combat, economic and objective changes. We should annotate co-occurring events, compare compatible pre-event states and retain unknown/confounded labels. A controlled model perturbation is a sensitivity check, not an intervention experiment.
2. **Keep strictly as-of inputs.** Eq6,p3 linearly interpolates between observations on both sides of a time point. If copied into live-feature training, this can use future data. Our causal carry-forward/as-of pipeline should remain intact. Future event-study windows may be used in retrospective diagnostics, never as current predictors.
3. **Keep chronological evaluation.** Match grouping is useful and already present in our project. The paper's random match split does not establish performance on later patches/time windows. Retain our chronological/purged validation and genuinely unseen final cohort.
4. **Do not copy undocumented item attribution.** The public description constructs Shapley coalitions through proportional feature interpolation (p4), without sufficient inventory/feature details to reproduce feasible item-specific states. A bundle of purchases need not allow credible per-item attribution. Do not invent hidden feature definitions or treat the public ranking as ground truth.
5. **Lagged differences need a clear estimand.** Eq12,p4 shifts both endpoints. A later adjacent-window change is not automatically persistence of the original purchase benefit. For our diagnostic, predeclare event-anchored trajectories and comparison windows, account for subsequent events, and avoid claiming that a stable curve proves causality.
6. **Calibration reporting needs clarification.** Table4,p6 gives early/mid ECE0.0071/0.0034, whereas Figure1,p7 labels those same phase ranges0.0029/0.0057. The public text does not explain the difference. The calibration table's sample totals/partition also need clarification before comparing them with held-out-test claims.
7. **Two bibliography links are wrong.** On p13 the Chen item-recommendation reference points to arXiv1812.00134, which actually hosts *Semi-Online Bipartite Matching*. The Hodge esports reference points to arXiv1906.10194, which actually hosts *Deep Neural Network Based Resource Allocation for V2X Communications*. These were checked against the primary arXiv pages. This is a bibliographic quality issue; it does not alone disprove all reported model results.
8. **No like-for-like accuracy comparison.** The paper's reported performance uses a different population, sampling and split. It cannot demonstrate that replacing our learner would improve our own calibrated prediction error. Our full current model did not beat its soul-lead baseline; generating event deltas does not repair that weakness.

## Suggested Agy testing addendum — proposal, not executed

Keep the prepared late-death/objective GOAL unchanged until incorporating a reviewed protocol. If adding WPA-style diagnostics:

1. Verify the probability baseline, objective bootstrap and event semantics first. Preserve existing models and frozen final-test receipts.
2. Predeclare event windows (for example, last valid state within5s before and as-of states5/15/30/60s afterward) and latency/gap rules. These are proposed settings to freeze before looking at effects, not tuned results.
3. Log item purchases/sales/consumed components, death/respawn, phase changes and objective losses separately. Track overlapping windows and multiple events; avoid counting one event many times as independent evidence.
4. Report raw event-associated delta, phase/economy/enemy-alive/objective context, unique games and game-cluster uncertainty. Show when an item or death coincides with a score change; do not translate that directly into causal power or a universal penalty.
5. Keep the primary feature-ladder/ablation experiment. Event analysis is a secondary explanation diagnostic, not a replacement for held-out predictive evaluation.
6. Do not issue individual hero-item recommendations from unsupported cells. Sample thresholds from another dataset are not universal guarantees; measure support by distinct games and disclose patch/rank differences.

## References checked directly

- Main public PDF: https://buildlocker.gg/docs/WPA_METHODOLOGY_PAPER_PUBLIC.pdf
- Mismatched reference1: https://arxiv.org/abs/1812.00134
- Mismatched reference2: https://arxiv.org/abs/1906.10194
- The cited original2024 Aalto master's thesis by Perttu Jalovaara is available from the university: https://sal.aalto.fi/publications/pdf-files/theses/mas/tjal24a_public.pdf . Its identity/abstract were verified; the full thesis has not been critically reviewed in this task. Use it as a candidate foundational source and verify its methods before citing specific results.

## Recommended use

Cite this as an industry/practitioner methodology reference with explicit limitations, verify bibliography entries independently, and test the contextual event-analysis idea on our own data. The useful contribution is an analysis framework for our coaching project, not a ready-made causal item bonus or an accuracy guarantee. No changes to the released model or the prepared Agy GOAL were made by this review.
