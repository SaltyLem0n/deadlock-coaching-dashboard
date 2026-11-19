"""Focused regressions for live-v2 UI stage B: team identities, 14 coaching roles, role chooser structure.

Nothing here retrains or rewrites a frozen model/manifest. Numerical score semantics are asserted
explicitly: the score always belongs to team_a and the complement belongs to team_b.
"""
import copy
import json
import re
import tempfile
import threading
import unittest

import requests

from deadlock_live import teams
from deadlock_live.coaching import (
    PLAY_ROLE_IDS,
    ROLE_LABELS,
    ROLE_TAGS,
    build_coaching_advice,
    role_catalog,
    sanitize_role_assignments,
)
from deadlock_live.research import PROJECT, ResearchModels
from deadlock_live.runner import MatchRunner
from deadlock_live.server import create_server
from deadlock_live.state import feature_row

WEB = PROJECT / 'web'

PLAN_ROLES = (
    ('m1_carry', 'M1 Carry'),
    ('spirit_damage', 'Spirit Damage'),
    ('initiator', 'Initiator'),
    ('support', 'Support'),
    ('split_pusher', 'Split Pusher'),
    ('frontline', 'Frontline'),
    ('healer', 'Healer'),
    ('peel', 'Peel'),
    ('crowd_control', 'Crowd Control'),
    ('assassin_flanker', 'Assassin/Flanker'),
    ('poke', 'Poke'),
    ('wave_clear', 'Wave Clear'),
    ('objective_damage', 'Objective Damage'),
    ('roamer', 'Roamer'),
)

HEROES = ['Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot',
          'Golf', 'Hotel', 'India', 'Juliet', 'Kilo', 'Lima']
CATALOG = {str(i + 1): name for i, name in enumerate(HEROES)}


def make_roster(souls_a, souls_b, kills_a=0, kills_b=0, assists_a=0, assists_b=0):
    """Valid 12-player roster; slots 0-5 are team 2 (team_a), 6-11 team 3 (team_b)."""
    players = []
    for team, souls, kills, assists, base in ((2, souls_a, kills_a, assists_a, 0), (3, souls_b, kills_b, assists_b, 6)):
        share, rem = divmod(souls, 6)
        for idx in range(6):
            slot = base + idx
            players.append({
                'slot': slot, 'team': team, 'hero_id': slot + 1,
                'souls': share + (rem if idx == 0 else 0),
                'kills': kills if idx == 0 else 0, 'deaths': 0,
                'assists': assists if idx == 0 else 0,
            })
    return players


def snapshot(souls_a=46000, souls_b=50000, **kwargs):
    return {'match_id': 1, 'observed_seconds': 720.0, 'players': make_roster(souls_a, souls_b, **kwargs)}


def advice_for(roles, **kwargs):
    kwargs.setdefault('focus_side', 'team_a')
    kwargs.setdefault('mode', 'live')
    kwargs.setdefault('status', 'live')
    return build_coaching_advice(kwargs.pop('snap', snapshot()), role_overrides=roles, catalog=CATALOG, **kwargs)


def plays_by_id(advice):
    return {play['id']: play for play in advice['plays']}


