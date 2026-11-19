# Snapshot Timing

**Pilot result.** The soul leader went on to win 25 of 45 matches at 9:00 and 33 of those same 45 at 12:00. The count remained 33 at 15:00. This makes 12:00 the first checkpoint to investigate for a useful earlier signal. It does not establish the best time to coach or the performance of a trained model.

## Method

We used 50 saved completed-match responses from the separate ICT 324 collection as source material for this pilot. The loader checks the saved responses against their recorded hashes and match IDs. Five games ended at or before 15:00. The 45 retained matches had a known winner, a standard roster and exact common frames for all 12 players at each early checkpoint. There were 42 unranked and three ranked matches.

At each observed time, we summed player souls within each team and counted how often the team ahead eventually won. Ties would be reported separately and excluded from the rate. The 3:00 through 15:00 rows use the same matches. Later rows are coverage summaries for the progressively smaller sets of matches that reached the indicated frame. The source switches from three-minute to five-minute spacing after 15:00.

## Raw API Timestamps

The completed-match endpoint `GET /v1/matches/metadata` with `include_player_stats=true` returns elapsed match seconds in `players[].stats[].time_stamp_s`. Inspection of the 50 saved raw responses and three fresh ranked responses showed regular frames at 180, 360, 540, 720 and 900 seconds (3:00, 6:00, 9:00, 12:00 and 15:00). From 15:00 onward the observed interval is 300 seconds (20:00, 25:00, 30:00, 35:00 and so on while the game continues).

The API also returns a final frame at the exact match duration. For example, ranked match 135957531 returned 180, 360, 540, 720, 900, 1200, 1500, 1800, 2100 and 2103 seconds for each of its 12 players. The last value is the 35:03 match end. Treat terminal frames separately from regular prediction checkpoints.

The verified 12:00 snapshot is an API observation at 720 seconds. A requested cutoff of 5:00 uses the preceding 3:00 observation in this sample, and a cutoff of 10:00 uses the preceding 9:00 observation.

## Leader Results

| Time | Matches with a frame | Soul leader won | Rate | Median absolute gap |
|---|---:|---:|---:|---:|
| 3:00 | 45 | 24 | 53.3% | 646 |
| 6:00 | 45 | 24 | 53.3% | 1,604 |
| 9:00 | 45 | 25 | 55.6% | 1,980 |
| 12:00 | 45 | 33 | 73.3% | 3,461 |
| 15:00 | 45 | 33 | 73.3% | 4,812 |
| 20:00 | 41 | 30 | 73.2% | 6,791 |
| 25:00 | 38 | 32 | 84.2% | 10,140.5 |
| 30:00 | 34 | 32 | 94.1% | 17,222.5 |
| 35:00 | 22 | 19 | 86.4% | 19,856 |
| 40:00 | 15 | 14 | 93.3% | 17,824 |
| 45:00 | 7 | 6 | 85.7% | 25,617 |
| 50:00 | 2 | 2 | 100.0% | 15,963 |
| 55:00 | 2 | 2 | 100.0% | 11,080 |

## Dashboard example

Match 119719696 was deliberately selected to show a comeback. Team A trailed by 1,331 souls at 9:00, 4,257 at 12:00 and 10,512 at 15:00. Team A eventually won. The replay timeline shows observed samples up to the chosen time. The separate leader result is a cohort statistic. Playbook cards are examples for review, and the dashboard leaves the model estimate pending.

## Next data check

The [100-match ranked pilot](ranked-pilot-100.md) verified exact common frames for all 12 players at 6:00, 9:00, 12:00 and 15:00, along with final winners and rank badges. The [expanded 500-match dataset](ranked-checkpoint-validation.md) supported the first chronological comparison. The 12:00 logistic model using deficit and deficit change had the lowest pooled validation Brier score. See the [frozen model and final test](comeback-model.md) for the subsequent classifier comparison and test result.

Use one row per match and checkpoint in the intermediate export. Build each checkpoint's model from one row per match. Store the trailing side's soul deficit, the change in its deficit over the preceding three-minute frame, and whether that side eventually won. Keep a match identifier for splitting and auditing, keep it out of the model inputs, and omit raw player account identifiers from the shared dataset. Confirm the exact dataset usage terms before sharing it and verify that pandas can open the CSV.

Use the same training and validation matches for the 9:00, 12:00 and 15:00 comparisons. Compare a dummy probability baseline, a soul-gap logistic regression, and a logistic regression that adds recent soul-gap change. Use training validation to choose the first dashboard checkpoint, leaving the newer test set for the final evaluation. An earlier checkpoint buys the coach more time to act if its probability quality is comparable.

## Reproduce

From the project folder, run this with the saved ICT 324 pilot present:

```powershell
python -B analysis/analyze_snapshots.py --pilot-dir 'D:/SCHOOL DOCs/ICT 324/Deadlock Project/data-pilot'
```

The command updates [the dashboard data](../dashboard/snapshots.js). It stores aggregate results and the anonymous replay's team totals. [Community Deadlock API documentation](https://api.deadlock-api.com/docs/)
