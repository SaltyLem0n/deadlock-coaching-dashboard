"""Tests for Stage F Live v2 runtime integration (capability gates, causal tracker, and active model contract).

All mock models, SSE streams, and synthetic player frames in this suite are explicitly synthetic
test fixtures used to verify causal alignment, fail-closed gating, and API/runner contracts.
"""
import copy
import json
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

import joblib
import numpy as np
import requests
from sklearn.linear_model import LogisticRegression

from deadlock_live.api import DeadlockApi, QUERIES, build_stream_queries
from deadlock_live.research import PROJECT, ResearchModels
from deadlock_live.runner import MatchRunner
from deadlock_live.server import create_server
from deadlock_live.v2.decoding import TIME_ORIGIN_MATCH_RELATIVE, TIME_ORIGIN_SERVER_ABSOLUTE
from deadlock_live.v2.live_runtime import (
    DEFAULT_VERIFIED_SEMANTICS_PATH,
    LiveCausalTracker,
    LiveRuntime,
    LiveV2ModelManager,
    load_verified_semantics,
    merge_aligned_v2_telemetry,
    replay_cached_live_capture,
)
from deadlock_live.v2.semantics import SEMANTICS_MANIFEST_SCHEMA_VERSION
from deadlock_live.v2.model import (
    CoveragePolicy,
    FULL_FEATURE_ORDER,
    FitOnlyPreprocessor,
    MODEL_SCHEMA_VERSION,
    PREPROCESSOR_MODE_LR,
    SigmoidCalibrator,
    file_sha256,
)


def _encode_u64_le_list(item_ids):
    return [list(struct.pack('<Q', int(iid))) for iid in item_ids]


def _synthetic_catalog_items():
    return [
        {'id': 100, 'name': 'Extra Stamina', 'type': 'upgrade', 'cost': 500, 'item_tier': 1, 'shopable': True},
        {'id': 200, 'name': 'Kinetic Dash', 'type': 'upgrade', 'cost': 1600, 'item_tier': 2, 'shopable': True},
        {'id': 300, 'name': 'Mystic Reverb', 'type': 'upgrade', 'cost': 6400, 'item_tier': 4, 'shopable': True},
    ]


def _synthetic_semantics_manifest(
    *,
    life_verified=True,
    upgrades_verified=True,
    unspent_verified=True,
    paused_verified=True,
    synthetic_fixture=False,
):
    return {
        'schema_version': SEMANTICS_MANIFEST_SCHEMA_VERSION,
        'status': 'verified_test_fixture',
        'verified_at_utc': '2026-01-01T00:00:00Z',
        'synthetic_fixture': synthetic_fixture,
        'groups': {
            'time': {'verified': True, 'clock_basis': 'paused_adjusted_server_time'},
            'economy_kda_core': {'verified': True},
            'death_respawn': {
                'verified': bool(life_verified),
                'source_reference': 'synthetic_test_fixture',
                'clock_basis': 'paused_adjusted_server_time' if paused_verified else 'unpaused_server_time',
                'life_state_mapping': {'0': 'alive', '2': 'dead'},
                'active_pause_dead_fail_closed': True,
            },
            'inventory_unspent': {
                'verified': bool(upgrades_verified and unspent_verified),
                'source_reference': 'synthetic_test_fixture',
                'connected_inventory_verified': bool(upgrades_verified),
                'gold_is_verified_unspent': bool(unspent_verified),
                'disconnected_inventory_verified': False,
                'slot_positions_available': False,
            },
        },
    }


def _synthetic_roster(souls_a=46000, souls_b=50000, overrides=None):
    overrides = overrides or {}
    players = []
    for team, souls, base in ((2, souls_a, 0), (3, souls_b, 6)):
        share, rem = divmod(souls, 6)
        for idx in range(6):
            slot = base + idx
            row = {
                'slot': slot,
                'entity_index': slot + 1,
                'lobby_slot': slot,
                'team': team,
                'hero_id': slot + 1,
                'souls': share + (rem if idx == 0 else 0),
                'kills': 2 if idx == 0 else 0,
                'deaths': 1 if idx == 0 else 0,
                'assists': 3 if idx == 0 else 0,
            }
            if slot in overrides:
                row.update(overrides[slot])
            players.append(row)
    return players


