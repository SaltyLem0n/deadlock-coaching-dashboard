"""Unit and integration tests for the ICT 336 course predictor and manual feature input pipeline.

Verifies:
- Complete 42-feature derivation and Deadlock domain semantic invariants
- Native handling of structural missingness (first snapshot vs lookback)
- Strict preservation of the frozen model candidate and calibration
- Complete isolation and zero user-input persistence
- Host-neutral health, metadata, preset, and graceful shutdown endpoints
"""
import copy
import math
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import requests

from deadlock_live.main_model import (
    ARM,
    PRESETS,
    VERSION,
    MainModelRuntime,
    build_manual_feature_row,
)
from deadlock_live.runner import MatchRunner
from deadlock_live.research import ResearchModels
from deadlock_live.coaching import ComebackModel
from deadlock_live.server import create_server


def portable_test_runner(sessions):
    """Use packaged legacy models, matching dashboard_app.py on a clean host."""
    root = Path(__file__).resolve().parents[1]
    return MatchRunner(sessions=sessions, models=ResearchModels(root / 'models'),
                       comeback_model=ComebackModel(root / 'model'))


class FeatureValidationTests(unittest.TestCase):
    def setUp(self):
        self.valid_payload = copy.deepcopy(PRESETS['balanced_midgame_12m']['data'])

    def test_complete_42_features_derived_properly(self):
        row = build_manual_feature_row(self.valid_payload)
        self.assertEqual(len(row), 43)  # 42 model features + observed_seconds
        self.assertEqual(row['elapsed_seconds'], 720.0)
        self.assertEqual(row['observed_seconds'], 720.0)
        self.assertEqual(row['net_worth_diff'], 52000.0 - 51500.0)
        self.assertEqual(row['kills_diff'], 14.0 - 13.0)
        self.assertEqual(row['deaths_diff'], 13.0 - 14.0)
        self.assertEqual(row['assists_diff'], 22.0 - 20.0)
        self.assertEqual(row['souls_std_diff'], 2500.0 - 2400.0)
        self.assertEqual(row['souls_growth_diff'], 6200.0 - 6100.0)
        self.assertEqual(row['guardian_lost_diff'], 0.0)
        self.assertEqual(row['walker_lost_diff'], 0.0)
        self.assertEqual(row['base_lost_diff'], 0.0)
        self.assertEqual(row['shrine_lost_diff'], 0.0)
        self.assertEqual(row['patron_lost_diff'], 0.0)

    def test_first_snapshot_structural_nulls_preserved(self):
        payload = copy.deepcopy(PRESETS['early_first_snapshot_8m']['data'])
        row = build_manual_feature_row(payload)
        self.assertEqual(row['previous_snapshot_available'], 0.0)
        self.assertIsNone(row['souls_growth_a'])
        self.assertIsNone(row['souls_growth_b'])
        self.assertIsNone(row['souls_growth_diff'])
        self.assertIsNone(row['death_observation_interval_seconds'])
        self.assertIsNone(row['death_increase_since_previous_a'])
        self.assertIsNone(row['death_increase_since_previous_b'])
        self.assertIsNone(row['death_increase_since_previous_diff'])

    def test_elapsed_seconds_out_of_range_rejected(self):
        payload = copy.deepcopy(self.valid_payload)
        payload['elapsed_seconds'] = 120.0  # Under 180s
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('between 180', str(ctx.exception))

        payload['elapsed_seconds'] = 4500.0  # Over 4200s
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('between 180', str(ctx.exception))

    def test_objective_maxima_three_lane_enforced(self):
        for key in ('guardian_lost_a', 'walker_lost_b', 'base_lost_a'):
            payload = copy.deepcopy(self.valid_payload)
            payload[key] = 4.0
            with self.assertRaises(ValueError):
                build_manual_feature_row(payload)

    def test_negative_stats_rejected(self):
        for key in ('net_worth_a', 'kills_b', 'deaths_a', 'guardian_lost_b'):
            payload = copy.deepcopy(self.valid_payload)
            payload[key] = -5.0
            with self.assertRaises(ValueError):
                build_manual_feature_row(payload)

    def test_non_finite_values_rejected(self):
        for val in (float('nan'), float('inf'), float('-inf')):
            payload = copy.deepcopy(self.valid_payload)
            payload['net_worth_a'] = val
            with self.assertRaises(ValueError):
                build_manual_feature_row(payload)

    def test_lane_progression_invariants_enforced(self):
        # Walker lost cannot exceed Guardian lost
        payload = copy.deepcopy(self.valid_payload)
        payload['guardian_lost_a'] = 0.0
        payload['walker_lost_a'] = 1.0
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('walker_lost_a cannot exceed guardian_lost_a', str(ctx.exception))

        # Base Guardian lost cannot exceed Walker lost
        payload = copy.deepcopy(self.valid_payload)
        payload['guardian_lost_b'] = 2.0
        payload['walker_lost_b'] = 1.0
        payload['base_lost_b'] = 2.0
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('base_lost_b cannot exceed walker_lost_b', str(ctx.exception))

        # Patron cannot be down without a shrine destroyed
        payload = copy.deepcopy(self.valid_payload)
        payload['patron_lost_a'] = 1.0
        payload['shrine_lost_a'] = 0.0
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('patron_lost_a requires at least 1 shrine destroyed', str(ctx.exception))

    def test_walker_only_loss_does_not_expose_base(self):
        # Frozen definition: base exposure is strictly any(base_lost, shrine_lost, patron_lost) > 0
        payload = copy.deepcopy(self.valid_payload)
        payload['guardian_lost_a'] = 2.0
        payload['walker_lost_a'] = 2.0
        payload['base_lost_a'] = 0.0
        payload['shrine_lost_a'] = 0.0
        payload['patron_lost_a'] = 0.0
        row = build_manual_feature_row(payload)
        self.assertEqual(row['base_exposed_a'], 0.0)

    def test_inconsistent_base_exposure_override_rejected(self):
        payload = copy.deepcopy(self.valid_payload)
        payload['base_lost_a'] = 0.0
        payload['shrine_lost_a'] = 0.0
        payload['patron_lost_a'] = 0.0
        payload['base_exposed_a'] = 1.0  # Inconsistent with 0 base/shrine/patron losses
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('Inconsistent base_exposed_a', str(ctx.exception))

    def test_empty_payload_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row({})
        self.assertIn('non-empty dictionary', str(ctx.exception))

    def test_string_boolean_rejected(self):
        payload = copy.deepcopy(self.valid_payload)
        payload['previous_snapshot_available'] = 'false'
        with self.assertRaises(TypeError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('cannot be a string', str(ctx.exception))

    def test_fractional_count_rejected(self):
        payload = copy.deepcopy(self.valid_payload)
        payload['guardian_lost_a'] = 2.5
        with self.assertRaises(ValueError) as ctx:
            build_manual_feature_row(payload)
        self.assertIn('must be an integer', str(ctx.exception))

    def test_independent_death_interval_without_growth_lookback(self):
        # Valid 300s death observation interval with missing 180s growth lookback (e.g. 20m, 25m, 30m)
        payload = copy.deepcopy(self.valid_payload)
        payload['previous_snapshot_available'] = False
        payload['souls_growth_a'] = None
        payload['souls_growth_b'] = None
        payload['death_observation_interval_seconds'] = 300.0
        payload['death_increase_since_previous_a'] = 4.0
        payload['death_increase_since_previous_b'] = 3.0
        row = build_manual_feature_row(payload)
        self.assertEqual(row['previous_snapshot_available'], 0.0)
        self.assertIsNone(row['souls_growth_a'])
        self.assertIsNone(row['souls_growth_b'])
        self.assertIsNone(row['souls_growth_diff'])
        self.assertEqual(row['death_observation_interval_seconds'], 300.0)
        self.assertEqual(row['death_increase_since_previous_a'], 4.0)
        self.assertEqual(row['death_increase_since_previous_b'], 3.0)
        self.assertEqual(row['death_increase_since_previous_diff'], 1.0)


class ManualPredictionModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = MainModelRuntime()

    def test_manual_mode_predicts_successfully(self):
        row = build_manual_feature_row(PRESETS['comeback_underdog_15m']['data'])
        res = self.runtime.predict(row, mode='manual', source='manual_feature_input', coached_team='team_a')
        self.assertTrue(res['available'])
        self.assertIsNone(res['reason'])
        self.assertEqual(res['mode'], 'manual')
        self.assertEqual(res['source'], 'manual_feature_input')
        self.assertIn('Explicit manual feature input', res['qualification'])
        self.assertGreater(res['prob_team_a'], 0.0)
        self.assertLess(res['prob_team_a'], 1.0)
        self.assertAlmostEqual(res['prob_team_a'] + res['prob_team_b'], 1.0, places=6)

    def test_live_gate_strictly_enforced_against_manual_source(self):
        row = build_manual_feature_row(PRESETS['balanced_midgame_12m']['data'])
        # If someone attempts to pass mode='live' with manual source, it MUST be rejected
        res = self.runtime.predict(row, mode='live', source='manual_feature_input')
        self.assertFalse(res['available'])
        self.assertIn('live_blockers', res)

    def test_all_four_presets_produce_calibrated_probabilities(self):
        for preset_id, preset in PRESETS.items():
            row = build_manual_feature_row(preset['data'])
            res = self.runtime.predict(row, mode='manual', source='manual_feature_input')
            self.assertTrue(res['available'], f"Failed for preset {preset_id}")
            self.assertTrue(0.0 <= res['prob_team_a'] <= 1.0)
            self.assertTrue(0.0 <= res['prob_team_b'] <= 1.0)


class ServerEndpointsAndZeroPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop('HTTP_PROXY', None)
        os.environ.pop('HTTPS_PROXY', None)
        os.environ['NO_PROXY'] = '*'
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.runner = portable_test_runner(cls.temp_dir.name)
        cls.server = create_server(0, cls.runner)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.runner.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.temp_dir.cleanup()

    def test_health_endpoint(self):
        r = requests.get(self.base + '/api/health', timeout=5)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['main_model'], VERSION)
        self.assertTrue(data['portable'])

    def test_presets_endpoint(self):
        r = requests.get(self.base + '/api/presets', timeout=5)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertIn('balanced_midgame_12m', data)
        self.assertIn('comeback_underdog_15m', data)
        self.assertIn('snowball_lead_18m', data)
        self.assertIn('early_first_snapshot_8m', data)

    def test_model_info_endpoint(self):
        r = requests.get(self.base + '/api/model-info', timeout=5)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data['model_version'], VERSION)
        self.assertEqual(data['arm'], ARM)
        self.assertEqual(data['feature_count'], 42)
        self.assertIn('brier', data['evaluation'])
        self.assertIn('Zero user-input persistence', data['privacy'])

    def test_predict_endpoint_success_and_baselines(self):
        payload = PRESETS['comeback_underdog_15m']['data']
        r = requests.post(self.base + '/api/predict', json=payload, timeout=5)
        self.assertEqual(r.status_code, 200)
        res = r.json()
        self.assertTrue(res['ok'])
        self.assertTrue(res['prediction']['available'])
        self.assertAlmostEqual(res['baselines']['class_prior'], 0.490623, places=4)
        self.assertIn('soul_lead', res['baselines'])
        self.assertTrue(0.0 <= res['baselines']['soul_lead'] <= 1.0)
        self.assertIn('privacy_note', res)

    def test_predict_endpoint_validation_error_handling(self):
        # Empty payload
        r = requests.post(self.base + '/api/predict', json={}, timeout=5)
        self.assertEqual(r.status_code, 400)
        self.assertIn('error', r.json())

        # Negative net worth on otherwise valid payload
        payload = copy.deepcopy(PRESETS['comeback_underdog_15m']['data'])
        payload['net_worth_a'] = -100
        r = requests.post(self.base + '/api/predict', json=payload, timeout=5)
        self.assertEqual(r.status_code, 400)
        self.assertIn('error', r.json())

        # Impossible objective state
        payload_obj = copy.deepcopy(PRESETS['comeback_underdog_15m']['data'])
        payload_obj['guardian_lost_a'] = 1
        payload_obj['walker_lost_a'] = 2
        r = requests.post(self.base + '/api/predict', json=payload_obj, timeout=5)
        self.assertEqual(r.status_code, 400)
        self.assertIn('walker_lost_a cannot exceed guardian_lost_a', r.json()['error'])

    def test_zero_user_input_persistence(self):
        # Count files in temp_dir before prediction
        files_before = set(os.listdir(self.temp_dir.name))
        secret_test_value = 88888.0
        payload = copy.deepcopy(PRESETS['snowball_lead_18m']['data'])
        payload['net_worth_a'] = secret_test_value
        r = requests.post(self.base + '/api/predict', json=payload, timeout=5)
        self.assertEqual(r.status_code, 200)
        files_after = set(os.listdir(self.temp_dir.name))
        # Ensure no session file or log was created
        self.assertEqual(files_before, files_after)
        # Search all files in temp_dir to verify secret value was never written
        for root, _, files in os.walk(self.temp_dir.name):
            for f in files:
                content = open(os.path.join(root, f), 'rb').read()
                self.assertNotIn(b'88888', content)


class CourseOnlyModeBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.pop('HTTP_PROXY', None)
        os.environ.pop('HTTPS_PROXY', None)
        os.environ['NO_PROXY'] = '*'
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.runner = portable_test_runner(cls.temp_dir.name)
        cls.server = create_server(0, cls.runner, course_only=True)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'

    @classmethod
    def tearDownClass(cls):
        cls.runner.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.temp_dir.cleanup()

    def test_course_only_health_reports_course_only_mode(self):
        r = requests.get(self.base + '/api/health', timeout=5)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertTrue(data.get('course_only'))
        self.assertEqual(data.get('mode'), 'course_only')

    def test_course_only_allows_stateless_routes(self):
        # UI page serves dedicated course.html with course-only-mode
        r = requests.get(self.base + '/', timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertIn('course-only-mode', r.text)
        self.assertIn('course-predictor-form', r.text)
        self.assertNotIn('/coaching.js', r.text)

        # Direct course.html route
        r_course = requests.get(self.base + '/course.html', timeout=5)
        self.assertEqual(r_course.status_code, 200)
        self.assertIn('course-only-mode', r_course.text)

        # Shared JS asset
        r_js = requests.get(self.base + '/course_predictor.js', timeout=5)
        self.assertEqual(r_js.status_code, 200)
        self.assertIn('initCoursePredictor', r_js.text)

        # Presets
        r = requests.get(self.base + '/api/presets', timeout=5)
        self.assertEqual(r.status_code, 200)
        # Model info
        r = requests.get(self.base + '/api/model-info', timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertIn('79,720', r.json()['data_source'])
        for lim in r.json()['limitations']:
            self.assertNotIn('<10m', lim)
        # Predict endpoint
        payload = PRESETS['balanced_midgame_12m']['data']
        r = requests.post(self.base + '/api/predict', json=payload, timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['ok'])

    def test_course_only_lightweight_runner_initialization(self):
        srv = create_server(0, course_only=True)
        try:
            self.assertEqual(srv.runner.mode, 'course_only')
            self.assertTrue(hasattr(srv.runner, 'main_runtime'))
            self.assertEqual(srv.runner.main_runtime.evaluation['games'], 1200)
        finally:
            srv.server_close()

    def test_course_only_denies_shared_get_endpoints(self):
        for path in ('/api/state', '/api/recordings', '/api/item-catalog', '/coaching'):
            r = requests.get(self.base + path, timeout=5)
            self.assertEqual(r.status_code, 403, f"Expected 403 for GET {path}")
            self.assertTrue(r.json().get('course_only'))

    def test_course_only_denies_shared_post_endpoints_before_action(self):
        denied_posts = [
            ('/api/connect', {'match_id': 12345}),
            ('/api/stop', {}),
            ('/api/playback', {'fixture': 'pilot'}),
            ('/api/playback/control', {'session_id': 'test', 'action': 'pause'}),
            ('/api/shutdown', {}),
            ('/api/coaching', {'hero_ids': {}}),
            ('/api/key', {'api_key': 'abc'}),
        ]
        for path, body in denied_posts:
            # Test without Origin
            r = requests.post(self.base + path, json=body, timeout=5)
            self.assertEqual(r.status_code, 403, f"Expected 403 for POST {path}")
            self.assertTrue(r.json().get('course_only'))

    def test_manual_prediction_does_not_populate_last_key_cache(self):
        runtime = MainModelRuntime()
        initial_key = runtime._last_key
        row = build_manual_feature_row(PRESETS['balanced_midgame_12m']['data'])
        res = runtime.predict(row, mode='manual', source='manual_feature_input')
        self.assertTrue(res['available'])
        # In manual mode, _last_key must not retain raw input
        self.assertEqual(runtime._last_key, initial_key)

    def test_negative_content_length_rejected_with_400(self):
        import socket
        host, port = self.server.server_address
        with socket.create_connection((host, port), timeout=3) as sock:
            sock.settimeout(3)
            raw_req = (
                f'POST /api/predict HTTP/1.1\r\n'
                f'Host: {host}:{port}\r\n'
                f'Content-Type: application/json\r\n'
                f'Content-Length: -5\r\n'
                f'Connection: close\r\n\r\n'
            ).encode('ascii')
            sock.sendall(raw_req)
            chunks = []
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                chunks.append(chunk)
            resp = b''.join(chunks).decode('utf-8', errors='replace')
        self.assertIn('400', resp.splitlines()[0])
        self.assertIn('Invalid Content-Length', resp)

    def test_unavailable_model_returns_503_without_leaking_paths(self):
        from deadlock_live.server import CourseRunner

        class BrokenRuntime(MainModelRuntime):
            def _load(self):
                raise FileNotFoundError(r'D:\private\secret\candidate.joblib')

        broken_runner = CourseRunner(main_runtime=BrokenRuntime())
        srv = create_server(0, runner=broken_runner, course_only=True)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            url = f'http://127.0.0.1:{srv.server_address[1]}/api/predict'
            r = requests.post(url, json=PRESETS['balanced_midgame_12m']['data'], timeout=5)
            self.assertEqual(r.status_code, 503)
            body = r.json()
            self.assertFalse(body.get('ok'))
            self.assertTrue(body.get('model_unavailable'))
            self.assertNotIn('D:\\', r.text)
            self.assertNotIn('candidate.joblib', r.text)
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=3)

    def test_model_info_reports_sigmoid_calibration_and_saved_metrics(self):
        r = requests.get(self.base + '/api/model-info', timeout=5)
        self.assertEqual(r.status_code, 200)
        info = r.json()
        self.assertEqual(info.get('calibration'), 'sigmoid')
        ev = info.get('evaluation', {})
        self.assertAlmostEqual(ev['brier'], 0.18212721548920122, places=6)
        self.assertAlmostEqual(ev['class_prior_brier'], 0.250244201674349, places=6)
        self.assertAlmostEqual(ev['auroc'], 0.8001260098318079, places=6)
        self.assertAlmostEqual(ev['match_balanced_accuracy'], 0.7130401207588708, places=6)
        self.assertNotIn('frame_weighted_accuracy', ev)

    def test_hosted_sanitized_demo_fixture_works_without_shared_dataset(self):
        from pathlib import Path
        rt = MainModelRuntime(root=Path(self.temp_dir.name) / 'nonexistent_shared')
        demo = rt.demo()
        self.assertEqual(demo['match_id'], 108000206)
        self.assertEqual(demo['source'], 'hash_verified_development_metadata')
        self.assertEqual(len(demo['bulk_rows']), 8)
        for row in demo['bulk_rows']:
            self.assertNotIn('team_a_win', row)
            pred = rt.predict(row, mode='recorded', source='hash_verified_development_metadata')
            self.assertTrue(pred['available'])
            self.assertGreaterEqual(pred['prob_team_a'], 0.0)
            self.assertLessEqual(pred['prob_team_a'], 1.0)


if __name__ == '__main__':
    unittest.main()
