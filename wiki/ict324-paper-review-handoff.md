# ICT 324 paper review: ICT 336 evidence handoff

Prepared **19 November 2026**, at the project owner's request to check whether the research paper needs additional content. This is a **review request**, not authorization to replace the paper, slides, public website or original models.

ICT 336 root: `D:\SCHOOL DOCs\ICT 336\Final Projects\Deadlock Coaching Dashboard`.

ICT 324 root: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`.

## Review returned on 19 November

The [written ICT 324 review](../../../../ICT%20324/Deadlock%20Project/ICT336%20Evidence%20Paper%20Review.md) recommends a **small Discussion/Limitations update**, plus an optional feature-scope sentence. Guardian/Walker findings are already included. It recommends no changes to the Abstract, main Results or benchmark claims, and keeps the ICT 336 studies separate. The report includes artifact hashes, verified arithmetic, proposed wording and remaining validation needs. It does not edit the paper or authorize publication.

## Read first

1. ICT 324's actual current `Deadlock Final Research Paper.docx`/PDF, `Deadlock Research Verification.md`, `research-design.md` and current course requirements. The verification file says the revised manuscript already includes the Guardian/Walker follow-up; check this before proposing duplicate material.
2. [ICT 336 current status](research-and-model-status.md), [items/respawn interpretation](items-respawn-and-timing.md), [live integration](live-coaching-integration.md) and their linked receipts.
3. [Exploratory 20-minute study](../experiments/comeback-20m/README.md), protocol/results/verification and [continuous model card](../live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md) plus final-test receipt.
4. [LDO-v1 protocol](../experiments/late-game-death-objectives/ldo-v1/protocol.json), collection manifest and capability/timing/objective audits linked in the status page. Check for newer completed artifacts before forming conclusions; no completed LDO result existed at handoff preparation.
5. Optional [BuildLocker WPA review](../research/buildlocker-wpa/REVIEW_FOR_ICT336.md). Treat the third-party paper as a literature lead requiring claim-level source verification, not an independently validated benchmark or evidence that an item purchase causes a probability change.

## Questions for the ICT 324 review

- Which findings are already covered by the current manuscript, and which omissions materially affect its claims?
- Should any ICT 336 work appear as a brief Discussion/Limitations/Future Work paragraph, a clearly separate appendix, or a separate study? A recommendation of no change is valid.
- Does the paper need to make the limits of economy-only checkpoints, item/respawn availability, calibration, live latency and feature parity clearer?
- What validation is still needed before claiming improved prediction from death × weakened defenses, inventory features, a 20-minute comeback cutoff, or WPA explanations?
- Give section-specific proposed wording with evidence pointers and status labels. Distinguish observed findings, hypotheses and future experiments. Review the current course page limit and reporting requirements before recommending added material.

## Boundaries that must survive the review

| Evidence | Safe interpretation | Unsupported transfer |
| --- | --- | --- |
| ICT 324 original benchmark and objective follow-up | Preserve original target, sample eligibility, selected procedures and reported uncertainty. Its controlled objective changes were 0, 0 and −1 percentage points. | Replacing original benchmark results with ICT 336 scores or claiming objectives reliably improved performance. |
| Continuous 500-match model | Operational feasibility plus a negative comparison: calibrated Brier 0.200224 versus soul-lead logistic 0.173285. Death ablation small; inventory ablation did not help. | Treating repeated-frame accuracy as one prediction per game, or claiming added features improved accuracy. |
| 20-minute comeback comparison | Exploratory forward-validation evidence on 183 games; Brier 0.181278 versus 12-minute 0.233263 on the same new matched cohort. | Comparing against the old 12-minute cohort as a controlled improvement, calling it a new final test, or treating trailing-side comeback and fixed-side winner as the same target. |
| LDO-v1 | New collection/protocol and feature feasibility audits; 1,018 listed combined IDs, including a designated 202 newer-match final set. Full live feature parity failed for Shrine state. | Claiming completed accuracy gains, a verified untouched final set, causal death effects or live deployment from collection/protocol alone. |
| Live capture | Saved changing estimates and successful transport-stop gating for a particular broadcast. | Guaranteed present-day availability, private-scrim support, measured game-to-feed delay or production deployment. |

Do not rerun reserved final tests to decide how to improve a model. Previously evaluated data become development evidence for any redesign. No new downloads or training are needed for this document review.

## Requested review deliverable

Write a dated Markdown report in the ICT 324 project, preferably `ICT336 Evidence Paper Review.md`. Record the actual manuscript/version inspected, recommendation, claim-to-source matrix, proposed section wording and remaining evidence required. Verify key numeric claims against the saved artifacts. Leave the paper, slides, website, datasets and model bundles unchanged during this review; present any proposed edits for the owner to consider.
