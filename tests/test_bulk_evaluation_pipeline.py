"""Synthetic end-to-end final scoring/recount/report test; no research evidence.

Uses 1,000 generated games only to exercise the real final-support gate. Constant
dummy estimators are fixtures, not trained Deadlock candidates. All data, models
and result files live in one temporary directory, never the real shared store.
"""
import contextlib
from datetime import datetime,timedelta,timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deadlock_live.shared import PROJECT,BrowserBudget,atomic_json,sha256
from tests.test_shared_bulk import game


@unittest.skipUnless(all(importlib.util.find_spec(p) for p in ['duckdb','matplotlib']),
                     'Install optional requirements-bulk.txt')
class FrozenEvaluationPipelineTests(unittest.TestCase):
    def test_synthetic_final_import_scoring_recount_and_reports(self):
        import duckdb
        import joblib
        import numpy as np
        import pandas as pd
        from sklearn.dummy import DummyClassifier
        from threadpoolctl import threadpool_limits
        from deadlock_live.bulk import evaluation,reports
        from deadlock_live.bulk.protocol import purged_partitions,expanding_folds
        from deadlock_live.bulk.selection import final_selection
        from deadlock_live.v2.model import FitOnlyPreprocessor,SigmoidCalibrator,PREPROCESSOR_MODE_LR
        from deadlock_live.v2.training import ClassPriorBaseline,SoulLeadLogisticBaseline
        from analysis import review_browser_bulk

        untouched=[PROJECT/'live-v2/active-model.json',PROJECT/'live-v2/budget/ledger.json']
        original={p:sha256(p) for p in untouched}
        with tempfile.TemporaryDirectory(prefix='ict336-synthetic-final-') as temp:
            root=Path(temp);candidate='synthetic-test-v1'
            evidence=root/'experiments/browser-bulk'/candidate
            model_folder=root/'models'/candidate
            model_folder.mkdir(parents=True)
            freeze_time=datetime.now(timezone.utc)-timedelta(minutes=1)
            lower='2026-01-10T00:00:00+00:00';upper='2026-01-20T00:00:00+00:00'
            source='https://data.deadlock-api.com/v1/tables/match_player/synthetic.parquet'
            selection=final_selection({'parts':[{'file':'synthetic.parquet','source_url':source,'tier':'primary'}]},lower,upper)
            start=datetime(2026,1,1,tzinfo=timezone.utc)
            dev=[{'match_id':i+1,'start_time_utc':(start+timedelta(hours=i)).isoformat(),
                  'outcome_available_at_utc':(start+timedelta(hours=i,minutes=30)).isoformat()} for i in range(80)]
            lookup={g['match_id']:g for g in dev};folds=expanding_folds(dev)
            protocol={'dataset_version':'synthetic-development','main_partitions':purged_partitions(dev,lower),
                'expanding_folds':folds,'inner_partitions':{f['fold']:purged_partitions(
                    [lookup[mid] for mid in f['train_ids']],f['decision_boundary']) for f in folds},
                'final_not_before_utc':lower,'final_before_exclusive_utc':upper,
                'final_source_selection':selection,'unsupported':['synthetic fixture; not research performance']}
            atomic_json(evidence/'development-protocol.json',protocol)
            atomic_json(root/'datasets/synthetic-development/matches.json',dev)
            # These tiny dummy fits exercise serialized estimator/calibrator interfaces.
            x=np.linspace(-1000,1000,10).reshape(-1,1);y=np.array([0]*4+[1]*6);w=np.ones(10)
            with threadpool_limits(limits=1):
                prep=FitOnlyPreprocessor(('net_worth_diff',),mode=PREPROCESSOR_MODE_LR)
                z=prep.fit_transform(x,sample_weight=w)
                dummy=DummyClassifier(strategy='prior').fit(z,y,sample_weight=w)
                cal=SigmoidCalibrator().fit(np.full(10,.6),y,sample_weight=w)
                item={'columns':('net_worth_diff',),'preprocessor':prep,'estimator':dummy,'calibrator':cal}
                models={name:{'selected_family':'lr','families':{'lr':item,'hgb':item}}
                        for name in ['base','death','objectives','additive','products','transactions']}
                baselines={'class_prior':ClassPriorBaseline().fit(y,w),
                           'soul_lead':SoulLeadLogisticBaseline().fit(x.ravel(),y,w)}
            bundle=model_folder/'candidate.joblib'
            joblib.dump({'models':models,'baselines':baselines,'protocol':protocol,'active':False},bundle)
            freeze={'candidate_sha256':sha256(bundle),'frozen_at_utc':freeze_time.isoformat(),
                'development_protocol_sha256':sha256(evidence/'development-protocol.json'),
                'source_hashes':{},'already_acquired_files':[],
                'all_previously_acquired_match_ids':list(lookup),'final_source_selection':selection}
            atomic_json(model_folder/'candidate-freeze.json',freeze)

            records=[];stamps=[180,360,540,720,900,1200,1500,1800,1980,2160,2340,2520]
            start=datetime(2026,1,10,tzinfo=timezone.utc)
            for i in range(1000):
                when=start+timedelta(days=i//125,minutes=i%125)
                for slot,p in enumerate(game()):
                    p.update(match_id=100000+i,account_id=1000000+12*i+slot,start_time=when,
                        created_at=when+timedelta(hours=1),duration_s=3000,game_mode_version=2,
                        winning_team='Team0' if i%2 else 'Team1',not_scored=False)
                    p['stats.time_stamp_s']=stamps
                    winning_side=(p['team']=='Team0')==bool(i%2)
                    p['stats.net_worth']=[1000+100*j+slot+300*winning_side for j in range(len(stamps))]
                    for stat in ['kills','deaths','assists']:
                        p['stats.'+stat]=[j//3 for j in range(len(stamps))]
                    p['objectives.destroyed_time_s']=[0,900,1500,2000]
                    p['objectives.team']=['Team0']*4
                    p['objectives.team_objective']=['Core','Tier1Lane1','BarrackBossLane1','TitanShieldGenerator1']
                    records.append(p)
            path=root/'downloads/synthetic.parquet';path.parent.mkdir()
            con=duckdb.connect();con.register('synthetic',pd.DataFrame(records))
            con.execute('COPY synthetic TO ?(FORMAT PARQUET)',[str(path)]);con.close()
            now=datetime.now(timezone.utc).isoformat()
            atomic_json(root/'api.json',{'total_downloaded_bytes':0,'active_reserved_bytes':0})
            atomic_json(root/'manifests/browser-acquisition-budget.json',{'migration_extra_bytes':0,'attempts':[
                {'name':'synthetic-only','url':source,'status':'complete','file':'downloads/synthetic.parquet',
                 'sha256':sha256(path),'reserved_at_utc':now,'settled_at_utc':now,
                 'allowance_bytes':path.stat().st_size}]})
            with patch.dict(os.environ,{'DEADLOCK_SHARED_ROOT':str(root)}),\
                 patch.object(evaluation,'PROJECT',root),patch.object(reports,'PROJECT',root),\
                 patch.object(review_browser_bulk,'ROOT',root),\
                 patch('deadlock_live.bulk.importer.BrowserBudget',lambda:BrowserBudget(root,root/'api.json')),\
                 contextlib.redirect_stdout(io.StringIO()):
                result=evaluation.score_final(candidate,[path],'synthetic-final')
                self.assertEqual(result['bands']['all']['games'],1000)
                self.assertEqual(result['bands']['all']['days'],8)
                self.assertEqual(result['bands']['all']['frames'],12000)
                report=review_browser_bulk.review(candidate)
                self.assertLess(report['maximum_brier_difference'],1e-12)
                output=reports.render(candidate)
                self.assertGreater((output/'final-brier-and-paired-intervals.png').stat().st_size,10000)
                self.assertGreater((output/'final-calibration.png').stat().st_size,10000)
                self.assertIn('not activated',(evidence/'MODEL_CARD.md').read_text())
                with self.assertRaisesRegex(ValueError,'already exists'):
                    evaluation.score_final(candidate,[path],'synthetic-final-repeat')
            self.assertFalse((root/'live-v2/active-model.json').exists())
        self.assertEqual(original,{p:sha256(p) for p in untouched})


if __name__=='__main__':unittest.main()
