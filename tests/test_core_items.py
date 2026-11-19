"""Tests for Stage C core-item milestones, catalog contract, atomic config, and dead-hero filtering."""
import copy
import json
import tempfile
import threading
import unittest

import requests

from deadlock_live.coaching import build_coaching_advice
from deadlock_live.core_items import (
    ItemCatalog,
    evaluate_player_core_items,
    parse_deadline_mmss,
)
from deadlock_live.research import PROJECT, ResearchModels
from deadlock_live.runner import MatchRunner
from deadlock_live.server import create_server
from deadlock_live.state import feature_row


SAMPLE_ITEMS = [
    {
        'id': 100,
        'name': 'Extra Stamina',
        'type': 'upgrade',
        'cost': 500,
        'item_tier': 1,
        'item_slot_type': 'vitality',
        'shopable': True,
        'component_items': [],
    },
    {
        'id': 200,
        'name': 'Kinetic Dash',
        'type': 'upgrade',
        'cost': 1600,
        'item_tier': 2,
        'item_slot_type': 'vitality',
        'shopable': True,
        'component_items': [100],
    },
    {
        'id': 300,
        'name': 'Mystic Reverb',
        'type': 'upgrade',
        'cost': 6400,
        'item_tier': 4,
        'item_slot_type': 'spirit',
        'shopable': True,
        'component_items': [],
    },
    {
        'id': 400,
        'name': 'Unpriced Shop Upgrade',
        'type': 'upgrade',
        'cost': None,
        'item_tier': 2,
        'item_slot_type': 'weapon',
        'shopable': True,
    },
    # Non-shop / ability / disabled entries must be filtered out.
    {
        'id': 901,
        'name': 'Hero Ultimate',
        'type': 'ability',
        'cost': 0,
    },
    {
        'id': 902,
        'name': 'Disabled Upgrade',
        'type': 'upgrade',
        'cost': 1600,
        'disabled': True,
    },
    {
        'id': 903,
        'name': 'Internal Non-Shop Upgrade',
        'type': 'upgrade',
        'cost': 1600,
        'shopable': False,
    },
]

HEROES = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot',
          'Golf', 'Hotel', 'India', 'Juliet', 'Kilo', 'Lima']
HERO_CATALOG = {str(i + 1): name for i, name in enumerate(HEROES)}


