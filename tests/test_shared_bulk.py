"""Meaningful integrity, cap, roster and future-event leakage checks for the new path."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from deadlock_live.shared import BrowserBudget,atomic_json,sha256,verify_export
from deadlock_live.bulk.features import common_snapshots,feature_row
from deadlock_live.bulk.protocol import purged_partitions,expanding_folds
from datetime import datetime,timedelta,timezone


def game():
    rows=[]
    for i in range(12):
        rows.append({'account_id':i+1,'player_slot':i,'team':'Team0' if i<6 else 'Team1',
            'match_id':1,'start_time':'2026-01-01T00:00:00+00:00','duration_s':1000,
            'winning_team':'Team0','match_mode':'Ranked','game_mode':'Normal','match_outcome':'TeamWin',
            'stats.time_stamp_s':[180,360,540], 'stats.net_worth':[1000+i,2000+i,3000+i],
            'stats.kills':[0,1,2], 'stats.deaths':[0,0,1],'stats.assists':[0,2,3],
            'death_details.game_time_s':[400], 'death_details.death_duration_s':[90],
            'items.game_time_s':[100,400], 'items.item_id':[1,2], 'items.sold_time_s':[500,0],
            'objectives.destroyed_time_s':[0,400], 'objectives.team':['Team0','Team0'],
            'objectives.team_objective':['TitanShieldGenerator1','Tier2Lane1']})
    return rows


class BulkFeatureTests(unittest.TestCase):
    def test_future_outcomes_and_death_durations_cannot_change_earlier_features(self):
        rows=game();base=feature_row(rows,360)
        altered=copy.deepcopy(rows)
        for p in altered:
            p['winning_team']='Team1'
            p['death_details.death_duration_s']=[1]  # never a current countdown input
            p['items.sold_time_s']=[999,998]  # both still future at360
            p['objectives.destroyed_time_s'][1]=900
            p['stats.net_worth'][2]=999999  # future snapshot
        self.assertEqual(base,feature_row(altered,360))
        self.assertEqual(base['walker_lost_a'],0)
        self.assertEqual(base['death_increase_since_previous_a'],0)

    def test_snapshot_and_event_boundaries_are_exact(self):
        rows=game();self.assertEqual(common_snapshots(rows),[180,360,540])
        with self.assertRaises(ValueError):feature_row(rows,500)
        row=feature_row(rows,540)
        self.assertEqual(row['walker_lost_a'],1)
        self.assertEqual(row['death_increase_since_previous_a'],6)
        self.assertEqual(row['death_observation_interval_seconds'],180)
        self.assertEqual(row['sales_last180_a'],6)
        self.assertIsNone(feature_row(rows,180)['souls_growth_a'])

    def test_partial_rosters_and_misaligned_arrays_are_rejected(self):
        with self.assertRaises(ValueError):common_snapshots(game()[:-1])
        rows=game();rows[0]['stats.kills']=[0]
        with self.assertRaises(ValueError):common_snapshots(rows)

    def test_missing_events_remain_unknown(self):
        rows=game()
        for p in rows:
            p['death_details.game_time_s']=None
            p['objectives.destroyed_time_s']=None
        row=feature_row(rows,360)
        self.assertEqual(row['death_increase_since_previous_a'],0)
        self.assertIsNone(row['base_exposed_a'])
        self.assertIsNone(row['snapshot_deaths_x_exposure_a'])

    def test_incomplete_death_events_do_not_change_snapshot_death_features(self):
        rows=game();base=feature_row(rows,540)
        for p in rows:
            p['death_details.game_time_s']=[]
            p['death_details.death_duration_s']=[]
        self.assertEqual(base,feature_row(rows,540))
        self.assertIsNone(feature_row(rows,180)['death_increase_since_previous_a'])


class SharedArtifactTests(unittest.TestCase):
    def test_corrupt_export_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);folder=root/'models/v1';folder.mkdir(parents=True)
            f=folder/'model.txt';f.write_text('original')
            atomic_json(folder/'shared-manifest.json',{'sha256':{'model.txt':sha256(f)}})
            verify_export('v1',root)
            f.write_text('tampered')
            with self.assertRaises(ValueError):verify_export('v1',root)
            with self.assertRaises(ValueError):verify_export('../outside',root)

    def test_browser_failures_and_api_usage_still_consume_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);api=root/'api.json'
            atomic_json(api,{'total_downloaded_bytes':100,'active_reserved_bytes':0})
            b=BrowserBudget(root,api,limit=1000,download_directory=root/'external')
            args={'name':'one','url':'https://data.deadlock-api.com/file.parquet',
                  'allowance_bytes':800,'expected_file_bytes':100,'processing_headroom_bytes':0}
            b.reserve(**args);b.settle('one',error='network failed')
            self.assertEqual(b.status()['combined_incoming_bytes'],900)
            args['name']='two';args['allowance_bytes']=200
            with self.assertRaises(ValueError):b.reserve(**args)
            self.assertEqual(json.loads(api.read_text())['total_downloaded_bytes'],100)


class AvailabilityPurgingTests(unittest.TestCase):
    def records(self):
        start=datetime(2026,1,1,tzinfo=timezone.utc)
        return [{'match_id':i,'start_time_utc':(start+timedelta(hours=i)).isoformat(),
                 'outcome_available_at_utc':(start+timedelta(hours=i,minutes=30)).isoformat()}
                for i in range(40)]

    def test_every_main_boundary_purges_delayed_outcomes(self):
        rows=self.records();rows[23]['outcome_available_at_utc']=rows[25]['start_time_utc']
        rows[31]['outcome_available_at_utc']=rows[33]['start_time_utc']
        rows[39]['outcome_available_at_utc']='2026-01-04T00:00:00+00:00'
        result=purged_partitions(rows,'2026-01-03T00:00:00+00:00')
        self.assertIn(23,result['purged_ids']['fit'])
        self.assertIn(31,result['purged_ids']['tune'])
        self.assertIn(39,result['purged_ids']['calibrate'])
        self.assertNotIn(23,result['splits']['fit'])

    def test_all_forward_training_outcomes_precede_validation(self):
        rows=self.records();rows[19]['outcome_available_at_utc']=rows[25]['start_time_utc']
        folds=expanding_folds(rows);lookup={r['match_id']:r for r in rows}
        self.assertEqual(len(folds),5)
        for fold in folds:
            self.assertFalse(set(fold['train_ids']) & set(fold['validation_ids']))
            self.assertTrue(all(lookup[i]['outcome_available_at_utc']<fold['decision_boundary']
                                for i in fold['train_ids']))


if __name__=='__main__':unittest.main()
