"""Focused tests for visible team readiness summary in coaching payload and UI."""
import math
import re
import unittest

from deadlock_live import teams
from deadlock_live.coaching import (
    TEAM_READINESS_CLARIFICATION,
    build_coaching_advice,
    build_team_readiness,
    summarize_side_readiness,
)
from deadlock_live.research import PROJECT

WEB = PROJECT / 'web'
HEROES = [
    'Alpha', 'Bravo', 'Charlie', 'Delta', 'Echo', 'Foxtrot',
    'Golf', 'Hotel', 'India', 'Juliet', 'Kilo', 'Lima',
]
CATALOG = {str(i + 1): name for i, name in enumerate(HEROES)}


def make_players(souls_a=42000, souls_b=48000):
    """Create 12 distinct valid player rows (slots 0-5 team 2, 6-11 team 3)."""
    players = []
    for team, total_souls, base in ((2, souls_a, 0), (3, souls_b, 6)):
        share, rem = divmod(total_souls, 6)
        for idx in range(6):
            slot = base + idx
            players.append({
                'slot': slot,
                'team': team,
                'hero_id': slot + 1,
                'souls': share + (rem if idx == 0 else 0),
                'kills': 2,
                'deaths': 1,
                'assists': 3,
                'alive': True,
                'respawn_remaining_s': None,
            })
    return players


def make_snapshot(players=None, observed_seconds=660.0, **extra):
    snap = {
        'match_id': 9001,
        'observed_seconds': observed_seconds,
        'players': players if players is not None else make_players(),
    }
    snap.update(extra)
    return snap


