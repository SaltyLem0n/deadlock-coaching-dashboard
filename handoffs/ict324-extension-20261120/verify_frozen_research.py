"""Verify frozen research independently of intentionally editable paper/site files.

Run with the dashboard's .venv Python. No fitting, export, downloads or UI changes.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
PROJECT=HERE.parents[1]
sys.path.insert(0,str(PROJECT))

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from deadlock_live.research import ResearchModels
from deadlock_live.shared import shared_root

HISTORICAL_SOURCE_HASHES = {
    'deadlock_live/v2/historical.py': 'b270f89e779385778df26003099e5ac2b3380c6654a01aa9d1be08d28f541814',
    'deadlock_live/v2/decoding.py': '06ec3770a267962522b070d531bbbb8b38511daaeb2be7a72d9b1db63f94fe57',
}


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    shared=shared_root()
    baseline=json.loads((shared/'manifests/reorganization-20261119-baseline.json').read_text())
    for path,expected in baseline['protected_files'].items():
        assert digest(path)==expected,path
    assert digest(PROJECT/'live-v2/active-model.json')==baseline['active_model_sha256']
    freeze=json.loads((shared/'models/browser-bulk-v1-balanced8000/candidate-freeze.json').read_text())
    for path,expected in freeze['source_hashes'].items():
        assert digest(PROJECT/path)==expected,path
    assert digest(shared/'models/browser-bulk-v1-balanced8000/candidate.joblib')==freeze['candidate_sha256']
    # Pin the reviewed sources without depending on an unpublished local audit dump.
    for relative_path,expected in HISTORICAL_SOURCE_HASHES.items():
        assert digest(PROJECT/relative_path)==expected,relative_path
    models=ResearchModels()
    data=pd.read_csv(models.folder/'clean_matches.csv',float_precision='round_trip')
    reference=pd.read_csv(Path(baseline['ict324_root'])/'data-study/final-comparison/audit/primary_predictions.csv',float_precision='round_trip')
    rows=[]
    with threadpool_limits(limits=1):
        for cutoff,bundle in sorted(models.models.items()):
            cfg=bundle['config']
            selected=data[data.cutoff_seconds.eq(cutoff)&data.partition.eq('test')].sort_values('match_id')
            ref=reference[reference.minute.eq(cutoff//60)].sort_values('match_id')
            assert len(selected)==len(ref)==200
            assert selected.match_id.tolist()==ref.match_id.tolist()
            predicted=bundle['model'].predict_proba(selected[cfg['columns']])[:,1]
            np.testing.assert_array_equal(predicted,ref.score_team_a.to_numpy())
            np.testing.assert_array_equal((predicted>=cfg['threshold']).astype(int),ref.predicted_team_a_win.to_numpy())
            rows.append({'cutoff_seconds':cutoff,'exact_predictions':len(selected),'max_probability_difference':0.0})
    result={'checked_at_utc':datetime.now(timezone.utc).isoformat(),
            'method':'Hash checks plus saved model inference; no fitting or exports',
            'protected_artifacts_unchanged':len(baseline['protected_files']),
            'frozen_source_files_unchanged':len(freeze['source_hashes']),
            'historical_decoder_sources_unchanged':True,'browser_candidate_unchanged':True,
            'active_pointer_unchanged':True,'exact_predictions':sum(r['exact_predictions'] for r in rows),
            'cutoffs':rows,'static_site_byte_identity_checked':False,
            'site_scope':'Paper/site revisions are intentionally editable; review their explicit file diff separately'}
    output=Path(sys.argv[1]) if len(sys.argv)>1 else HERE/'audit/frozen-research-verification.json'
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
