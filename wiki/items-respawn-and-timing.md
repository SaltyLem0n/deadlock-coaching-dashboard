# How items and respawn affect the prediction

See [current research status](research-and-model-status.md) for the completed LDO review and availability-amended browser-data evaluation. Their source capabilities, targets and cohorts stay separate from the active live-v2 ablations below.

The **continuous live-v2 winner model** uses these features. The earlier 12-minute comeback model uses only soul deficit and its change; the original ICT 324 checkpoints retain their own economy/KDA inputs. The models answer different questions.

## Items and unspent souls

The continuous model receives team owned-item counts, nominal catalog value, counts in each item tier, higher-tier differences, and unspent souls. These can describe spending and current resources beyond total net worth. Unspent souls are saving, not a purchased power spike. A lower item count can still represent stronger upgraded items, so count alone is not a reliable power measure.

The current model does **not** learn individual item combinations, hero-specific builds, exact numbered inventory slots or a fixed percentage increase from buying a named item. Owned IDs/names and coach-defined targets are available to the interface, but those targets are not ML inputs. Missing a coach target does not manually subtract win probability.

## Death and respawn

The continuous model receives each team's alive/dead counts, total remaining respawn seconds and net-worth souls held by dead heroes, plus team differences. These describe temporarily available fighting resources. Two dead heroes with 30 and 50 seconds left contribute 80 seconds to the team's total; the model combines this with economy, time and the other features. A dead high-net-worth hero can matter differently from a dead low-net-worth hero.

These souls are not lost currency. Timers count down and verified respawns change the feature row and the resulting estimate. There is no universal "one death costs X percentage points" rule, and the model's response need not be monotonic for every state. Remaining time is displayed only when verified; missing/stale required data gates the estimate rather than inventing values.

## What the held-out experiment actually found

| Continuous-model variant | Match-balanced test Brier (lower is better) |
| --- | ---: |
| Full model | 0.200224 |
| Without death/respawn | 0.201064 |
| Without inventory/unspent | 0.199796 |
| Soul-lead logistic baseline | 0.173285 |

Death/respawn provided a small improvement in this experiment. The combined inventory/unspent group did not improve it; removing that group was slightly better. These are prediction-error comparisons, **not percentage-point effects on any player's chance of winning**. Ablations do not establish causal game effects, and the differences alone do not establish robust benefit across patches. The full model remains experimental and did not outperform the soul-lead baseline.

## Additional 20-minute test

The new [development-only checkpoint comparison](../experiments/comeback-20m/README.md) tested 9/12/15/20 minutes on the same eligible cached full histories. Twenty minutes performed best there, while the original released model remains unchanged. See notebook Section 19 for saved code/results. That economy-only timing comparison is separate from the item/respawn ablations above.

## Later browser-data results and objective coaching

The frozen 8,000-game browser candidate was evaluated once on 1,200 fresh games across eight UTC dates. Calibrated additive Brier is 0.182127 versus soul lead 0.187988. Objective-containing pipelines account for most incremental improvement; death changes, explicit products and raw item/ability-event counts did not establish an extra overall gain in their paired intervals. This is predictive association, not a causal respawn penalty or item effectiveness percentage.

That browser source uses cumulative death-count changes over mixed-cadence snapshots. It does not establish current alive state or remaining respawn. Its raw item events may include abilities; current shop ownership, slots and component-adjusted power spikes are unverified. The primary additive model excludes the raw-item arm. It remains offline/inactive. [Model card](../experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md).

Phase A combines independently verified live respawn telemetry with limited observed objective transitions for **rule-based coaching**. An urgent defense check requires current tick-supported base weakening, a 45s+ ally respawn, verified living enemy presence and fresh/unpaused player data. Unsupported or retained observations suppress urgency. Model probabilities are not manually reduced. [Live-objective capabilities](live-objectives.md) · [ICT 324 research extension & feature-capability matrix](ict324-research-extension.md).
