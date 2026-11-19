"""Recompute all600 frozen checkpoint probabilities through the shared export."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from deadlock_live.research import ResearchModels
from deadlock_live.shared import shared_root,sha256,atomic_json


def main():
    baseline=json.loads((shared_root()/'manifests/reorganization-20261119-baseline.json').read_text())
    assert all(sha256(p)==h for p,h in baseline['protected_files'].items())
    assert sha256(ROOT/'live-v2/active-model.json')==baseline['active_model_sha256']
    research=Path(baseline['ict324_root'])
    model=ResearchModels()
    assert model.folder.resolve()==(shared_root()/'models/ict324-frozen-9-15-20-v1').resolve()
    data=pd.read_csv(model.folder/'clean_matches.csv',float_precision='round_trip')
    reference=pd.read_csv(research/'data-study/final-comparison/audit/primary_predictions.csv',float_precision='round_trip')
    rows=[]
    with threadpool_limits(limits=1):
        for cutoff,bundle in sorted(model.models.items()):
            cfg=bundle['config']
            d=data[data.cutoff_seconds.eq(cutoff)&data.partition.eq('test')].sort_values('match_id')
            ref=reference[reference.minute.eq(cutoff//60)].sort_values('match_id')
            assert len(d)==len(ref)==200 and d.match_id.tolist()==ref.match_id.tolist()
            p=bundle['model'].predict_proba(d[cfg['columns']])[:,1]
            np.testing.assert_array_equal(p,ref.score_team_a.to_numpy())
            decisions=(p>=cfg['threshold']).astype(int)
            np.testing.assert_array_equal(decisions,ref.predicted_team_a_win.to_numpy())
            rows.append({'minute':cutoff//60,'games':len(d),'max_absolute_probability_difference':float(np.max(abs(p-ref.score_team_a.to_numpy()))),
                         'decision_matches':int(np.sum(decisions==ref.predicted_team_a_win.to_numpy()))})
    static=0
    for name,h in baseline['website_tracked_sha256'].items():
        if name in {'.gitignore','.gitattributes','README.md'}:continue
        assert sha256(research/name)==h,name
        static+=1
    assert not (research/'website/.git').exists()
    assert subprocess.run(['git','-C',str(research),'merge-base','--is-ancestor',baseline['ict324_head'],'HEAD']).returncode==0
    receipt={'owner':'Codex','method':'independent batched predict_proba recount; no refits',
             'shared_folder':str(model.folder),'checkpoint_recount':rows,'exact_predictions':sum(r['games'] for r in rows),
             'protected_files_unchanged':len(baseline['protected_files']),
             'static_website_files_byte_identical':static,'history_preserved':True,'active_pointer_unchanged':True}
    atomic_json(ROOT/'validation/shared-migration-verification.json',receipt)
    print(json.dumps(receipt,indent=2))


if __name__=='__main__':main()
