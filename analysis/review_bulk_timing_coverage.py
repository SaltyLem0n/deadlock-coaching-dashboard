"""Record actual development checkpoint support; no fits or new final outcomes."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import duckdb
from deadlock_live.bulk.timing import coverage
from deadlock_live.shared import atomic_json,shared_root,sha256


def review(version,output):
    folder=shared_root()/'datasets'/version
    manifest=json.loads((folder/'manifest.json').read_text())
    assert manifest['purpose']=='development_only','Do not open fresh final data with this development tool'
    assert sha256(folder/'features.parquet')==manifest['features_sha256']
    con=duckdb.connect();frame=con.read_parquet(str(folder/'features.parquet')).df();con.close()
    report={'dataset_version':version,'manifest_sha256':sha256(folder/'manifest.json'),
            'reviewed_at_utc':datetime.now(timezone.utc).isoformat(),**coverage(frame)}
    atomic_json(output,report)
    print(json.dumps({'dataset':version,'four_way_matched_games':report['four_cutoff_matched_games'],
        'per_cutoff':{m:{k:r[k] for k in ['observed_games_within_lag','actual_180second_lookback_games','eligible_untied_games']}
                      for m,r in report['per_cutoff'].items()},'limitation':report['limitation']}))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('dataset_version')
    parser.add_argument('--output',required=True);args=parser.parse_args();review(args.dataset_version,args.output)
