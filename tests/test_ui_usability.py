"""Offline connection-fixture checks supporting actual browser verification."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
import shutil
import subprocess


SOURCE = Path(__file__).resolve().parents[1] / 'validation/ui-usability/preview_server.py'
spec = importlib.util.spec_from_file_location('ui_preview', SOURCE)
preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preview)


class OfflineConnectionFixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runner = preview.PreviewRunner(sessions=self.tmp.name)

    def tearDown(self):
        self.runner.stop()
        self.tmp.cleanup()

    def test_success_phases_distinguish_received_telemetry_from_model_readiness(self):
        r = self.runner
        r.start_live(1001)
        self.assertEqual(r.snapshot()['status'], 'connecting')
        r.fixture_started -= 3
        self.assertEqual(r.snapshot()['status'], 'buffering')
        r.fixture_started -= 3
        state = r.snapshot()
        self.assertEqual(state['status'], 'live')
        self.assertEqual(len(state['snapshot']['players']), 12)
        self.assertFalse(state['live_prediction']['available'])
        self.assertTrue(state['ui_test_fixture'])

    def test_error_rate_limit_reconnect_and_stale_are_distinct(self):
        r = self.runner
        for match_id, expected in [(1003, 'error'), (1004, 'rate_limited'), (1005, 'reconnecting'), (1008, 'live')]:
            r.start_live(match_id)
            r.fixture_started -= 3
            state = r.snapshot()
            self.assertEqual(state['status'], expected)
            if expected == 'rate_limited': self.assertIn('retry_at', state['cooldown'])
            if match_id == 1008: self.assertTrue(state['stale'])

    def test_stop_ends_slow_fixture_and_switching_to_replay_drops_mock_state(self):
        r = self.runner
        r.start_live(1002); r.fixture_started -= 16
        self.assertEqual(r.snapshot()['status'], 'connecting')
        r.stop()
        self.assertEqual(r.snapshot()['status'], 'stopped')
        r._prepare(55, 'recorded')
        self.assertEqual(r.snapshot()['mode'], 'recorded')
        self.assertNotIn('ui_test_fixture', r.snapshot())

    def test_unknown_ids_never_reach_a_provider_and_rejected_post_keeps_old_session(self):
        r = self.runner
        r.start_live(1001); session = r.session_id
        with self.assertRaises(ValueError): r.start_live(1006)
        with self.assertRaises(ValueError): r.start_live(140000000)
        self.assertEqual(session, r.session_id)


class JavaScriptUsability(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node is required for JavaScript behavior checks')
    def test_feedback_replay_races_cancel_ordering_and_reduced_motion(self):
        result = subprocess.run(['node', 'tests/ui_usability_logic.js'], cwd=SOURCE.parents[2],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
