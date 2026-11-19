# Browser Parquet pilot review — Codex

19 November 2026. This validates data feasibility, not trained-model performance.

## Observed local files

- Original part0:37,746,570bytes,29,194player rows/2,682match IDs, from29April–13August2024UTC. Contains Unranked/CoopBot only; **zero Ranked matches**, so it is not included in the training target.2,329matches have12distinct players. File type/footer, SHA256 and original Windows Zone.Identifier HostUrl match the official selected browser download. The automation completion event timed out, but the stored file and download timestamps establish that content arrived; failed/uncertain attempt allowances remain conservatively charged.
- Current part138:938,764bytes,766player rows/94match IDs,15November2026 16:03:16–16:22:34UTC. Download supplied through the user's browser after automated navigation reported `ERR_BLOCKED_BY_CLIENT`. Modes:640Unranked StreetBrawl rows,6PrivateLobby StreetBrawl,84Unranked Normal,36Ranked Normal.10games have12players; **3are Ranked/Normal**. Eight-player StreetBrawl games must not be counted as failed six-per-side Ranked games or mixed into training.

Acquisition/checksum receipts are under `D:\SCHOOL DOCs\Deadlock Shared\manifests`. The originals remain local; no raw player account identifiers are published.

## Verified schema and constraints

`stats.time_stamp_s` uses180-second observations in this pilot, plus a final partial timestamp. Death times/durations and item arrays are aligned in all766rows. These checks establish schema/array feasibility only; meaningful feature semantics still require explicit tests. Current normal-mode map version in this file is2; StreetBrawl uses1. This field is not a complete client/patch version.

The bulk candidate must therefore use actual snapshot times with declared lag; it must not manufacture5-second rows or claim the same evaluated timing as ICT324/live-v2. Exact20m/17m observations may not exist in180-second histories. Any coarse as-of timing comparison must disclose observation times/lags, or omit an unsupported exact-cutoff comparison.

Death starts and timestamped completed respawn transitions can reconstruct historical availability after verifying duration semantics. A completed death's duration is not the timer known at the start: **do not use it to compute earlier remaining respawn**. Current ownership also requires verifying sales/upgrade/component flags; until then, transaction-history counts must not be named verified owned-slot/power-spike measures.

## Subsequent development-file checks (19 November UTC)

Part116 contains3,053 complete Ranked/Normal games from13 October UTC. The revised immutable dataset `bulk-development-part116-v3` samples1,000 games/8,549actual rows. A separately coded20-game raw-source recount matched4,524 retained input values exactly. It found death-event counts below cumulative snapshot deaths in134/2,088 checked player observations (125byone,8bytwo,1bythree). The cause and complete causal availability of that event history are unverified. **Death_details and completed durations are therefore excluded from the revised death predictors.** Those predictors use changes in cumulative snapshot deaths over the actual previous shared observation interval, retaining its length.

Cadence differs from the small newer pilot: the20checked part116games contain80shared180-second intervals and74shared300-second intervals. Nineteen contain a1,200-second observation; none contains1,020seconds. A20-minute state can exist while its exact17-minute lookback does not. Do not infer uniform cadence or fabricate the missing observation. The old v2feature-policy dataset and initial recount remain local historical evidence; no candidate was trained from them.

Parts108/112 are received with settled receipts. Their actual UTC match starts are27 September and6 October respectively. The files retain generic Windows internet marks rather than their origin URLs; filename/selected URL/hash/schema are recorded, and direct origin verification is not claimed. Part120 is pending. No fresh final outcomes have been acquired. The part116IDs do not overlap the saved live-v2/LDO history cohorts, so this is same-source consistency evidence, not live-feed parity.

## Remaining acquisition

Receive part120 and import the validated development files together. Verify actual eligible/date support and every availability-purged partition before fitting. Later final-data files must remain unacquired until model/calibration choices are fixed. No model has been trained from this pilot, and the active model remains unchanged.
