import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

import requests

from deadlock_live.api import PROJECT
from deadlock_live.match_results import MatchResultClient, WinnerChecks, recorded_result, validate_result_rows
from deadlock_live.objectives_live import CombinedBudgetObjectiveStream
from deadlock_live.runner import ConflictError, MatchRunner
from deadlock_live.server import create_server
from deadlock_live.shared import BrowserBudget
from deadlock_live.v2.budget import BudgetLedger, HARD_CAP_BYTES
from tests.test_pipeline import roster


def eventually(predicate, timeout=4):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('Condition was not reached')


def metadata(side='Team0', mid=123):
    return [{'match_id': mid, 'start_time': '2026-01-01T00:00:00+00:00',
             'duration_s': 2400, 'winning_team': side, 'match_outcome': 'TeamWin'}]


class WinnerCallTests(unittest.TestCase):
    def test_asof_call_is_frozen_and_never_uses_future_or_old_rows(self):
        c = WinnerChecks()
        c.observe({'available': True, 'observed_seconds': 534, 'prob_team_a': .9}, 534)
        c.observe({'available': True, 'observed_seconds': 538, 'prob_team_a': .4}, 538)
        c.observe({'available': True, 'observed_seconds': 541, 'prob_team_a': .9}, 541)
        self.assertEqual(c.continuous[540]['predicted_side'], 'team_b')
        self.assertEqual(c.continuous[540]['observed_seconds'], 538)
        c.observe({'available': True, 'observed_seconds': 540, 'prob_team_a': .8}, 540)
        self.assertEqual(c.continuous[540]['predicted_side'], 'team_b')
        c.observe({'available': False, 'observed_seconds': 1201}, 1201)
        self.assertIsNone(c.continuous[900])
        self.assertIsNone(c.continuous[1200])

    def test_saved_threshold_decision_not_largest_score_controls_correctness(self):
        c = WinnerChecks()
        call = {'predicted_side': 'team_a', 'score_team_a': .47, 'threshold': .45, 'observed_seconds': 540}
        rows = c.rows({540: call}, {'status': 'verified', 'winner_side': 'team_a'}, 1200, True)
        self.assertEqual(rows[0]['status'], 'correct')
        self.assertEqual(rows[1]['status'], 'not_captured')
        self.assertEqual(c.rows({540: call}, {'status': 'verified', 'winner_side': 'team_b'}, 1200)[0]['status'], 'incorrect')
        self.assertEqual(c.rows({540: call}, {'status': 'pending'}, 1200)[0]['status'], 'awaiting_result')

    def test_short_recording_does_not_round_up_to_future_cutoff(self):
        c = WinnerChecks()
        c.observe({'available': True, 'observed_seconds': 1198, 'prob_team_a': .8}, 1198)
        c.finish()
        self.assertIsNone(c.continuous[1200])

    def test_result_validation_rejects_pending_conflicting_future_or_wrong_match(self):
        self.assertEqual(validate_result_rows(metadata(), 123)['winner_side'], 'team_a')
        self.assertEqual(validate_result_rows(metadata('Team1'), 123)['winner_side'], 'team_b')
        self.assertIsNone(validate_result_rows([], 123))
        self.assertIsNone(validate_result_rows(metadata() + metadata('Team1'), 123))
        self.assertIsNone(validate_result_rows(metadata(mid=124), 123))
        bad = metadata(); bad[0]['duration_s'] = 0
        self.assertIsNone(validate_result_rows(bad, 123))
        bad = metadata(); bad[0]['start_time'] = '2099-01-01T00:00:00+00:00'
        self.assertIsNone(validate_result_rows(bad, 123))


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.runner = MatchRunner(sessions=self.root / 'sessions')

    def tearDown(self):
        self.runner.stop()
        for t in self.runner.threads:
            t.join(2)
        self.tmp.cleanup()

    def test_pause_ack_freezes_frames_and_resume_preserves_checkpoint_and_spoilers(self):
        r = self.runner
        r.start_recorded(delay=.08)
        eventually(lambda: len(r.predictions) >= 1)
        sid = r.session_id
        r.playback_control(sid, 'pause')
        before = r.snapshot()
        time.sleep(.15)
        after = r.snapshot()
        self.assertEqual(before['snapshot'], after['snapshot'])
        self.assertEqual(before['soul_history'], after['soul_history'])
        self.assertEqual(before['checkpoints'], after['checkpoints'])
        self.assertNotIn('winner_side', after['match_result'])
        self.assertFalse(any(x['status'] in ('correct', 'incorrect') for x in after['prediction_checks']))
        r.playback_control(sid, 'resume')
        eventually(lambda: r.status == 'ended')
        state = r.snapshot()
        self.assertEqual(state['playback']['state'], 'finished')
        self.assertEqual(state['match_result']['winner_side'], 'team_a')
        self.assertTrue(all(x['status'] in ('correct', 'incorrect') for x in state['prediction_checks'] if x['predictor'] == 'ict324'))
        self.assertEqual(before['checkpoints'][0], state['checkpoints'][0])

    def test_stop_while_paused_wakes_worker_without_revealing_result(self):
        r = self.runner
        r.start_recorded(delay=.1)
        eventually(lambda: r.state.latest is not None)
        r.playback_control(r.session_id, 'pause')
        r.stop()
        r.threads[0].join(1)
        self.assertFalse(r.threads[0].is_alive())
        self.assertEqual(r.snapshot()['playback']['state'], 'stopped')
        self.assertNotIn('winner_side', r.snapshot()['match_result'])

    def test_session_replacement_cancels_paused_worker_and_rejects_old_actions(self):
        r = self.runner
        r.start_recorded(delay=.1)
        eventually(lambda: r.state.latest is not None)
        old, thread = r.session_id, r.threads[0]
        r.playback_control(old, 'pause')
        r.start_recorded(delay=0)
        thread.join(1)
        self.assertFalse(thread.is_alive())
        with self.assertRaises(ConflictError):
            r.playback_control(old, 'resume')
        eventually(lambda: r.status == 'ended')

    def test_unknown_recording_result_is_unavailable_and_labels_are_hash_bound(self):
        fixture = self.root / 'unknown.json'
        fixture.write_text(json.dumps({'match_id': 99, 'snapshots': [{'observed_seconds': 180, 'players': roster()}]}))
        self.runner.start_recorded(fixture, delay=0)
        eventually(lambda: self.runner.status == 'ended')
        self.assertEqual(self.runner.snapshot()['match_result']['status'], 'unavailable')
        self.assertIsNone(recorded_result(139032895, fixture))

    def test_dense_samples_and_wire_rows_can_pause(self):
        pilot = json.loads((PROJECT / 'live-v2/pilot-demo-match.json').read_bytes())
        fixtures = [
            {'match_id': pilot['match_id'], 'samples': pilot['samples'][:10]},
            {'match_id': 99, 'clock_rows': [{'tick': 0, 'game_start_time': 0, 'total_paused_ticks': 0, 'paused': False}],
             'controller_rows': [dict(p, tick=t, lobby_slot=p['slot'], entity_index=p['slot']+1, delta_type='update')
                                 for t in (6400, 6464, 6528, 6592) for p in roster()]},
        ]
        for i, data in enumerate(fixtures):
            fixture = self.root / f'{i}.json'; fixture.write_text(json.dumps(data))
            self.runner.start_recorded(fixture, delay=.06)
            eventually(lambda: self.runner.state.latest is not None)
            self.runner.playback_control(self.runner.session_id, 'pause')
            at = self.runner.snapshot()['snapshot']
            time.sleep(.12)
            self.assertEqual(at, self.runner.snapshot()['snapshot'])
            self.runner.playback_control(self.runner.session_id, 'resume')
            eventually(lambda: self.runner.status == 'ended')

    def test_clock_crossing_cutoff_freezes_last_eligible_call_without_new_v2_sample(self):
        r = self.runner
        pilot = json.loads((PROJECT / 'live-v2/pilot-demo-match.json').read_bytes())
        sample = max((s for s in pilot['samples'] if s['observed_seconds'] <= 540),
                     key=lambda s: s['observed_seconds'])
        r._prepare(pilot['match_id'], 'recorded')
        r.v2_tracker.reconstructor.latest_snapshot = sample
        r.v2_tracker.reconstructor.samples.append(sample)
        r.state.latest = {'observed_seconds': sample['observed_seconds'],
                          'tick': sample['tick'], 'players': sample['players']}
        r._score_v2()
        self.assertNotIn(540, r.winner_checks.continuous)
        r.state.latest['observed_seconds'] = 541
        r._score_v2()
        self.assertEqual(r.winner_checks.continuous[540]['observed_seconds'], sample['observed_seconds'])

    def test_transient_save_lock_does_not_lose_recorded_result(self):
        real_replace = Path.replace
        locked_once = []
        def replace(path, target):
            if path.name == 'prediction-540.json.tmp' and not locked_once:
                locked_once.append(True)
                raise PermissionError('Transient file lock')
            return real_replace(path, target)
        with unittest.mock.patch.object(Path, 'replace', replace):
            self.runner.start_recorded(delay=0)
            self.runner.threads[0].join(3)
        self.assertTrue(locked_once)
        self.assertEqual(self.runner.status, 'ended')
        self.assertEqual(self.runner.snapshot()['match_result']['status'], 'verified')

    def test_persistent_save_failure_stops_playback_and_keeps_result_hidden(self):
        original_save = self.runner._save
        def save(name, data):
            if name.startswith('prediction-'):
                raise PermissionError('Persistent file lock')
            original_save(name, data)
        with unittest.mock.patch.object(self.runner, '_save', side_effect=save):
            self.runner.start_recorded(delay=0)
            self.runner.threads[0].join(3)
        self.assertEqual(self.runner.status, 'error')
        self.assertEqual(self.runner.playback_state, 'stopped')
        self.assertNotIn('winner_side', self.runner.snapshot()['match_result'])


