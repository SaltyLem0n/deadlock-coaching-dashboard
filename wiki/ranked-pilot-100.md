# 100 Match Ranked Pilot

On 12 November 2026 we verified 100 distinct completed standard ranked matches with exact 6:00, 9:00, 12:00 and 15:00 soul snapshots for all 12 players and a final winner. All 100 matches had an average rank badge. The [checkpoint CSV](../data/ranked-pilot-100/checkpoint-data.csv) has 300 rows, with one row per match and prediction checkpoint.

## Sampling and coverage

The source was the community Deadlock API bulk match metadata endpoint with player snapshots enabled. We sampled 7–11 November 2026 in Bangkok time. For each date we requested the 15 newest standard ranked matches in each 12-hour window and selected the ten newest eligible results. That gave 20 matches per day and 100 across ten windows. All 150 returned candidates passed the eligibility checks. The 50 unselected candidates were eligible reserves. This is a time-window sample of matches available through the community API.

Checks required a ranked standard match lasting past 15:00, a winner, two six-player rosters with distinct player accounts, valid soul observations at each exact frame, and a non-tied soul gap at each prediction checkpoint. The saved source captures preserve match and frame values with the request URL, retrieval time and response hash. Player account identifiers were dropped before saving.

| Checkpoint | Matches | Trailing team won | Trailing team lost |
|---|---:|---:|---:|
| 9:00 | 100 | 38 | 62 |
| 12:00 | 100 | 33 | 67 |
| 15:00 | 100 | 37 | 63 |

The trailing team is identified independently at each checkpoint. The same match may therefore use a different team's perspective at different times. The 12:00 soul leader won most often in this sample. Use validation on the larger ranked dataset to select the dashboard's first prediction checkpoint.

## Export and verification

- `match_id` and `start_time_utc` support auditing and a chronological split. `average_badge` supports rank coverage analysis.
- `checkpoint_seconds` and `previous_seconds` identify the two exact API observations. `trailing_team` is the team behind at the current checkpoint.
- `soul_deficit` is the leading team's souls minus the trailing team's souls. `previous_deficit_same_team` uses those same two sides at the earlier frame, so it can be negative if the lead switched.
- `deficit_change_3min` is the current deficit minus the preceding deficit. A positive value means the current trailing team's position worsened over the interval. `trailing_team_won` is the binary target derived from the final winner.

Pandas opened the CSV and verified 100 unique match IDs, 300 unique match/checkpoint rows, and each row's team totals, deficit, deficit change, and label against the saved frames and winner. The offline rebuild reproduced the CSV and [coverage receipt](../data/ranked-pilot-100/coverage.json) byte for byte.

From the project folder, rebuild from the saved captures with:

```powershell
python -B analysis/collect_ranked_pilot.py --offline
```

The publisher describes the API data as free to use. The publisher separately identifies MIT as the source-code licence. [Deadlock API documentation](https://api.deadlock-api.com/docs/) · [Publisher's usage statement](https://github.com/deadlock-api/deadlock-api/blob/master/website/public/llms.txt)
