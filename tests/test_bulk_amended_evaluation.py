"""Availability exception tests use tiny inert/synthetic files, never real final labels."""
import ast
import contextlib
from datetime import datetime, timedelta, timezone
import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deadlock_live.bulk import amended_evaluation as amended, amended_importer, evaluation, importer
from deadlock_live.shared import PROJECT, BrowserBudget, atomic_json, sha256


class AmendedEvaluationTests(unittest.TestCase):
    @contextlib.contextmanager
    def fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); candidate='test-candidate'
            evidence=root/'experiments/browser-bulk'; evidence.mkdir(parents=True)
            folder=root/'models'/candidate; folder.mkdir(parents=True)
            downloads=root/'downloads'; downloads.mkdir()
            now=datetime.now(timezone.utc)
            frozen=(now-timedelta(minutes=20)).isoformat()
            recorded=(now-timedelta(minutes=10)).isoformat()
            prefix='https://data.deadlock-api.com/v1/tables/match_player/g3/base/'
            parts=[{'partition':n,'tier':'primary','file':f'original{n}.parquet',
                    'source_url':prefix+f'part-{n}/original{n}.parquet','display_mb':1}
                   for n in range(124,132)]
            lower='2026-01-10T00:00:00+00:00'; upper='2026-01-20T00:00:00+00:00'
            plan={'parts':parts,'minimum_start_utc':lower,'maximum_start_exclusive_utc':upper,
                  'sampling':{'maximum_games':1200,'per_utc_start_day_cap':150}}
            original=parts[6]
            replacement={**original,'file':'20261119T203300Z-48bfa20500e9-0.parquet'}
            replacement['source_url']=prefix+'part-130/'+replacement['file']
            selection=evidence/'final-source-selection-v1.json'; atomic_json(selection,plan)
            protocol=evidence/candidate/'development-protocol.json'
            atomic_json(protocol,{'final_source_selection':plan,'environment':{}})
            (folder/'candidate.joblib').write_bytes(b'inert candidate')
            (root/'frozen.py').write_bytes(b'frozen source')
            freeze={'candidate_sha256':sha256(folder/'candidate.joblib'),
                    'development_protocol_sha256':sha256(protocol),'frozen_at_utc':frozen,
                    'already_acquired_files':[],'source_hashes':{'frozen.py':sha256(root/'frozen.py')},
                    'all_previously_acquired_match_ids':[1,2,3],'final_source_selection':plan}
            atomic_json(folder/'candidate-freeze.json',freeze)
            amendment={'schema':1,'candidate_version':candidate,'recorded_at_utc':recorded,
                       'candidate_sha256':freeze['candidate_sha256'],'candidate_frozen_at_utc':frozen,
                       'frozen_development_protocol_sha256':sha256(protocol),
                       'original_source_selection_sha256':sha256(selection),
                       'original_part':original,'replacement_part':replacement,
                       'failed_browser_attempt':'failed-original','replacement_browser_attempt':'new130',
                       'replacement_not_yet_acquired':True,'new_final_predictions_exist':False}
            amendment_path=evidence/'amendment.json'; atomic_json(amendment_path,amendment)
            files=[]; attempts=[{'name':'failed-original','status':'failed','url':original['source_url']}]
            for n,part in enumerate(parts):
                part=replacement if n==6 else part
                path=downloads/part['file']; path.write_bytes(f'inert file {n}'.encode()); files.append(path)
                attempts.append({'name':'new130' if n==6 else f'new{n}','status':'complete',
                    'file':'downloads/'+part['file'],
                    'url':part['source_url'],'sha256':sha256(path),
                    'reserved_at_utc':(now-timedelta(minutes=15)).isoformat(),
                    'settled_at_utc':now.isoformat(),'allowance_bytes':path.stat().st_size})
            ledger=root/'manifests/browser-acquisition-budget.json'
            atomic_json(ledger,{'migration_extra_bytes':0,'attempts':attempts})
            atomic_json(root/'api.json',{'total_downloaded_bytes':0,'active_reserved_bytes':0})
            with patch.dict(os.environ,{'DEADLOCK_SHARED_ROOT':str(root)}),patch.object(amended,'PROJECT',root):
                yield root,candidate,files,amendment_path,amendment,freeze

    def test_permits_exact_full_amended_batch_and_preserves_original_guard(self):
        with self.fixture() as (root,candidate,files,path,record,_):
            freeze,receipts=amended.guard_final_files(files,candidate,path,sha256(path))
            self.assertEqual(len(receipts),8)
            with patch.object(evaluation,'PROJECT',root),self.assertRaises(ValueError):
                evaluation.guard_final_files(files,candidate)
            with self.assertRaisesRegex(ValueError,'full primary'):
                amended.guard_final_files(files[:-1],candidate,path,sha256(path))

    def test_requires_pinned_amendment_and_unmodified_model_and_source(self):
        with self.fixture() as (root,candidate,files,path,record,_):
            with self.assertRaisesRegex(ValueError,'amendment content changed'):
                amended.guard_final_files(files,candidate,path,'0'*64)
            (root/'frozen.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Source changed'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record,_):
            (root/'models'/candidate/'candidate.joblib').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'candidate content changed'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record,_):
            p=root/'experiments/browser-bulk'/candidate/'development-protocol.json'
            p.write_text(p.read_text()+' ')
            with self.assertRaisesRegex(ValueError,'protocol changed'):
                amended.guard_final_files(files,candidate,path,sha256(path))

    def test_rejects_other_shard_or_partition_and_receipt_mismatch(self):
        with self.fixture() as (root,candidate,files,path,record,_):
            record['replacement_part']['file']=record['replacement_part']['file'].replace('-0.parquet','-1.parquet')
            atomic_json(path,record)
            with self.assertRaisesRegex(ValueError,'first shard'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record,_):
            record['replacement_part']['source_url']=record['replacement_part']['source_url'].replace('/part-130/','/part-131/')
            atomic_json(path,record)
            with self.assertRaisesRegex(ValueError,'same-partition'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record,_):
            files[6].write_bytes(b'swapped file')
            with self.assertRaisesRegex(ValueError,'browser receipt'):
                amended.guard_final_files(files,candidate,path,sha256(path))

    def test_rejects_replacement_acquired_before_amendment(self):
        with self.fixture() as (root,candidate,files,path,record,_):
            old=datetime.fromisoformat(record['recorded_at_utc']).timestamp()-1
            os.utime(files[6],(old,old))
            with self.assertRaisesRegex(ValueError,'acquisition boundary'):
                amended.guard_final_files(files,candidate,path,sha256(path))

    def test_nested_importer_rejects_changed_sampling_exclusions_purpose_and_preserves_old_importer(self):
        with self.fixture() as (root,candidate,files,path,record,freeze):
            decl=freeze['final_source_selection']
            kw=dict(max_games=1200,per_day_cap=150,purpose='final_test',frozen_candidate=candidate,
                    excluded_match_ids=freeze['all_previously_acquired_match_ids'],
                    minimum_start_utc=decl['minimum_start_utc'],
                    maximum_start_utc=decl['maximum_start_exclusive_utc'],
                    amendment_path=path,amendment_sha256=sha256(path))
            # Original frozen importer MUST still reject the amended files
            with patch.object(evaluation,'PROJECT',root),self.assertRaisesRegex(ValueError,'predeclared source order'):
                importer.import_development(files,'orig-must-fail',max_games=1200,per_day_cap=150,
                    purpose='final_test',frozen_candidate=candidate,
                    excluded_match_ids=freeze['all_previously_acquired_match_ids'],
                    minimum_start_utc=decl['minimum_start_utc'],maximum_start_utc=decl['maximum_start_exclusive_utc'])
            with self.assertRaisesRegex(ValueError,'restricted to purpose=final_test'):
                amended_importer.import_amended_final(files,'bad-purpose',**{**kw,'purpose':'development_only'})
            with self.assertRaisesRegex(ValueError,'eligibility/sampling differs'):
                amended_importer.import_amended_final(files,'bad-max',**{**kw,'max_games':1000})
            with self.assertRaisesRegex(ValueError,'eligibility/sampling differs'):
                amended_importer.import_amended_final(files,'bad-day',**{**kw,'per_day_cap':100})
            with self.assertRaisesRegex(ValueError,'eligibility/sampling differs'):
                amended_importer.import_amended_final(files,'bad-excl',**{**kw,'excluded_match_ids':[1,2]})
            with self.assertRaisesRegex(ValueError,'eligibility/sampling differs'):
                amended_importer.import_amended_final(files,'bad-min',**{**kw,'minimum_start_utc':'2026-01-11T00:00:00+00:00'})
            with self.assertRaisesRegex(ValueError,'full primary'):
                amended_importer.import_amended_final(files[:-1],'missing-primary',**kw)
            with self.assertRaisesRegex(ValueError,'amendment content changed'):
                amended_importer.import_amended_final(files,'bad-amend',**{**kw,'amendment_sha256':'0'*64})

    def test_numeric_engine_ast_matches_frozen_evaluator(self):
        original=ast.parse(inspect.getsource(evaluation.score_final)).body[0]
        changed=ast.parse(inspect.getsource(amended.score_final)).body[0]
        changed.args=original.args
        # Replace only: (0) guard_final_files call, (4) import statement, (8) import_amended_final call
        changed.body[0]=original.body[0]
        self.assertIsInstance(changed.body[4],ast.ImportFrom)
        self.assertEqual(changed.body[4].module,'deadlock_live.bulk.amended_importer')
        changed.body[4]=original.body[4]
        self.assertIsInstance(changed.body[8],ast.Assign)
        self.assertEqual(changed.body[8].value.func.id,'import_amended_final')
        changed.body[8]=original.body[8]
        additions=[n for n in changed.body if isinstance(n,ast.Assign)
                   and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Name)
                   and n.value.func.id=='amendment_provenance']
        self.assertEqual(len(additions),1)
        changed.body.remove(additions[0])
        self.assertEqual(ast.dump(changed,include_attributes=False),ast.dump(original,include_attributes=False))

    def test_importer_transformation_ast_matches_frozen_importer(self):
        original=ast.parse(inspect.getsource(importer.import_development)).body[0]
        changed=ast.parse(inspect.getsource(amended_importer.import_amended_final)).body[0]
        # Strip everything before `root = shared_root()` (the guard preamble) and after `manifest = {...}` (provenance)
        def slice_body(fn_node):
            start=next(i for i,n in enumerate(fn_node.body)
                       if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id=='root')
            end=next(i for i,n in enumerate(fn_node.body)
                     if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Subscript)
                     and isinstance(n.targets[0].value,ast.Name) and n.targets[0].value.id=='manifest')
            tail=next(i for i,n in enumerate(fn_node.body)
                      if i > end and isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
                      and isinstance(n.value.func,ast.Name) and n.value.func.id=='atomic_json')
            return fn_node.body[start:end], fn_node.body[tail:]
        orig_core, orig_tail = slice_body(original)
        ch_core, ch_tail = slice_body(changed)
        self.assertGreater(len(orig_core), 20)
        self.assertEqual(len(ch_core), len(orig_core))
        diffs = [(i, ast.dump(a, include_attributes=False), ast.dump(b, include_attributes=False))
                 for i, (a, b) in enumerate(zip(orig_core, ch_core))
                 if ast.dump(a, include_attributes=False) != ast.dump(b, include_attributes=False)]
        # Only the 8GB spill budget headroom check and max_temp_directory_size='8GB' pragma may differ
        self.assertEqual(len(diffs), 2)
        self.assertIn('8500000000', diffs[0][2])
        self.assertIn('2500000000', diffs[0][1])
        self.assertIn("max_temp_directory_size='8GB'", diffs[1][2])
        self.assertIn("max_temp_directory_size='2GB'", diffs[1][1])
        self.assertEqual([ast.dump(n,include_attributes=False) for n in ch_tail],
                         [ast.dump(n,include_attributes=False) for n in orig_tail])

    @unittest.skipUnless(all(importlib.util.find_spec(p) for p in ['duckdb','matplotlib']),
                         'Install optional requirements-bulk.txt')
    def test_synthetic_end_to_end_amended_import_scoring_parity_recount_and_reports(self):
        import duckdb
        import joblib
        import numpy as np
        import pandas as pd
        from sklearn.dummy import DummyClassifier
        from threadpoolctl import threadpool_limits
        from deadlock_live.bulk import reports
        from deadlock_live.bulk.protocol import purged_partitions, expanding_folds
        from deadlock_live.bulk.selection import final_selection
        from deadlock_live.v2.model import FitOnlyPreprocessor, SigmoidCalibrator, PREPROCESSOR_MODE_LR
        from deadlock_live.v2.training import ClassPriorBaseline, SoulLeadLogisticBaseline
        from analysis import review_browser_bulk
        from tests.test_shared_bulk import game

        untouched=[PROJECT/'live-v2/active-model.json',PROJECT/'live-v2/budget/ledger.json']
        original_hashes={p:sha256(p) for p in untouched}
        with tempfile.TemporaryDirectory(prefix='ict336-amended-final-') as temp:
            root=Path(temp); candidate='synthetic-amended-v1'
            evidence_root=root/'experiments/browser-bulk'
            evidence=evidence_root/candidate
            model_folder=root/'models'/candidate
            model_folder.mkdir(parents=True)
            downloads=root/'downloads'; downloads.mkdir()
            now=datetime.now(timezone.utc)
            freeze_time=now-timedelta(minutes=20)
            recorded_time=now-timedelta(minutes=10)
            lower='2026-01-10T00:00:00+00:00'; upper='2026-01-20T00:00:00+00:00'
            prefix='https://data.deadlock-api.com/v1/tables/match_player/g3/base/'
            parts=[{'partition':n,'tier':'primary','file':f'orig{n}.parquet',
                    'source_url':prefix+f'part-{n}/orig{n}.parquet','display_mb':1}
                   for n in range(124,132)]
            selection=final_selection({'parts':parts},lower,upper)
            atomic_json(evidence_root/'final-source-selection-v1.json',selection)

            start_dev=datetime(2026,1,1,tzinfo=timezone.utc)
            dev=[{'match_id':i+1,'start_time_utc':(start_dev+timedelta(hours=i)).isoformat(),
                  'outcome_available_at_utc':(start_dev+timedelta(hours=i,minutes=30)).isoformat()} for i in range(80)]
            lookup={g['match_id']:g for g in dev}; folds=expanding_folds(dev)
            protocol={'dataset_version':'synthetic-development','main_partitions':purged_partitions(dev,lower),
                'expanding_folds':folds,'inner_partitions':{f['fold']:purged_partitions(
                    [lookup[mid] for mid in f['train_ids']],f['decision_boundary']) for f in folds},
                'final_not_before_utc':lower,'final_before_exclusive_utc':upper,
                'final_source_selection':selection,'unsupported':['synthetic fixture; not research performance']}
            atomic_json(evidence/'development-protocol.json',protocol)
            atomic_json(root/'datasets/synthetic-development/matches.json',dev)

            x=np.linspace(-1000,1000,10).reshape(-1,1); y=np.array([0]*4+[1]*6); w=np.ones(10)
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

            original_p130=parts[6]
            replacement_p130={**original_p130,'file':'20261119T203300Z-48bfa20500e9-0.parquet'}
            replacement_p130['source_url']=prefix+'part-130/'+replacement_p130['file']
            amendment={'schema':1,'candidate_version':candidate,'recorded_at_utc':recorded_time.isoformat(),
                       'candidate_sha256':freeze['candidate_sha256'],'candidate_frozen_at_utc':freeze['frozen_at_utc'],
                       'frozen_development_protocol_sha256':freeze['development_protocol_sha256'],
                       'original_source_selection_sha256':sha256(evidence_root/'final-source-selection-v1.json'),
                       'original_part':original_p130,'replacement_part':replacement_p130,
                       'failed_browser_attempt':'failed-p130','replacement_browser_attempt':'repl-p130',
                       'replacement_not_yet_acquired':True,'new_final_predictions_exist':False}
            amendment_path=evidence_root/'amendment-v1.json'
            atomic_json(amendment_path,amendment)

            # Build 8 synthetic Parquet parts (125 games per part = 1,000 games across 8 UTC start days)
            stamps=[180,360,540,720,900,1200,1500,1800,1980,2160,2340,2520]
            start_final=datetime(2026,1,10,tzinfo=timezone.utc)
            orig_files=[]; amended_files=[]
            attempts=[{'name':'failed-p130','status':'failed','url':original_p130['source_url'],'allowance_bytes':1}]
            for part_idx, part in enumerate(parts):
                records=[]
                for local_i in range(125):
                    i=part_idx*125+local_i
                    when=start_final+timedelta(days=part_idx,minutes=local_i)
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
                orig_p=downloads/part['file']
                con=duckdb.connect(); con.register('syn',pd.DataFrame(records))
                con.execute('COPY syn TO ? (FORMAT PARQUET)',[str(orig_p)]); con.close()
                orig_files.append(orig_p)
                attempts.append({'name':f'orig-{part_idx}','url':part['source_url'],'status':'complete',
                    'file':'downloads/'+orig_p.name,'sha256':sha256(orig_p),
                    'reserved_at_utc':(now-timedelta(minutes=15)).isoformat(),
                    'settled_at_utc':now.isoformat(),'allowance_bytes':orig_p.stat().st_size})
                if part_idx==6:
                    repl_p=downloads/replacement_p130['file']
                    repl_p.write_bytes(orig_p.read_bytes())
                    amended_files.append(repl_p)
                    attempts.append({'name':'repl-p130','url':replacement_p130['source_url'],'status':'complete',
                        'file':'downloads/'+repl_p.name,'sha256':sha256(repl_p),
                        'reserved_at_utc':(now-timedelta(minutes=5)).isoformat(),
                        'settled_at_utc':now.isoformat(),'allowance_bytes':repl_p.stat().st_size})
                else:
                    amended_files.append(orig_p)

            atomic_json(root/'api.json',{'total_downloaded_bytes':0,'active_reserved_bytes':0})
            atomic_json(root/'manifests/browser-acquisition-budget.json',{'migration_extra_bytes':0,'attempts':attempts})

            # 1. Score via amended evaluator (full nested amended_importer -> scoring -> recount -> reports)
            # Note: patch PROJECT on amended_evaluation so `PROJECT/'experiments/browser-bulk'` resolves inside temp,
            # while keeping actual source paths inside real PROJECT for sha256 provenance.
            with patch.dict(os.environ,{'DEADLOCK_SHARED_ROOT':str(root)}),\
                 patch.object(amended,'PROJECT',root),patch.object(reports,'PROJECT',root),\
                 patch.object(review_browser_bulk,'ROOT',root),\
                 patch('deadlock_live.bulk.amended_importer.BrowserBudget',lambda:BrowserBudget(root,root/'api.json')),\
                 patch('deadlock_live.bulk.amended_evaluation.amendment_provenance',
                       lambda ap,ah:{'status':'availability-amended final evaluation; original source protocol preserved',
                                     'amendment_file':Path(ap).name,'amendment_sha256':ah,
                                     'record':json.loads(Path(ap).read_text()),
                                     'amended_evaluator_sha256':sha256(Path(amended.__file__)),
                                     'original_evaluator_sha256':sha256(Path(evaluation.__file__)),
                                     'amended_importer_sha256':sha256(Path(amended_importer.__file__)),
                                     'original_importer_sha256':sha256(Path(importer.__file__))}),\
                 contextlib.redirect_stdout(io.StringIO()):
                res_amended=amended.score_final(candidate,amended_files,'syn-amended-final',amendment_path,sha256(amendment_path))
                self.assertEqual(res_amended['bands']['all']['games'],1000)
                self.assertEqual(res_amended['bands']['all']['days'],8)
                self.assertEqual(res_amended['bands']['all']['frames'],12000)
                dm=json.loads((root/'datasets/syn-amended-final/manifest.json').read_text())
                self.assertIn('amended_importer.py',dm['input_code_sha256'])
                self.assertIn('features.py',dm['input_code_sha256'])
                self.assertEqual(dm['availability_amendment']['amendment_sha256'],sha256(amendment_path))
                rep=review_browser_bulk.review(candidate)
                self.assertLess(rep['maximum_brier_difference'],1e-12)
                self.assertEqual(rep['availability_amendment_rechecked']['replacement_file'],replacement_p130['file'])
                out_plots=reports.render(candidate)
                self.assertGreater((out_plots/'final-brier-and-paired-intervals.png').stat().st_size,10000)
                self.assertGreater((out_plots/'final-calibration.png').stat().st_size,10000)
                card_text=(evidence/'MODEL_CARD.md').read_text()
                self.assertIn('availability-amended final evaluation',card_text)
                self.assertIn('not activated',card_text)
                with self.assertRaisesRegex(ValueError,'already exists'):
                    amended.score_final(candidate,amended_files,'syn-amended-repeat',amendment_path,sha256(amendment_path))

            # 2. Numeric scoring parity against original frozen evaluator on identical synthetic rows
            (evidence/'final-evaluation.json').unlink()
            with patch.dict(os.environ,{'DEADLOCK_SHARED_ROOT':str(root)}),\
                 patch.object(evaluation,'PROJECT',root),\
                 patch('deadlock_live.bulk.importer.BrowserBudget',lambda:BrowserBudget(root,root/'api.json')),\
                 contextlib.redirect_stdout(io.StringIO()):
                res_orig=evaluation.score_final(candidate,orig_files,'syn-orig-final')
            df_am=pd.read_csv(root/'datasets/syn-amended-final/frozen-final-predictions.csv.gz',float_precision='round_trip')
            df_or=pd.read_csv(root/'datasets/syn-orig-final/frozen-final-predictions.csv.gz',float_precision='round_trip')
            self.assertEqual(list(df_am.columns),list(df_or.columns))
            for col in [c for c in df_am.columns if c.startswith('p_') or c=='weight']:
                self.assertEqual(float(np.max(np.abs(df_am[col].to_numpy()-df_or[col].to_numpy()))),0.0)
            self.assertEqual(res_amended['bands']['all']['paired_comparisons']['p_additive_cal_minus_p_soul_lead']['delta'],
                             res_orig['bands']['all']['paired_comparisons']['p_additive_cal_minus_p_soul_lead']['delta'])
        self.assertEqual(original_hashes,{p:sha256(p) for p in untouched})


if __name__=='__main__':
    unittest.main()
