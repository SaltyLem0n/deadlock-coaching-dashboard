"""Independently verify the saved current-broadcast demonstration without network."""
import hashlib
import json
from pathlib import Path
from deadlock_live.v2.budget import atomic_write_json, utc_now

root=Path('live-v2/audit')
source=root/'actual-live-model-final-state.json'
data=json.loads(source.read_bytes())['state']
target=json.loads((root/'current-live-validation-target.json').read_bytes())['metadata']
assert data['mode']=='live' and data['match_id']==target['match_id']==139861791
assert target['match_mode']==4 and target['game_mode']==1 and target['players_count']==12
prediction=data['live_prediction']
assert prediction['available'] and prediction['release_status']=='evaluated_experimental'
assert prediction['evaluation_summary']['production_approved'] is False
assert not prediction['evaluation_summary']['measured_test_beats_soul_lead_logistic']
assert set(data['stream_status'])=={'players','pawn','clock'}
assert all(status=='receiving' for status in data['stream_status'].values())
assert len(data['snapshot']['players'])==12
assert len({p['slot'] for p in data['snapshot']['players']})==12
coverage=data['v2_source_quality']['coverage']
assert all(coverage[key]==12 for key in ('alive_verified_count','inventory_verified_count','unspent_souls_verified_count','pawn_linked_count'))
assert all(value['available'] for value in prediction['group_availability'].values())
history=data['v2_score_history']
assert len(history)>=12 and len({r['prob_team_a'] for r in history})>1
assert history[-1]['seconds']>history[0]['seconds']>1200
assert all(row['mode']=='live' and abs(row['prob_team_a']+row['prob_team_b']-1)<1e-12 for row in history)
assert prediction['coached_team']=='team_b' and prediction['coached_team_name']=='The Archmother'
assert prediction['prob_coached_team']==prediction['prob_team_b']
stale=json.loads((root/'actual-live-stale-validation.json').read_bytes())['state']
assert not stale['live_prediction']['available'] and stale['coaching']['actionable_suppressed']
assert all(row['inventory']['historical_only'] for row in stale['coaching']['roster_roles'])
transfer=json.loads((root/'actual-live-validation-transfers.json').read_bytes())
assert transfer['budget']['active_reserved_bytes']==0
assert transfer['budget']['total_downloaded_bytes']<20_000_000_000
receipt={'verified_at_utc':utc_now(),'current_live_evidence':True,'recorded':False,
         'match_id':data['match_id'],'ranked_mode_verified':True,'normal_mode_verified':True,
         'source_state_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
         'model_version':prediction['model_version'],'experimental_not_production':True,
         'all_three_streams_receiving':True,'all_twelve_life_inventory_unspent_pawn_links_verified':True,
         'history_points':len(history),'first_prediction_observed_seconds':history[0]['seconds'],
         'last_prediction_observed_seconds':history[-1]['seconds'],
         'last_prob_team_a':history[-1]['prob_team_a'],'last_prob_team_b':history[-1]['prob_team_b'],
         'changing_complementary_predictions':True,'coached_team_mapping_passed':True,
         'deliberate_stream_limit_suppresses_prediction_and_calls':True,
         'stale_inventory_labelled_historical':True,'all_network_reservations_settled':True,
         'current_total_downloaded_payload_bytes':transfer['budget']['total_downloaded_bytes'],
         'stream_payload_bytes':sum(row['bytes'] for row in transfer['transfers']),
         'limitations':['Delayed spectator broadcast, not direct game-client telemetry',
                        'One current ranked broadcast is functional integration evidence, not accuracy validation',
                        'Validation transport was finite240s/400MB per response; normal production app path otherwise unchanged',
                        'Initial clock reconnect temporarily gated death features until twelve causal pawn links recovered',
                        'No fixed numbered item slots established; ownership and currency are separately verified']}
atomic_write_json(root/'actual-live-model-validation.json',receipt)
print(json.dumps(receipt,indent=2))