class LiveResultTests(unittest.TestCase):
    def test_stop_discards_inflight_automatic_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            entered, release = threading.Event(), threading.Event()
            def lookup(mid):
                entered.set(); release.wait(2)
                return validate_result_rows(metadata(mid=mid), mid)
            r = MatchRunner(sessions=tmp, result_client_factory=lambda: Mock(lookup=lookup, retry_at=0))
            r._prepare(123, 'live'); r._start_result_poll()
            self.assertTrue(entered.wait(1))
            r.stop(); release.set(); r.threads[-1].join(1)
            self.assertEqual(r.match_result['status'], 'pending')
            self.assertEqual(r.status, 'stopped')

    def test_late_lookup_cannot_apply_to_replacement_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            entered, release = threading.Event(), threading.Event()
            def lookup(mid):
                entered.set(); release.wait(2)
                return validate_result_rows(metadata(mid=mid), mid)
            r = MatchRunner(sessions=tmp, result_client_factory=lambda: Mock(lookup=lookup, retry_at=0))
            r._prepare(123, 'live'); old = r.session_id
            t = threading.Thread(target=lambda: r.check_result(old)); t.start()
            self.assertTrue(entered.wait(1))
            r._prepare(456, 'live'); release.set(); t.join(1)
            self.assertEqual(r.match_result['status'], 'pending')
            r.stop()

    def test_verified_outcome_finishes_live_session_but_pending_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = Mock(retry_at=0); client.lookup.return_value = None
            r = MatchRunner(sessions=tmp, result_client_factory=lambda: client)
            r._prepare(123, 'live'); r.status = 'live'
            r.check_result(r.session_id)
            self.assertEqual(r.status, 'live')
            r.result_next_check = 0
            client.lookup.return_value = validate_result_rows(metadata('Team1'), 123)
            r.check_result(r.session_id)
            self.assertEqual(r.match_result['winner_side'], 'team_b')
            self.assertEqual(r.status, 'ended')
            self.assertTrue(r.stop_event.is_set())
            r.stop()


