"""Focused tests for live schema selection, fallback gating, and truthful source quality reporting."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import joblib
import numpy as np
import requests
from sklearn.linear_model import LogisticRegression

from deadlock_live.api import BASE, DeadlockApi, QUERIES, build_stream_queries
from deadlock_live.v2.decoding import TIME_ORIGIN_SERVER_ABSOLUTE
from deadlock_live.v2.live_runtime import LiveRuntime
from deadlock_live.v2.model import (
    CoveragePolicy,
    FULL_FEATURE_ORDER,
    FitOnlyPreprocessor,
    MODEL_SCHEMA_VERSION,
    PREPROCESSOR_MODE_LR,
    SigmoidCalibrator,
    file_sha256,
)
from deadlock_live.v2.semantics import SEMANTICS_MANIFEST_SCHEMA_VERSION

PROJECT = Path(__file__).resolve().parents[1]


def _representative_global_schema_payload():
    return {
        'match_id': 139800001,
        'demo_url': 'https://example.invalid/replays/139800001.dem.bz2',
        'tables': {
            'CCitadelPlayerController': {
                'columns': {
                    'tick': 'Int64',
                    'entity_index': 'Int32',
                    'delta_type': 'Utf8',
                    'm_iTeamNum': 'Int32',
                    'm_PlayerDataGlobal__m_nHeroID': 'Int32',
                    'm_unLobbyPlayerSlot': 'Binary',
                    'm_PlayerDataGlobal__m_iGoldNetWorth': 'Int32',
                    'm_PlayerDataGlobal__m_iPlayerKills': 'Int32',
                    'm_PlayerDataGlobal__m_iDeaths': 'Int32',
                    'm_PlayerDataGlobal__m_iPlayerAssists': 'Int32',
                    'm_PlayerDataGlobal__m_bAlive': 'Boolean',
                    'm_PlayerDataGlobal__m_flRespawnTime': 'Float32',
                    'm_PlayerDataGlobal__m_iHealth': 'Int32',
                    'm_PlayerDataGlobal__m_iHealthMax': 'Int32',
                    'm_PlayerDataGlobal__m_iGold': 'Int32',
                    'm_PlayerDataGlobal__m_vecAbilityUpgradeState__m_ItemID': 'List(UInt32)',
                    'm_PlayerDataGlobal__m_vecAbilityUpgradeState__m_nUpgradeInfo': 'List(UInt32)',
                    'm_PlayerDataGlobal__m_vecUpgrades': 'List(Binary)',
                    'm_hPawn': 'UInt32',
                    'm_hHeroPawn': 'UInt32',
                    'm_iConnected': 'Int32',
                }
            },
            'CCitadelPlayerPawn': {
                'columns': {
                    'tick': 'Int64',
                    'entity_index': 'Int32',
                    'delta_type': 'Utf8',
                    'm_lifeState': 'Int32',
                    'm_flDeathTime': 'Float32',
                    'm_flRespawnTime': 'Float32',
                    'm_iHealth': 'Int32',
                    'm_iTeamNum': 'Int32',
                    'm_nHeroID': 'Int32',
                    'm_hController': 'UInt32',
                    'm_hDefaultController': 'UInt32',
                }
            },
            'CCitadelGameRulesProxy': {
                'columns': {
                    'tick': 'Int64',
                    'entity_index': 'Int32',
                    'delta_type': 'Utf8',
                    'm_pGameRules__m_flGameStartTime': 'Float32',
                    'm_pGameRules__m_nMatchClockUpdateTick': 'Int32',
                    'm_pGameRules__m_flMatchClockAtLastUpdate': 'Float32',
                    'm_pGameRules__m_nTotalPausedTicks': 'Int32',
                    'm_pGameRules__m_nPauseStartTick': 'Int32',
                    'm_pGameRules__m_bGamePaused': 'Boolean',
                    'm_pGameRules__m_bServerPaused': 'Boolean',
                    'm_pGameRules__m_eGameState': 'Int32',
                }
            },
        },
    }


def _verified_semantics_manifest():
    return {
        'schema_version': SEMANTICS_MANIFEST_SCHEMA_VERSION,
        'status': 'verified_test_fixture',
        'verified_at_utc': '2026-01-01T00:00:00Z',
        'synthetic_fixture': False,
        'groups': {
            'time': {'verified': True, 'clock_basis': 'paused_adjusted_server_time'},
            'economy_kda_core': {'verified': True},
            'death_respawn': {
                'verified': True,
                'source_reference': 'test_live_schema',
                'clock_basis': 'paused_adjusted_server_time',
                'life_state_mapping': {'0': 'alive', '2': 'dead'},
                'active_pause_dead_fail_closed': True,
            },
            'inventory_unspent': {
                'verified': True,
                'source_reference': 'test_live_schema',
                'connected_inventory_verified': True,
                'gold_is_verified_unspent': True,
                'disconnected_inventory_verified': False,
                'slot_positions_available': False,
            },
        },
    }


def _build_four_group_bundle(models_root: Path, version_name: str):
    feature_order = tuple(FULL_FEATURE_ORDER)
    rng = np.random.default_rng(7)
    X = np.abs(rng.normal(0.0, 1.0, size=(24, len(feature_order)))) * 10.0 + 1.0
    y = np.array([0, 1] * 12, dtype=np.int64)
    pre = FitOnlyPreprocessor(feature_order, mode=PREPROCESSOR_MODE_LR).fit(X)
    Xt = pre.transform(X)
    est = LogisticRegression(C=1.0, max_iter=200).fit(Xt, y)
    cal = SigmoidCalibrator().fit(est.predict_proba(Xt)[:, 1], y)
    active_groups = ('time', 'economy_kda_core', 'death_respawn', 'inventory_unspent')
    policy = CoveragePolicy(
        min_observed_seconds=60.0,
        max_trained_observed_seconds=1800.0,
        p99_trained_observed_seconds=1750.0,
        trained_time_band_matches={'0-9': 10, '9-15': 10, '15-20': 10, '20-30': 10, '30+': 0},
        required_groups=active_groups,
        allow_time_extrapolation_with_warning=True,
    )
    bundle = {
        'schema_version': MODEL_SCHEMA_VERSION,
        'model_version': version_name,
        'release_status': 'evaluated_production_candidate',
        'model_family': 'logistic_regression',
        'candidate_id': f'test_{version_name}',
        'feature_order': list(feature_order),
        'active_groups': list(active_groups),
        'preprocessor': pre,
        'estimator': est,
        'calibrator': cal,
        'coverage_policy': policy.to_dict(),
        'protocol_hash': 'test-live-schema-hash',
    }
    vdir = models_root / version_name
    vdir.mkdir(parents=True, exist_ok=True)
    bundle_path = vdir / 'model_bundle.joblib'
    joblib.dump(bundle, bundle_path)
    manifest = {
        'model_version': version_name,
        'release_status': 'evaluated_production_candidate',
        'feature_order': list(feature_order),
        'protocol_hash': 'test-live-schema-hash',
        'bundle_sha256': file_sha256(bundle_path),
    }
    (vdir / 'model_manifest.json').write_text(json.dumps(manifest), encoding='utf-8')


class LiveSchemaFetchTests(unittest.TestCase):
    def test_live_connection_uses_global_schema_without_match_params_and_builds_3_streams(self):
        payload = _representative_global_schema_payload()
        response = Mock()
        response.status_code = 200
        response.json.return_value = payload
        session = Mock()
        session.get.return_value = response

        with tempfile.TemporaryDirectory() as tmp:
            api = DeadlockApi(runtime=tmp, session=session)
            got = api.fetch_demo_schema(
                match_id=139854788,
                broadcast_url='http://dist1-ord1.steamcontent.com/tv/139854788_999',
            )

            self.assertEqual(got, payload)
            session.get.assert_called_once()
            args, kwargs = session.get.call_args
            self.assertEqual(args[0], BASE + '/v1/matches/demo/schema')
            self.assertIsNone(kwargs['params'])
            self.assertEqual(api.last_schema_meta['schema_scope'], 'global')
            self.assertFalse(api.last_schema_meta['used_query_params'])
            self.assertTrue(api.last_schema_meta['ok'])
            self.assertEqual(api.last_schema_meta['field_availability_validated_by'], 'received_rows')

            queries, info = build_stream_queries(got)
            self.assertTrue(info['schema_verified'])
            self.assertEqual(set(queries), {'players', 'clock', 'pawn'})
            self.assertEqual(info['streams'], ['players', 'clock', 'pawn'])
            self.assertIsNone(info['warning'])
            self.assertEqual(info['schema_match_id'], 139800001)
            self.assertEqual(info['field_availability_validated_by'], 'received_rows')
            self.assertIn('controller_gold_raw', info['controller_extra_fields'])
            self.assertIn('controller_upgrades_raw', info['controller_extra_fields'])
            self.assertIn('pawn_life_state', info['pawn_fields'])
            self.assertIn('game_state', info['clock_extra_fields'])
            for sql in queries.values():
                self.assertNotIn(' WHERE ', sql.upper())
                self.assertNotIn(' JOIN ', sql.upper())
                self.assertNotIn(' ORDER BY ', sql.upper())

    def test_non_live_match_specific_lookup_preserves_match_id_param(self):
        payload = _representative_global_schema_payload()
        response = Mock()
        response.status_code = 200
        response.json.return_value = payload
        session = Mock()
        session.get.return_value = response

        with tempfile.TemporaryDirectory() as tmp:
            api = DeadlockApi(runtime=tmp, session=session)
            got = api.fetch_demo_schema(match_id=987654)

            self.assertEqual(got, payload)
            _, kwargs = session.get.call_args
            self.assertEqual(kwargs['params'], {'match_id': 987654})
            self.assertEqual(api.last_schema_meta['schema_scope'], 'match')
            self.assertTrue(api.last_schema_meta['used_query_params'])
            self.assertTrue(api.last_schema_meta['ok'])

            session.get.reset_mock()
            api.fetch_demo_schema()
            _, global_kwargs = session.get.call_args
            self.assertIsNone(global_kwargs['params'])
            self.assertEqual(api.last_schema_meta['schema_scope'], 'global')
            self.assertFalse(api.last_schema_meta['used_query_params'])

    def test_schema_failure_and_malformed_payloads_fall_back_and_gate_primary_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            # 1) HTTP error, network timeout, and invalid JSON each fail once without retries.
            http_err_resp = Mock(status_code=503)
            bad_json_resp = Mock(status_code=200)
            bad_json_resp.json.side_effect = ValueError('invalid json')

            for side_effect in ([http_err_resp], requests.Timeout('timed out'), [bad_json_resp]):
                session = Mock()
                session.get.side_effect = side_effect
                api = DeadlockApi(runtime=tpath, session=session)
                res = api.fetch_demo_schema(
                    match_id=139854788,
                    broadcast_url='http://dist1-ord1.steamcontent.com/tv/139854788_999',
                )
                self.assertIsNone(res)
                self.assertEqual(session.get.call_count, 1)
                self.assertFalse(api.last_schema_meta['ok'])

            # 2) Malformed / unusable payloads keep fallback core-only queries and warning.
            for bad_payload in (None, {}, {'tables': {}}, {'unexpected': []}, 'invalid'):
                queries, info = build_stream_queries(bad_payload)
                self.assertFalse(info['schema_verified'])
                self.assertEqual(queries, QUERIES)
                self.assertEqual(info['streams'], ['players', 'clock'])
                self.assertTrue(info['warning'])

            # 3) With fallback core-only rows, primary prediction stays gated rather than guessing.
            models_root = tpath / 'live-v2' / 'models'
            _build_four_group_bundle(models_root, 'v-test-4group')
            active_path = tpath / 'live-v2' / 'active-model.json'
            active_path.write_text(json.dumps({'version_dir': 'v-test-4group'}), encoding='utf-8')
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(json.dumps(_verified_semantics_manifest()), encoding='utf-8')
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps([{'id': 100, 'name': 'Extra Stamina', 'type': 'upgrade', 'cost': 500}]), encoding='utf-8')

            runtime = LiveRuntime(
                semantics_path=sem_path,
                active_model_path=active_path,
                models_root=models_root,
                item_catalog_path=cat_path,
            )
            tracker = runtime.create_tracker(139854788, tick_rate=64.0, time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)
            tick = int((700.0 + 100.0) * 64)
            tracker.apply_event('clock', {
                'tick': tick, 'game_start_time': 100.0, 'total_paused_ticks': 0, 'paused': False,
            })
            for slot in range(12):
                tracker.apply_event('controller', {
                    'tick': tick,
                    'entity_index': slot + 1,
                    'delta_type': 'create',
                    'lobby_slot': slot,
                    'team': 2 if slot < 6 else 3,
                    'hero_id': slot + 1,
                    'souls': 8000,
                    'kills': 1,
                    'deaths': 1,
                    'assists': 2,
                })
            samples = tracker.flush()
            self.assertEqual(len(samples), 1)
            cov = samples[0]['feature_coverage']
            self.assertEqual(cov['alive_verified_count'], 0)
            self.assertEqual(cov['inventory_verified_count'], 0)
            self.assertEqual(cov['unspent_souls_verified_count'], 0)

            _, fallback_info = build_stream_queries(None)
            pred = runtime.predict(
                sample=samples[0],
                coached_team='team_a',
                is_stale=False,
                mode='live',
                received_age_seconds=0.5,
                schema_info=fallback_info,
            )
            self.assertFalse(pred['available'])
            self.assertEqual(pred['status'], 'blocked_missing_verified_groups')
            self.assertIn(fallback_info['warning'], pred['source_quality']['issues'])


class FrontendSourceQualitySummaryTests(unittest.TestCase):
    def test_summarize_source_quality_uses_observed_coverage_counts_and_semantics_flags(self):
        js_text = (PROJECT / 'web' / 'app.js').read_text(encoding='utf-8')
        start = js_text.index('function formatVerifiedGroupQuality(')
        end = js_text.index('function formatEvaluationWarning(')
        snippet = js_text[start:end]

        node = shutil.which('node')
        if not node:
            self.assertIn('alive_verified_count', snippet)
            self.assertIn('inventory_verified_count', snippet)
            self.assertIn('unspent_souls_verified_count', snippet)
            return

        harness = snippet + """
