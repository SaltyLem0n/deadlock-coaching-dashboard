"""Causal snapshot/target construction and temporal purging for the exploratory comparison."""
import unittest
import numpy as np
import pandas as pd
from analysis.compare_comeback_20m import asof_sample, checkpoint_row, forward_folds


def snapshot(seconds, a_total, b_total):
    players=[]
    for team,total,base in ((2,a_total,0),(3,b_total,6)):
        value,rest=divmod(total,6)
        players += [{'slot':base+i,'team':team,'souls':value+(rest if i==0 else 0)} for i in range(6)]
    return {'observed_seconds':seconds,'players':players}


class Comeback20MinuteTests(unittest.TestCase):
    def test_asof_never_selects_future_or_old_frames(self):
        states=[snapshot(1014,6,12),snapshot(1018,6,12),snapshot(1021,6,12)]
        self.assertIs(asof_sample(states,[1014,1018,1021],1020),states[1])
        self.assertIsNone(asof_sample(states[:1],[1014],1020))
        self.assertIsNone(asof_sample(states,[1014,1018,1021],1000))

    def test_twenty_minutes_uses_seventeen_minute_history(self):
        row=checkpoint_row(snapshot(1199,9000,12000),snapshot(1019,9000,10000),1200,1)
        self.assertEqual(row['actual_lookback_seconds'],180)
        self.assertEqual(row['soul_deficit'],3000)
        self.assertAlmostEqual(row['deficit_change_per_minute'],2000/3)
        self.assertEqual(row['trailing_team_won'],1)
        self.assertEqual(row['observation_lag_s'],1)

    def test_prior_gap_uses_same_current_trailing_side_after_lead_flip(self):
        row=checkpoint_row(snapshot(720,12000,9000),snapshot(540,9000,10000),720,0)
        self.assertEqual(row['trailing_live_team'],3)
        self.assertEqual(row['prior_deficit_same_side'],-1000)
        self.assertAlmostEqual(row['deficit_change_per_minute'],4000/3)
        self.assertEqual(row['trailing_team_won'],1)

    def test_ties_invalid_rosters_and_bad_lookback_rejected(self):
        with self.assertRaisesRegex(ValueError,'Tied'):
            checkpoint_row(snapshot(1200,10000,10000),snapshot(1020,9000,10000),1200,1)
        invalid=snapshot(1200,9000,10000)
        invalid['players'][1]['slot']=invalid['players'][0]['slot']
        with self.assertRaisesRegex(ValueError,'distinct'):
            checkpoint_row(invalid,snapshot(1020,9000,10000),1200,1)
        with self.assertRaisesRegex(ValueError,'lookback'):
            checkpoint_row(snapshot(1200,9000,10000),snapshot(900,8000,10000),1200,1)

    def test_expanding_folds_purge_games_not_finished_before_validation(self):
        starts=pd.date_range('2026-11-18',periods=100,freq='min',tz='UTC')
        frame=pd.DataFrame({'start_time_utc':starts,'finish_bound_utc':starts+pd.Timedelta(minutes=8)})
        seen=[]
        for _,train,val,purged in forward_folds(frame):
            self.assertGreater(purged,0)
            self.assertLess(frame.iloc[train]['finish_bound_utc'].max(),frame.iloc[val]['start_time_utc'].min())
            self.assertFalse(set(train).intersection(val))
            seen.extend(val)
        self.assertEqual(seen,list(range(50,100)))


if __name__=='__main__':
    unittest.main()