class LookupBudgetTests(unittest.TestCase):
    def test_truncated_or_failed_reads_remain_unverified_and_release_reservations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            browser = BrowserBudget(root=root / 'browser', api_ledger=ledger.ledger_path, limit=HARD_CAP_BYTES)
            response = Mock(status_code=200, headers={}, raw=io.BytesIO(b'x' * 65536))
            session = Mock(); session.get.return_value = response
            guard = CombinedBudgetObjectiveStream(ledger=ledger, browser_budget=browser, session=session)
            c = MatchResultClient(guard=guard)
            with self.assertRaises(ValueError): c.lookup(123)
            self.assertEqual(ledger.total_downloaded_bytes, 65536)
            self.assertEqual(ledger.active_reserved_bytes, 0)
            response.raw = Mock()
            response.raw.read.side_effect = [b'partial', OSError('broken stream')]
            with self.assertRaises(OSError): c.lookup(123)
            self.assertEqual(ledger.total_downloaded_bytes, 65536 + 7 + 4096)
            self.assertEqual(ledger.active_reserved_bytes, 0)

    def test_bounded_lookup_cache_cooldown_and_exhausted_combined_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            browser = BrowserBudget(root=root / 'browser', api_ledger=ledger.ledger_path, limit=HARD_CAP_BYTES)
            raw = io.BytesIO(json.dumps(metadata()).encode())
            response = Mock(status_code=200, headers={}, raw=raw)
            session = Mock(); session.get.return_value = response
            guard = CombinedBudgetObjectiveStream(ledger=ledger, browser_budget=browser, session=session)
            c = MatchResultClient(guard=guard)
            self.assertEqual(c.lookup(123)['winner_side'], 'team_a')
            self.assertEqual(ledger.total_downloaded_bytes, len(json.dumps(metadata()).encode()))
            c.lookup(123); self.assertEqual(session.get.call_count, 1)
            response.status_code = 429; response.headers = {'Retry-After': '120'}; response.raw = io.BytesIO(b'{}')
            with self.assertRaises(ValueError): c.lookup(124)
            self.assertGreater(c.retry_at, time.time() + 110)
            with self.assertRaises(ValueError): c.lookup(124)
            self.assertEqual(session.get.call_count, 2)
            c.retry_at = 0
            with unittest.mock.patch.object(guard, 'combined_remaining_bytes', return_value=0):
                with self.assertRaises(ValueError): c.lookup(124)
            self.assertEqual(session.get.call_count, 2)
            self.assertEqual(ledger.active_reserved_bytes, 0)


class ResultEndpointTests(unittest.TestCase):
    def test_controls_reject_stale_sessions_and_wrong_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = MatchRunner(sessions=tmp)
            server = create_server(0, r)
            t = threading.Thread(target=server.serve_forever, daemon=True); t.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                r.start_recorded(delay=.1)
                sid = r.session_id
                self.assertEqual(requests.post(base+'/api/playback/control', json={'session_id': 'old', 'action': 'pause'}).status_code, 409)
                self.assertEqual(requests.post(base+'/api/playback/control', json={'session_id': sid, 'action': 'pause'}).status_code, 200)
                self.assertEqual(requests.get(base+'/api/state').json()['playback']['state'], 'paused')
                self.assertEqual(requests.post(base+'/api/result/check', json={'session_id': sid}).status_code, 400)
                self.assertEqual(requests.post(base+'/api/playback/control', json={'session_id': sid, 'action': 'invalid'}).status_code, 400)
            finally:
                r.stop(); server.shutdown(); server.server_close(); t.join(1)
