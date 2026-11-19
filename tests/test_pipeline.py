import copy
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import requests

from deadlock_live.api import ApiError, DeadlockApi, QUERIES, check_broadcast_url, sse_events
from deadlock_live.coaching import ComebackModel, build_coaching_advice
from deadlock_live.research import PROJECT, ResearchModels
from deadlock_live.runner import APP_ID, MatchRunner
from deadlock_live.server import classify_port_occupant, create_server, resolve_static_asset
from deadlock_live.state import MatchState, feature_row, slot_number, validate_players


def roster(souls=1000):
    return [{'slot': i, 'team': 2 if i < 6 else 3, 'hero_id': i + 1,
             'souls': souls + i * 100, 'kills': i, 'deaths': 0, 'assists': i // 2} for i in range(12)]


def balanced_roster(souls_a, souls_b, kills_a=0, kills_b=0, deaths_a=0, deaths_b=0,
                    assists_a=0, assists_b=0, hero_offset=1):
    """Build a valid 12-player roster with exact team soul and cumulative KDA totals."""
    players = []
    for team, total_s, tot_k, tot_d, tot_a, slot_base in (
        (2, souls_a, kills_a, deaths_a, assists_a, 0),
        (3, souls_b, kills_b, deaths_b, assists_b, 6),
    ):
        base_s, rem_s = divmod(total_s, 6)
        base_k, rem_k = divmod(tot_k, 6)
        base_d, rem_d = divmod(tot_d, 6)
        base_a, rem_a = divmod(tot_a, 6)
        for idx in range(6):
            slot = slot_base + idx
            players.append({
                'slot': slot,
                'team': team,
                'hero_id': hero_offset + slot,
                'souls': base_s + (rem_s if idx == 0 else 0),
                'kills': base_k + (rem_k if idx == 0 else 0),
                'deaths': base_d + (rem_d if idx == 0 else 0),
                'assists': base_a + (rem_a if idx == 0 else 0),
            })
    return players


def frame(state_obj, seconds, players=None):
    for player in players or roster():
        state_obj.apply('players', {'tick': round(seconds * 64), 'entity_index': player['slot'] + 1,
                                    'delta_type': 'update', 'lobby_slot': player['slot'], **player})
    state_obj.commit()


def state():
    result = MatchState(1)
    result.apply('clock', {'tick': 0, 'game_start_time': 0, 'total_paused_ticks': 0, 'paused': False})
    return result


class StateTests(unittest.TestCase):
    def test_future_stats_cannot_change_checkpoint(self):
        live = state()
        frame(live, 539.875, roster(1000))
        frame(live, 540.125, roster(9000))
        saved = live.checkpoints[540]
        self.assertEqual(saved['observed_seconds'], 539.875)
        self.assertEqual(saved['players'][0]['souls'], 1000)
        self.assertEqual(saved['lag_seconds'], 0.125)
        frame(live, 550, roster(20000))
        self.assertEqual(live.checkpoints[540], saved)

    def test_late_join_does_not_invent_earlier_data(self):
        live = state()
        frame(live, 1000)
        frame(live, 1000.125)
        self.assertNotIn(540, live.checkpoints)
        self.assertNotIn(900, live.checkpoints)
        self.assertIn(540, live.missed)

    def test_gap_before_cutoff_is_rejected(self):
        live = state()
        frame(live, 897)
        frame(live, 901)
        self.assertNotIn(900, live.checkpoints)
        self.assertIn(900, live.missed)

    def test_partial_roster_and_missing_fields_are_not_zero_filled(self):
        live = state()
        frame(live, 500, roster()[:11])
        self.assertIsNone(live.latest)
        players = roster()
        del players[-1]['souls']
        frame(live, 501, players)
        self.assertIsNone(live.latest)

    def test_null_update_preserves_known_values(self):
        live = state()
        frame(live, 500)
        live.apply('players', {'tick': 500 * 64 + 8, 'entity_index': 1, 'delta_type': 'update', 'souls': None})
        live.commit()
        self.assertEqual(live.latest['players'][0]['souls'], 1000)

    def test_spectators_are_excluded(self):
        live = state()
        frame(live, 500)
        live.apply('players', {'tick': 500 * 64 + 8, 'entity_index': 14, 'delta_type': 'create',
                               'lobby_slot': 14, 'team': 1, 'hero_id': 0, 'souls': 0})
        live.commit()
        self.assertEqual(len(live.latest['players']), 12)

    def test_duplicate_slots_are_rejected(self):
        players = roster()
        players[11]['slot'] = 0
        with self.assertRaises(ValueError):
            validate_players(players)

    def test_hex_slot_is_little_endian(self):
        self.assertEqual(slot_number('0b00000000000000'), 11)

    def test_clock_uses_tick_rate_start_and_pause_offset(self):
        live = MatchState(1, tick_rate=64)
        live.apply('clock', {'tick': 0, 'game_start_time': 10, 'total_paused_ticks': 128})
        frame(live, 100)
        self.assertEqual(live.latest['observed_seconds'], 88)

    def test_active_pause_freezes_clock(self):
        live = MatchState(1)
        live.apply('clock', {'tick': 0, 'game_start_time': 10, 'total_paused_ticks': 128,
                            'pause_start_tick': 90 * 64, 'paused': True})
        frame(live, 100)
        self.assertEqual(live.latest['observed_seconds'], 78)

    def test_twenty_minute_growth_uses_fifteen_minute_frame(self):
        live = state()
        frame(live, 900, roster(1000))
        frame(live, 900.125, roster(1000))
        frame(live, 1199.875, roster(2500))
        frame(live, 1200.125, roster(3000))
        features = live.checkpoint_features(1200)
        self.assertEqual(features['team_a_rank_1_soul_growth_per_minute'], round(1500 * 60 / 299.875, 6))
        self.assertEqual(features['team_a_rank_1_souls'], 3000)

    def test_twenty_minute_model_requires_prior_soul_frame(self):
        live = state()
        frame(live, 1199.875)
        frame(live, 1200.125)
        with self.assertRaisesRegex(ValueError, '15-minute'):
            live.checkpoint_features(1200)

    def test_rolling_buffer_samples_every_five_seconds_and_is_bounded(self):
        live = state()
        for sec in range(0, 700, 1):
            frame(live, sec, roster(1000 + sec))
        self.assertLessEqual(len(live.recent_snapshots), 120)
        times = [s['observed_seconds'] for s in live.recent_snapshots]
        for earlier_t, later_t in zip(times, times[1:]):
            self.assertGreaterEqual(later_t - earlier_t, 5.0)
        picked = live.snapshot_before(650.0, 180.0, 5.0)
        self.assertIsNotNone(picked)
        self.assertEqual(picked['observed_seconds'], 470.0)
        picked_within_tol = live.snapshot_before(653.0, 180.0, 5.0)
        self.assertIsNotNone(picked_within_tol)
        self.assertEqual(picked_within_tol['observed_seconds'], 470.0)

    def test_snapshot_before_rejects_sparse_future_and_after_target(self):
        live = state()
        for sec in (180, 360, 540, 720, 900, 1200):
            frame(live, sec, roster(1000 + sec))
            frame(live, sec + 0.125, roster(1000 + sec))
        valid_900 = live.snapshot_before(900.125, 180.0, 5.0)
        self.assertIsNotNone(valid_900)
        self.assertEqual(valid_900['observed_seconds'], 720.0)
        # 1200 -> 900 is a 5-minute gap; must not be treated as a 3-minute observation.
        self.assertIsNone(live.snapshot_before(1200.125, 180.0, 5.0))
        # Boundary tolerance: 540 - 360 = 180 (ok), 545 - 360 = 185 (ok), 545.5 - 360 = 185.5 (too old), 539.5 - 360 = 179.5 (after target).
        self.assertEqual(live.snapshot_before(545.0, 180.0, 5.0)['observed_seconds'], 360.0)
        self.assertIsNone(live.snapshot_before(545.5, 180.0, 5.0))
        self.assertIsNone(live.snapshot_before(539.5, 180.0, 5.0))
        # Must never select future observations.
        self.assertIsNone(live.snapshot_before(300.0, 180.0, 5.0))


class ComebackModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = ComebackModel()

    def test_verify_confirms_frozen_artifact_integrity(self):
        info = self.model.verify()
        self.assertEqual(info['checkpoint_seconds'], 720)
        self.assertTrue(info['model_sha256'])

    def test_missing_history_yields_unavailable_without_zero_fill(self):
        snap_720 = {'match_id': 1, 'observed_seconds': 720.0, 'players': balanced_roster(46000, 50000)}
        res = self.model.score_12m(snap_720, None)
        self.assertEqual(res['status'], 'unavailable')
        self.assertFalse(res['available'])
        self.assertIn('9:00', res['reason'])
        self.assertIsNone(res['deficit_change_3min'])
        self.assertIsNone(res['comeback_probability'])
        self.assertIsNone(res['predicted_comeback'])

        snap_540 = {'match_id': 1, 'observed_seconds': 540.0, 'players': balanced_roster(34000, 36000)}
        res_no_12 = self.model.score_12m(None, snap_540)
        self.assertEqual(res_no_12['status'], 'unavailable')
        self.assertFalse(res_no_12['available'])
        self.assertIn('12:00', res_no_12['reason'])

    def test_future_stale_and_invalid_observations_rejected(self):
        valid_720 = {'match_id': 1, 'observed_seconds': 720.0, 'players': balanced_roster(46000, 50000)}
        valid_540 = {'match_id': 1, 'observed_seconds': 540.0, 'players': balanced_roster(34000, 36000)}

        after_720 = {**valid_720, 'observed_seconds': 720.1}
        self.assertEqual(self.model.score_12m(after_720, valid_540)['status'], 'unavailable')

        after_540 = {**valid_540, 'observed_seconds': 540.05}
        self.assertEqual(self.model.score_12m(valid_720, after_540)['status'], 'unavailable')

        stale_720 = {**valid_720, 'observed_seconds': 718.9}
        self.assertEqual(self.model.score_12m(stale_720, valid_540)['status'], 'unavailable')

        stale_540 = {**valid_540, 'observed_seconds': 538.9}
        self.assertEqual(self.model.score_12m(valid_720, stale_540)['status'], 'unavailable')

        incomplete_540 = {'match_id': 1, 'observed_seconds': 540.0, 'players': balanced_roster(34000, 36000)[:11]}
        res_bad = self.model.score_12m(valid_720, incomplete_540)
        self.assertEqual(res_bad['status'], 'unavailable')
        self.assertIsNone(res_bad['deficit_change_3min'])

        # Exact 1.0s lag boundary is valid.
        edge_720 = {**valid_720, 'observed_seconds': 719.0}
        edge_540 = {**valid_540, 'observed_seconds': 539.0}
        res_edge = self.model.score_12m(edge_720, edge_540)
        self.assertEqual(res_edge['status'], 'available')
        self.assertTrue(res_edge['available'])

    def test_equal_souls_at_12_is_not_applicable_without_invented_fifty_percent(self):
        snap_540 = {'match_id': 1, 'observed_seconds': 540.0, 'players': balanced_roster(35000, 37000)}
        snap_720 = {'match_id': 1, 'observed_seconds': 720.0, 'players': balanced_roster(49000, 49000)}
        res = self.model.score_12m(snap_720, snap_540)
        self.assertEqual(res['status'], 'not_applicable')
        self.assertFalse(res['available'])
        self.assertIsNone(res['comeback_probability'])
        self.assertIsNone(res['predicted_comeback'])
        self.assertIsNone(res['deficit_change_3min'])
        self.assertIsNone(res['trailing_team'])
        self.assertEqual(res['soul_deficit'], 0)
        self.assertIn('tied', res['reason'].lower())

    def test_lead_reversal_keeps_same_trailing_side_for_9_to_12_change(self):
        # At 9:00 Amber led by 4,000; at 12:00 Amber trails by 2,000 -> change is +6,000 for Amber.
        snap_540 = {'match_id': 1, 'observed_seconds': 540.0, 'players': balanced_roster(40000, 36000)}
        snap_720 = {'match_id': 1, 'observed_seconds': 720.0, 'players': balanced_roster(48000, 50000)}
        res = self.model.score_12m(snap_720, snap_540)
        self.assertEqual(res['status'], 'available')
        self.assertTrue(res['available'])
        self.assertEqual(res['trailing_team'], 'Hidden King')
        self.assertEqual(res['leading_team'], 'The Archmother')
        self.assertEqual(res['trailing_side'], 'team_a')
        self.assertEqual(res['leading_side'], 'team_b')
        self.assertEqual(res['soul_deficit'], 2000)
        self.assertEqual(res['previous_deficit_same_team'], -4000)
        self.assertEqual(res['deficit_change_3min'], 6000)
        self.assertTrue(res['lead_reversed'])
        self.assertGreater(res['comeback_probability'], 0.0)
        self.assertLess(res['comeback_probability'], 1.0)


class CoachingAdviceTests(unittest.TestCase):
    def test_late_join_does_not_wait_for_a_past_checkpoint(self):
        snap = {'match_id': 1, 'observed_seconds': 1200.0, 'players': balanced_roster(60000, 66000)}
        advice = build_coaching_advice(snap, active_checkpoint=None)
        self.assertIn('No evaluated winner checkpoint', advice['summary'])
        self.assertNotIn('Waiting for the 9:00', advice['summary'])
        snap['observed_seconds'] = 500.0
        self.assertIn('Waiting for the 9:00', build_coaching_advice(snap)['summary'])

    def test_roles_start_unassigned_and_allow_multiple_and_clear(self):
        snap = {'match_id': 1, 'observed_seconds': 720.0, 'players': balanced_roster(46000, 50000)}
        advice = build_coaching_advice(snap, focus_side='team_a', role_overrides={})
        self.assertTrue(advice['ready'])
        self.assertTrue(all(member['roles'] == [] and member['unassigned'] for member in advice['roster_roles']))
        for play in advice['plays']:
            self.assertIn('Unassigned', play['assigned_roles'])

        tagged = build_coaching_advice(
            snap,
            focus_side='team_a',
            role_overrides={0: ['m1_carry', 'split_pusher'], 1: ['support']},
        )
        slot0 = next(r for r in tagged['roster_roles'] if r['slot'] == 0)
        self.assertEqual(slot0['roles'], ['m1_carry', 'split_pusher'])
        self.assertFalse(slot0['unassigned'])

        cleared = build_coaching_advice(snap, focus_side='team_a', role_overrides={0: [], 1: []})
        self.assertTrue(all(member['roles'] == [] and member['unassigned'] for member in cleared['roster_roles']))

    def test_sparse_and_future_trend_rejected_and_actual_interval_exposed(self):
        snap_1200 = {'match_id': 1, 'observed_seconds': 1200.0, 'players': balanced_roster(60000, 66000)}
        snap_900 = {'match_id': 1, 'observed_seconds': 900.0, 'players': balanced_roster(50000, 52000)}
        sparse = build_coaching_advice(snap_1200, earlier_snapshot=snap_900, focus_side='team_a')
        self.assertFalse(sparse['telemetry']['trend_available'])
        self.assertIsNone(sparse['telemetry']['gap_delta_3min'])
        self.assertIsNone(sparse['telemetry']['trend_interval_seconds'])
        self.assertTrue(all(r['soul_growth_per_min'] is None for r in sparse['roster_roles']))

        future_snap = {'match_id': 1, 'observed_seconds': 1500.0, 'players': balanced_roster(70000, 72000)}
        future_rejected = build_coaching_advice(snap_1200, earlier_snapshot=future_snap, focus_side='team_a')
        self.assertFalse(future_rejected['telemetry']['trend_available'])
        self.assertIsNone(future_rejected['telemetry']['gap_delta_3min'])

        snap_722 = {'match_id': 1, 'observed_seconds': 722.0, 'players': balanced_roster(46000, 50000)}
        snap_540 = {'match_id': 1, 'observed_seconds': 540.0, 'players': balanced_roster(36000, 38000)}
        valid_trend = build_coaching_advice(snap_722, earlier_snapshot=snap_540, focus_side='team_a')
        self.assertTrue(valid_trend['telemetry']['trend_available'])
        self.assertEqual(valid_trend['telemetry']['trend_interval_seconds'], 182.0)
        self.assertEqual(valid_trend['telemetry']['trend_from_seconds'], 540.0)
        self.assertEqual(valid_trend['telemetry']['trend_to_seconds'], 722.0)
        self.assertEqual(valid_trend['telemetry']['gap_delta_3min'], -2000)
        self.assertIn('182.0s', valid_trend['plays'][0]['observed_evidence'])

    def test_single_primary_conditional_fight_and_epistemic_copy(self):
        # Both economy and map-trade numeric rules apply -> ONLY economy is primary.
        snap_both = {'match_id': 1, 'observed_seconds': 720.0,
                     'players': balanced_roster(45000, 49000, kills_a=4, kills_b=10, assists_a=4, assists_b=12)}
        both = build_coaching_advice(snap_both, focus_side='team_a', mode='live', status='live')
        plays_by_id = {p['id']: p for p in both['plays']}
        self.assertEqual(sum(1 for p in both['plays'] if p['recommended']), 1)
        self.assertEqual(sum(1 for p in both['plays'] if p['priority'] == 'PRIMARY CALL'), 1)
        self.assertTrue(plays_by_id['recover_economy']['recommended'])
        self.assertFalse(plays_by_id['trade_map_pressure']['recommended'])
        self.assertFalse(plays_by_id['fight_with_advantage']['recommended'])
        self.assertEqual(plays_by_id['fight_with_advantage']['priority'], 'CONDITIONAL CALL')

        # Economy rule false (deficit 2,000, no tagged carry behind >1,000), split rule true -> ONLY map trade is primary.
        snap_split = {'match_id': 1, 'observed_seconds': 720.0,
                      'players': balanced_roster(48000, 50000, kills_a=4, kills_b=10, assists_a=4, assists_b=12)}
        split_only = build_coaching_advice(snap_split, focus_side='team_a', mode='live', status='live')
        split_by_id = {p['id']: p for p in split_only['plays']}
        self.assertEqual(sum(1 for p in split_only['plays'] if p['recommended']), 1)
        self.assertTrue(split_by_id['trade_map_pressure']['recommended'])
        self.assertFalse(split_by_id['recover_economy']['recommended'])
        self.assertEqual(split_by_id['fight_with_advantage']['priority'], 'CONDITIONAL CALL')

        # Team leading with high kills -> fight STILL conditional (never primary).
        snap_ahead = {'match_id': 1, 'observed_seconds': 720.0,
                      'players': balanced_roster(52000, 48000, kills_a=12, kills_b=4, assists_a=14, assists_b=4)}
        ahead = build_coaching_advice(snap_ahead, focus_side='team_a', mode='live', status='live')
        self.assertEqual(sum(1 for p in ahead['plays'] if p['recommended']), 0)
        fight_ahead = next(p for p in ahead['plays'] if p['id'] == 'fight_with_advantage')
        self.assertFalse(fight_ahead['recommended'])
        self.assertEqual(fight_ahead['priority'], 'CONDITIONAL CALL')

        # Copy hygiene: no wards, no cumulative KDA called recent momentum, no guaranteed offset, explicit unobserved scope.
        all_text = ' '.join(
            ' '.join(str(p.get(k, '')) for k in ('title', 'action', 'why', 'abort', 'assigned_roles', 'observed_evidence', 'unobserved_conditions'))
            for p in both['plays'] + split_only['plays'] + ahead['plays']
        ).lower()
        self.assertNotRegex(all_text, r'\bwards?\b')
        self.assertNotIn('positive/even momentum', all_text)
        self.assertNotIn('recent momentum', all_text)
        self.assertNotIn('offsets a ', all_text)
        for play in both['plays']:
            self.assertTrue(play['observed_evidence'])
            self.assertIn('not observed', play['unobserved_conditions'].lower())

    def test_stale_error_stopped_live_suppress_calls_keep_checkpoints_and_playback_stays_playback(self):
        snap = {'match_id': 1, 'observed_seconds': 720.0, 'players': balanced_roster(44000, 50000)}
        cp = {'cutoff_seconds': 540, 'prediction': {'model': 'Random Forest', 'predicted_winner': 'Sapphire Flame',
                                                    'score_team_a': 0.31, 'threshold': 0.45}}
        cb = {'status': 'available', 'available': True, 'checkpoint_seconds': 720, 'comeback_probability': 0.25}

        for status_val, stale_val in (('live', True), ('error', False), ('rate_limited', False),
                                      ('stopped', False), ('reconnecting', False), ('ended', False)):
            advice = build_coaching_advice(snap, active_checkpoint=cp, comeback_12m=cb,
                                           mode='live', status=status_val, stale=stale_val)
            self.assertTrue(advice['actionable_suppressed'])
            self.assertTrue(advice['historical_only'])
            self.assertEqual(advice['active_checkpoint'], cp)
            self.assertEqual(advice['comeback_12m'], cb)
            for play in advice['plays']:
                self.assertFalse(play['recommended'])
                self.assertTrue(play['suppressed'])
                self.assertIn('HISTORICAL', play['priority'])

        playback = build_coaching_advice(snap, active_checkpoint=cp, comeback_12m=cb,
                                         mode='recorded', status='ended', stale=False)
        self.assertTrue(playback['is_playback'])
        self.assertFalse(playback['actionable_suppressed'])
        self.assertIn('Recorded playback', playback['summary'])


class TransportTests(unittest.TestCase):
    def test_client_sampling_keeps_creation_and_removal_events(self):
        class Response:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def iter_lines(self, chunk_size=None):
                for row in [{'tick': 1, 'delta_type': 'update'}, {'tick': 8, 'delta_type': 'update'},
                            {'tick': 9, 'delta_type': 'create'}, {'tick': 10, 'delta_type': 'delete'}]:
                    yield ('data: ' + json.dumps(row)).encode()
                    yield b''
                yield b'event: end'
                yield b'data: {}'
                yield b''
        with tempfile.TemporaryDirectory() as directory:
            session = Mock()
            session.get.return_value = Response()
            rows = list(DeadlockApi(runtime=directory, session=session).stream(
                'players', 'http://dist1-ord1.steamcontent.com/tv/123_456', threading.Event()))
            self.assertEqual([r['data']['tick'] for r in rows if r['event'] == 'message'], [8, 9, 10])
            self.assertNotIn(' WHERE ', QUERIES['players'])

    def test_sse_multiline_comments_and_end(self):
        rows = list(sse_events([b': ping', b'', b'event: status', b'data: first', b'data: second', b'',
                                b'data: {"tick":1}', b'', b'event: end', b'data: {}', b'']))
        self.assertEqual(rows, [('status', 'first\nsecond'), ('message', '{"tick":1}'), ('end', '{}')])

    def test_new_broadcast_can_buffer_before_sync_is_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Mock()
            not_ready = Mock(status_code=405)
            ready = Mock(status_code=200)
            ready.json.return_value = {'tps': 64, 'protocol': 5}
            session.get.side_effect = [not_ready, ready]
            stop = Mock()
            stop.is_set.return_value = False
            stop.wait.return_value = False
            rate, _ = DeadlockApi(runtime=directory, session=session).tick_rate(
                'http://dist1-ord1.steamcontent.com/tv/123_456', stop)
            self.assertEqual(rate, 64)
            self.assertEqual(session.get.call_count, 2)

    def test_cancel_is_checked_on_heartbeats(self):
        stop = threading.Event()
        stop.set()
        self.assertEqual(list(sse_events([b': ping', b'', b'data: secret'], stop)), [])

    def test_broadcast_identity_must_match(self):
        url = 'http://dist1-ord1.steamcontent.com/tv/123_456'
        self.assertEqual(check_broadcast_url(url, 123), url)
        with self.assertRaises(ValueError):
            check_broadcast_url(url, 124)
        with self.assertRaises(ValueError):
            check_broadcast_url('http://127.0.0.1:1/tv/123_456', 123)

    def test_rate_limit_is_persisted_and_prevents_new_spectate(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Mock()
            api = DeadlockApi(runtime=directory, session=session)
            response = Mock(status_code=429, headers={'Retry-After': '120'})
            response.json.return_value = {'status': 429, 'error': {'next_request_in': 90}}
            error = api.response_error(response, spectate=True)
            self.assertGreater(error.retry_at, time.time() + 115)
            registry = Mock(status_code=200)
            registry.json.return_value = []
            session.get.return_value = registry
            with self.assertRaises(ApiError):
                api.resolve(123)
            self.assertEqual(session.get.call_count, 1)
            self.assertTrue(session.get.call_args.args[0].endswith('/live/urls'))

    def test_registered_url_is_available_during_spectate_cooldown(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Mock()
            registry = Mock(status_code=200)
            registry.json.return_value = [{'match_id': 123, 'broadcast_url': 'http://dist1-ord1.steamcontent.com/tv/123_456'}]
            session.get.return_value = registry
            api = DeadlockApi(runtime=directory, session=session)
            api.cooldown_path.write_text(json.dumps({'retry_at': time.time() + 600, 'keyed': False}))
            self.assertIn('/123_456', api.resolve(123))
            self.assertEqual(session.get.call_count, 1)

    def test_quota_is_not_consumed_by_parallel_stream_resolution(self):
        with tempfile.TemporaryDirectory() as directory:
            session = Mock()
            registry = Mock(status_code=200)
            registry.json.return_value = []
            resolved = Mock(status_code=200)
            resolved.json.return_value = {'broadcast_url': 'http://dist1-ord1.steamcontent.com/tv/123_456'}
            session.get.side_effect = [registry, resolved]
            api = DeadlockApi(runtime=directory, session=session)
            self.assertEqual(api.resolve(123), api.resolve(123))
            self.assertEqual(session.get.call_count, 2)


class ResearchIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = ResearchModels()
        cls.fixture = json.loads((PROJECT / 'examples/research-match.json').read_bytes())

    @staticmethod
    def _feed_live_frame(runner, seconds, players):
        runner.process_event('clock', {'event': 'message', 'data': {'tick': 0, 'game_start_time': 0,
                                                                    'total_paused_ticks': 0, 'paused': False}})
        tick = round(seconds * 64)
        for player in players:
            row = {'tick': tick, 'entity_index': player['slot'] + 1, 'delta_type': 'update',
                   'lobby_slot': player['slot'], **player}
            runner.process_event('players', {'event': 'message', 'data': row})
        runner.state.commit()
        runner._score()

    def test_real_recorded_match_reproduces_all_three_saved_predictions(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner.start_recorded(delay=0)
            runner.threads[0].join(timeout=15)
            self.assertFalse(runner.threads[0].is_alive())
            self.assertEqual(set(runner.predictions), {540, 900, 1200})
            research = Path(self.models.manifest['research_path'])
            reference = pd.read_csv(research / 'data-study/final-comparison/audit/primary_predictions.csv')
            for cutoff, prediction in runner.predictions.items():
                row = reference.loc[reference.match_id.eq(self.fixture['match_id']) & reference.minute.eq(cutoff // 60)].iloc[0]
                self.assertAlmostEqual(prediction['score_team_a'], row.score_team_a, places=12)
                self.assertEqual(prediction['source'], 'recorded')

    def test_recorded_playback_20m_does_not_call_5m_gap_a_3m_trend(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner.start_recorded(delay=0)
            runner.threads[0].join(timeout=15)
            snap = runner.snapshot()
            self.assertTrue(snap['coaching']['is_playback'])
            self.assertFalse(snap['coaching']['telemetry']['trend_available'])
            self.assertIsNone(snap['coaching']['telemetry']['gap_delta_3min'])
            self.assertEqual(snap['comeback_12m']['status'], 'available')
            self.assertTrue(snap['comeback_12m']['available'])

    def test_nine_minute_call_uses_frozen_045_threshold(self):
        model = self.models.models[540]['model']
        original = model.predict_proba
        model.predict_proba = lambda _: __import__('numpy').array([[0.53, 0.47]])
        try:
            current = next(s for s in self.fixture['snapshots'] if s['observed_seconds'] == 540)
            result = self.models.predict(540, feature_row(current), 540)
            self.assertEqual(result['predicted_winner'], 'Hidden King')
            self.assertEqual(result['predicted_side'], 'team_a')
        finally:
            model.predict_proba = original

    def test_terminal_clock_error_cannot_be_hidden_by_player_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(123, 'live')
            runner.process_event('clock', {'event': 'error', 'data': {'status': 400, 'error': 'Bad clock schema'}})
            runner.process_event('players', {'event': 'message', 'data': {'tick': 1, 'entity_index': 1, 'team': 2}})
            self.assertEqual(runner.status, 'error')
            self.assertEqual(runner.message, 'Bad clock schema')
            self.assertIsNone(runner.state.latest)

    def test_stream_429_is_terminal_rather_than_false_reconnecting(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(123, 'live')
            runner.process_event('players', {'event': 'transport_error',
                                             'data': {'status': 429, 'message': 'Quota exhausted', 'retry_at': time.time() + 120}})
            self.assertEqual(runner.status, 'rate_limited')

    def test_stop_cancels_a_queued_match_and_changes_its_status(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(123, 'live')
            runner.status = 'rate_limited'
            runner.message = 'Match queued'
            runner.stop()
            self.assertTrue(runner.stop_event.is_set())
            self.assertEqual(runner.status, 'stopped')

    def test_same_match_checkpoint_can_resume_without_future_data(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / '123-live-older'
            folder.mkdir()
            (folder / 'session.json').write_text(json.dumps({
                'match_id': 123, 'mode': 'live',
                'research_hashes': self.models.manifest['source_hashes'],
            }))
            saved_frame = copy.deepcopy(next(s for s in self.fixture['snapshots'] if s['observed_seconds'] == 900))
            saved_frame.update(match_id=123, cutoff_seconds=900, lag_seconds=0, exact=True)
            (folder / 'snapshot-900.json').write_text(json.dumps(saved_frame))
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(123, 'live')
            runner._restore_checkpoints(123)
            runner._score()
            self.assertIn(900, runner.predictions)
            self.assertIsNone(runner.state.latest)
            self.assertEqual(len(runner.resumed_checkpoints), 1)

    def test_resume_rejects_another_bundle_and_future_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / '123-live-older'
            folder.mkdir()
            metadata = {'match_id': 123, 'mode': 'live', 'research_hashes': {}}
            (folder / 'session.json').write_text(json.dumps(metadata))
            bad_frame = copy.deepcopy(next(s for s in self.fixture['snapshots'] if s['observed_seconds'] == 900))
            bad_frame.update(match_id=123, cutoff_seconds=900, observed_seconds=900.1)
            (folder / 'snapshot-900.json').write_text(json.dumps(bad_frame))
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(123, 'live')
            runner._restore_checkpoints(123)
            self.assertFalse(runner.state.checkpoints)
            metadata['research_hashes'] = self.models.manifest['source_hashes']
            (folder / 'session.json').write_text(json.dumps(metadata))
            runner._restore_checkpoints(123)
            self.assertFalse(runner.state.checkpoints)

    def test_role_scoping_same_match_reconnect_identity_change_and_new_match_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(101, 'live')
            players = balanced_roster(46000, 50000)
            self._feed_live_frame(runner, 500, players)

            # Starts unassigned.
            initial = runner.snapshot()
            self.assertTrue(all(r['roles'] == [] for r in initial['coaching']['roster_roles']))

            runner.configure_coaching(focus_side='team_a', roles={0: ['m1_carry', 'split_pusher'], 1: ['support']})
            assigned = runner.snapshot()
            r0 = next(r for r in assigned['coaching']['roster_roles'] if r['slot'] == 0)
            r1 = next(r for r in assigned['coaching']['roster_roles'] if r['slot'] == 1)
            self.assertEqual(r0['roles'], ['m1_carry', 'split_pusher'])
            self.assertEqual(r1['roles'], ['support'])

            # Same-match SSE reconnect with identical player identities preserves roles.
            runner.process_event('players', {'event': 'connection', 'data': {'kind': 'players', 'attempt': 1}})
            self._feed_live_frame(runner, 505, players)
            reconnected = runner.snapshot()
            self.assertEqual(
                next(r for r in reconnected['coaching']['roster_roles'] if r['slot'] == 0)['roles'],
                ['m1_carry', 'split_pusher'],
            )
            self.assertEqual(
                next(r for r in reconnected['coaching']['roster_roles'] if r['slot'] == 1)['roles'],
                ['support'],
            )

            # Same-match restart (_prepare same match_id + mode) with matching identities preserves roles.
            runner._prepare(101, 'live')
            self._feed_live_frame(runner, 510, players)
            restarted = runner.snapshot()
            self.assertEqual(
                next(r for r in restarted['coaching']['roster_roles'] if r['slot'] == 0)['roles'],
                ['m1_carry', 'split_pusher'],
            )

            # Identity change on slot 0 (hero_id changes) resets slot 0 while preserving unchanged slot 1.
            altered = copy.deepcopy(players)
            altered[0]['hero_id'] = 999
            self._feed_live_frame(runner, 515, altered)
            after_id_change = runner.snapshot()
            self.assertEqual(
                next(r for r in after_id_change['coaching']['roster_roles'] if r['slot'] == 0)['roles'],
                [],
            )
            self.assertEqual(
                next(r for r in after_id_change['coaching']['roster_roles'] if r['slot'] == 1)['roles'],
                ['support'],
            )

            # Mode switch on the same match resets all roles.
            runner._prepare(101, 'recorded')
            self._feed_live_frame(runner, 520, altered)
            after_mode = runner.snapshot()
            self.assertTrue(all(r['roles'] == [] for r in after_mode['coaching']['roster_roles']))

            # Re-tag then switch to a different match_id -> resets all roles.
            runner.configure_coaching(roles={1: ['support']})
            runner._prepare(202, 'live')
            self._feed_live_frame(runner, 525, players)
            after_new_match = runner.snapshot()
            self.assertTrue(all(r['roles'] == [] for r in after_new_match['coaching']['roster_roles']))

    def test_stale_and_stopped_live_runner_suppresses_calls_and_preserves_checkpoints(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(303, 'live')
            players = balanced_roster(42000, 48000)
            self._feed_live_frame(runner, 539.875, players)
            self._feed_live_frame(runner, 540.125, players)

            healthy = runner.snapshot()
            self.assertEqual(healthy['active_checkpoint']['cutoff_seconds'], 540)
            self.assertFalse(healthy['coaching']['actionable_suppressed'])

            runner.last_received['players'] = time.time() - 30
            stale_snap = runner.snapshot()
            self.assertTrue(stale_snap['stale'])
            self.assertTrue(stale_snap['coaching']['actionable_suppressed'])
            self.assertTrue(stale_snap['coaching']['historical_only'])
            self.assertEqual(stale_snap['active_checkpoint']['cutoff_seconds'], 540)
            self.assertTrue(all(not p['recommended'] for p in stale_snap['coaching']['plays']))

            runner.last_received['players'] = time.time()
            runner.stop()
            stopped_snap = runner.snapshot()
            self.assertEqual(stopped_snap['status'], 'stopped')
            self.assertTrue(stopped_snap['coaching']['actionable_suppressed'])
            self.assertEqual(stopped_snap['active_checkpoint']['cutoff_seconds'], 540)

    def test_late_join_past_12m_exposes_unavailable_comeback_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = MatchRunner(models=self.models, sessions=directory)
            runner._prepare(404, 'live')
            players = balanced_roster(55000, 60000)
            self._feed_live_frame(runner, 800, players)
            self._feed_live_frame(runner, 801, players)
            snap = runner.snapshot()
            self.assertIsNotNone(snap['comeback_12m'])
            self.assertEqual(snap['comeback_12m']['status'], 'unavailable')
            self.assertFalse(snap['comeback_12m']['available'])
            self.assertIn('12:00', snap['comeback_12m']['reason'])


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.runner = MatchRunner(sessions=cls.directory.name)
        cls.server = create_server(0, cls.runner)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.runner.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.directory.cleanup()

    def test_dashboard_and_initial_state(self):
        page = requests.get(self.base, timeout=5)
        self.assertEqual(page.status_code, 200)
        self.assertIn("font-src 'self'", page.headers.get('Content-Security-Policy', ''))
        self.assertIn('data-theme="brown"', page.text)
        state_data = requests.get(self.base + '/api/state', timeout=5).json()
        self.assertEqual(len(state_data['model_verification']), 3)
        self.assertEqual(state_data['app_id'], APP_ID)
        self.assertFalse(state_data['experimental_enabled'])

    def test_invalid_match_is_rejected_before_network_request(self):
        response = requests.post(self.base + '/api/connect', json={'match_id': '123'}, timeout=5)
        self.assertEqual(response.status_code, 400)

    def test_key_is_never_echoed_or_written(self):
        key = 'local-test-key-not-a-real-credential'
        response = requests.post(self.base + '/api/key', json={'api_key': key}, timeout=5)
        self.assertEqual(response.status_code, 200)
        state_text = requests.get(self.base + '/api/state', timeout=5).text
        self.assertNotIn(key, state_text)
        self.assertTrue(json.loads(state_text)['api_key_configured'])

    def test_cross_origin_control_is_rejected(self):
        response = requests.post(self.base + '/api/stop', json={}, headers={'Origin': 'http://example.com'}, timeout=5)
        self.assertEqual(response.status_code, 403)

    def test_coaching_endpoint_and_recorded_comeback_advice(self):
        with self.runner.lock:
            self.runner.role_scope = None
            self.runner.scoped_roles = {}
            self.runner.known_roster_identities = {}
        self.runner.start_recorded(delay=0)
        self.runner.threads[0].join(timeout=15)

        initial = requests.get(self.base + '/api/state', timeout=5).json()
        self.assertIsNotNone(initial['active_checkpoint'])
        self.assertEqual(initial['active_checkpoint']['cutoff_seconds'], 1200)
        self.assertIsNotNone(initial['comeback_12m'])
        self.assertEqual(initial['comeback_12m']['checkpoint_seconds'], 720)
        self.assertEqual(initial['comeback_12m']['status'], 'available')
        self.assertTrue(initial['coaching']['ready'])
        self.assertTrue(all(r['roles'] == [] for r in initial['coaching']['roster_roles']))

        # Switch focus to team_b and assign non-exclusive roles to slot 7.
        match_id = initial['match_id']
        slot7_hero = next(p['hero_id'] for p in initial['snapshot']['players'] if p['slot'] == 7)
        response = requests.post(
            self.base + '/api/coaching',
            json={
                'focus_side': 'team_b',
                'roles': {'7': ['m1_carry', 'split_pusher']},
                'match_id': match_id,
                'mode': 'recorded',
                'hero_ids': {'7': slot7_hero},
            },
            timeout=5,
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['coaching']['resolved_side'], 'team_b')
        slot7 = next(r for r in body['coaching']['roster_roles'] if r['slot'] == 7)
        self.assertEqual(slot7['roles'], ['m1_carry', 'split_pusher'])
        self.assertLessEqual(sum(1 for p in body['coaching']['plays'] if p['recommended']), 1)

        # Racing / mismatched match_id or hero_id returns 409 Conflict without clobbering state.
        conflict_match = requests.post(
            self.base + '/api/coaching',
            json={'roles': {'7': ['support']}, 'match_id': match_id + 1, 'mode': 'recorded'},
            timeout=5,
        )
        self.assertEqual(conflict_match.status_code, 409)
        conflict_hero = requests.post(
            self.base + '/api/coaching',
            json={'roles': {'7': ['support']}, 'match_id': match_id, 'mode': 'recorded', 'hero_ids': {'7': slot7_hero + 99}},
            timeout=5,
        )
        self.assertEqual(conflict_hero.status_code, 409)

        # Clearing slot 7 keeps it cleared.
        cleared = requests.post(
            self.base + '/api/coaching',
            json={'roles': {'7': []}, 'match_id': match_id, 'mode': 'recorded', 'hero_ids': {'7': slot7_hero}},
            timeout=5,
        )
        self.assertEqual(cleared.status_code, 200)
        slot7_after = next(r for r in cleared.json()['coaching']['roster_roles'] if r['slot'] == 7)
        self.assertEqual(slot7_after['roles'], [])
        self.assertTrue(slot7_after['unassigned'])

    def test_static_asset_serving_mime_csp_and_traversal_protection(self):
        expected = {
            '/assets/3767b5d0404c-Inter-latin.woff2': 'font/woff2',
            '/assets/667bcdf962fe-ValveOccult-SemiBold.woff2': 'font/woff2',
            '/assets/9e7bc6eec86a-Broadway_01.jpg': 'image/jpeg',
            '/assets/f0110fb22ccb-280px-Map_Nav.png': 'image/png',
        }
        for path, mime in expected.items():
            res = requests.get(self.base + path, timeout=5)
            self.assertEqual(res.status_code, 200, path)
            self.assertEqual(res.headers.get('Content-Type'), mime)
            self.assertIn("font-src 'self'", res.headers.get('Content-Security-Policy', ''))
            self.assertEqual(res.headers.get('X-Content-Type-Options'), 'nosniff')
            self.assertGreater(len(res.content), 0)

        for blocked in (
            '/assets/..%2Fapp.js',
            '/assets/%2e%2e%2fstyle.css',
            '/assets/..%5cindex.html',
            '/assets/SOURCE-ATTRIBUTION.md',
            '/assets/does-not-exist.png',
        ):
            res = requests.get(self.base + blocked, timeout=5)
            self.assertEqual(res.status_code, 404, blocked)

        assets_root = PROJECT / 'web' / 'assets'
        self.assertIsNone(resolve_static_asset(assets_root, '/assets/../app.js'))
        self.assertIsNone(resolve_static_asset(assets_root, '/assets/..\\app.js'))
        self.assertIsNone(resolve_static_asset(assets_root, '/assets/SOURCE-ATTRIBUTION.md'))

        # Verify self-hosted theme assets only (no remote runtime URLs in CSS or HTML media/script/link tags).
        css_text = (PROJECT / 'web' / 'style.css').read_text(encoding='utf-8')
        self.assertNotIn('http://', css_text)
        self.assertNotIn('https://', css_text)
        self.assertIn('/assets/667bcdf962fe-ValveOccult-SemiBold.woff2', css_text)
        self.assertIn('/assets/3767b5d0404c-Inter-latin.woff2', css_text)
        self.assertIn('/assets/9e7bc6eec86a-Broadway_01.jpg', css_text)

    def test_port_occupant_classification_and_setup_start_preservation(self):
        kind_this, msg_this = classify_port_occupant(8765, {'app_id': APP_ID, 'project_root': str(PROJECT)})
        self.assertEqual(kind_this, 'this_app')
        self.assertIn('already running', msg_this.lower())

        kind_old, msg_old = classify_port_occupant(8765, {'model_verification': [], 'checkpoints': []})
        self.assertEqual(kind_old, 'legacy_standalone')
        self.assertIn('standalone', msg_old.lower())
        self.assertIn('8766', msg_old)

        kind_unknown, msg_unknown = classify_port_occupant(8765, None)
        self.assertEqual(kind_unknown, 'unknown')
        self.assertIn('8766', msg_unknown)

        setup_text = (PROJECT / 'Setup.ps1').read_text(encoding='utf-8')
        self.assertIn('[switch]$RebuildModels', setup_text)
        self.assertIn('[switch]$RebuildExample', setup_text)
        self.assertIn('verify-models', setup_text)

        start_text = (PROJECT / 'Start.ps1').read_text(encoding='utf-8')
        self.assertIn(APP_ID, start_text)
        self.assertIn('model_verification', start_text)
        self.assertNotIn('Stop-Process', start_text)
        self.assertNotIn('taskkill', start_text.lower())


if __name__ == '__main__':
    unittest.main()