def make_roster(souls_a=46000, souls_b=50000, overrides=None):
    overrides = overrides or {}
    players = []
    for team, souls, base in ((2, souls_a, 0), (3, souls_b, 6)):
        share, rem = divmod(souls, 6)
        for idx in range(6):
            slot = base + idx
            row = {
                'slot': slot,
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


class ItemCatalogTests(unittest.TestCase):
    def test_missing_and_invalid_catalogs_are_explicitly_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            missing_path = f'{directory}/missing-items.json'
            catalog = ItemCatalog(missing_path)
            payload = catalog.payload()
            self.assertFalse(payload['available'])
            self.assertEqual(payload['status'], 'unavailable')
            self.assertEqual(payload['items'], [])
            self.assertTrue(payload['reason'])

            bad_path = f'{directory}/bad-items.json'
            with open(bad_path, 'w', encoding='utf-8') as handle:
                handle.write('{not valid json')
            bad_catalog = ItemCatalog(bad_path)
            self.assertFalse(bad_catalog.available)
            self.assertEqual(bad_catalog.payload()['items'], [])

    def test_catalog_filters_to_verified_shop_upgrades_and_reloads_on_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f'{directory}/items.json'
            catalog = ItemCatalog(path)
            self.assertFalse(catalog.available)

            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(SAMPLE_ITEMS, handle)

            payload = catalog.payload()
            self.assertTrue(payload['available'])
            self.assertEqual(payload['status'], 'available')
            ids = {item['id'] for item in payload['items']}
            self.assertEqual(ids, {100, 200, 300, 400})
            self.assertNotIn(901, ids)
            self.assertNotIn(902, ids)
            self.assertNotIn(903, ids)
            self.assertEqual(catalog.get_item(200)['component_items'], [100])

    def test_deadline_mmss_parser(self):
        self.assertIsNone(parse_deadline_mmss(''))
        self.assertIsNone(parse_deadline_mmss('   '))
        self.assertIsNone(parse_deadline_mmss(None))
        self.assertEqual(parse_deadline_mmss('11:30'), 690)
        self.assertEqual(parse_deadline_mmss('0:45'), 45)
        for bad in ('11:65', '-1:00', 'abc', '11', 120):
            with self.assertRaises(ValueError):
                parse_deadline_mmss(bad)


class PureCoreItemEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.catalog_path = f'{self.tempdir.name}/items.json'
        with open(self.catalog_path, 'w', encoding='utf-8') as handle:
            json.dump(SAMPLE_ITEMS, handle)
        self.catalog = ItemCatalog(self.catalog_path)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_owned_blank_deadline_and_late_states(self):
        player = {
            'slot': 0, 'team': 2, 'hero_id': 1, 'souls': 9000, 'kills': 1, 'deaths': 0, 'assists': 1,
            'inventory': {'available': True, 'owned_item_ids': [100]},
            'unspent_souls': 1200,
        }
        targets = [
            {'item_id': 100, 'deadline_s': 400},   # owned -> complete even after deadline
            {'item_id': 200, 'deadline_s': None},  # missing + blank deadline -> incomplete, never late
            {'item_id': 300, 'deadline_s': 700},   # missing + deadline passed -> late
        ]
        ev = evaluate_player_core_items(player, targets, observed_seconds=800, freshness={'stale': False}, catalog=self.catalog)
        self.assertEqual(ev['inventory_status'], 'available')
        self.assertEqual(ev['owned_count'], 1)
        self.assertEqual(ev['incomplete_count'], 1)
        self.assertEqual(ev['late_count'], 1)
        self.assertEqual(ev['missing_count'], 2)
        self.assertEqual(ev['unavailable_count'], 0)

        by_id = {it['item_id']: it for it in ev['items']}
        self.assertEqual(by_id[100]['status'], 'complete')
        self.assertEqual(by_id[200]['status'], 'incomplete')
        self.assertEqual(by_id[300]['status'], 'late')

    def test_unknown_inventory_is_unavailable_even_after_deadline(self):
        targets = [{'item_id': 200, 'deadline_s': 300}]
        for player in (
            {'slot': 0},
            {'slot': 0, 'inventory': None},
            {'slot': 0, 'inventory': {'available': False, 'owned_item_ids': None}},
            {'slot': 0, 'inventory': {'available': True, 'owned_item_ids': None}},
        ):
            ev = evaluate_player_core_items(player, targets, observed_seconds=900, catalog=self.catalog)
            self.assertEqual(ev['inventory_status'], 'unavailable')
            self.assertEqual(ev['owned_count'], 0)
            self.assertEqual(ev['missing_count'], 0)
            self.assertEqual(ev['late_count'], 0)
            self.assertEqual(ev['unavailable_count'], 1)
            self.assertEqual(ev['items'][0]['status'], 'unavailable')

    def test_item_sale_reverts_owned_status_to_incomplete_or_late(self):
        targets = [{'item_id': 200, 'deadline_s': 650}]
        bought = {'inventory': {'available': True, 'owned_item_ids': [200]}, 'unspent_souls': 100}
        sold_before_deadline = {'inventory': {'available': True, 'owned_item_ids': []}, 'unspent_souls': 900}
        sold_after_deadline = {'inventory': {'available': True, 'owned_item_ids': []}, 'unspent_souls': 900}

        self.assertEqual(
            evaluate_player_core_items(bought, targets, 600, catalog=self.catalog)['items'][0]['status'],
            'complete',
        )
        self.assertEqual(
            evaluate_player_core_items(sold_before_deadline, targets, 620, catalog=self.catalog)['items'][0]['status'],
            'incomplete',
        )
        self.assertEqual(
            evaluate_player_core_items(sold_after_deadline, targets, 700, catalog=self.catalog)['items'][0]['status'],
            'late',
        )

    def test_components_and_upgrades_require_exact_target_id(self):
        # Owning component 100 does NOT satisfy upgrade target 200.
        with_component = {'inventory': {'available': True, 'owned_item_ids': [100]}}
        ev_upgrade = evaluate_player_core_items(
            with_component, [{'item_id': 200, 'deadline_s': None}], 600, catalog=self.catalog
        )
        self.assertEqual(ev_upgrade['items'][0]['status'], 'incomplete')

        # Owning upgrade 200 does NOT guess-satisfy component target 100 unless exact ID is present.
        with_upgrade = {'inventory': {'available': True, 'owned_item_ids': [200]}}
        ev_component = evaluate_player_core_items(
            with_upgrade, [{'item_id': 100, 'deadline_s': None}], 600, catalog=self.catalog
        )
        self.assertEqual(ev_component['items'][0]['status'], 'incomplete')

    def test_saving_is_distinct_from_ownership_and_unverified_cash_is_unknown(self):
        # Enough unspent souls to buy Kinetic Dash (1600), but NOT owned -> incomplete, ready_to_buy=True.
        rich_unbought = {
            'inventory': {'available': True, 'owned_item_ids': []},
            'unspent_souls': 2000,
        }
        ev_ready = evaluate_player_core_items(
            rich_unbought, [{'item_id': 200, 'deadline_s': None}], 500, catalog=self.catalog
        )
        item = ev_ready['items'][0]
        self.assertEqual(item['status'], 'incomplete')
        self.assertEqual(item['saving_status'], 'ready')
        self.assertTrue(item['ready_to_buy'])
        self.assertEqual(item['souls_needed'], 0)
        self.assertIn('not ownership', item['saving_note'].lower())

        # Unverified cash or unknown catalog price -> saving_status='unknown'.
        unverified_cash = {'inventory': {'available': True, 'owned_item_ids': []}, 'unspent_souls': None}
        ev_unknown_cash = evaluate_player_core_items(
            unverified_cash, [{'item_id': 200, 'deadline_s': None}], 500, catalog=self.catalog
        )
        self.assertEqual(ev_unknown_cash['items'][0]['saving_status'], 'unknown')
        self.assertIsNone(ev_unknown_cash['items'][0]['ready_to_buy'])

        unknown_price_item = {'inventory': {'available': True, 'owned_item_ids': []}, 'unspent_souls': 5000}
        ev_unknown_price = evaluate_player_core_items(
            unknown_price_item, [{'item_id': 400, 'deadline_s': None}], 500, catalog=self.catalog
        )
        self.assertEqual(ev_unknown_price['items'][0]['saving_status'], 'unknown')
        self.assertIsNone(ev_unknown_price['items'][0]['souls_needed'])

    def test_stale_freshness_marks_evaluation_stale(self):
        player = {'inventory': {'available': True, 'owned_item_ids': [200]}, 'unspent_souls': 500}
        ev = evaluate_player_core_items(
            player, [{'item_id': 200, 'deadline_s': 600}], 700, freshness={'stale': True}, catalog=self.catalog
        )
        self.assertTrue(ev['stale'])
        self.assertTrue(ev['items'][0]['stale'])

    def test_manual_targets_never_enter_ml_feature_row(self):
        snap = {'match_id': 1, 'observed_seconds': 540.0, 'players': make_roster()}
        row = feature_row(snap)
        for key in row:
            self.assertNotIn('item', key.lower())
            self.assertNotIn('role', key.lower())
            self.assertNotIn('milestone', key.lower())


class DeadPlayerCoachingTests(unittest.TestCase):
    def test_dead_players_never_assigned_active_tasks_and_listed_separately(self):
        players = make_roster(
            45000, 50000,
            overrides={
                0: {'alive': False, 'respawn_remaining_s': 28.0},
                1: {'alive': True},
                2: {'alive': False, 'respawn_remaining_s': 14.0},
            },
        )
        snap = {'match_id': 1, 'observed_seconds': 720.0, 'players': players}
        roles = {0: ['m1_carry', 'initiator'], 1: ['support', 'frontline'], 2: ['split_pusher']}
        advice = build_coaching_advice(snap, focus_side='team_a', role_overrides=roles, catalog=HERO_CATALOG)

        self.assertTrue(advice['death_telemetry_available'])
        dead_heroes = advice['dead_heroes']
        self.assertEqual([d['hero'] for d in dead_heroes], ['Alpha', 'Charlie'])
        self.assertEqual(dead_heroes[0]['respawn_remaining_s'], 28.0)

        plays = {p['id']: p for p in advice['plays']}
        # Alpha (dead m1_carry) and Charlie (dead split_pusher) must NOT be in active assigned_by_role or actions.
        for play in plays.values():
            assigned_flat = [name for names in play['assigned_by_role'].values() for name in names]
            self.assertNotIn('Alpha', assigned_flat)
            self.assertNotIn('Charlie', assigned_flat)
            self.assertNotIn('Alpha', play['action'])
            self.assertNotIn('Charlie', play['action'])

        # Alive Bravo (frontline / support) IS still assigned.
        self.assertIn('Bravo', plays['fight_with_advantage']['assigned_by_role'].get('frontline', []))
        self.assertEqual([d['hero'] for d in plays['recover_economy']['dead_heroes']], ['Alpha'])
        self.assertEqual([d['hero'] for d in plays['trade_map_pressure']['dead_heroes']], ['Charlie'])

        # Numeric triggers preserved: economy deficit >= 2500 still recommends recover_economy.
        self.assertTrue(plays['recover_economy']['recommended'])

    def test_missing_alive_and_inventory_stay_explicitly_unknown_and_unavailable(self):
        snap = {'match_id': 1, 'observed_seconds': 720.0, 'players': make_roster(46000, 50000)}
        advice = build_coaching_advice(snap, focus_side='team_a', catalog=HERO_CATALOG)
        self.assertFalse(advice['death_telemetry_available'])
        self.assertFalse(advice['inventory_telemetry_available'])
        self.assertEqual(advice['dead_heroes'], [])
        for member in advice['roster_roles']:
            self.assertIsNone(member['alive'])
            self.assertEqual(member['alive_status'], 'unknown')
            self.assertEqual(member['core_items']['inventory_status'], 'unavailable')
            self.assertFalse(member['inventory']['available'])
            self.assertEqual(member['inventory']['availability'], 'unavailable')
            self.assertIsNone(member['inventory']['owned_item_count'])
            self.assertIsNone(member['inventory']['owned_item_value'])
            self.assertIsNone(member['inventory']['tier_counts'])


class InventoryVisibilityTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.catalog_path = f'{self.tempdir.name}/items.json'
        with open(self.catalog_path, 'w', encoding='utf-8') as handle:
            json.dump(SAMPLE_ITEMS, handle)
        self.catalog = ItemCatalog(self.catalog_path)

    def tearDown(self):
        self.tempdir.cleanup()

    def test_verified_empty_unknown_and_unverified_inventory_forwarded_without_milestones(self):
        players = make_roster(
            46000,
            50000,
            overrides={
                0: {
                    'inventory': {
                        'available': True,
                        'availability': 'verified',
                        'owned_item_ids': [100, 200],
                        'owned_item_count': 2,
                        'owned_item_value': 2100,
                        'tier_counts': {1: 1, 2: 1},
                        'unknown_item_ids': [],
                        'slot_positions_available': False,
                    },
                    'unspent_souls': 1450,
                },
                1: {
                    'inventory': {
                        'available': True,
                        'availability': 'verified',
                        'owned_item_ids': [],
                        'owned_item_count': 0,
                        'owned_item_value': 0,
                        'tier_counts': {},
                        'unknown_item_ids': [],
                        'slot_positions_available': False,
                    },
                    'unspent_souls': 0,
                },
                2: {
                    'inventory': {
                        'available': True,
                        'availability': 'verified',
                        'owned_item_ids': [100, 999999],
                    },
                    'unspent_souls': 800,
                },
                3: {
                    'inventory': {
                        'available': False,
                        'availability': 'raw_unverified',
                        'owned_item_ids': None,
                    },
                    'unspent_souls': 500,
                    'unspent_souls_availability': 'raw_unverified',
                },
                4: {
                    'inventory': {
                        'available': False,
                        'availability': 'stale_disconnected',
                        'owned_item_ids': None,
                    },
                    'controller_stale': True,
                    'unspent_souls': 999,
                },
                5: {
                    'inventory': None,
                },
            },
        )
        snap = {'match_id': 1, 'observed_seconds': 720.0, 'players': players}
        advice = build_coaching_advice(
            snap,
            focus_side='team_a',
            mode='live',
            status='live',
            catalog=HERO_CATALOG,
            item_catalog=self.catalog,
        )
        self.assertTrue(advice['inventory_telemetry_available'])
        by_slot = {m['slot']: m['inventory'] for m in advice['roster_roles']}

        # Slot 0: full verified inventory without any configured milestones.
        inv0 = by_slot[0]
        self.assertTrue(inv0['available'])
        self.assertEqual(inv0['availability'], 'verified')
        self.assertEqual(inv0['owned_item_ids'], [100, 200])
        self.assertEqual(inv0['owned_item_count'], 2)
        self.assertEqual(inv0['owned_item_value'], 2100)
        self.assertEqual(inv0['tier_counts'], {1: 1, 2: 1})
        self.assertFalse(inv0['slot_positions_available'])
        self.assertEqual(inv0['unspent_souls'], 1450)
        self.assertTrue(inv0['unspent_known'])
        # Slot 4 disconnects, so the complete feed is suppressed: even verified
        # ownership on other heroes is labeled last-observed rather than current.
        self.assertTrue(advice['actionable_suppressed'])
        self.assertTrue(inv0['stale'])
        self.assertTrue(inv0['historical_only'])

        # Slot 1: verified empty inventory legitimately exposes zeros.
        inv1 = by_slot[1]
        self.assertTrue(inv1['available'])
        self.assertEqual(inv1['availability'], 'verified')
        self.assertEqual(inv1['owned_item_ids'], [])
        self.assertEqual(inv1['owned_item_count'], 0)
        self.assertEqual(inv1['owned_item_value'], 0)
        self.assertEqual(inv1['tier_counts'], {})
        self.assertEqual(inv1['unspent_souls'], 0)
        self.assertTrue(inv1['unspent_known'])

        # Slot 2: unknown catalog ID stays unfabricated (count=2, unknown_item_ids=[999999], value/tiers None).
        inv2 = by_slot[2]
        self.assertTrue(inv2['available'])
        self.assertEqual(inv2['owned_item_ids'], [100, 999999])
        self.assertEqual(inv2['owned_item_count'], 2)
        self.assertEqual(inv2['unknown_item_ids'], [999999])
        self.assertIsNone(inv2['owned_item_value'])
        self.assertIsNone(inv2['tier_counts'])
        self.assertEqual(inv2['unspent_souls'], 800)

        # Slot 3: raw_unverified stays unavailable, never zero or empty; unverified unspent also withheld.
        inv3 = by_slot[3]
        self.assertFalse(inv3['available'])
        self.assertEqual(inv3['availability'], 'raw_unverified')
        self.assertIsNone(inv3['owned_item_ids'])
        self.assertIsNone(inv3['owned_item_count'])
        self.assertIsNone(inv3['owned_item_value'])
        self.assertIsNone(inv3['tier_counts'])
        self.assertIsNone(inv3['unspent_souls'])
        self.assertFalse(inv3['unspent_known'])

        # Slot 4: stale_disconnected stays unavailable even if raw unspent_souls was present.
        inv4 = by_slot[4]
        self.assertFalse(inv4['available'])
        self.assertEqual(inv4['availability'], 'stale_disconnected')
        self.assertIsNone(inv4['owned_item_ids'])
        self.assertIsNone(inv4['owned_item_count'])
        self.assertIsNone(inv4['unspent_souls'])
        self.assertFalse(inv4['unspent_known'])
        self.assertTrue(inv4['stale'])

        # Slot 5: missing inventory is unavailable, never zero.
        inv5 = by_slot[5]
        self.assertFalse(inv5['available'])
        self.assertEqual(inv5['availability'], 'unavailable')
        self.assertIsNone(inv5['owned_item_count'])
        self.assertIsNone(inv5['owned_item_value'])
        self.assertIsNone(inv5['tier_counts'])

    def test_stale_global_telemetry_marks_forwarded_inventory_historical(self):
        players = make_roster(
            46000,
            50000,
            overrides={
                0: {
                    'inventory': {
                        'available': True,
                        'availability': 'verified',
                        'owned_item_ids': [100],
                    },
                    'unspent_souls': 600,
                },
            },
        )
        snap = {'match_id': 1, 'observed_seconds': 720.0, 'players': players}
        advice = build_coaching_advice(
            snap,
            focus_side='team_a',
            mode='live',
            status='stale',
            stale=True,
            catalog=HERO_CATALOG,
            item_catalog=self.catalog,
        )
        inv0 = next(m['inventory'] for m in advice['roster_roles'] if m['slot'] == 0)
        self.assertTrue(inv0['available'])
        self.assertTrue(inv0['stale'])
        self.assertTrue(inv0['historical_only'])
        self.assertEqual(inv0['owned_item_count'], 1)
        self.assertEqual(inv0['owned_item_value'], 500)
        self.assertEqual(inv0['tier_counts'], {1: 1})

    def test_frontend_inventory_visibility_hooks_and_styles_exist(self):
        js = (PROJECT / 'web' / 'app.js').read_text(encoding='utf-8')
        css = (PROJECT / 'web' / 'style.css').read_text(encoding='utf-8')
        for token in (
            'resolveInventorySummary',
            'syncInventoryUI',
            'formatTierCounts',
            'refreshAllInventoryDisplays',
            'inventory-details',
            'Unknown item #',
            'Historical · last observed (not current)',
            'numbered positions unavailable',
            'Verified empty inventory (0 items owned)',
        ):
            self.assertIn(token, js, token)
        for token in (
            '.inventory-section',
            '.inventory-metrics',
            '.inventory-pill',
            '.inventory-details',
            '.inventory-item-list',
            '.inventory-item-chip',
        ):
            self.assertIn(token, css, token)


class RunnerAndServerCoreItemsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = ResearchModels()

    def _recorded_runner(self, directory, catalog_path):
        runner = MatchRunner(
            models=self.models,
            sessions=directory,
            item_catalog=ItemCatalog(catalog_path),
        )
        runner.start_recorded(delay=0)
        runner.threads[0].join(timeout=15)
        self.assertFalse(runner.threads[0].is_alive())
        return runner

    def test_recorded_match_without_catalog_exposes_unavailable_and_rejects_fabricated_items(self):
        with tempfile.TemporaryDirectory() as directory:
            missing_catalog = f'{directory}/missing-items.json'
            runner = self._recorded_runner(directory, missing_catalog)
            server = create_server(0, runner)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                cat_resp = requests.get(base + '/api/item-catalog', timeout=5).json()
                self.assertFalse(cat_resp['available'])
                self.assertEqual(cat_resp['items'], [])

                state = requests.get(base + '/api/state', timeout=5).json()
                self.assertFalse(state['coaching']['item_catalog']['available'])
                self.assertFalse(state['coaching']['inventory_telemetry_available'])
                self.assertFalse(state['coaching']['death_telemetry_available'])

                slot = state['coaching']['roster_roles'][0]['slot']
                reject = requests.post(
                    base + '/api/coaching',
                    json={'core_items': {str(slot): [{'item_id': 200, 'deadline_s': 600}]}},
                    timeout=5,
                )
                self.assertEqual(reject.status_code, 400)
            finally:
                runner.stop()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_atomic_validation_identity_scoping_conflicts_and_clearing(self):
        with tempfile.TemporaryDirectory() as directory:
            catalog_path = f'{directory}/items.json'
            with open(catalog_path, 'w', encoding='utf-8') as handle:
                json.dump(SAMPLE_ITEMS, handle)

            runner = MatchRunner(models=self.models, sessions=directory, item_catalog=ItemCatalog(catalog_path))
            runner._prepare(777, 'live')
            players = make_roster(46000, 50000)
            runner.process_event('clock', {'event': 'message', 'data': {'tick': 0, 'game_start_time': 0,
                                                                        'total_paused_ticks': 0, 'paused': False}})
            for p in players:
                runner.process_event('players', {'event': 'message', 'data': {
                    'tick': 600 * 64, 'entity_index': p['slot'] + 1, 'delta_type': 'update',
                    'lobby_slot': p['slot'], **p,
                }})
            runner.state.commit()
            runner._score()

            server = create_server(0, runner)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_address[1]}'
            try:
                cat_resp = requests.get(base + '/api/item-catalog', timeout=5).json()
                self.assertTrue(cat_resp['available'])
                self.assertEqual({i['id'] for i in cat_resp['items']}, {100, 200, 300, 400})

                rev0 = requests.get(base + '/api/state', timeout=5).json()['role_revision']

                # Atomic validation: valid role + invalid unknown item_id -> 400 and NO half-role save!
                bad_combo = requests.post(
                    base + '/api/coaching',
                    json={
                        'roles': {'0': ['m1_carry']},
                        'core_items': {'0': [{'item_id': 999999, 'deadline_s': 600}]},
                        'match_id': 777,
                        'mode': 'live',
                        'hero_ids': {'0': 1},
                        'expected_revision': rev0,
                    },
                    timeout=5,
                )
                self.assertEqual(bad_combo.status_code, 400)
                after_fail = requests.get(base + '/api/state', timeout=5).json()
                self.assertEqual(after_fail['role_revision'], rev0)
                slot0 = next(m for m in after_fail['coaching']['roster_roles'] if m['slot'] == 0)
                self.assertEqual(slot0['roles'], [])
                self.assertEqual(slot0['core_items']['items'], [])

                # Invalid deadline / overlarge list (>12) -> 400.
                for invalid_targets in (
                    [{'item_id': 200, 'deadline_s': -10}],
                    [{'item_id': 200, 'deadline_s': 'not-a-number'}],
                    [{'item_id': 200, 'deadline_s': None}] * 2,  # duplicate item_id
                    [{'item_id': 200}] * 13,  # overlarge
                ):
                    r = requests.post(base + '/api/coaching', json={'core_items': {'0': invalid_targets}}, timeout=5)
                    self.assertEqual(r.status_code, 400)

                # Valid role + core_items save.
                ok_save = requests.post(
                    base + '/api/coaching',
                    json={
                        'roles': {'0': ['m1_carry']},
                        'core_items': {'0': [{'item_id': 200, 'deadline_s': 720}, {'item_id': 300, 'deadline_s': None}]},
                        'match_id': 777,
                        'mode': 'live',
                        'hero_ids': {'0': 1},
                        'expected_revision': rev0,
                    },
                    timeout=5,
                )
                self.assertEqual(ok_save.status_code, 200)
                body = ok_save.json()
                rev1 = body['role_revision']
                self.assertGreater(rev1, rev0)

                # Stale revision -> 409 Conflict.
                stale_rev = requests.post(
                    base + '/api/coaching',
                    json={'core_items': {'0': []}, 'expected_revision': rev0},
                    timeout=5,
                )
                self.assertEqual(stale_rev.status_code, 409)

                # Stale hero_id -> 409 Conflict.
                stale_hero = requests.post(
                    base + '/api/coaching',
                    json={'core_items': {'0': []}, 'match_id': 777, 'mode': 'live', 'hero_ids': {'0': 999}},
                    timeout=5,
                )
                self.assertEqual(stale_hero.status_code, 409)

                # Same-match reconnect preserves roles & core_items; replacement hero drops slot 0 only.
                runner.process_event('players', {'event': 'connection', 'data': {'kind': 'players', 'attempt': 1}})
                for p in players:
                    runner.process_event('players', {'event': 'message', 'data': {
                        'tick': 610 * 64, 'entity_index': p['slot'] + 1, 'delta_type': 'update',
                        'lobby_slot': p['slot'], **p,
                    }})
                runner.state.commit()
                slot0_reconn = next(m for m in runner.snapshot()['coaching']['roster_roles'] if m['slot'] == 0)
                self.assertEqual(slot0_reconn['roles'], ['m1_carry'])
                self.assertEqual([i['item_id'] for i in slot0_reconn['core_items']['items']], [200, 300])

                # Replacement hero on slot 0 wipes slot 0's core_items & roles.
                altered = copy.deepcopy(players)
                altered[0]['hero_id'] = 88
                for p in altered:
                    runner.process_event('players', {'event': 'message', 'data': {
                        'tick': 620 * 64, 'entity_index': p['slot'] + 1, 'delta_type': 'update',
                        'lobby_slot': p['slot'], **p,
                    }})
                runner.state.commit()
                slot0_replaced = next(m for m in runner.snapshot()['coaching']['roster_roles'] if m['slot'] == 0)
                self.assertEqual(slot0_replaced['roles'], [])
                self.assertEqual(slot0_replaced['core_items']['items'], [])

                # Re-add on slot 0 (hero 88) then clear cleanly.
                set_88 = requests.post(
                    base + '/api/coaching',
                    json={'core_items': {'0': [{'item_id': 100, 'deadline_s': 480}]}, 'hero_ids': {'0': 88}},
                    timeout=5,
                )
                self.assertEqual(set_88.status_code, 200)
                cleared = requests.post(
                    base + '/api/coaching',
                    json={'core_items': {'0': []}, 'hero_ids': {'0': 88}},
                    timeout=5,
                )
                self.assertEqual(cleared.status_code, 200)
                slot0_cleared = next(m for m in cleared.json()['coaching']['roster_roles'] if m['slot'] == 0)
                self.assertEqual(slot0_cleared['core_items']['items'], [])
            finally:
                runner.stop()
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)


if __name__ == '__main__':
    unittest.main()
