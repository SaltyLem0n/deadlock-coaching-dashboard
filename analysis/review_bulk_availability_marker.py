"""Quantify frozen partition margins; provider record time is not a public trace."""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
from deadlock_live.shared import shared_root,sha256,atomic_json


def review(candidate):
    root=ROOT/'experiments/browser-bulk'/candidate
    protocol=json.loads((root/'development-protocol.json').read_text())
    dataset=shared_root()/'datasets'/protocol['dataset_version']
    games=json.loads((dataset/'matches.json').read_text());lookup={g['match_id']:g for g in games}
    def ts(value):return datetime.fromisoformat(value).timestamp()
    def describe(ids,bound):
        margin=np.array([ts(bound)-ts(lookup[mid]['outcome_available_at_utc']) for mid in ids])
        assert np.all(margin>0)
        return {'games':len(ids),'minimum_margin_seconds':float(margin.min()),
            'median_margin_seconds':float(np.median(margin)),
            'games_with_marker_margin_at_most_seconds':{str(delay):int((margin<=delay).sum()) for delay in [60,300,900,3600,86400]}}
    rows={}
    for stage,ids in protocol['main_partitions']['splits'].items():
        rows['main_'+stage]=describe(ids,protocol['main_partitions']['boundaries'][stage])
    for fold in protocol['expanding_folds']:
        rows[f'outer{fold["fold"]}_train']=describe(fold['train_ids'],fold['decision_boundary'])
        inner=protocol['inner_partitions'][str(fold['fold'])]
        for stage,ids in inner['splits'].items():
            rows[f'inner{fold["fold"]}_{stage}']=describe(ids,inner['boundaries'][stage])
    delay=np.array([ts(g['outcome_available_at_utc'])-ts(g['start_time_utc'])-g['duration_s'] for g in games])
    assert np.all(delay>=0)
    record={'reviewed_at_utc':datetime.now(timezone.utc).isoformat(),'candidate':candidate,
        'protocol_sha256':sha256(root/'development-protocol.json'),
        'marker':'maximum created_at across latest player records',
        'verified_public_api_availability_timestamps':False,
        'verified_publication_delay_bound_seconds':None,
        'interpretation':'strict purging against the provider-record marker is verified; public visibility latency was not observed. Margin counts are sensitivity diagnostics, not measured publication delays or a new refit.',
        'marker_minus_start_plus_duration_quantile_seconds':dict(zip(['min','q25','median','q75','q95','max'],np.quantile(delay,[0,.25,.5,.75,.95,1]).tolist())),
        'partitions':rows,'refits':0,'new_final_data_read':False,
        'primary_source':'https://github.com/deadlock-api/deadlock-api/blob/98d457689b238a477956f20979924074024a2c74/db/clickhouse/default/match_player.sql'}
    atomic_json(root/'availability-marker-review.json',record)
    print(json.dumps({'main':{k:v for k,v in rows.items() if k.startswith('main_')},
                      'public_visibility_verified':False},indent=2))
    return record


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('candidate_version');review(p.parse_args().candidate_version)
