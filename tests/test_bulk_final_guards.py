"""Check acquisition blinding and paired uncertainty without reading real final labels."""
from datetime import datetime,timezone,timedelta
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deadlock_live.shared import atomic_json,sha256


@unittest.skipUnless(importlib.util.find_spec('duckdb'),'Optional bulk tools required')
class FinalGuardTests(unittest.TestCase):
    def fixture(self,root):
        folder=root/'models/v1';folder.mkdir(parents=True)
        (folder/'candidate.joblib').write_bytes(b'owned synthetic test placeholder; never unpickled')
        protocol=root/'experiments/browser-bulk/v1/development-protocol.json'
        atomic_json(protocol,{'final_source_selection':{'parts':[
            {'file':'new.parquet','source_url':'https://data.deadlock-api.com/v1/tables/match_player/new.parquet','tier':'primary'},
            {'file':'extra.parquet','source_url':'https://data.deadlock-api.com/v1/tables/match_player/extra.parquet','tier':'fallback'}]}})
        data=root/'downloads/new.parquet';data.parent.mkdir();data.write_bytes(b'synthetic')
        freeze={'candidate_sha256':sha256(folder/'candidate.joblib'),
                'development_protocol_sha256':sha256(protocol),'source_hashes':{},
                'frozen_at_utc':(datetime.now(timezone.utc)-timedelta(seconds=60)).isoformat(),
                'already_acquired_files':[]}
        atomic_json(folder/'candidate-freeze.json',freeze)
        now=datetime.now(timezone.utc).isoformat()
        atomic_json(root/'manifests/browser-acquisition-budget.json',{'attempts':[
            {'name':'synthetic-browser','url':'https://data.deadlock-api.com/v1/tables/match_player/new.parquet',
             'status':'complete','sha256':sha256(data),'reserved_at_utc':now,'settled_at_utc':now}]})
        return folder,data,freeze

    def test_preexisting_or_changed_files_fail_before_label_import(self):
        from deadlock_live.bulk.evaluation import guard_final_files
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);folder,data,freeze=self.fixture(root)
            with patch('deadlock_live.bulk.evaluation.shared_root',return_value=root),\
                 patch('deadlock_live.bulk.evaluation.PROJECT',root):
                guard_final_files([data],'v1')
                with self.assertRaisesRegex(ValueError,'predeclared source order'):
                    guard_final_files([root/'downloads/unlisted.parquet'],'v1')
                ledger=root/'manifests/browser-acquisition-budget.json'
                saved=ledger.read_text();atomic_json(ledger,{'attempts':[]})
                with self.assertRaisesRegex(ValueError,'Missing post-freeze browser receipt'):
                    guard_final_files([data],'v1')
                ledger.write_text(saved)
                old=datetime.now(timezone.utc).timestamp()-120
                os.utime(data,(old,old))
                with self.assertRaisesRegex(ValueError,'before candidate freeze'):
                    guard_final_files([data],'v1')
                (folder/'candidate.joblib').write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError,'candidate content changed'):
                    guard_final_files([data],'v1')

    def test_source_pool_window_and_order_are_frozen(self):
        from deadlock_live.bulk.selection import final_selection,check_source_prefix
        plan={'parts':[{'file':f'{n}.parquet','source_url':f'https://data.deadlock-api.com/v1/tables/match_player/{n}.parquet',
                        'tier':'primary' if n<2 else 'fallback'} for n in range(4)]}
        frozen=final_selection(plan,'2026-02-01T00:00:00+00:00','2026-02-10T00:00:00+00:00')
        check_source_prefix(['0.parquet','1.parquet'],frozen)
        with self.assertRaisesRegex(ValueError,'date window differs'):
            final_selection(frozen,'2026-02-02T00:00:00+00:00','2026-02-10T00:00:00+00:00')
        with self.assertRaisesRegex(ValueError,'full primary'):
            check_source_prefix(['0.parquet'],frozen)
        with self.assertRaisesRegex(ValueError,'source order'):
            check_source_prefix(['0.parquet','1.parquet','3.parquet'],frozen)
        with self.assertRaisesRegex(ValueError,'positive width'):
            final_selection(plan,'2026-02-10T00:00:00+00:00','2026-02-01T00:00:00+00:00')

    def test_environment_drift_is_rejected_before_import(self):
        import json
        from deadlock_live.bulk.evaluation import guard_final_files
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);folder,data,freeze=self.fixture(root)
            path=root/'experiments/browser-bulk/v1/development-protocol.json'
            protocol=json.loads(path.read_text());protocol['environment']={'numpy':'0.0.synthetic-impossible'}
            atomic_json(path,protocol);freeze['development_protocol_sha256']=sha256(path)
            atomic_json(folder/'candidate-freeze.json',freeze)
            with patch('deadlock_live.bulk.evaluation.shared_root',return_value=root),\
                 patch('deadlock_live.bulk.evaluation.PROJECT',root):
                with self.assertRaisesRegex(ValueError,'environment version changed: numpy'):
                    guard_final_files([data],'v1')

    def test_paired_cluster_interval_preserves_identical_predictions(self):
        import pandas as pd
        from deadlock_live.bulk.evaluation import paired_intervals
        frame=pd.DataFrame({'match_id':[1,1,2,2,3,3],
            'start_time_utc':['2026-01-01']*2+['2026-01-02']*2+['2026-01-03']*2,
            'team_a_win':[0,0,1,1,0,0],'first':[.2,.3,.8,.7,.4,.1],'second':[.2,.3,.8,.7,.4,.1]})
        result=paired_intervals(frame,'first','second',replicates=100)
        self.assertEqual(result['match_ci95'],[0.,0.])
        self.assertEqual(result['start_day_cluster_ci95'],[0.,0.])
        self.assertEqual(result['games'],3)

    def test_descriptive_states_do_not_treat_frames_as_independent_games(self):
        import pandas as pd
        from deadlock_live.bulk.strata import describe
        d=pd.DataFrame({'match_id':[1]*10+[2,3], 'observed_seconds':[1980]*12,
            'team_a_win':[1]*10+[0,1], 'net_worth_diff':[1000.]*12,
            'death_increase_since_previous_a':[1.]*11+[None], 'death_increase_since_previous_b':[0.]*12,
            'death_observation_interval_seconds':[300.]*12,
            'base_exposed_a':[1.]*12})
        result=describe(d)
        self.assertEqual(result['excluded_late_frames_with_unknown_context'],1)
        cell=result['cells'][0]
        self.assertEqual(cell['unique_games'],2)
        self.assertEqual(cell['match_balanced_win_rate'],.5)
        self.assertTrue(cell['sparse_lt30_games'])


if __name__=='__main__':unittest.main()
