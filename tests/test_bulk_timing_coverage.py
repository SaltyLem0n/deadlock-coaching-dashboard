"""Checkpoint support must use actual past observations at the same lookback."""
import unittest
import pandas as pd
from deadlock_live.bulk.timing import coverage


class TimingCoverageTests(unittest.TestCase):
    def frame(self,stamps):
        return pd.DataFrame({'match_id':[1]*len(stamps),'observed_seconds':stamps,
            'net_worth_diff':[-100 if t<1200 else 100 for t in stamps],'team_a_win':[1]*len(stamps)})

    def test_twenty_minute_state_does_not_supply_missing_seventeen_minute_lookback(self):
        report=coverage(self.frame([360,540,720,900,1200]))
        self.assertEqual(report['per_cutoff']['20']['observed_games_within_lag'],1)
        self.assertEqual(report['per_cutoff']['20']['actual_180second_lookback_games'],0)
        self.assertEqual(report['four_cutoff_matched_games'],0)
        self.assertEqual(report['12_to_20_trailing_side_switches']['switches'],1)

    def test_complete_lookbacks_and_lag_bound_are_checked(self):
        d=self.frame([360,540,720,900,1020,1200])
        report=coverage(d)
        self.assertEqual(report['four_cutoff_matched_eligible_ids'],[1])
        future=self.frame([360,540,720,900,1020,1201])
        self.assertEqual(coverage(future)['per_cutoff']['20']['observed_games_within_lag'],0)
        stale=self.frame([360,540,720,900,1014,1194])
        self.assertEqual(coverage(stale)['per_cutoff']['20']['observed_games_within_lag'],0)


if __name__=='__main__':unittest.main()
