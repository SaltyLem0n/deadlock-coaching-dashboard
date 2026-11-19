"""Bounded real-network smoke test; saves current-stream evidence separately from playback."""
import argparse
import json
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from deadlock_live.runner import MatchRunner
from deadlock_live.api import utc_now


def verify_live(match_id, broadcast_url=None, seconds=90, checkpoint=None):
    runner = MatchRunner()
    runner.preview_enabled = checkpoint is None
    runner.start_live(match_id, broadcast_url)
    deadline = time.monotonic()+seconds
    last_status = None
    try:
        while time.monotonic() < deadline:
            current = runner.snapshot()
            if current['status'] != last_status:
                print(current['status']+': '+current['message'],flush=True)
                last_status = current['status']
            if current['status'] in ('error','rate_limited','ended'):
                raise RuntimeError(current['message'])
            checkpoint_ready = checkpoint is not None and checkpoint in runner.predictions
            if current['snapshot'] and (checkpoint_ready or (checkpoint is None and len(current['score_history']) >= 2)):
                snapshot = current['snapshot']
                result = {'verified_at_utc':utc_now(), 'source':'actual current hosted live stream',
                          'match_id':match_id, 'players':len(snapshot['players']),
                          'observed_seconds':snapshot['observed_seconds'],
                          'stream_status':current['stream_status'],
                          'received_age_seconds':current['received_age_seconds'],
                          'tick_rate':runner.state.tick_rate,
                          'distinct_scored_observations':len(current['score_history']),
                          'experimental_output':current['experimental'],
                          'checkpoint_outputs':[c for c in current['checkpoints'] if c['prediction']],
                          'session_folder':current['session_folder']}
                if result['players'] != 12 or result['received_age_seconds'] > 10:
                    raise RuntimeError('The current stream did not contain a fresh complete roster')
                target = PROJECT/'validation'/f'live-network-{match_id}.json'
                target.parent.mkdir(exist_ok=True)
                target.write_text(json.dumps(result,indent=2)+'\n')
                print(json.dumps({k:v for k,v in result.items() if k!='experimental_output'},indent=2),flush=True)
                if result['experimental_output']:
                    print('Experimental output:',result['experimental_output']['predicted_winner'],
                          'Amber score',round(result['experimental_output']['score_team_a'],4),flush=True)
                return result
            time.sleep(1)
        raise TimeoutError('No complete advancing live stream and two model outputs within the test window')
    finally:
        runner.stop()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('match_id',type=int)
    parser.add_argument('--broadcast-url')
    parser.add_argument('--seconds',type=int,default=90)
    parser.add_argument('--checkpoint',type=int,choices=(540,900,1200))
    args=parser.parse_args()
    verify_live(args.match_id,args.broadcast_url,args.seconds,args.checkpoint)