const cases = [
  summarizeSourceQuality(null),
  summarizeSourceQuality({ semantics: { life_respawn_verified: true } }),
  summarizeSourceQuality({
    core_economy_fresh: true,
    disconnected_controller_count: 0,
    semantics: {
      life_respawn_verified: true,
      inventory_upgrades_verified: true,
      unspent_souls_verified: true,
    },
    coverage: {
      core_complete: true,
      alive_verified_count: 0,
      inventory_verified_count: 0,
      unspent_souls_verified_count: 0,
    },
    issues: ["Live schema unavailable; using core economy and clock fields only."],
  }),
  summarizeSourceQuality({
    core_economy_fresh: true,
    disconnected_controller_count: 0,
    semantics: {
      life_respawn_verified: true,
      inventory_upgrades_verified: false,
      unspent_souls_verified: true,
    },
    coverage: {
      core_complete: true,
      alive_verified_count: 7,
      inventory_verified_count: 12,
      unspent_souls_verified_count: 12,
    },
  }),
  summarizeSourceQuality({
    core_economy_fresh: false,
    disconnected_controller_count: 1,
    semantics: {
      life_respawn_verified: true,
      inventory_upgrades_verified: true,
      unspent_souls_verified: true,
    },
    coverage: {
      core_complete: true,
      alive_verified_count: 12,
      inventory_verified_count: 11,
      unspent_souls_verified_count: 11,
    },
  }),
];
console.log(JSON.stringify(cases));
"""
        proc = subprocess.run([node, '-e', harness], check=True, capture_output=True, text=True)
        outputs = json.loads(proc.stdout)

        self.assertEqual(outputs[0], 'Source capability: waiting for match telemetry.')
        self.assertEqual(outputs[1], 'Verified source capabilities loaded · Waiting for match telemetry.')

        zero_cov = outputs[2]
        self.assertIn('Economy/KDA ready', zero_cov)
        self.assertIn('Life/respawn unavailable (0/12)', zero_cov)
        self.assertIn('Inventory unavailable (0/12)', zero_cov)
        self.assertIn('Unspent souls unavailable (0/12)', zero_cov)
        self.assertNotIn('Life/respawn ready', zero_cov)
        self.assertNotIn('Inventory ready', zero_cov)
        self.assertNotIn('Unspent souls ready', zero_cov)

        partial_cov = outputs[3]
        self.assertIn('Life/respawn partial (7/12)', partial_cov)
        self.assertIn('Inventory unavailable (12/12)', partial_cov)
        self.assertNotIn('Inventory ready', partial_cov)
        self.assertIn('Unspent souls ready (12/12)', partial_cov)

        dc_cov = outputs[4]
        self.assertIn('Economy/KDA stale (1 DC controller)', dc_cov)
        self.assertIn('Life/respawn ready (12/12)', dc_cov)
        self.assertIn('Inventory partial (11/12)', dc_cov)
        self.assertIn('Unspent souls partial (11/12)', dc_cov)


if __name__ == '__main__':
    unittest.main()