class TeamReadinessPayloadTests(unittest.TestCase):
    def test_both_teams_mapping_and_centralized_labels(self):
        players = make_players(souls_a=36000, souls_b=42000)
        # Put 1 dead on team_a (slot 0) and 2 dead on team_b (slots 6, 7).
        players[0].update({'alive': False, 'respawn_remaining_s': 14.5, 'souls': 7500})
        players[6].update({'alive': False, 'respawn_remaining_s': 20.0, 'souls': 8200})
        players[7].update({'alive': False, 'respawn_remaining_s': 10.5, 'souls': 6800})
        snap = make_snapshot(players)

        advice_a = build_coaching_advice(snap, focus_side='team_a', catalog=CATALOG, mode='live', status='live')
        tr_a = advice_a['team_readiness']
        self.assertTrue(tr_a['ready'])
        self.assertTrue(tr_a['available'])
        self.assertEqual(tr_a['coached_side'], 'team_a')
        self.assertEqual(tr_a['opponent_side'], 'team_b')
        self.assertEqual(tr_a['coached']['side'], 'team_a')
        self.assertEqual(tr_a['coached']['team'], teams.TEAM_NAMES['team_a'])
        self.assertEqual(tr_a['opponent']['side'], 'team_b')
        self.assertEqual(tr_a['opponent']['team'], teams.TEAM_NAMES['team_b'])
        self.assertEqual(tr_a['teams']['team_a'], tr_a['coached'])
        self.assertEqual(tr_a['teams']['team_b'], tr_a['opponent'])

        # Flipping focus_side swaps coached/opponent cleanly without changing per-side totals.
        advice_b = build_coaching_advice(snap, focus_side='team_b', catalog=CATALOG, mode='live', status='live')
        tr_b = advice_b['team_readiness']
        self.assertEqual(tr_b['coached_side'], 'team_b')
        self.assertEqual(tr_b['opponent_side'], 'team_a')
        self.assertEqual(tr_b['coached']['team'], teams.TEAM_NAMES['team_b'])
        self.assertEqual(tr_b['opponent']['team'], teams.TEAM_NAMES['team_a'])
        self.assertEqual(tr_b['coached']['alive_count'], 4)
        self.assertEqual(tr_b['opponent']['alive_count'], 5)

        # Auto focus selects trailing team (team_a here).
        advice_auto = build_coaching_advice(snap, focus_side='auto', catalog=CATALOG, mode='live', status='live')
        self.assertEqual(advice_auto['team_readiness']['coached_side'], 'team_a')

        # Clarification & wording requirements.
        self.assertIn('Souls held by dead heroes', TEAM_READINESS_CLARIFICATION)
        self.assertIn('temporarily unavailable combat economy', TEAM_READINESS_CLARIFICATION)
        self.assertIn('not lost currency', TEAM_READINESS_CLARIFICATION)
        self.assertIn('no score penalty', TEAM_READINESS_CLARIFICATION.lower())
        self.assertIn('do not claim guaranteed power spikes', TEAM_READINESS_CLARIFICATION.lower())

        # Original response fields & role behavior preserved.
        self.assertIn('numbers_window', advice_a)
        self.assertEqual(advice_a['numbers_window']['team_alive'], 5)
        self.assertEqual(advice_a['numbers_window']['opponent_alive'], 4)
        self.assertEqual(len(advice_a['plays']), 3)
        self.assertEqual(len(advice_a['roster_roles']), 6)

    def test_all_alive_produces_legitimate_zero_totals(self):
        players = make_players()
        # Alive heroes with None or even nonzero stale respawn fields must contribute 0 respawn.
        players[1]['respawn_remaining_s'] = 42.0
        advice = build_coaching_advice(make_snapshot(players), focus_side='team_a', catalog=CATALOG)
        for side_key in ('team_a', 'team_b'):
            summary = advice['team_readiness']['teams'][side_key]
            self.assertTrue(summary['roster_complete'])
            self.assertTrue(summary['alive_verified'])
            self.assertEqual(summary['alive_count'], 6)
            self.assertEqual(summary['dead_count'], 0)
            self.assertTrue(summary['respawn_available'])
            self.assertEqual(summary['dead_respawn_total_s'], 0.0)
            self.assertTrue(summary['dead_economy_available'])
            self.assertEqual(summary['dead_souls_total'], 0)

    def test_one_dead_totals_and_alive_respawn_ignored(self):
        players = make_players()
        players[2].update({'alive': False, 'respawn_remaining_s': 23.4, 'souls': 9150})
        players[3].update({'alive': True, 'respawn_remaining_s': 99.0, 'souls': 8000})
        players[8].update({'alive': False, 'respawn_remaining_s': 0.0, 'souls': 0})

        advice = build_coaching_advice(make_snapshot(players), focus_side='team_a', catalog=CATALOG)
        coached = advice['team_readiness']['coached']
        opp = advice['team_readiness']['opponent']

        self.assertEqual(coached['alive_count'], 5)
        self.assertEqual(coached['dead_count'], 1)
        self.assertTrue(coached['respawn_available'])
        self.assertEqual(coached['dead_respawn_total_s'], 23.4)
        self.assertTrue(coached['dead_economy_available'])
        self.assertEqual(coached['dead_souls_total'], 9150)

        self.assertEqual(opp['alive_count'], 5)
        self.assertEqual(opp['dead_count'], 1)
        self.assertTrue(opp['respawn_available'])
        self.assertEqual(opp['dead_respawn_total_s'], 0.0)
        self.assertTrue(opp['dead_economy_available'])
        self.assertEqual(opp['dead_souls_total'], 0)

    def test_unknown_or_partial_life_never_fabricates_counts_or_zeros(self):
        for bad_alive in (None, 1, 0, 'true'):
            players = make_players()
            # Give player cumulative deaths and zero health to ensure deaths are never inferred from them.
            players[0]['alive'] = bad_alive
            players[0]['deaths'] = 5
            players[0]['health'] = 0
            advice = build_coaching_advice(make_snapshot(players), focus_side='team_a', catalog=CATALOG)
            coached = advice['team_readiness']['coached']
            opp = advice['team_readiness']['opponent']

            self.assertTrue(coached['roster_complete'])
            self.assertFalse(coached['alive_verified'])
            self.assertIsNone(coached['alive_count'])
            self.assertIsNone(coached['dead_count'])
            self.assertFalse(coached['respawn_available'])
            self.assertIsNone(coached['dead_respawn_total_s'])
            self.assertFalse(coached['dead_economy_available'])
            self.assertIsNone(coached['dead_souls_total'])

            # Opponent side with all 6 verified still reports accurately.
            self.assertTrue(opp['alive_verified'])
            self.assertEqual(opp['alive_count'], 6)
            self.assertEqual(opp['dead_respawn_total_s'], 0.0)
            self.assertEqual(opp['dead_souls_total'], 0)

    def test_unknown_or_paused_dead_timer_stays_unavailable_while_alive_and_economy_stay_known(self):
        for bad_timer in (None, True, False, -1.0, float('nan'), float('inf'), '15'):
            players = make_players()
            players[0].update({'alive': False, 'respawn_remaining_s': bad_timer, 'souls': 6400})
            advice = build_coaching_advice(make_snapshot(players), focus_side='team_a', catalog=CATALOG)
            coached = advice['team_readiness']['coached']
            self.assertTrue(coached['alive_verified'])
            self.assertEqual(coached['alive_count'], 5)
            self.assertEqual(coached['dead_count'], 1)
            self.assertFalse(coached['respawn_available'])
            self.assertIsNone(coached['dead_respawn_total_s'])
            self.assertTrue(coached['dead_economy_available'])
            self.assertEqual(coached['dead_souls_total'], 6400)

        # Paused match / paused dead timer stays unavailable even if numeric timer exists.
        players_paused = make_players()
        players_paused[0].update({'alive': False, 'respawn_remaining_s': 18.0, 'souls': 6400})
        advice_paused = build_coaching_advice(
            make_snapshot(players_paused, paused=True),
            focus_side='team_a',
            catalog=CATALOG,
        )
        coached_paused = advice_paused['team_readiness']['coached']
        self.assertTrue(coached_paused['alive_verified'])
        self.assertEqual(coached_paused['alive_count'], 5)
        self.assertFalse(coached_paused['respawn_available'])
        self.assertIsNone(coached_paused['dead_respawn_total_s'])
        self.assertTrue(coached_paused['dead_economy_available'])
        self.assertEqual(coached_paused['dead_souls_total'], 6400)

    def test_missing_or_invalid_souls_on_dead_hero_makes_dead_economy_unavailable_not_zero(self):
        for bad_souls in (None, True, False, -500, float('nan'), float('inf'), '5000'):
            players = make_players()
            players[0].update({'alive': False, 'respawn_remaining_s': 15.0, 'souls': bad_souls})
            players[1].update({'alive': False, 'respawn_remaining_s': 10.0, 'souls': 4000})
            summary = summarize_side_readiness(players, team_num=2, side='team_a')
            self.assertTrue(summary['roster_complete'])
            self.assertTrue(summary['alive_verified'])
            self.assertEqual(summary['alive_count'], 4)
            self.assertEqual(summary['dead_count'], 2)
            self.assertTrue(summary['respawn_available'])
            self.assertEqual(summary['dead_respawn_total_s'], 25.0)
            self.assertFalse(summary['dead_economy_available'])
            self.assertIsNone(summary['dead_souls_total'])

    def test_duplicate_or_incomplete_roster_produces_no_totals(self):
        # Fewer than 6 players on team_a.
        fewer = make_players()[1:]
        s_fewer = summarize_side_readiness(fewer, team_num=2, side='team_a')
        self.assertFalse(s_fewer['roster_complete'])
        self.assertIsNone(s_fewer['alive_count'])
        self.assertIsNone(s_fewer['dead_respawn_total_s'])
        self.assertIsNone(s_fewer['dead_souls_total'])

        # Duplicate slot on team_a (6 rows, 5 distinct slots).
        dup6 = make_players()
        dup6[1]['slot'] = dup6[0]['slot']
        s_dup6 = summarize_side_readiness(dup6, team_num=2, side='team_a')
        self.assertFalse(s_dup6['roster_complete'])
        self.assertIsNone(s_dup6['alive_count'])
        self.assertIsNone(s_dup6['dead_respawn_total_s'])
        self.assertIsNone(s_dup6['dead_souls_total'])

        # More than 6 rows on team_a (7 rows even if 6 distinct slots exist).
        extra7 = make_players()
        extra7.append({**extra7[0]})
        s_extra7 = summarize_side_readiness(extra7, team_num=2, side='team_a')
        self.assertFalse(s_extra7['roster_complete'])
        self.assertIsNone(s_extra7['alive_count'])

        # Invalid slot type (bool) rejected.
        bool_slot = make_players()
        bool_slot[0]['slot'] = True
        s_bool = summarize_side_readiness(bool_slot, team_num=2, side='team_a')
        self.assertFalse(s_bool['roster_complete'])
        self.assertIsNone(s_bool['alive_count'])

        # build_coaching_advice on incomplete/duplicate roster returns ready=False and no totals.
        for bad_players in (fewer, dup6, extra7):
            advice = build_coaching_advice(make_snapshot(bad_players), catalog=CATALOG)
            self.assertFalse(advice['ready'])
            tr = advice['team_readiness']
            self.assertFalse(tr['ready'])
            self.assertFalse(tr['available'])
            self.assertIsNone(tr['coached']['alive_count'])
            self.assertIsNone(tr['coached']['dead_respawn_total_s'])
            self.assertIsNone(tr['coached']['dead_souls_total'])
            self.assertIsNone(tr['opponent']['alive_count'])

    def test_stale_and_recorded_labeling_and_waiting_states_safe(self):
        players = make_players()
        players[0].update({'alive': False, 'respawn_remaining_s': 19.0, 'souls': 7000})
        snap = make_snapshot(players)

        # Stale / stopped / disconnected controller -> historical last observed, not current.
        for kwargs in (
            {'mode': 'live', 'status': 'live', 'stale': True},
            {'mode': 'live', 'status': 'stopped', 'stale': False},
            {'mode': 'live', 'status': 'error', 'stale': False},
        ):
            advice = build_coaching_advice(snap, focus_side='team_a', catalog=CATALOG, **kwargs)
            tr = advice['team_readiness']
            self.assertTrue(tr['is_historical'])
            self.assertIn('last observed', tr['freshness_label'].lower())
            self.assertIn('not current', tr['freshness_label'].lower())
            self.assertTrue(tr['coached']['is_historical'])

        # Disconnected controller makes core economy stale -> suppressed / historical.
        dc_players = make_players()
        dc_players[0]['controller_stale'] = True
        dc_advice = build_coaching_advice(make_snapshot(dc_players), focus_side='team_a', catalog=CATALOG)
        self.assertTrue(dc_advice['team_readiness']['is_historical'])
        self.assertIn('last observed', dc_advice['team_readiness']['freshness_label'].lower())

        # Recorded playback -> labeled recorded / last observed / not live.
        rec_advice = build_coaching_advice(snap, focus_side='team_a', catalog=CATALOG, mode='recorded', status='recorded')
        rec_tr = rec_advice['team_readiness']
        self.assertTrue(rec_tr['is_playback'])
        self.assertIn('recorded', rec_tr['freshness_label'].lower())
        self.assertIn('last observed', rec_tr['freshness_label'].lower())
        self.assertIn('not live', rec_tr['freshness_label'].lower())

        # Waiting states return unavailable safely without exceptions.
        for waiting_snap in (None, {}, {'players': []}):
            waiting = build_coaching_advice(waiting_snap)
            self.assertFalse(waiting['ready'])
            tr = waiting['team_readiness']
            self.assertFalse(tr['available'])
            self.assertFalse(tr['ready'])
            self.assertIsNone(tr['coached']['alive_count'])
            self.assertIsNone(tr['opponent']['alive_count'])
            self.assertIsNone(tr['coached']['dead_respawn_total_s'])
            self.assertIsNone(tr['coached']['dead_souls_total'])

    def test_build_team_readiness_handles_unknown_focus_safely(self):
        tr = build_team_readiness(make_players(), coached_side='unexpected')
        self.assertEqual(tr['coached_side'], 'team_a')
        self.assertEqual(tr['opponent_side'], 'team_b')


class TeamReadinessFrontendHookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (WEB / 'index.html').read_text(encoding='utf-8')
        cls.js = (WEB / 'app.js').read_text(encoding='utf-8')

    def test_team_readiness_dom_and_safe_rendering_hooks_exist(self):
        for elem_id in (
            'team-readiness-panel',
            'team-readiness-heading',
            'team-readiness-freshness',
            'team-readiness-note',
            'team-readiness-grid',
            'team-readiness-coached',
            'team-readiness-coached-title',
            'team-readiness-coached-badge',
            'team-readiness-coached-metrics',
            'team-readiness-opponent',
            'team-readiness-opponent-title',
            'team-readiness-opponent-badge',
            'team-readiness-opponent-metrics',
        ):
            self.assertIn(f'id="{elem_id}"', self.html)

        self.assertIn('Souls held by dead heroes', self.html)
        self.assertIn('temporarily unavailable combat economy', self.html)
        self.assertIn('renderTeamReadiness', self.js)
        self.assertIn('renderTeamReadinessSide', self.js)
        self.assertNotIn('innerHTML', self.js)

        ids = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', self.js))
        missing = sorted(i for i in ids if f'id="{i}"' not in self.html)
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
