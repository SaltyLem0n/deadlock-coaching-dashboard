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

## Next acquisition

The old smallest files are unsuitable for the target. Select a development-only current-era base part, validate its actual date/mode/completeness yield, and then select more development parts within the20GBbudget. A visible catalogue candidate is part116/`20261117T121300Z-6a819b0846b3-0.parquet` (displayed371MB,267.2Krows). Its build time is **not** its match-date range; read that only after import. Later final-data files must remain unacquired until model/calibration choices are fixed. No model has been trained from this pilot, and the active model remains unchanged.
