import json
from pathlib import Path
import random
import tempfile
import threading
import unittest
from unittest.mock import patch

import requests

from deadlock_live.match_results import recorded_result
from deadlock_live.recorded_library import RecordedMatchLibrary
from deadlock_live.runner import MatchRunner
from deadlock_live.server import create_server
from tests.test_pipeline import roster


def make_library(root, count=4):
    directory = root / 'live-v2/cohort-500/matches'
    directory.mkdir(parents=True)
    protocol = root / 'live-v2/models/live-v2-20261119-ranked500/frozen_protocol.json'
    protocol.parent.mkdir(parents=True)
    protocol.write_text(json.dumps({'split_manifest': {'splits': {
        'fit': list(range(1, count + 1)), 'tune': [], 'calibrate': [], 'test': [999]}}}))
    rows = []
    for mid in [*range(1, count + 1), 999]:
        rows.append({'match_id': mid, 'duration_s': 2400, 'sample_count': 2})
        doc = {'match_id': mid, 'semantics_status': 'verified', 'gold_is_verified_unspent': True,
               'metadata': {'match_id': mid, 'start_time_utc': '2020-01-01T00:00:00Z', 'duration_s': 2400,
                            'winning_team': 'Team0' if mid % 2 else 'Team1', 'team_a_win': mid % 2,
                            'match_outcome': 'TeamWin', 'not_scored': False, 'game_mode': 'Normal', 'match_mode': 'Ranked'},
               'samples': [{'match_id': mid, 'tick': 6400, 'observed_seconds': 100,
                            'players': roster(), 'features': {}}]}
        (directory / f'{mid}.json').write_text(json.dumps(doc))
    (root / 'live-v2/cohort-500/cohort_manifest.json').write_text(json.dumps({'matches': rows}))
    return RecordedMatchLibrary(root, rng=random.Random(336))


class RecordedLibraryTests(unittest.TestCase):
    def test_shuffled_development_pool_does_not_select_final_test_or_repeat_in_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = make_library(Path(tmp))
            self.assertEqual(lib.snapshot()['count'], 4)
            first = [int(lib.draw().stem) for _ in range(4)]
            self.assertEqual(set(first), {1, 2, 3, 4})
            self.assertNotEqual(int(lib.draw().stem), first[-1])
            self.assertNotIn('winner', json.dumps(lib.snapshot()))

    def test_two_recording_pool_handles_switching_from_a_fixed_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = make_library(Path(tmp), count=2)
            first = int(lib.draw().stem)
            other = 1 if first == 2 else 2
            self.assertEqual(int(lib.draw(exclude_match_id=other).stem), first)
            self.assertEqual(int(lib.draw(exclude_match_id=first).stem), other)

    def test_missing_short_and_removed_sources_are_not_played(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); make_library(root)
            p = root / 'live-v2/cohort-500/cohort_manifest.json'
            data = json.loads(p.read_text()); data['matches'][0]['duration_s'] = 900
            p.write_text(json.dumps(data))
            (root / 'live-v2/cohort-500/matches/2.json').unlink()
            lib = RecordedMatchLibrary(root)
            self.assertEqual(lib.snapshot()['count'], 2)
            (root / 'live-v2/cohort-500/matches/3.json').unlink()
            (root / 'live-v2/cohort-500/matches/4.json').unlink()
            with self.assertRaises(ValueError): lib.draw()
            self.assertFalse(lib.snapshot()['available'])

    def test_missing_library_is_unavailable_without_breaking_fixed_demos(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = RecordedMatchLibrary(Path(tmp))
            self.assertEqual(lib.snapshot()['count'], 0)
            with self.assertRaises(ValueError): lib.draw()

    def test_source_result_is_verified_only_for_canonical_path_and_consistent_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); make_library(root)
            p = root / 'live-v2/cohort-500/matches/2.json'
            with patch('deadlock_live.match_results.PROJECT', root):
                self.assertEqual(recorded_result(2, p)['winner_side'], 'team_b')
                data = json.loads(p.read_text()); data['metadata']['team_a_win'] = 1
                p.write_text(json.dumps(data))
                self.assertIsNone(recorded_result(2, p))
                data['metadata']['team_a_win'] = 0
                outside = root / 'outside.json'; outside.write_text(json.dumps(data))
                self.assertIsNone(recorded_result(2, outside))

    def test_invalid_random_source_does_not_stop_current_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); lib = make_library(root, count=1)
            p = lib.draw(); data = json.loads(p.read_text()); data['semantics_status'] = 'unverified'
            p.write_text(json.dumps(data))
            r = MatchRunner(sessions=root / 'sessions'); r._prepare(55, 'recorded')
            current = r.session_id
            with patch('deadlock_live.match_results.PROJECT', root):
                with self.assertRaises(ValueError):
                    r.start_recorded(p, require_verified_result=True)
            self.assertEqual(r.session_id, current)
            r.stop()

    def test_random_endpoint_plays_saved_sources_and_rejects_arbitrary_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); lib = make_library(root, count=2)
            r = MatchRunner(sessions=root / 'sessions'); r.recorded_library = lib
            server = create_server(0, r)
            worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                with patch('deadlock_live.match_results.PROJECT', root):
                    data = requests.get(base+'/api/recordings', timeout=3).json()
                    self.assertEqual(data['count'], 2)
                    response = requests.post(base+'/api/playback', json={'fixture': 'random'}, timeout=3)
                    self.assertEqual(response.status_code, 200)
                    r.threads[0].join(2)
                    first = r.state.match_id
                    self.assertIn(first, [1, 2])
                    self.assertEqual(r.snapshot()['match_result']['status'], 'verified')
                    response = requests.post(base+'/api/playback', json={'fixture': 'random'}, timeout=3)
                    self.assertEqual(response.status_code, 200)
                    self.assertNotEqual(r.state.match_id, first)
                    self.assertEqual(requests.post(base+'/api/playback', json={'fixture':'../../bad'}, timeout=3).status_code, 400)
            finally:
                r.stop()
                for thread in r.threads: thread.join(1)
                server.shutdown(); server.server_close(); worker.join(1)