class TeamIdentityTests(unittest.TestCase):
    def test_canonical_names_and_numeric_ids_are_unchanged(self):
        self.assertEqual(teams.TEAM_NAMES, {'team_a': 'Hidden King', 'team_b': 'The Archmother'})
        self.assertEqual(teams.side_for_team_number(2), 'team_a')
        self.assertEqual(teams.side_for_team_number(3), 'team_b')
        self.assertEqual(teams.team_number_for_side('team_a'), 2)
        self.assertEqual(teams.team_number_for_side('team_b'), 3)
        self.assertEqual(teams.opponent_side('team_a'), 'team_b')
        self.assertEqual(teams.opponent_side('team_b'), 'team_a')
        with self.assertRaises(KeyError):
            teams.opponent_side('team_c')
        display = teams.team_display_map()
        self.assertEqual(display['team_a']['name'], 'Hidden King')
        self.assertEqual(display['team_a']['live_team'], 2)
        self.assertEqual(display['team_a']['metadata_team'], 'Team0')
        self.assertEqual(display['team_b']['name'], 'The Archmother')
        self.assertEqual(display['team_b']['live_team'], 3)
        self.assertEqual(display['team_b']['metadata_team'], 'Team1')
        self.assertIn('Amber Hand', display['team_a']['legacy_names'])
        self.assertIn('Sapphire Flame', display['team_b']['legacy_names'])

    def test_aliases_resolve_without_swapping_sides(self):
        for label in ('Hidden King', 'hidden king', ' HIDDEN  KING ', 'Amber Hand', 'team_a', 'live2',
                      'live team 2', 'metadataTeam0'):
            self.assertEqual(teams.side_for_label(label), 'team_a', label)
        for label in ('The Archmother', 'the archmother', 'Sapphire Flame', 'team_b', 'live3',
                      'live team 3', 'metadataTeam1'):
            self.assertEqual(teams.side_for_label(label), 'team_b', label)
        for label in (None, True, '', 'Unknown Team', 'team_c', 5):
            self.assertIsNone(teams.side_for_label(label), repr(label))
        self.assertEqual(teams.display_label('Amber Hand'), 'Hidden King')
        self.assertEqual(teams.display_label('Sapphire Flame'), 'The Archmother')
        self.assertEqual(teams.display_label('Somebody Else'), 'Somebody Else')

    def test_both_side_predictions_at_045_and_050_thresholds(self):
        for threshold, below, at, above in ((0.45, 0.4499, 0.45, 0.4501), (0.50, 0.4999, 0.50, 0.5001)):
            self.assertEqual(teams.predicted_side_for_score(below, threshold), 'team_b')
            self.assertEqual(teams.predicted_side_for_score(at, threshold), 'team_a')
            self.assertEqual(teams.predicted_side_for_score(above, threshold), 'team_a')
        self.assertEqual(teams.predicted_side_for_score(0.0, 0.5), 'team_b')
        self.assertEqual(teams.predicted_side_for_score(1.0, 0.45), 'team_a')

    def test_soul_lead_side_uses_leader_then_training_majority(self):
        self.assertEqual(teams.soul_lead_side(500, majority_team_a=0), 'team_a')
        self.assertEqual(teams.soul_lead_side(-500, majority_team_a=1), 'team_b')
        self.assertEqual(teams.soul_lead_side(0, majority_team_a=1), 'team_a')
        self.assertEqual(teams.soul_lead_side(0, majority_team_a=0), 'team_b')

    def test_legacy_prediction_is_relabelled_for_display_without_mutation(self):
        legacy = {'cutoff_seconds': 540, 'model': 'Random Forest', 'threshold': 0.45,
                  'score_team_a': 0.31, 'score_team_b': 0.69,
                  'predicted_winner': 'Sapphire Flame', 'soul_lead_winner': 'Amber Hand'}
        before = copy.deepcopy(legacy)
        shown = teams.localize_prediction(legacy)
        self.assertEqual(legacy, before)  # saved/frozen evidence is untouched
        self.assertEqual(shown['predicted_winner'], 'The Archmother')
        self.assertEqual(shown['predicted_side'], 'team_b')
        self.assertEqual(shown['soul_lead_winner'], 'Hidden King')
        self.assertEqual(shown['soul_lead_side'], 'team_a')
        # Score semantics: team_a keeps its score; team_b gets the complement.
        self.assertEqual(shown['score_team_a'], 0.31)
        self.assertEqual(shown['score_team_b'], 0.69)
        self.assertEqual(shown['score_by_side'], {'team_a': 0.31, 'team_b': 1 - 0.31})

        amber = {'threshold': 0.5, 'score_team_a': 0.8, 'predicted_winner': 'Amber Hand'}
        self.assertEqual(teams.localize_prediction(amber)['predicted_side'], 'team_a')
        score_only = {'threshold': 0.45, 'score_team_a': 0.45}
        self.assertEqual(teams.localize_prediction(score_only)['predicted_side'], 'team_a')
        self.assertEqual(teams.localize_prediction(score_only)['predicted_winner'], 'Hidden King')
        self.assertIsNone(teams.localize_prediction(None))

    def test_current_prediction_is_idempotent(self):
        current = {'threshold': 0.5, 'score_team_a': 0.2, 'predicted_winner': 'The Archmother',
                   'predicted_side': 'team_b', 'soul_lead_winner': 'Hidden King', 'soul_lead_side': 'team_a'}
        once = teams.localize_prediction(current)
        self.assertEqual(teams.localize_prediction(once), once)
        self.assertEqual(once['predicted_side'], 'team_b')

    def test_comeback_result_uses_current_names_and_keeps_sides(self):
        legacy = {'status': 'available', 'trailing_team': 'Amber Hand', 'leading_team': 'Sapphire Flame',
                  'trailing_side': 'team_a', 'leading_side': 'team_b', 'comeback_probability': 0.4}
        shown = teams.localize_comeback(legacy)
        self.assertEqual((shown['trailing_team'], shown['leading_team']), ('Hidden King', 'The Archmother'))
        self.assertEqual((shown['trailing_side'], shown['leading_side']), ('team_a', 'team_b'))
        self.assertEqual(shown['comeback_probability'], 0.4)
        self.assertEqual(legacy['trailing_team'], 'Amber Hand')
        unavailable = {'status': 'unavailable', 'trailing_team': None, 'trailing_side': None}
        self.assertIsNone(teams.localize_comeback(unavailable)['trailing_team'])


class ResearchPredictionSideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = ResearchModels()
        cls.fixture = json.loads((PROJECT / 'examples/research-match.json').read_bytes())

    def _predict(self, cutoff, team_a_score, features=None):
        import numpy as np
        model = self.models.models[cutoff]['model']
        original = model.predict_proba
        model.predict_proba = lambda _: np.array([[1 - team_a_score, team_a_score]])
        try:
            snap = next(s for s in self.fixture['snapshots'] if s['observed_seconds'] == cutoff)
            row = features or feature_row(snap)
            return self.models.predict(cutoff, row, cutoff)
        finally:
            model.predict_proba = original

    def test_threshold_edges_for_nine_and_fifteen_minute_models(self):
        cases = ((540, 0.45, 'team_a', 'team_b'), (900, 0.50, 'team_a', 'team_b'))
        for cutoff, threshold, high, low in cases:
            at = self._predict(cutoff, threshold)
            self.assertEqual(at['threshold'], threshold)
            self.assertEqual(at['predicted_side'], high)
            self.assertEqual(at['predicted_winner'], teams.TEAM_NAMES[high])
            below = self._predict(cutoff, threshold - 0.0001)
            self.assertEqual(below['predicted_side'], low)
            self.assertEqual(below['predicted_winner'], teams.TEAM_NAMES[low])
            # The score is never reassigned: team_a keeps `score_team_a`, team_b gets the complement.
            self.assertAlmostEqual(below['score_team_a'], threshold - 0.0001, places=12)
            self.assertAlmostEqual(below['score_team_b'], 1 - (threshold - 0.0001), places=12)
            self.assertEqual(below['score_by_side']['team_a'], below['score_team_a'])
            self.assertEqual(below['score_by_side']['team_b'], below['score_team_b'])

    def test_soul_lead_winner_names_match_side_identifiers(self):
        snap = next(s for s in self.fixture['snapshots'] if s['observed_seconds'] == 540)
        base = feature_row(snap)
        for difference, side in ((750, 'team_a'), (-750, 'team_b')):
            result = self._predict(540, 0.5, {**base, 'souls_difference': difference})
            self.assertEqual(result['soul_lead_side'], side)
            self.assertEqual(result['soul_lead_winner'], teams.TEAM_NAMES[side])
        tied = self._predict(540, 0.5, {**base, 'souls_difference': 0})
        expected = 'team_a' if self.models.manifest['majority_team_a'] else 'team_b'
        self.assertEqual(tied['soul_lead_side'], expected)

    def test_frozen_manifest_keeps_historical_ict324_labels(self):
        mapping = self.models.manifest['team_mapping']
        self.assertTrue(mapping['team_a'].startswith('Amber Hand'))
        self.assertTrue(mapping['team_b'].startswith('Sapphire Flame'))

    def test_manual_roles_never_enter_model_inputs(self):
        for bundle in self.models.models.values():
            for column in bundle['config']['columns']:
                self.assertNotIn('role', column.lower())
        snap = snapshot()
        self.assertFalse([c for c in feature_row(snap) if 'role' in c.lower()])


