"""Read an already-running local session twice; never starts/stops collection."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
import time
from urllib.request import urlopen

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from deadlock_live.shared import atomic_json,sha256


def observe(port,output):
    if not 1<=port<=65535:raise ValueError('Invalid local port')
    url=f'http://127.0.0.1:{port}/api/state'
    def read():
        with urlopen(url,timeout=5) as response:state=json.load(response)
        if Path(state['project_root']).resolve()!=ROOT.resolve():
            raise ValueError('Listener belongs to a different project')
        snapshot=state.get('snapshot') or {};prediction=state.get('live_prediction') or {}
        # Account identifiers, credentials and source/broadcast URLs are omitted.
        return {'read_at_utc':datetime.now(timezone.utc).isoformat(),'mode':state['mode'],
            'status':state['status'],'match_id':state['match_id'],
            'observed_seconds':snapshot.get('observed_seconds'),'tick':snapshot.get('tick'),
            'players':len(snapshot.get('players',[])),'received_age_seconds':state.get('received_age_seconds'),
            'stale':state.get('stale'),'available_prediction':prediction.get('available'),
            'prediction_observed_seconds':prediction.get('observed_seconds'),
            'prob_team_a':prediction.get('prob_team_a'),'model_version':prediction.get('model_version'),
            'error_count':len(state.get('errors',[])),
            'stream_status':{k:v for k,v in state.get('stream_status',{}).items() if v in ['live','connected','connecting','stopped','error']}}
    before=read();time.sleep(5);after=read()
    live=(before['mode']==after['mode']=='live' and before['match_id']==after['match_id']
          and before['players']==after['players']==12
          and before['observed_seconds'] is not None and after['observed_seconds'] is not None
          and after['observed_seconds']>before['observed_seconds']
          and before['available_prediction'] and after['available_prediction']
          and before['stale'] is False and after['stale'] is False
          and before['error_count']==after['error_count']==0)
    receipt={'verified_at_utc':datetime.now(timezone.utc).isoformat(),'url':url,
        'scope':'read-only observation of an existing user-started local session; no connect/stop calls',
        'before':before,'after':after,'actual_advancing_live_observation_verified':bool(live),
        'active_pointer_sha256':sha256(ROOT/'live-v2/active-model.json'),
        'public_hosting':False,'new_bulk_candidate_activated':False,
        'limitation':'not end-to-end latency, reconnect/bootstrap/objective parity or new-candidate accuracy validation'}
    atomic_json(output,receipt);print(json.dumps(receipt,indent=2))
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--output',required=True);args=parser.parse_args();observe(args.port,args.output)