def _synthetic_bundle_dir(
    models_root: Path,
    version_name: str,
    *,
    release_status: str = 'evaluated_production_candidate',
    feature_order=None,
    active_groups=None,
    extra_manifest=None,
):
    """Build a tiny deterministic synthetic v2 model bundle in a temporary models directory."""
    feature_order = tuple(feature_order or FULL_FEATURE_ORDER)
    rng = np.random.default_rng(42)
    X = rng.normal(0.0, 1.0, size=(24, len(feature_order)))
    # Ensure non-negative values on non-difference columns
    X = np.abs(X) * 10.0 + 1.0
    y = np.array([0, 1] * 12, dtype=np.int64)

    pre = FitOnlyPreprocessor(feature_order, mode=PREPROCESSOR_MODE_LR).fit(X)
    Xt = pre.transform(X)
    est = LogisticRegression(C=1.0, max_iter=200).fit(Xt, y)
    raw = est.predict_proba(Xt)[:, 1]
    cal = SigmoidCalibrator().fit(raw, y)

    policy = CoveragePolicy(
        min_observed_seconds=60.0,
        max_trained_observed_seconds=1800.0,
        p99_trained_observed_seconds=1750.0,
        trained_time_band_matches={'0-9': 10, '9-15': 10, '15-20': 10, '20-30': 10, '30+': 0},
        required_groups=tuple(active_groups or ('time', 'economy_kda_core')),
        allow_time_extrapolation_with_warning=True,
    )

    bundle = {
        'schema_version': MODEL_SCHEMA_VERSION,
        'model_version': version_name,
        'release_status': release_status,
        'model_family': 'logistic_regression',
        'candidate_id': f'synthetic_{version_name}',
        'feature_order': list(feature_order),
        'active_groups': list(active_groups or ('time', 'economy_kda_core')),
        'preprocessor': pre,
        'estimator': est,
        'calibrator': cal,
        'coverage_policy': policy.to_dict(),
        'protocol_hash': 'synthetic-protocol-hash',
    }
    vdir = models_root / version_name
    vdir.mkdir(parents=True, exist_ok=True)
    bundle_path = vdir / 'model_bundle.joblib'
    joblib.dump(bundle, bundle_path)
    manifest = {
        'model_version': version_name,
        'release_status': release_status,
        'feature_order': list(feature_order),
        'protocol_hash': 'synthetic-protocol-hash',
        'bundle_sha256': file_sha256(bundle_path),
    }
    if extra_manifest:
        manifest.update(extra_manifest)
    (vdir / 'model_manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return vdir


class VerifiedSemanticsAndSchemaTests(unittest.TestCase):
    def test_missing_and_non_canonical_semantics_manifests_fail_closed(self):
        self.assertEqual(
            DEFAULT_VERIFIED_SEMANTICS_PATH,
            PROJECT / 'live-v2' / 'audit' / 'verified_semantics.json',
        )
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            gate = load_verified_semantics(tpath / 'missing.json')
            self.assertFalse(gate.loaded)
            self.assertIsNone(gate.timing_spec)
            self.assertIsNone(gate.controller_upgrades_spec)
            self.assertFalse(gate.gold_is_verified_unspent)

            # Non-canonical / legacy manifest schema is rejected fail-closed.
            legacy_path = tpath / 'legacy.json'
            legacy_path.write_text(json.dumps({'schema_version': 'legacy-1', 'life_respawn': {'verified': True}}), encoding='utf-8')
            legacy_gate = load_verified_semantics(legacy_path)
            self.assertFalse(legacy_gate.loaded)
            self.assertIsNone(legacy_gate.timing_spec)

            # Canonical draft marked synthetic_fixture=True keeps unspent gold fail-closed.
            draft_path = tpath / 'draft.json'
            draft_path.write_text(json.dumps(_synthetic_semantics_manifest(synthetic_fixture=True)), encoding='utf-8')
            draft_gate = load_verified_semantics(draft_path)
            self.assertTrue(draft_gate.loaded)
            self.assertFalse(draft_gate.gold_is_verified_unspent)
            self.assertFalse(draft_gate.ready_for_training)

            # Canonical published manifest distinguishes post-pause from active pause.
            pub_path = tpath / 'published.json'
            pub_path.write_text(json.dumps(_synthetic_semantics_manifest()), encoding='utf-8')
            pub_gate = load_verified_semantics(pub_path)
            self.assertTrue(pub_gate.loaded)
            self.assertTrue(pub_gate.post_pause_verified)
            self.assertTrue(pub_gate.active_pause_dead_fail_closed)
            self.assertIsNotNone(pub_gate.timing_spec)
            self.assertFalse(pub_gate.timing_spec.require_unpaused)
            self.assertTrue(pub_gate.timing_spec.fail_closed_dead_while_paused)
            self.assertIsNotNone(pub_gate.controller_upgrades_spec)
            self.assertTrue(pub_gate.gold_is_verified_unspent)

    def test_schema_driven_narrow_queries_and_semantic_stream_preservation(self):
        schema_payload = {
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
                    'm_PlayerDataGlobal__m_iGold': 'Int32',
                    'm_PlayerDataGlobal__m_vecUpgrades': 'List(Binary)',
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
                    'm_flRespawnTime': 'Float32',
                    'm_hController': 'UInt32',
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
        }
        queries, info = build_stream_queries(schema_payload)
        self.assertTrue(info['schema_verified'])
        self.assertEqual(set(queries), {'players', 'clock', 'pawn'})
        self.assertLessEqual(len(queries), 4)
        for sql in queries.values():
            self.assertNotIn(' WHERE ', sql)
            self.assertNotIn(' JOIN ', sql.upper())
            self.assertNotIn(' ORDER BY ', sql.upper())

        # Unverified schema falls back cleanly to core fields only.
        fallback_q, fallback_info = build_stream_queries(None)
        self.assertFalse(fallback_info['schema_verified'])
        self.assertEqual(fallback_q, QUERIES)

        # Odd-tick semantic changes (death, same-count upgrade replacement, DC) MUST NOT be dropped.
        class Response:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def iter_lines(self, chunk_size=None):
                events = [
                    {'tick': 6400, 'entity_index': 1, 'delta_type': 'create', 'deaths': 0,
                     'controller_upgrades_raw': _encode_u64_le_list([100]), 'connected_state': 0},
                    {'tick': 6401, 'entity_index': 1, 'delta_type': 'update', 'deaths': 0,
                     'controller_upgrades_raw': _encode_u64_le_list([100]), 'connected_state': 0},  # unchanged -> drop
                    {'tick': 6403, 'entity_index': 1, 'delta_type': 'update', 'deaths': 1,
                     'controller_upgrades_raw': _encode_u64_le_list([100]), 'connected_state': 0},  # death -> keep!
                    {'tick': 6405, 'entity_index': 1, 'delta_type': 'update', 'deaths': 1,
                     'controller_upgrades_raw': _encode_u64_le_list([200]), 'connected_state': 0},  # same-count swap -> keep!
                ]
                for row in events:
                    yield ('data: ' + json.dumps(row)).encode()
                    yield b''
                yield b'event: end'
                yield b'data: {}'
                yield b''

        with tempfile.TemporaryDirectory() as tmp:
            session = Mock()
            session.get.return_value = Response()
            rows = list(DeadlockApi(runtime=tmp, session=session).stream(
                'players', 'http://dist1-ord1.steamcontent.com/tv/123_456', __import__('threading').Event(),
                query=queries['players'],
            ))
            kept_ticks = [r['data']['tick'] for r in rows if r['event'] == 'message']
            self.assertEqual(kept_ticks, [6400, 6403, 6405])


class LiveCausalTrackerTests(unittest.TestCase):
    def test_server_absolute_clock_death_respawn_pause_and_cross_stream_causality(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(json.dumps(_synthetic_semantics_manifest()), encoding='utf-8')
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')

            runtime = LiveRuntime(semantics_path=sem_path, item_catalog_path=cat_path)
            tracker = runtime.create_tracker(999, tick_rate=64.0, time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)

            # Live server_absolute: game_start_time=100.0s, total_paused_ticks=128 (2s), tick=44928 => (44928-128)/64 - 100 = 600.0s
            tracker.apply_event('clock', {
                'tick': 44928, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                'paused': False, 'game_state': 7,
            })
            # Future pawn event at tick 45056 must NOT enter tick 44928 snapshot.
            tracker.apply_event('pawn', {
                'tick': 45056, 'entity_index': 501, 'delta_type': 'update',
                'pawn_life_state': 2, 'pawn_respawn_time': 740.0,
            })
            # Current pawn events at tick 44928: slot 0 dead with respawn at engine 728.0 (28s remaining at 700s engine time).
            for idx in range(12):
                tracker.apply_event('pawn', {
                    'tick': 44928, 'entity_index': 500 + idx, 'delta_type': 'create',
                    'pawn_life_state': 2 if idx == 0 else 0,
                    'pawn_respawn_time': 728.0 if idx == 0 else 0.0,
                })
            for p in _synthetic_roster(46000, 50000):
                slot = p['slot']
                tracker.apply_event('players', {
                    **p,
                    'tick': 44928,
                    'delta_type': 'create',
                    'hero_pawn_handle': 500 + slot,
                    'connected_state': 0,
                    'controller_gold_raw': 1500,
                    'controller_upgrades_raw': _encode_u64_le_list([200] if slot == 0 else [100]),
                })
            snap = tracker.commit_pending()
            self.assertIsNotNone(snap)
            self.assertAlmostEqual(snap['observed_seconds'], 600.0, places=3)
            p0 = snap['players'][0]
            self.assertIs(p0['alive'], False)
            self.assertAlmostEqual(p0['respawn_remaining_s'], 28.0, places=2)
            self.assertTrue(p0['inventory']['available'])
            self.assertEqual(p0['inventory']['owned_item_ids'], [200])
            self.assertEqual(p0['unspent_souls'], 1500)

            # Paused tick fails closed on unpaused life semantics (no fabricated alive/respawn).
            tracker.apply_event('clock', {
                'tick': 45056, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                'paused': True, 'pause_start_tick': 45000, 'game_state': 7,
            })
            for p in _synthetic_roster(46000, 50000):
                tracker.apply_event('players', {**p, 'tick': 45056, 'delta_type': 'update', 'hero_pawn_handle': 500 + p['slot']})
            paused_snap = tracker.commit_pending()
            self.assertTrue(paused_snap['paused'])
            self.assertIsNone(paused_snap['players'][0]['alive'])

            # Time-aligned merge never pulls a later v2 tick into an earlier v1 frame.
            older_v1 = {'match_id': 999, 'tick': 44800, 'observed_seconds': 598.0, 'players': _synthetic_roster()}
            merged = merge_aligned_v2_telemetry(older_v1, snap)
            self.assertNotIn('alive', merged['players'][0])

    def test_replay_cached_live_capture_offline_parity_synthetic(self):
        """Verify offline cache-based tracker vs CausalMatchReconstructor parity on a synthetic fixture."""
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')
            cap_dir = tpath / 'capture'
            cap_dir.mkdir(parents=True)

            clock_rows = [
                {
                    'tick': 44928, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                    'paused': False, 'game_state': 7,
                },
                {
                    'tick': 45248, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                    'paused': False, 'game_state': 7,
                },
            ]
            pawn_rows = []
            ctrl_rows = []
            for idx in range(12):
                pawn_rows.append({
                    'tick': 44928, 'entity_index': 500 + idx, 'delta_type': 'create',
                    'pawn_life_state': 2 if idx == 0 else 0,
                    'pawn_respawn_time': 728.0 if idx == 0 else 0.0,
                })
                pawn_rows.append({
                    'tick': 45248, 'entity_index': 500 + idx, 'delta_type': 'update',
                    'pawn_life_state': 0,
                    'pawn_respawn_time': 0.0,
                })
            for p in _synthetic_roster(46000, 50000):
                slot = p['slot']
                ctrl_rows.append({
                    **p, 'tick': 44928, 'delta_type': 'create', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 1500,
                    'controller_upgrades_raw': _encode_u64_le_list([200] if slot == 0 else [100]),
                })
                ctrl_rows.append({
                    **p, 'tick': 45248, 'delta_type': 'update', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 2000,
                    'controller_upgrades_raw': _encode_u64_le_list([200] if slot == 0 else [100]),
                })

            (cap_dir / 'clock.json').write_text(json.dumps({'rows': clock_rows}), encoding='utf-8')
            (cap_dir / 'pawn.json').write_text(json.dumps({'rows': pawn_rows}), encoding='utf-8')
            (cap_dir / 'controller.json').write_text(json.dumps({'rows': ctrl_rows}), encoding='utf-8')

            summary = replay_cached_live_capture(
                cap_dir,
                match_id=999,
                semantics_path=tpath / 'missing-sem.json',
                catalog_path=cat_path,
                audit_post_pause_spec=True,
            )
            self.assertTrue(summary['audit_only_override'])
            self.assertFalse(summary['gold_is_verified_unspent'])
            self.assertEqual(summary['tracker_sample_count'], 2)
            self.assertEqual(summary['batch_sample_count'], 2)
            self.assertEqual(summary['common_tick_count'], 2)
            self.assertEqual(summary['different_common_tick_count'], 0)
            self.assertEqual(summary['tracker_only_ticks'], [])
            self.assertEqual(summary['batch_only_ticks'], [])
            self.assertEqual(summary['deferred_tail_ticks'], [])
            self.assertFalse(summary['deferred_tail_beyond_controller'])
            self.assertIsNone(summary['deferred_tail_reason'])
            self.assertTrue(summary['exact_feature_parity'])
            self.assertTrue(summary['common_finalized_parity'])
            self.assertTrue(summary['all12_every_sample'])
            self.assertFalse(summary['model_prediction_verified'])
            self.assertAlmostEqual(summary['first_observed_s'], 600.0, places=2)
            self.assertAlmostEqual(summary['last_observed_s'], 605.0, places=2)

    def test_replay_cached_live_capture_canonical_gold_and_stale_dc_parity(self):
        """Canonical verified gold must be enabled identically in streaming tracker and batch comparator."""
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(
                json.dumps(_synthetic_semantics_manifest(unspent_verified=True, synthetic_fixture=False)),
                encoding='utf-8',
            )
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')
            cap_dir = tpath / 'capture'
            cap_dir.mkdir(parents=True)

            clock_rows = [
                {
                    'tick': 44928, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                    'paused': False, 'game_state': 7,
                },
                {
                    'tick': 45248, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                    'paused': False, 'game_state': 7,
                },
            ]
            pawn_rows = []
            ctrl_rows = []
            for idx in range(12):
                pawn_rows.append({
                    'tick': 44928, 'entity_index': 500 + idx, 'delta_type': 'create',
                    'pawn_life_state': 0, 'pawn_respawn_time': 0.0,
                })
                pawn_rows.append({
                    'tick': 45248, 'entity_index': 500 + idx, 'delta_type': 'update',
                    'pawn_life_state': 0, 'pawn_respawn_time': 0.0,
                })
            for p in _synthetic_roster(46000, 50000):
                slot = p['slot']
                ctrl_rows.append({
                    **p, 'tick': 44928, 'delta_type': 'create', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 1500,
                    'controller_upgrades_raw': _encode_u64_le_list([200] if slot == 0 else [100]),
                })
                ctrl_rows.append({
                    **p, 'tick': 45248, 'delta_type': 'update', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 8 if slot == 0 else 0, 'controller_gold_raw': 2000,
                    'controller_upgrades_raw': _encode_u64_le_list([200] if slot == 0 else [100]),
                })

            (cap_dir / 'clock.json').write_text(json.dumps({'rows': clock_rows}), encoding='utf-8')
            (cap_dir / 'pawn.json').write_text(json.dumps({'rows': pawn_rows}), encoding='utf-8')
            (cap_dir / 'controller.json').write_text(json.dumps({'rows': ctrl_rows}), encoding='utf-8')

            summary = replay_cached_live_capture(
                cap_dir,
                match_id=999,
                semantics_path=sem_path,
                catalog_path=cat_path,
                audit_post_pause_spec=False,
            )
            self.assertFalse(summary['audit_only_override'])
            self.assertTrue(summary['gold_is_verified_unspent'])
            self.assertEqual(summary['tracker_sample_count'], 2)
            self.assertEqual(summary['batch_sample_count'], 2)
            self.assertEqual(summary['common_tick_count'], 2)
            self.assertEqual(summary['different_common_tick_count'], 0)
            self.assertTrue(summary['exact_feature_parity'])
            self.assertTrue(summary['common_finalized_parity'])
            self.assertEqual(summary['unspent_souls_verified_count_last'], 11)
            self.assertTrue(summary['all12_every_sample'])
            self.assertFalse(summary['model_prediction_verified'])

            # Verify streaming tracker preserves all 12 players and suppresses stale DC gold.
            runtime = LiveRuntime(semantics_path=sem_path, item_catalog_path=cat_path)
            tracker = runtime.create_tracker(999, tick_rate=64.0, time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)
            for row in clock_rows:
                tracker.apply_event('clock', row)
            for row in pawn_rows:
                tracker.apply_event('pawn', row)
            for row in sorted(ctrl_rows, key=lambda event: event['tick']):
                tracker.apply_event('controller', row)
            samples = tracker.flush()
            self.assertEqual(len(samples), 2)
            self.assertEqual(samples[0]['features']['team_a_unspent_souls'], 9000)
            self.assertEqual(samples[0]['features']['team_b_unspent_souls'], 9000)
            self.assertEqual(samples[1]['features']['team_a_unspent_souls_known_count'], 5)
            self.assertEqual(samples[1]['features']['team_b_unspent_souls_known_count'], 6)
            # One disconnected player's cash is unknown, so the full team total is unknown.
            self.assertIsNone(samples[1]['features']['team_a_unspent_souls'])
            self.assertEqual(samples[1]['features']['team_b_unspent_souls'], 12000)
            self.assertTrue(samples[1]['players'][0]['controller_stale'])
            self.assertIsNone(samples[1]['players'][0]['unspent_souls'])

    def test_flush_retains_final_controller_tick_without_leaking_future_pawn_tail(self):
        """flush() finalizes the last observed controller tick while deferring future pawn-only tail ticks."""
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(
                json.dumps(_synthetic_semantics_manifest(unspent_verified=True, synthetic_fixture=False)),
                encoding='utf-8',
            )
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')

            runtime = LiveRuntime(semantics_path=sem_path, item_catalog_path=cat_path)
            tracker = runtime.create_tracker(999, tick_rate=64.0, time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)

            # Future pawn-first update arrives at 45056 before controller has progressed past 44928.
            tracker.apply_event('pawn', {
                'tick': 45056, 'entity_index': 500, 'delta_type': 'update',
                'pawn_life_state': 2, 'pawn_respawn_time': 730.0,
            })
            tracker.apply_event('clock', {
                'tick': 44928, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                'paused': False, 'game_state': 7,
            })
            for idx in range(12):
                tracker.apply_event('pawn', {
                    'tick': 44928, 'entity_index': 500 + idx, 'delta_type': 'create',
                    'pawn_life_state': 0, 'pawn_respawn_time': 0.0,
                })
            for p in _synthetic_roster(46000, 50000):
                slot = p['slot']
                tracker.apply_event('players', {
                    **p, 'tick': 44928, 'delta_type': 'create', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 1500,
                    'controller_upgrades_raw': _encode_u64_le_list([100]),
                })

            flushed = tracker.flush()
            self.assertEqual(len(flushed), 1)
            self.assertEqual(flushed[0]['tick'], 44928)
            self.assertAlmostEqual(flushed[0]['observed_seconds'], 600.0, places=3)
            self.assertEqual(len(flushed[0]['players']), 12)
            self.assertIs(flushed[0]['players'][0]['alive'], True)
            self.assertEqual(tracker.last_controller_tick, 44928)
            self.assertEqual(tracker.deferred_tail_info()['deferred_pawn_ticks'], [45056])

            # Once clock and controller arrive at 45056, the deferred pawn update finalizes cleanly.
            tracker.apply_event('clock', {
                'tick': 45056, 'game_start_time': 100.0, 'total_paused_ticks': 128,
                'paused': False, 'game_state': 7,
            })
            for p in _synthetic_roster(46500, 50500):
                slot = p['slot']
                tracker.apply_event('players', {
                    **p, 'tick': 45056, 'delta_type': 'update', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 1600,
                    'controller_upgrades_raw': _encode_u64_le_list([100]),
                })
            flushed_after = tracker.flush()
            self.assertEqual(len(flushed_after), 2)
            self.assertEqual(flushed_after[1]['tick'], 45056)
            self.assertIs(flushed_after[1]['players'][0]['alive'], False)
            self.assertEqual(tracker.deferred_tail_info()['deferred_ticks'], [])

            # Capture replay with a pawn-only tail tick beyond final controller tick reports deferred tail honestly.
            cap_dir = tpath / 'capture_tail'
            cap_dir.mkdir(parents=True)
            clock_rows = [
                {'tick': 44928, 'game_start_time': 100.0, 'total_paused_ticks': 128, 'paused': False, 'game_state': 7},
                {'tick': 45248, 'game_start_time': 100.0, 'total_paused_ticks': 128, 'paused': False, 'game_state': 7},
            ]
            pawn_rows = []
            ctrl_rows = []
            for idx in range(12):
                pawn_rows.append({
                    'tick': 44928, 'entity_index': 500 + idx, 'delta_type': 'create',
                    'pawn_life_state': 2 if idx == 0 else 0,
                    'pawn_respawn_time': 728.0 if idx == 0 else 0.0,
                })
                pawn_rows.append({
                    'tick': 45248, 'entity_index': 500 + idx, 'delta_type': 'update',
                    'pawn_life_state': 2 if idx == 0 else 0,
                    'pawn_respawn_time': 728.0 if idx == 0 else 0.0,
                })
            # Pawn-only respawn at 45376 (607.0s) with no controller row at or beyond 45376.
            pawn_rows.append({
                'tick': 45376, 'entity_index': 500, 'delta_type': 'update',
                'pawn_life_state': 0, 'pawn_respawn_time': 0.0,
            })
            for p in _synthetic_roster(46000, 50000):
                slot = p['slot']
                ctrl_rows.append({
                    **p, 'tick': 44928, 'delta_type': 'create', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 1500,
                    'controller_upgrades_raw': _encode_u64_le_list([100]),
                })
                ctrl_rows.append({
                    **p, 'tick': 45248, 'delta_type': 'update', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 0, 'controller_gold_raw': 1800,
                    'controller_upgrades_raw': _encode_u64_le_list([100]),
                })
            (cap_dir / 'clock.json').write_text(json.dumps({'rows': clock_rows}), encoding='utf-8')
            (cap_dir / 'pawn.json').write_text(json.dumps({'rows': pawn_rows}), encoding='utf-8')
            (cap_dir / 'controller.json').write_text(json.dumps({'rows': ctrl_rows}), encoding='utf-8')

            summary = replay_cached_live_capture(
                cap_dir,
                match_id=999,
                semantics_path=sem_path,
                catalog_path=cat_path,
                audit_post_pause_spec=False,
            )
            self.assertEqual(summary['tracker_sample_count'], 2)
            self.assertEqual(summary['batch_sample_count'], 3)
            self.assertFalse(summary['exact_feature_parity'])
            self.assertTrue(summary['common_finalized_parity'])
            self.assertEqual(summary['common_tick_count'], 2)
            self.assertEqual(summary['different_common_tick_count'], 0)
            self.assertEqual(summary['tracker_only_ticks'], [])
            self.assertEqual(summary['batch_only_ticks'], [45376])
            self.assertEqual(summary['last_controller_tick'], 45248)
            self.assertEqual(summary['deferred_tail_ticks'], [45376])
            self.assertTrue(summary['deferred_tail_beyond_controller'])
            self.assertEqual(summary['unexplained_batch_only_ticks'], [])
            self.assertIn('45376', summary['deferred_tail_reason'])
            self.assertAlmostEqual(summary['last_observed_s'], 605.0, places=2)
            self.assertAlmostEqual(summary['batch_last_observed_s'], 607.0, places=2)
            self.assertTrue(summary['gold_is_verified_unspent'])
            self.assertEqual(summary['unspent_souls_verified_count_last'], 12)
            self.assertTrue(summary['all12_every_sample'])
            self.assertFalse(summary['model_prediction_verified'])


class ActiveModelContractAndInferenceTests(unittest.TestCase):
    def test_missing_and_invalid_active_model_fail_closed_without_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            models_root = tpath / 'live-v2' / 'models'
            models_root.mkdir(parents=True)
            active_path = tpath / 'live-v2' / 'active-model.json'

            mgr = LiveV2ModelManager(active_model_path=active_path, models_root=models_root)
            res = mgr.predict({'observed_seconds': 900.0, 'players': _synthetic_roster()}, coached_team='team_a')
            self.assertFalse(res['available'])
            self.assertEqual(res['status'], 'pending_training')
            self.assertIsNone(res['prob_team_a'])
            self.assertIsNone(res['prob_coached_team'])

            # Escape path outside live-v2/models/ rejected.
            active_path.write_text(json.dumps({'version_dir': '../../outside'}), encoding='utf-8')
            res_escape = mgr.predict(None)
            self.assertFalse(res_escape['available'])
            self.assertEqual(res_escape['status'], 'invalid_active_model')

            # Synthetic bundle rejected when allow_synthetic_for_tests=False.
            _synthetic_bundle_dir(models_root, 'v-synth', release_status='synthetic_test_fixture_only')
            active_path.write_text(json.dumps({'version_dir': 'v-synth'}), encoding='utf-8')
            res_synth = mgr.predict(None)
            self.assertFalse(res_synth['available'])
            self.assertEqual(res_synth['status'], 'rejected_synthetic')

    def test_verified_bundle_inference_complements_over_20m_stale_and_no_refit(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            models_root = tpath / 'live-v2' / 'models'
            _synthetic_bundle_dir(
                models_root,
                'v-prod-test',
                release_status='evaluated_production_candidate',
                active_groups=('time', 'economy_kda_core'),
            )
            active_path = tpath / 'live-v2' / 'active-model.json'
            active_path.write_text(json.dumps({'version_dir': 'v-prod-test'}), encoding='utf-8')

            mgr = LiveV2ModelManager(active_model_path=active_path, models_root=models_root)
            adapter = mgr.adapter
            self.assertIsNotNone(adapter)
            adapter.estimator.fit = Mock(side_effect=AssertionError('Model must never refit during inference'))

            sample_25m = {'observed_seconds': 1500.0, 'players': _synthetic_roster(48000, 52000)}
            pred_a = mgr.predict(sample_25m, coached_team='team_a', is_stale=False)
            pred_b = mgr.predict(sample_25m, coached_team='team_b', is_stale=False)

            self.assertTrue(pred_a['available'])
            self.assertEqual(pred_a['time_band'], '20-30')
            self.assertAlmostEqual(pred_a['prob_team_a'] + pred_a['prob_team_b'], 1.0, places=9)
            self.assertAlmostEqual(pred_a['prob_coached_team'] + pred_a['prob_opponent_team'], 1.0, places=9)
            self.assertAlmostEqual(pred_a['prob_coached_team'], pred_a['prob_team_a'], places=9)
            self.assertAlmostEqual(pred_b['prob_coached_team'], pred_a['prob_team_b'], places=9)
            self.assertEqual(pred_b['coached_team_name'], 'The Archmother')
            self.assertEqual(pred_b['opponent_team_name'], 'Hidden King')

            # Staleness suppresses active prediction.
            stale_pred = mgr.predict(sample_25m, coached_team='team_a', is_stale=True)
            self.assertFalse(stale_pred['available'])
            self.assertEqual(stale_pred['coverage_status'], 'blocked_stale')
            self.assertIsNone(stale_pred['prob_coached_team'])

    def test_evaluated_experimental_qualification_and_manifest_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            models_root = tpath / 'live-v2' / 'models'
            extra_manifest = {
                'final_test_evaluated': True,
                'production_approved': False,
                'validity_assessment': {
                    'release_status': 'evaluated_experimental',
                    'measured_test_beats_class_prior': True,
                    'measured_test_beats_soul_lead_logistic': False,
                    'test_time_band_unique_matches': {'0-9': 100, '9-15': 99, '15-20': 98, '20-30': 98, '30+': 84},
                    'blocking_reasons': [
                        'Calibrated full model match-balanced test Brier (0.200224) did not improve over soul_lead_logistic (0.173285).'
                    ],
                    'negative_results_and_caveats': [
                        'Sigmoid calibration slightly worsened match-balanced test Brier (0.200224 vs uncalibrated 0.182462).'
                    ],
                },
                'measured_test_summary': {
                    'unique_match_count': 100,
                    'row_count': 91984,
                    'full_calibrated_overall': {
                        'match_balanced': {
                            'brier': 0.200224,
                            'log_loss': 0.574061,
                            'auroc': 0.793576,
                            'accuracy': 0.673977,
                        },
                        'paired_delta_vs_ref': {
                            'brier_delta_match_balanced': 0.026939,
                        },
                    },
                    'test_time_band_unique_matches': {'0-9': 100, '9-15': 99, '15-20': 98, '20-30': 98, '30+': 84},
                },
            }
            _synthetic_bundle_dir(
                models_root,
                'v-exp-1',
                release_status='evaluated_experimental',
                active_groups=('time', 'economy_kda_core'),
                extra_manifest=extra_manifest,
            )
            active_path = tpath / 'live-v2' / 'active-model.json'
            active_path.write_text(json.dumps({'version_dir': 'v-exp-1'}), encoding='utf-8')

            mgr = LiveV2ModelManager(active_model_path=active_path, models_root=models_root)
            meta_blocked = mgr.metadata()
            self.assertFalse(meta_blocked['loaded'])
            self.assertEqual(meta_blocked['status'], 'experimental_blocked')
            self.assertEqual(meta_blocked['release_status'], 'evaluated_experimental')
            self.assertEqual(meta_blocked['evaluation_summary']['unique_match_count'], 100)
            self.assertIs(meta_blocked['evaluation_summary']['measured_test_beats_soul_lead_logistic'], False)
            self.assertAlmostEqual(meta_blocked['evaluation_summary']['match_balanced_brier'], 0.200224, places=6)
            self.assertAlmostEqual(meta_blocked['evaluation_summary']['paired_brier_delta_vs_ref'], 0.026939, places=6)
            self.assertEqual(meta_blocked['evaluation_summary']['test_time_band_unique_matches']['30+'], 84)
            self.assertEqual(len(meta_blocked['evaluation_summary']['blocking_reasons']), 1)

            sample_25m = {'observed_seconds': 1500.0, 'players': _synthetic_roster(46000, 50000)}
            blocked_pred = mgr.predict(sample_25m, coached_team='team_a')
            self.assertFalse(blocked_pred['available'])
            self.assertEqual(blocked_pred['status'], 'experimental_blocked')
            self.assertIs(blocked_pred['evaluation_summary']['measured_test_beats_soul_lead_logistic'], False)

            # Explicit allow_experimental=True enables prediction while keeping honest qualification and gates intact.
            active_path.write_text(
                json.dumps({'version_dir': 'v-exp-1', 'allow_experimental': True}),
                encoding='utf-8',
            )
            meta_ready = mgr.metadata()
            self.assertTrue(meta_ready['loaded'])
            self.assertEqual(meta_ready['status'], 'ready')
            self.assertEqual(meta_ready['qualification'], 'Experimental (not production-approved)')

            exp_pred = mgr.predict(sample_25m, coached_team='team_a', is_stale=False)
            self.assertTrue(exp_pred['available'])
            self.assertEqual(exp_pred['release_status'], 'evaluated_experimental')
            self.assertEqual(exp_pred['qualification'], 'Experimental (not production-approved)')
            self.assertEqual(exp_pred['evaluation_summary']['unique_match_count'], 100)
            self.assertIs(exp_pred['evaluation_summary']['measured_test_beats_soul_lead_logistic'], False)
            self.assertEqual(
                exp_pred['evaluation_summary']['blocking_reasons'],
                extra_manifest['validity_assessment']['blocking_reasons'],
            )
            self.assertEqual(
                exp_pred['evaluation_summary']['negative_results_and_caveats'],
                extra_manifest['validity_assessment']['negative_results_and_caveats'],
            )
            stale_exp = mgr.predict(sample_25m, coached_team='team_a', is_stale=True)
            self.assertFalse(stale_exp['available'])
            self.assertEqual(stale_exp['coverage_status'], 'blocked_stale')


class RunnerAndServerV2RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = ResearchModels()

    def test_recorded_legacy_fixture_keeps_frozen_outputs_and_pending_v2(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            runtime = LiveRuntime(
                semantics_path=tpath / 'missing-sem.json',
                active_model_path=tpath / 'missing-active.json',
                models_root=tpath / 'models',
                item_catalog_path=tpath / 'missing-items.json',
            )
            runner = MatchRunner(models=self.models, sessions=tpath / 'sessions', live_runtime=runtime)
            runner.start_recorded(delay=0)
            runner.threads[0].join(timeout=15)
            snap = runner.snapshot()
            self.assertEqual(len(snap['checkpoints']), 3)
            self.assertFalse(snap['live_prediction']['available'])
            self.assertEqual(snap['live_prediction']['status'], 'pending_training')
            self.assertFalse(snap['coaching']['death_telemetry_available'])
            self.assertFalse(snap['coaching']['inventory_telemetry_available'])
            self.assertTrue(snap['v2_source_quality']['issues'])

    def test_live_5s_cadence_prompt_transition_reconnect_stale_and_dense_playback(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            models_root = tpath / 'live-v2' / 'models'
            _synthetic_bundle_dir(models_root, 'v-cand-1', release_status='evaluated_production_candidate')
            active_path = tpath / 'live-v2' / 'active-model.json'
            active_path.write_text(json.dumps({'version_dir': 'v-cand-1'}), encoding='utf-8')
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(json.dumps(_synthetic_semantics_manifest()), encoding='utf-8')
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')

            runtime = LiveRuntime(
                semantics_path=sem_path,
                active_model_path=active_path,
                models_root=models_root,
                item_catalog_path=cat_path,
            )
            runner = MatchRunner(models=self.models, sessions=tpath / 'sessions', live_runtime=runtime)
            runner._prepare(555, 'live', time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)

            # Frame at t=540s (tick = 640 * 64 = 40960 with game_start_time=100s)
            def send_frame(sec, *, dead_slot=None):
                tick = int((sec + 100.0) * 64)
                runner.process_event('clock', {'event': 'message', 'data': {
                    'tick': tick, 'game_start_time': 100.0, 'total_paused_ticks': 0, 'paused': False, 'game_state': 7,
                }})
                for idx in range(12):
                    runner.process_event('pawn', {'event': 'message', 'data': {
                        'tick': tick, 'entity_index': 500 + idx, 'delta_type': 'update',
                        'pawn_life_state': 2 if idx == dead_slot else 0,
                        'pawn_respawn_time': sec + 125.0 if idx == dead_slot else 0.0,
                    }})
                for p in _synthetic_roster(45000, 50000):
                    slot = p['slot']
                    runner.process_event('players', {'event': 'message', 'data': {
                        **p, 'tick': tick, 'delta_type': 'update', 'hero_pawn_handle': 500 + slot,
                        'connected_state': 0, 'controller_gold_raw': 1800,
                        'controller_upgrades_raw': _encode_u64_le_list([200] if slot == 0 else [100]),
                    }})
                runner.state.commit()
                runner._score()

            send_frame(540.0, dead_slot=None)
            # Prompt death transition at +1s (t=541.0s < 5s cadence!) triggers prompt v2 sample & prediction.
            send_frame(541.0, dead_slot=6)
            snap = runner.snapshot()
            self.assertTrue(snap['live_prediction']['available'])
            self.assertEqual(snap['live_prediction']['observed_seconds'], 541.0)
            self.assertEqual(len(snap['v2_score_history']), 2)
            # Numbers advantage window uses observed alive counts (6 vs 5 (+1)).
            nw = snap['coaching']['numbers_window']
            self.assertTrue(nw['available'])
            self.assertTrue(nw['advantage'])
            self.assertEqual((nw['team_alive'], nw['opponent_alive']), (6, 5))

            # Focus switch immediately flips coached_team & prob_coached_team complement in live_prediction.
            runner.configure_coaching(focus_side='team_b')
            flipped_snap = runner.snapshot()
            self.assertEqual(flipped_snap['live_prediction']['coached_team'], 'team_b')
            self.assertAlmostEqual(
                flipped_snap['live_prediction']['prob_coached_team'] + snap['live_prediction']['prob_coached_team'],
                1.0,
                places=9,
            )

            # Stale (>20s) blocks live_prediction immediately on snapshot.
            runner.last_received['players'] = time.time() - 30.0
            stale_snap = runner.snapshot()
            self.assertTrue(stale_snap['stale'])
            self.assertFalse(stale_snap['live_prediction']['available'])
            self.assertEqual(stale_snap['live_prediction']['coverage_status'], 'blocked_stale')

            # Pawn-stream reconnect clears pawn buffers safely.
            runner.process_event('pawn', {'event': 'connection', 'data': {'kind': 'pawn', 'attempt': 1}})

            # Reconnect resets unconfirmed rosters without backfilling checkpoints.
            runner.last_received['players'] = time.time()
            runner.process_event('players', {'event': 'connection', 'data': {'kind': 'players', 'attempt': 1}})
            self.assertIsNone(runner.state.latest)
            self.assertIsNone(runner.v2_tracker.latest_snapshot)

            # Old session stop_event cannot write errors into a newer session.
            old_stop = runner.stop_event
            old_folder = runner.session_folder
            runner._prepare(556, 'live', time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)
            new_folder = runner.session_folder
            self.assertNotEqual(old_folder, new_folder)
            runner._error(RuntimeError('old worker late error'), old_stop)
            self.assertEqual(runner.errors, [])
            self.assertFalse((new_folder / 'errors.json').exists())

            # Dense pilot samples playback sets mode='recorded' cleanly.
            dense_path = tpath / 'dense-pilot.json'
            dense_path.write_text(json.dumps({
                'match_id': 888,
                'time_origin': TIME_ORIGIN_MATCH_RELATIVE,
                'samples': [
                    {'observed_seconds': 540.0, 'players': _synthetic_roster(46000, 50000)},
                    {'observed_seconds': 545.0, 'players': _synthetic_roster(47000, 50000)},
                ],
            }), encoding='utf-8')
            runner.start_recorded(fixture=dense_path, delay=0)
            runner.threads[0].join(timeout=10)
            dense_snap = runner.snapshot()
            self.assertEqual(dense_snap['mode'], 'recorded')
            self.assertTrue(dense_snap['live_prediction']['available'])
            self.assertEqual(dense_snap['live_prediction']['observed_seconds'], 545.0)

    def test_disconnected_controller_stale_suppresses_prediction_and_coaching(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            models_root = tpath / 'live-v2' / 'models'
            _synthetic_bundle_dir(models_root, 'v-cand-1', release_status='evaluated_production_candidate')
            active_path = tpath / 'live-v2' / 'active-model.json'
            active_path.write_text(json.dumps({'version_dir': 'v-cand-1'}), encoding='utf-8')
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(json.dumps(_synthetic_semantics_manifest()), encoding='utf-8')
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')

            runtime = LiveRuntime(
                semantics_path=sem_path,
                active_model_path=active_path,
                models_root=models_root,
                item_catalog_path=cat_path,
            )
            runner = MatchRunner(models=self.models, sessions=tpath / 'sessions', live_runtime=runtime)
            runner._prepare(557, 'live', time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)

            tick = int((600.0 + 100.0) * 64)
            runner.process_event('clock', {'event': 'message', 'data': {
                'tick': tick, 'game_start_time': 100.0, 'total_paused_ticks': 0, 'paused': False, 'game_state': 7,
            }})
            for idx in range(12):
                runner.process_event('pawn', {'event': 'message', 'data': {
                    'tick': tick, 'entity_index': 500 + idx, 'delta_type': 'create',
                    'pawn_life_state': 0, 'pawn_respawn_time': 0.0,
                }})
            for p in _synthetic_roster(46000, 50000):
                slot = p['slot']
                runner.process_event('players', {'event': 'message', 'data': {
                    **p, 'tick': tick, 'delta_type': 'create', 'hero_pawn_handle': 500 + slot,
                    'connected_state': 8 if slot == 0 else 0,
                    'controller_gold_raw': 1200,
                    'controller_upgrades_raw': _encode_u64_le_list([100]),
                }})
            runner.state.commit()
            runner._score()

            snap = runner.snapshot()
            self.assertEqual(len(snap['snapshot']['players']), 12)
            self.assertTrue(snap['snapshot']['players'][0]['controller_stale'])
            self.assertFalse(snap['v2_source_quality']['core_economy_fresh'])
            self.assertEqual(snap['v2_source_quality']['disconnected_controller_count'], 1)
            self.assertFalse(snap['live_prediction']['available'])
            self.assertEqual(snap['live_prediction']['coverage_status'], 'blocked_stale_core')
            self.assertTrue(snap['coaching']['actionable_suppressed'])
            self.assertEqual(snap['coaching']['feed_state'], 'stale_controller')
            self.assertTrue(snap['coaching']['historical_only'])
            self.assertTrue(all(play['suppressed'] for play in snap['coaching']['plays']))

    def test_paused_precomputed_samples_playback_aligns_clocks_and_retains_telemetry_beyond_20m(self):
        """Paused precomputed 'samples' playback keeps core/v2 observed times aligned without loosening merge skew."""
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            models_root = tpath / 'live-v2' / 'models'
            _synthetic_bundle_dir(
                models_root,
                'v-cand-full',
                release_status='evaluated_production_candidate',
                active_groups=('time', 'economy_kda_core', 'death_respawn', 'inventory_unspent'),
            )
            active_path = tpath / 'live-v2' / 'active-model.json'
            active_path.write_text(json.dumps({'version_dir': 'v-cand-full'}), encoding='utf-8')
            sem_path = tpath / 'verified_semantics.json'
            sem_path.write_text(json.dumps(_synthetic_semantics_manifest()), encoding='utf-8')
            cat_path = tpath / 'items.json'
            cat_path.write_text(json.dumps(_synthetic_catalog_items()), encoding='utf-8')

            runtime = LiveRuntime(
                semantics_path=sem_path,
                active_model_path=active_path,
                models_root=models_root,
                item_catalog_path=cat_path,
            )
            runner = MatchRunner(models=self.models, sessions=tpath / 'sessions', live_runtime=runtime)

            def build_sample(obs, paused_s, souls_a, souls_b, *, dead_slot=None):
                raw_tick = int(round((obs + paused_s) * 64.0))
                players = []
                for p in _synthetic_roster(souls_a, souls_b):
                    slot = p['slot']
                    is_dead = dead_slot is not None and slot == dead_slot
                    respawn = 18.5 if is_dead else 0.0
                    item_id = 200 if slot == 0 else 100
                    item_cost = 1600 if slot == 0 else 500
                    tier_key = '2' if slot == 0 else '1'
                    players.append({
                        **p,
                        'alive': not is_dead,
                        'respawn_remaining_s': respawn,
                        'connected_state': 0,
                        'controller_stale': False,
                        'unspent_souls': 1200 + slot * 100,
                        'life': {
                            'availability': 'verified',
                            'alive': not is_dead,
                            'respawn_remaining_s': respawn,
                        },
                        'inventory': {
                            'available': True,
                            'availability': 'verified',
                            'owned_item_ids': [item_id],
                            'owned_item_count': 1,
                            'owned_item_value': item_cost,
                            'tier_counts': {tier_key: 1},
                            'slot_positions_available': False,
                        },
                    })
                return {
                    'match_id': 139652900,
                    'tick': raw_tick,
                    'observed_seconds': obs,
                    'time_origin': TIME_ORIGIN_MATCH_RELATIVE,
                    'paused': False,
                    'feature_coverage': {
                        'core_complete': True,
                        'alive_verified_count': 12,
                        'inventory_verified_count': 12,
                        'unspent_souls_verified_count': 12,
                        'disconnected_controller_count': 0,
                    },
                    'players': players,
                    'features': {'elapsed_seconds': obs},
                }

            fixture_path = tpath / 'paused-pilot.json'
            fixture_path.write_text(json.dumps({
                'match_id': 139652900,
                'time_origin': TIME_ORIGIN_MATCH_RELATIVE,
                'samples': [
                    build_sample(360.0, 0.0, 20000, 22000),
                    build_sample(361.0, 0.0, 20200, 22200),
                    build_sample(540.0, 10.0, 34000, 38000),
                    build_sample(541.0, 10.0, 34200, 38200),
                    build_sample(720.0, 20.0, 45000, 50000),
                    build_sample(721.0, 20.0, 45200, 50200),
                    build_sample(900.0, 30.0, 60000, 64000),
                    build_sample(901.0, 30.0, 60200, 64200),
                    build_sample(1200.0, 40.0, 82000, 88000),
                    build_sample(1201.0, 40.0, 82200, 88200),
                    build_sample(1500.0, 40.484375, 110000, 116000, dead_slot=0),
                ],
            }), encoding='utf-8')

            runner.start_recorded(fixture=fixture_path, delay=0)
            runner.threads[0].join(timeout=15)

            snap = runner.snapshot()
            self.assertEqual(snap['mode'], 'recorded')
            self.assertEqual(snap['snapshot']['observed_seconds'], 1500.0)
            self.assertTrue(snap['live_prediction']['available'])
            self.assertEqual(snap['live_prediction']['observed_seconds'], 1500.0)
            self.assertEqual(snap['live_prediction']['time_band'], '20-30')

            # Original raw v2 sample provenance (raw tick 98591 = 1540.484375s unpaused) and features are preserved.
            v2_latest = runner.v2_tracker.latest_snapshot
            self.assertEqual(v2_latest['tick'], 98591)
            self.assertEqual(v2_latest['observed_seconds'], 1500.0)
            self.assertEqual(v2_latest['features']['elapsed_seconds'], 1500.0)

            # All 12 players retain actual life, current inventory, and unspent souls.
            players = snap['snapshot']['players']
            self.assertEqual(len(players), 12)
            for p in players:
                slot = p['slot']
                self.assertEqual(p['unspent_souls'], 1200 + slot * 100)
                self.assertTrue(p['inventory']['available'])
                self.assertEqual(p['inventory']['owned_item_ids'], [200] if slot == 0 else [100])
                if slot == 0:
                    self.assertIs(p['alive'], False)
                    self.assertAlmostEqual(p['respawn_remaining_s'], 18.5, places=2)
                else:
                    self.assertIs(p['alive'], True)

            self.assertTrue(snap['coaching']['death_telemetry_available'])
            self.assertTrue(snap['coaching']['inventory_telemetry_available'])
            self.assertEqual(len(snap['coaching']['dead_heroes']), 1)
            self.assertAlmostEqual(snap['coaching']['dead_heroes'][0]['respawn_remaining_s'], 18.5, places=2)
            self.assertTrue(snap['coaching']['numbers_window']['available'])
            self.assertEqual((snap['coaching']['numbers_window']['team_alive'], snap['coaching']['numbers_window']['opponent_alive']), (5, 6))

            # Causal checkpoints (9/15/20) and 12m comeback capture at true causal observed time despite pauses.
            self.assertEqual([c['cutoff_seconds'] for c in snap['checkpoints'] if c['prediction']], [540, 900, 1200])
            self.assertEqual(snap['checkpoints'][0]['prediction']['observed_seconds'], 540.0)
            self.assertEqual(snap['checkpoints'][1]['prediction']['observed_seconds'], 900.0)
            self.assertEqual(snap['checkpoints'][2]['prediction']['observed_seconds'], 1200.0)
            self.assertTrue(snap['comeback_12m']['available'])
            self.assertEqual(snap['comeback_12m']['observed_seconds'], 720.0)

            # Merge skew and future-tick causality remain strict (never loosened).
            core_skewed = {
                'match_id': 139652900,
                'tick': 98591,
                'observed_seconds': 1540.484375,
                'players': _synthetic_roster(110000, 116000),
            }
            self.assertNotIn('alive', merge_aligned_v2_telemetry(core_skewed, v2_latest)['players'][0])
            core_aligned = {
                'match_id': 139652900,
                'tick': 98591,
                'observed_seconds': 1500.0,
                'players': _synthetic_roster(110000, 116000),
            }
            future_v2 = {**v2_latest, 'tick': 98655, 'observed_seconds': 1501.0}
            self.assertNotIn('alive', merge_aligned_v2_telemetry(core_aligned, future_v2)['players'][0])


if __name__ == '__main__':
    unittest.main()
