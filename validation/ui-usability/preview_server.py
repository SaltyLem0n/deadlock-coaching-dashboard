"""Offline browser fixtures for connection UI; never contacts a provider.

Run from the project root with its Python environment. Match IDs 1001..1008
select documented synthetic connection scenarios. Real recorded playback and
pause/resume still use the normal local runner. No production API changes.
"""
import argparse
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from deadlock_live.runner import MatchRunner
from deadlock_live.server import create_server


class PreviewRunner(MatchRunner):
    def __init__(self, sessions=None):
        super().__init__(sessions=sessions or ROOT / 'validation/ui-usability/preview-sessions')
        self.fixture_started = None
        self.fixture_id = None

    def start_live(self, match_id, broadcast_url=None):
        if match_id not in range(1001, 1009):
            raise ValueError('Offline UI preview accepts only fixture IDs 1001–1008.')
        if match_id == 1006:
            raise ValueError('Offline fixture: connection request rejected.')
        if match_id == 1007:
            time.sleep(2)  # Acknowledgement delay; tests immediate client feedback.
        self._prepare(match_id, 'live')
        self.fixture_started = time.monotonic()
        self.fixture_id = match_id

    def snapshot(self):
        state = super().snapshot()
        if (self.mode != 'live' or self.fixture_id != state['match_id']
                or self.fixture_started is None or self.stop_event.is_set()):
            return state
        elapsed = time.monotonic() - self.fixture_started
        kind = self.fixture_id
        status = 'connecting'
        if kind in (1001, 1007):
            status = 'live' if elapsed >= 5 else 'buffering' if elapsed >= 2 else 'connecting'
        elif kind == 1003 and elapsed >= 2:
            status = 'error'
        elif kind == 1004 and elapsed >= 2:
            status = 'rate_limited'
        elif kind == 1005:
            status = 'live' if elapsed >= 5 else 'reconnecting'
        elif kind == 1008:
            status = 'live'
        state['status'] = status
        state['message'] = 'Offline UI fixture: ' + {
            'connecting': 'finding the broadcast.', 'buffering': 'waiting for complete player and clock data.',
            'live': 'receiving synthetic telemetry; this is not a live-match verification.',
            'error': 'provider connection failed.', 'rate_limited': 'provider quota is cooling down.',
            'reconnecting': 'reconnecting to synthetic telemetry.',
        }[status]
        state['ui_test_fixture'] = True
        if status == 'rate_limited':
            state['cooldown'] = {'retry_at': time.time() + 60}
        if status == 'live':
            players = [dict(slot=i, team=2 if i < 6 else 3, hero_id=i+1,
                            souls=3000+i*100, kills=i, deaths=0, assists=i//2) for i in range(12)]
            state['snapshot'] = {'observed_seconds': 1210, 'tick': 77440, 'players': players}
            state['stream_status'] = {'players': 'receiving', 'clock': 'receiving'}
            state['coaching']['historical_only'] = False
            state['stale'] = kind == 1008
            state['received_age_seconds'] = 32 if kind == 1008 else 1
        return state


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    server = create_server(args.port, PreviewRunner())
    print(f'http://127.0.0.1:{server.server_address[1]}/', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.runner.stop()
    finally:
        server.server_close()
