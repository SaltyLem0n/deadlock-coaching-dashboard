"""Unit tests for the isolated LDO-v1 late-game death x objective experiment."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from deadlock_live.ldo.features import (
    LADDER_SPECS,
    assemble_ldo_sample_features,
    compute_interaction_features,
    compute_long_death_features,
)
from deadlock_live.ldo.objectives import OBJECTIVE_FEATURE_NAMES, compute_objective_state_asof, parse_objective_events
from deadlock_live.ldo.transport import SubcapBudgetLedger, SubcapSnapshot
from deadlock_live.v2.budget import BudgetExceededError
from deadlock_live.v2.model import FeatureValidationError


def _make_players(team_a_rems: list[float], team_b_rems: list[float], *, verified: bool = True) -> list[dict]:
    players = []
    for side, team, rems in (("team_a", 2, team_a_rems), ("team_b", 3, team_b_rems)):
        for i, rem in enumerate(rems):
            alive = rem <= 0.0
            players.append({
                "slot": len(players) + 1,
                "side": side,
                "team": team,
                "life": {
                    "availability": "verified" if verified else "stale",
                    "alive": alive,
                    "respawn_remaining_s": 0.0 if alive else rem,
                },
            })
    return players


class TestLdoObjectivesAndFeatures(unittest.TestCase):
    def test_zero_time_placeholders_excluded_and_asof_causal(self) -> None:
        meta = {
            "objectives": [
                {"team": "Team1", "team_objective": "TitanShieldGenerator1", "destroyed_time_s": 0},
                {"team": "Team0", "team_objective": "Tier1Lane1", "destroyed_time_s": 400},
                {"team": "Team0", "team_objective": "Tier2Lane1", "destroyed_time_s": 900},
                {"team": "Team0", "team_objective": "BarrackBossLane1", "destroyed_time_s": 1850},
                {"team": "Team1", "team_objective": "Tier1Lane3", "destroyed_time_s": 600},
                {"team": "Team0", "team_objective": "Core", "destroyed_time_s": 2200},
            ]
        }
        events = parse_objective_events(meta)
        assert events is not None
        self.assertEqual(len(events), 5)  # zero-time shrine excluded

        # At t=899: Team0 lost 1 guardian, Team1 lost 1 guardian, no walker yet
        s899 = compute_objective_state_asof(events, 899.0)
        self.assertEqual(s899["team_a_guardians_lost"], 1.0)
        self.assertEqual(s899["team_b_guardians_lost"], 1.0)
        self.assertEqual(s899["team_a_walkers_lost"], 0.0)
        self.assertEqual(s899["team_a_open_lanes_count"], 0.0)
        self.assertEqual(s899["team_a_base_exposed"], 0.0)

        # At t=900: Team0 Lane1 walker destroyed -> open_lanes_count == 1
        s900 = compute_objective_state_asof(events, 900.0)
        self.assertEqual(s900["team_a_walkers_lost"], 1.0)
        self.assertEqual(s900["team_a_open_lanes_count"], 1.0)
        self.assertEqual(s900["team_a_base_exposed"], 0.0)

        # At t=1850: Team0 BarrackBossLane1 destroyed -> base_exposed == 1
        s1850 = compute_objective_state_asof(events, 1850.0)
        self.assertEqual(s1850["team_a_base_guardians_lost"], 1.0)
        self.assertEqual(s1850["team_a_lanes_breached_count"], 1.0)
        self.assertEqual(s1850["team_a_base_exposed"], 1.0)

    def test_missing_objective_history_is_none_not_zero(self) -> None:
        self.assertIsNone(parse_objective_events(None))
        self.assertIsNone(parse_objective_events({"match_id": 1}))
        feats = compute_objective_state_asof(None, 1800.0)
        self.assertEqual(set(feats.keys()), set(OBJECTIVE_FEATURE_NAMES))
        self.assertTrue(all(v is None for v in feats.values()))

    def test_long_death_thresholds_and_fail_closed(self) -> None:
        players = _make_players([50.0, 70.0, 0.0, 0.0, 0.0, 0.0], [30.0, 0.0, 0.0, 0.0, 0.0, 0.0])
        ld = compute_long_death_features(players)
        self.assertEqual(ld["team_a_long_dead_45s_count"], 2.0)
        self.assertEqual(ld["team_a_long_dead_60s_count"], 1.0)
        self.assertEqual(ld["team_a_max_respawn_s"], 70.0)
        self.assertEqual(ld["team_b_long_dead_45s_count"], 0.0)
        self.assertEqual(ld["long_dead_45s_diff"], 2.0)

        stale = _make_players([50.0, 0.0, 0.0, 0.0, 0.0, 0.0], [0.0] * 6, verified=False)
        ld_stale = compute_long_death_features(stale)
        self.assertTrue(all(v is None for v in ld_stale.values()))

    def test_interactions_and_counterexamples(self) -> None:
        base = {
            "elapsed_seconds": 1900.0,
            "team_a_respawn_total_s": 120.0,
            "team_b_respawn_total_s": 0.0,
            "team_a_long_dead_45s_count": 2.0,
            "team_b_long_dead_45s_count": 0.0,
            "team_a_alive_count": 4.0,
            "team_b_alive_count": 6.0,
            "team_a_base_exposed": 1.0,
            "team_b_base_exposed": 0.0,
            "team_a_walkers_lost": 2.0,
            "team_b_walkers_lost": 1.0,
            "team_a_open_lanes_count": 2.0,
            "team_b_open_lanes_count": 1.0,
        }
        inter = compute_interaction_features(base)
        self.assertEqual(inter["team_a_respawn_total_x_base_exposed"], 120.0)
        self.assertEqual(inter["team_a_respawn_x_opp_alive"], 720.0)
        # Counterexample: team_a has exposed base & long dead, but all enemies are dead (team_b_alive_count=0)
        ce = dict(base, team_b_alive_count=0.0, team_b_respawn_total_s=300.0)
        inter_ce = compute_interaction_features(ce)
        self.assertEqual(inter_ce["team_a_respawn_x_opp_alive"], 0.0)

    def test_ladder_excludes_inventory_and_forbidden_keys(self) -> None:
        for step in ("step1_base", "step2_death", "step3_objectives", "step4_additive", "step5_interactions"):
            cols = LADDER_SPECS[step]
            self.assertFalse(any("owned_item" in c or "unspent_souls" in c for c in cols))
        with self.assertRaises(FeatureValidationError):
            assemble_ldo_sample_features({"observed_seconds": 100.0, "features": {"duration_s": 2000.0}, "players": []}, None)

    def test_subcap_ledger_enforces_2gb_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            snap = SubcapSnapshot(
                start_total_downloaded_bytes=0,
                start_active_reserved_bytes=0,
                subcap_bytes=1000,
                recorded_at_utc="2026-11-19T00:00:00+00:00",
            )
            ledger = SubcapBudgetLedger(tdir, snapshot=snap)
            res = ledger.reserve(category="test", url="https://example.com", requested_bytes=600)
            ledger.settle(res, status="ok", decoded_bytes=600)
            self.assertEqual(ledger.experiment_remaining_bytes(), 400)
            with self.assertRaises(BudgetExceededError):
                ledger.reserve(category="test", url="https://example.com", requested_bytes=500, min_bytes=500)


if __name__ == "__main__":
    unittest.main()
