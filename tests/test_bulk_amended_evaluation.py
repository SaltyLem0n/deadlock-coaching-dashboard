"""Availability exception tests use tiny inert files, never real final labels."""
import ast
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import inspect
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deadlock_live.bulk import amended_evaluation as amended, evaluation
from deadlock_live.shared import atomic_json, sha256


class AmendedEvaluationTests(unittest.TestCase):
    @contextmanager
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
            plan={'parts':parts}; original=parts[6]
            replacement={**original,'file':'20261119T203300Z-48bfa20500e9-0.parquet'}
            replacement['source_url']=prefix+'part-130/'+replacement['file']
            selection=evidence/'final-source-selection-v1.json'; atomic_json(selection,plan)
            protocol=evidence/candidate/'development-protocol.json'
            atomic_json(protocol,{'final_source_selection':plan,'environment':{}})
            (folder/'candidate.joblib').write_bytes(b'inert candidate')
            (root/'frozen.py').write_bytes(b'frozen source')
            freeze={'candidate_sha256':sha256(folder/'candidate.joblib'),
                    'development_protocol_sha256':sha256(protocol),'frozen_at_utc':frozen,
                    'already_acquired_files':[],'source_hashes':{'frozen.py':sha256(root/'frozen.py')}}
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
                    'url':part['source_url'],'sha256':sha256(path),
                    'reserved_at_utc':(now-timedelta(minutes=15)).isoformat(),
                    'settled_at_utc':now.isoformat()})
            ledger=root/'manifests/browser-acquisition-budget.json'
            atomic_json(ledger,{'attempts':attempts})
            with patch.dict(os.environ,{'DEADLOCK_SHARED_ROOT':str(root)}),patch.object(amended,'PROJECT',root):
                yield root,candidate,files,amendment_path,amendment

    def test_permits_exact_full_amended_batch_and_preserves_original_guard(self):
        with self.fixture() as (root,candidate,files,path,record):
            freeze,receipts=amended.guard_final_files(files,candidate,path,sha256(path))
            self.assertEqual(len(receipts),8)
            with patch.object(evaluation,'PROJECT',root),self.assertRaises(ValueError):
                evaluation.guard_final_files(files,candidate)
            with self.assertRaisesRegex(ValueError,'full primary'):
                amended.guard_final_files(files[:-1],candidate,path,sha256(path))

    def test_requires_pinned_amendment_and_unmodified_model_and_source(self):
        with self.fixture() as (root,candidate,files,path,record):
            with self.assertRaisesRegex(ValueError,'amendment content changed'):
                amended.guard_final_files(files,candidate,path,'0'*64)
            (root/'frozen.py').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Source changed'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record):
            (root/'models'/candidate/'candidate.joblib').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'candidate content changed'):
                amended.guard_final_files(files,candidate,path,sha256(path))

    def test_rejects_other_shard_or_partition_and_receipt_mismatch(self):
        with self.fixture() as (root,candidate,files,path,record):
            record['replacement_part']['file']=record['replacement_part']['file'].replace('-0.parquet','-1.parquet')
            atomic_json(path,record)
            with self.assertRaisesRegex(ValueError,'first shard'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record):
            record['replacement_part']['source_url']=record['replacement_part']['source_url'].replace('/part-130/','/part-131/')
            atomic_json(path,record)
            with self.assertRaisesRegex(ValueError,'same-partition'):
                amended.guard_final_files(files,candidate,path,sha256(path))
        with self.fixture() as (root,candidate,files,path,record):
            files[6].write_bytes(b'swapped file')
            with self.assertRaisesRegex(ValueError,'browser receipt'):
                amended.guard_final_files(files,candidate,path,sha256(path))

    def test_rejects_replacement_acquired_before_amendment(self):
        with self.fixture() as (root,candidate,files,path,record):
            old=datetime.fromisoformat(record['recorded_at_utc']).timestamp()-1
            os.utime(files[6],(old,old))
            with self.assertRaisesRegex(ValueError,'acquisition boundary'):
                amended.guard_final_files(files,candidate,path,sha256(path))

    def test_numeric_engine_ast_matches_frozen_evaluator(self):
        original=ast.parse(inspect.getsource(evaluation.score_final)).body[0]
        changed=ast.parse(inspect.getsource(amended.score_final)).body[0]
        changed.args=original.args
        changed.body[0]=original.body[0]
        additions=[n for n in changed.body if isinstance(n,ast.Assign)
                   and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Name)
                   and n.value.func.id=='amendment_provenance']
        self.assertEqual(len(additions),1)
        changed.body.remove(additions[0])
        self.assertEqual(ast.dump(changed,include_attributes=False),ast.dump(original,include_attributes=False))


if __name__=='__main__':
    unittest.main()
