# Late deaths and objective deficit — research preflight

Prepared with Codex on **19 November 2026 (Asia/Bangkok)**. This preflight supports the proposed Antigravity GOAL. It does not claim that the combined effect has been trained, verified or integrated.

## Online respawn references

The [Deadlock Wiki death page](https://deadlock.wiki/Death) currently lists reference curve points of 8 seconds at 5 minutes, 38 seconds at 20 minutes, 70 seconds at 30 minutes and 85 seconds at 40 minutes, with a reported 90-second cap. These are reference values, not a replacement for observed timers on a particular patch.

Primary corroboration: a Valve developer's [20 January 2026 post](https://forums.playdeadlock.com/threads/12-29-2025-update.95233/) reduced the 30-minute timer to 70 seconds and described additional time for dying while significantly richer than the opponent team's average. The [29 July 2025 Valve notes](https://forums.playdeadlock.com/threads/07-29-2025-update.72760/) retained the 40-minute point at 85 seconds. The [16 September 2026 Steam announcement](https://steamcommunity.com/games/1422450/announcements/detail/698776157349216435) is the original source linked by the wiki for the 20-minute change.

The wiki also describes non-hero death penalties, wealth-related penalties, revives and defending-team timer shortening when the Patron changes phase. Cap/modifier ordering and the exact rules on the current build still need empirical checking. In particular, a weakened base can coincide with shortened remaining timers from a phase transition; the model must read the actual timer instead of applying a universal duration or penalty.

## Offline timer check completed now

`runtime/audit_late_death_goal_preflight.py` read the existing **20 reviewed pilot histories** without new downloads or model changes. It found 1,228 known-alive → dead transitions. For the summaries below it required a verified remaining timer, a previous alive observation at most five seconds earlier, and no active pause.

| Observed match minutes | Eligible near-death observations | Distinct matches | Median remaining seconds | Observed range |
| --- | ---: | ---: | ---: | ---: |
| Under 20 | 738 | 20 | 19.688 | 2.969–57.066 |
| 20–30 | 342 | 15 | 54.586 | 1.813–89.503 |
| 30–40 | 144 | 9 | 74.364 | 2.844–89.969 |
| 40+ | 0 | 0 | Unavailable | Unavailable |

These are first-observed **remaining** timers, not exact initial respawn durations. The pilot is not a representative performance cohort. Short observed timers can involve game modifiers/revives or timing differences and must not be silently removed to match a preferred curve. There is no 40+ minute empirical support in this pilot.

Evidence: `preflight/respawn-and-objective-capability.json` and `preflight/observed-death-edges.json`, including source hashes. No winner/tower association was tested in this timing-only check.

## What objective data already exists

Read-only ICT 324 sources:

- `D:\SCHOOL DOCs\ICT 324\Deadlock Project\data-study\objective-verification\README.md` verified timestamped destruction events and owner mapping for the original 1,000 benchmark matches. Zero-time placeholder records were excluded. Final masks were audit checks, not early-time predictors. Remaining counts require a verified map inventory; enum lane IDs do not prove active lane counts.
- `D:\SCHOOL DOCs\ICT 324\Deadlock Project\data-study\objective-experiment\README.md` tested Guardian/Walker losses. The controlled primary comparisons changed accuracy by 0, 0 and -1 percentage points at 9/15/20 minutes; adding objectives alone did not establish a reliable improvement. Its fresh-test results are already seen and cannot become a new untouched holdout.
- Those experiment captures contain 300 source match IDs; their overlap with the new live-v2 500-match histories is **zero**. Therefore, an ID-valid join for this new death/objective interaction cannot yet be claimed. Fetch and verify matching objective histories or use a separately documented compatible cohort.

The saved global schema contains candidate tables `BossKilledEvent`, `CNPC_TrooperBoss`, `CNPC_Boss_Tier2`, `CNPC_BarrackBoss`, `CNPC_Boss_Tier3` and `CNPC_Boss_Tier3Core`. Candidates expose team/health/life/lane fields where available; `BossKilledEvent` includes tick, objective_team, gametime, entity class, mask change and bosses_remaining. **Schema presence is not live-field proof.** Team ownership, types, units, map inventory, event timing, late-join initialization and reconnection still require actual row checks.

Existing live collection uses three streams. A narrow fourth objective stream may fit its four-stream bound, but must be empirically verified and may not be duplicated or expanded into unbounded per-building streams. An event stream beginning mid-game may omit earlier destroyed structures; missing history cannot mean all objectives are intact.

## Hypothesis to test

At comparable game time, economy and opponent availability, does a team's long respawn burden predict a larger win-probability reduction when that team has fewer/less-protective defensive structures? Distinguish relative objective deficit from absolute base exposure. This is a plausible hypothesis, not an established causal effect or a fixed percentage adjustment.

The existing 20-minute result (Brier0.1813 vs0.2333 at12m on183 new forward-validation games) is **economy-only, exploratory and conditional on games reaching20m**. It does not establish an overall accuracy improvement or verify death/objective interactions.

Current durable API/training ledger snapshot: **582,869,954 / 20,000,000,000 decoded payload bytes**, zero active reservations. This preflight downloaded no match data. The next stage must use the existing bounded transport/ledger and verify its current total before new requests.