class RoleCatalogueTests(unittest.TestCase):
    def test_all_fourteen_roles_match_the_plan_exactly(self):
        self.assertEqual(len(ROLE_TAGS), 14)
        self.assertEqual(tuple(ROLE_TAGS), tuple(role_id for role_id, _ in PLAN_ROLES))
        self.assertEqual(dict(ROLE_LABELS), dict(PLAN_ROLES))
        self.assertEqual(tuple(ROLE_TAGS[:5]),
                         ('m1_carry', 'spirit_damage', 'initiator', 'support', 'split_pusher'))
        catalogue = role_catalog()
        self.assertEqual([(r['id'], r['label']) for r in catalogue], list(PLAN_ROLES))
        self.assertTrue(all(r['description'] for r in catalogue))

    def test_every_role_is_consumed_by_at_least_one_playbook_call(self):
        used = {role for roles in PLAY_ROLE_IDS.values() for role in roles}
        self.assertEqual(used, set(ROLE_TAGS))

    def test_sanitize_accepts_all_valid_tags_and_drops_invalid_ones(self):
        shuffled = list(reversed(ROLE_TAGS))
        cleaned = sanitize_role_assignments({'3': shuffled + ['bogus', 'M1 Carry', '', None, 7]})
        self.assertEqual(cleaned, {3: list(ROLE_TAGS)})  # catalogue order, deduplicated
        self.assertEqual(sanitize_role_assignments({'1': ['frontline', 'frontline', 'nope']}), {1: ['frontline']})
        self.assertEqual(sanitize_role_assignments({'1': ['bogus']}), {1: []})  # clearing an invalid-only list
        self.assertEqual(sanitize_role_assignments({'abc': ['healer'], '99': ['healer'], '-1': ['healer'],
                                                    '2': 'healer', '4': ['healer']}), {4: ['healer']})
        self.assertEqual(sanitize_role_assignments(None), {})
        self.assertEqual(sanitize_role_assignments(['healer']), {})
        for tag in ROLE_TAGS:
            self.assertEqual(sanitize_role_assignments({0: [tag]}), {0: [tag]})


class RoleDrivenPlaybookTests(unittest.TestCase):
    def test_unassigned_defaults_have_no_role_effects(self):
        advice = advice_for({})
        self.assertTrue(advice['ready'])
        self.assertTrue(all(member['roles'] == [] and member['unassigned'] for member in advice['roster_roles']))
        self.assertEqual([r['id'] for r in advice['available_roles']], list(ROLE_TAGS))
        for play in advice['plays']:
            self.assertIn('Unassigned', play['assigned_roles'])
            self.assertEqual(play['assigned_by_role'], {})
            self.assertEqual(play['role_ids'], list(PLAY_ROLE_IDS[play['id']]))

    def test_all_fourteen_tags_are_accepted_and_invalid_tags_are_ignored_in_advice(self):
        roles = {0: list(ROLE_TAGS[:5]) + ['not_a_role'], 1: list(ROLE_TAGS[5:]) + ['Healer']}
        advice = advice_for(roles)
        by_slot = {m['slot']: m for m in advice['roster_roles']}
        self.assertEqual(by_slot[0]['roles'], list(ROLE_TAGS[:5]))
        self.assertEqual(by_slot[1]['roles'], list(ROLE_TAGS[5:]))
        self.assertEqual(by_slot[1]['role_labels'], [ROLE_LABELS[t] for t in ROLE_TAGS[5:]])
        self.assertFalse(by_slot[0]['unassigned'])
        self.assertTrue(by_slot[2]['unassigned'])
        self.assertTrue(by_slot[2]['roles'] == [])

    def test_clearing_removes_role_effects_again(self):
        tagged = advice_for({0: ['frontline', 'healer'], 1: ['crowd_control']})
        self.assertTrue(plays_by_id(tagged)['fight_with_advantage']['assigned_by_role'])
        cleared = advice_for({0: [], 1: []})
        self.assertTrue(all(m['roles'] == [] and m['unassigned'] for m in cleared['roster_roles']))
        for play in cleared['plays']:
            self.assertEqual(play['assigned_by_role'], {})
            self.assertIn('Unassigned', play['assigned_roles'])

    def test_economy_call_uses_peel_for_exit_cover_and_wave_clear_for_farm(self):
        advice = advice_for({0: ['m1_carry'], 1: ['peel'], 2: ['wave_clear']})
        economy = plays_by_id(advice)['recover_economy']
        self.assertEqual(economy['assigned_by_role'],
                         {'m1_carry': ['Alpha'], 'peel': ['Bravo'], 'wave_clear': ['Charlie']})
        self.assertIn('Bravo', economy['action'])
        self.assertIn('covers the exit route', economy['action'])
        self.assertIn('Charlie can clear lane waves', economy['action'])
        self.assertIn('Bravo (Peel)', economy['assigned_roles'])
        self.assertIn('Charlie (Wave Clear)', economy['assigned_roles'])
        self.assertEqual(economy['unassigned_roles'], [])  # Peel counts as exit cover
        without_cover = plays_by_id(advice_for({0: ['m1_carry']}))['recover_economy']
        self.assertEqual(without_cover['unassigned_roles'], ['Support'])
        self.assertIn('Support or Peel', without_cover['action'])

    def test_fight_call_uses_frontline_cc_flank_poke_healer_peel_and_roamer(self):
        roles = {0: ['frontline'], 1: ['crowd_control'], 2: ['assassin_flanker'], 3: ['healer'],
                 4: ['roamer'], 5: ['poke']}
        fight = plays_by_id(advice_for(roles))['fight_with_advantage']
        action = fight['action']
        self.assertTrue(action.startswith('Conditional only'))
        self.assertIn('Alpha can engage with follow-up from Charlie', action)  # Frontline engages, Flanker follows
        self.assertIn('Bravo can lock down', action)
        self.assertIn('Delta should stay with the follow-up damage', action)
        self.assertIn('Echo can rotate in only if the coach confirms a numbers advantage', action)
        self.assertIn('Foxtrot can apply ranged pressure', action)
        self.assertEqual(fight['priority'], 'CONDITIONAL CALL')
        self.assertFalse(fight['recommended'])
        self.assertNotIn('Initiator', fight['unassigned_roles'])  # Frontline supplies the engage
        self.assertEqual(fight['unassigned_roles'], ['Spirit Damage', 'M1 Carry'])
        for label in ('Frontline', 'Assassin/Flanker', 'Crowd Control', 'Poke', 'Healer', 'Roamer'):
            self.assertIn(f'({label})', fight['assigned_roles'])
        self.assertIn('not observed', fight['unobserved_conditions'].lower())

    def test_map_call_uses_objective_damage_roamer_and_wave_clear_without_changing_primary(self):
        roles = {0: ['split_pusher'], 1: ['objective_damage'], 2: ['roamer'], 3: ['wave_clear']}
        advice = advice_for(roles, snap=snapshot(48000, 50000, kills_a=4, kills_b=10, assists_a=4, assists_b=12))
        split = plays_by_id(advice)['trade_map_pressure']
        self.assertIn('Bravo can add objective damage only after the coach confirms', split['action'])
        self.assertIn('Charlie can rotate to check lane numbers only when the coach confirms', split['action'])
        self.assertIn('Delta can clear waves', split['action'])
        self.assertNotIn('Support', split['unassigned_roles'])  # Roamer provides lane-cover
        self.assertIn('Bravo (Objective Damage)', split['assigned_roles'])
        self.assertTrue(split['recommended'])  # numeric trigger unchanged; roles add context only
        self.assertEqual(sum(1 for p in advice['plays'] if p['recommended']), 1)

    def test_single_primary_and_conditional_fight_survive_all_fourteen_roles(self):
        roles = {slot: [tag for index, tag in enumerate(ROLE_TAGS) if index % 6 == slot] for slot in range(6)}
        for snap in (snapshot(45000, 49000, kills_a=4, kills_b=10, assists_a=4, assists_b=12),
                     snapshot(48000, 50000, kills_a=4, kills_b=10, assists_a=4, assists_b=12),
                     snapshot(52000, 48000, kills_a=12, kills_b=4, assists_a=14, assists_b=4)):
            advice = advice_for(roles, snap=snap)
            self.assertLessEqual(sum(1 for p in advice['plays'] if p['recommended']), 1)
            fight = plays_by_id(advice)['fight_with_advantage']
            self.assertFalse(fight['recommended'])
            self.assertEqual(fight['priority'], 'CONDITIONAL CALL')
            self.assertTrue(fight['action'].startswith('Conditional only'))

    def test_stale_and_error_feeds_suppress_calls_even_with_roles(self):
        roles = {0: ['frontline', 'healer'], 1: ['m1_carry', 'peel'], 2: ['split_pusher', 'roamer']}
        for status, stale in (('live', True), ('error', False), ('stopped', False), ('reconnecting', False)):
            advice = advice_for(roles, status=status, stale=stale)
            self.assertTrue(advice['actionable_suppressed'])
            for play in advice['plays']:
                self.assertFalse(play['recommended'])
                self.assertTrue(play['suppressed'])
                self.assertIn('HISTORICAL', play['priority'])

    def test_roles_are_not_inferred_from_soul_rank_or_hero_name(self):
        lowest_slot = 5  # lowest-soul team_a slot in make_roster
        advice = advice_for({lowest_slot: ['healer']})
        for member in advice['roster_roles']:
            expected = ['healer'] if member['slot'] == lowest_slot else []
            self.assertEqual(member['roles'], expected)
        self.assertEqual(plays_by_id(advice)['fight_with_advantage']['assigned_by_role'], {'healer': ['Foxtrot']})
        self.assertEqual(plays_by_id(advice)['recover_economy']['assigned_by_role'], {})

    def test_coaching_payload_exposes_canonical_sides_and_display_map(self):
        for focus, side, opponent in (('team_a', 'team_a', 'team_b'), ('team_b', 'team_b', 'team_a')):
            advice = advice_for({}, focus_side=focus)
            self.assertEqual(advice['resolved_side'], side)
            self.assertEqual(advice['opponent_side'], opponent)
            self.assertEqual(advice['resolved_team'], teams.TEAM_NAMES[side])
            self.assertEqual(advice['opponent_team'], teams.TEAM_NAMES[opponent])
            self.assertEqual(advice['team_display']['team_a']['name'], 'Hidden King')
        auto = advice_for({}, focus_side='auto', snap=snapshot(40000, 50000))
        self.assertEqual(auto['resolved_side'], 'team_a')  # trailing team on souls
        self.assertEqual(auto['resolved_team'], 'Hidden King')
        waiting = build_coaching_advice(None)
        self.assertFalse(waiting['ready'])
        self.assertEqual(waiting['team_display']['team_b']['name'], 'The Archmother')

    def test_headline_names_the_called_side_for_current_and_legacy_checkpoints(self):
        def headline(prediction):
            checkpoint = {'cutoff_seconds': 540, 'prediction': prediction}
            return advice_for({}, active_checkpoint=checkpoint)['summary']

        current = headline({'model': 'Random Forest', 'predicted_winner': 'The Archmother',
                            'predicted_side': 'team_b', 'score_team_a': 0.31, 'threshold': 0.45})
        legacy = headline({'model': 'Random Forest', 'predicted_winner': 'Sapphire Flame',
                           'score_team_a': 0.31, 'threshold': 0.45})
        for text in (current, legacy):
            self.assertIn('favors The Archmother', text)
            self.assertIn('Hidden King score 31.0%', text)
            self.assertNotIn('Amber', text)
            self.assertNotIn('Sapphire', text)
        legacy_a = headline({'model': 'Random Forest', 'predicted_winner': 'Amber Hand',
                             'score_team_a': 0.62, 'threshold': 0.45})
        self.assertIn('favors Hidden King', legacy_a)


class RunnerDisplayBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = ResearchModels()

    def _recorded_runner(self, directory):
        runner = MatchRunner(models=self.models, sessions=directory)
        runner.start_recorded(delay=0)
        runner.threads[0].join(timeout=15)
        self.assertFalse(runner.threads[0].is_alive())
        return runner

    def test_snapshot_uses_current_names_with_scores_on_the_right_side(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = self._recorded_runner(directory)
            state = runner.snapshot()
            self.assertEqual(state['team_display']['team_a']['name'], 'Hidden King')
            self.assertEqual(state['team_display']['team_b']['name'], 'The Archmother')
            seen = 0
            for item in state['checkpoints']:
                prediction = item['prediction']
                if not prediction:
                    continue
                seen += 1
                side = 'team_a' if prediction['score_team_a'] >= prediction['threshold'] else 'team_b'
                self.assertEqual(prediction['predicted_side'], side)
                self.assertEqual(prediction['predicted_winner'], teams.TEAM_NAMES[side])
                self.assertEqual(prediction['score_by_side']['team_a'], prediction['score_team_a'])
                raw = runner.predictions[item['cutoff_seconds']]
                self.assertEqual(raw['score_team_a'], prediction['score_team_a'])  # numbers untouched
            self.assertEqual(seen, 3)
            self.assertEqual(state['comeback_12m']['trailing_team'], teams.TEAM_NAMES[state['comeback_12m']['trailing_side']])
            self.assertIn(state['coaching']['resolved_team'], ('Hidden King', 'The Archmother'))

    def test_legacy_saved_labels_are_mapped_at_display_without_rewriting_storage(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = self._recorded_runner(directory)
            legacy = copy.deepcopy(runner.predictions[540])
            for key in ('predicted_side', 'soul_lead_side', 'score_by_side', 'team_names'):
                legacy.pop(key, None)
            score, threshold = legacy['score_team_a'], legacy['threshold']
            legacy['predicted_winner'] = 'Amber Hand' if score >= threshold else 'Sapphire Flame'
            legacy['soul_lead_winner'] = 'Sapphire Flame'
            runner.predictions[540] = legacy
            stored = copy.deepcopy(legacy)
            shown = next(i for i in runner.snapshot()['checkpoints'] if i['cutoff_seconds'] == 540)['prediction']
            self.assertEqual(runner.predictions[540], stored)  # storage never rewritten
            expected_side = 'team_a' if score >= threshold else 'team_b'
            self.assertEqual(shown['predicted_side'], expected_side)
            self.assertEqual(shown['predicted_winner'], teams.TEAM_NAMES[expected_side])
            self.assertEqual(shown['soul_lead_winner'], 'The Archmother')
            self.assertEqual(shown['score_team_a'], score)

    def test_all_fourteen_roles_round_trip_through_the_runner(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = self._recorded_runner(directory)
            slot = runner.snapshot()['coaching']['roster_roles'][0]['slot']
            runner.configure_coaching(roles={slot: list(reversed(ROLE_TAGS)) + ['bogus']})
            member = next(m for m in runner.snapshot()['coaching']['roster_roles'] if m['slot'] == slot)
            self.assertEqual(member['roles'], list(ROLE_TAGS))
            runner.configure_coaching(roles={slot: []})
            member = next(m for m in runner.snapshot()['coaching']['roster_roles'] if m['slot'] == slot)
            self.assertEqual(member['roles'], [])
            self.assertTrue(member['unassigned'])


class RoleEndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.runner = MatchRunner(sessions=cls.directory.name)
        cls.server = create_server(0, cls.runner)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_address[1]}'
        cls.runner.start_recorded(delay=0)
        cls.runner.threads[0].join(timeout=15)

    @classmethod
    def tearDownClass(cls):
        cls.runner.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        cls.directory.cleanup()

    def test_coaching_post_accepts_fourteen_tags_and_reports_team_display(self):
        state = requests.get(self.base + '/api/state', timeout=5).json()
        slot = state['coaching']['roster_roles'][0]['slot']
        hero = next(p['hero_id'] for p in state['snapshot']['players'] if p['slot'] == slot)
        response = requests.post(self.base + '/api/coaching', json={
            'roles': {str(slot): list(ROLE_TAGS) + ['bogus']},
            'match_id': state['match_id'], 'mode': 'recorded', 'hero_ids': {str(slot): hero},
        }, timeout=5)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body['ok'])
        self.assertEqual(body['team_display']['team_a']['name'], 'Hidden King')
        member = next(m for m in body['coaching']['roster_roles'] if m['slot'] == slot)
        self.assertEqual(member['roles'], list(ROLE_TAGS))
        self.assertEqual([r['id'] for r in body['coaching']['available_roles']], list(ROLE_TAGS))
        self.assertEqual(body['coaching']['resolved_team'], teams.TEAM_NAMES[body['coaching']['resolved_side']])
        # Identity scoping still returns 409 for a changed hero.
        conflict = requests.post(self.base + '/api/coaching', json={
            'roles': {str(slot): ['healer']}, 'match_id': state['match_id'], 'mode': 'recorded',
            'hero_ids': {str(slot): hero + 99},
        }, timeout=5)
        self.assertEqual(conflict.status_code, 409)
        cleared = requests.post(self.base + '/api/coaching', json={'roles': {str(slot): []}}, timeout=5)
        self.assertEqual(cleared.status_code, 200)
        member = next(m for m in cleared.json()['coaching']['roster_roles'] if m['slot'] == slot)
        self.assertEqual(member['roles'], [])

    def test_state_payload_is_json_with_team_display(self):
        state = requests.get(self.base + '/api/state', timeout=5).json()
        self.assertEqual(set(state['team_display']), {'team_a', 'team_b'})
        self.assertEqual(state['coaching']['team_display'], state['team_display'])


class FrontendStructureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / 'index.html').read_text(encoding='utf-8')
        cls.js = (WEB / 'app.js').read_text(encoding='utf-8')
        cls.css = (WEB / 'style.css').read_text(encoding='utf-8')

    def test_current_team_names_replace_legacy_copy_but_provenance_is_kept(self):
        for name in ('Hidden King', 'The Archmother'):
            self.assertIn(name, self.html)
            self.assertIn(name, self.js)
        # Legacy names may only appear in the explicit ICT 324 provenance sentence.
        without_provenance = re.sub(r'The ICT 324 research named the teams.*?identical scores and sides\.', '',
                                    self.html, flags=re.S)
        self.assertNotIn('Amber Hand', without_provenance)
        self.assertNotIn('Sapphire Flame', without_provenance)
        self.assertIn('The ICT 324 research named the teams Amber Hand', self.html)

    def test_javascript_never_picks_a_side_by_comparing_a_display_name(self):
        self.assertIsNone(re.search(r'[=!]==?\s*["\'](Amber Hand|Sapphire Flame|Hidden King|The Archmother)["\']', self.js))
        self.assertIsNone(re.search(r'["\'](Amber Hand|Sapphire Flame|Hidden King|The Archmother)["\']\s*[=!]==?', self.js))
        self.assertIn('LABEL_ALIASES', self.js)
        self.assertIn('predictedSide', self.js)
        self.assertIn('applyTeamDisplay', self.js)

    def test_stable_element_ids_still_exist_for_every_script_lookup(self):
        ids = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', self.js))
        self.assertGreater(len(ids), 30)
        missing = sorted(i for i in ids if f'id="{i}"' not in self.html)
        self.assertEqual(missing, [])
        for required in ('role-roster', 'role-editor-status', 'role-editor-panel', 'focus-side',
                         'connect-form', 'soul-chart', 'checkpoints', 'playbook-cards'):
            self.assertIn(f'id="{required}"', self.html)

    def test_role_matrix_is_replaced_by_searchable_chooser_with_pills_and_remove_controls(self):
        self.assertNotIn('role-pill', self.js)
        self.assertNotIn('role-pill', self.css)
        self.assertNotIn('aria-pressed', self.js)
        for token in ('role-chooser', 'role-chip-remove', 'role-empty', 'role-no-match', 'Clear all roles',
                      'type = "search"', 'type = "checkbox"', 'createElement("fieldset")', '"legend"',
                      'aria-controls', 'aria-live', 'filterRoleOptions', 'commitRoles', 'handleRoleChange'):
            self.assertIn(token, self.js, token)
        for token in ('.role-chooser', '.role-chip', '.role-chip-remove', '.role-option', '.role-empty',
                      '.visually-hidden', '.role-options'):
            self.assertIn(token, self.css, token)
        self.assertIn('14 searchable role tags', self.html)

    def test_polling_safe_structure_and_race_handling_are_retained(self):
        for token in ('renderedRoleRosterKey', 'structureKey', 'pendingSlots', 'slotQueues', 'slotSeq',
                      'activeScopeKey', 'lastServerRoleRevision', 'desiredRolesBySlot', 'confirmedRolesBySlot',
                      'setInterval(refresh, 1500)', 'a.slot - b.slot', 'hero_ids', 'match_id: reqMatchId',
                      'mode: reqMode', 'Could not save role update', 'Saving…', 'aria-busy'):
            self.assertIn(token, self.js, token)
        # Chips are diffed rather than rebuilt so a focused remove button survives each poll.
        self.assertIn('entry.chips', self.js)
        self.assertIn('neighbour.focus()', self.js)

    def test_layout_and_accessibility_hooks_exist(self):
        self.assertIn('data-theme="brown"', self.html)
        self.assertIn(':focus-visible', self.css)
        self.assertIn('prefers-reduced-motion: reduce', self.css)
        self.assertIn('overflow-x: clip', self.css)
        self.assertIn('max-width: 720px', self.css)
        self.assertNotIn('http://', self.css)
        self.assertNotIn('https://', self.css)
        self.assertNotRegex(self.js, r'https?://(?!www\.w3\.org/2000/svg)')


if __name__ == '__main__':
    unittest.main()
