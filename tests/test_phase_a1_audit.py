"""Unit & rejection tests for the corrected Phase A1 objective lifecycle audit."""

from __future__ import annotations

import unittest

from deadlock_live.phase_a1_audit import (
    ClockTransform,
    analyze_completed_match_lifecycle,
    build_completed_objective_lifecycle_sql,
    build_live_objective_sse_sql,
    reconstruct_standing_entities_from_live_rows,
)


class PhaseA1AuditTests(unittest.TestCase):
    def test_sql_builders_include_all_five_tables_and_parenthesized_predicates(self) -> None:
        comp_sql = build_completed_objective_lifecycle_sql()
        live_sql = build_live_objective_sse_sql()
        for tbl in ("CNPC_TrooperBoss", "CNPC_Boss_Tier2", "CNPC_BarrackBoss", "CNPC_Boss_Tier3", "CNPC_Boss_Tier3Core"):
            self.assertIn(tbl, comp_sql)
            self.assertIn(tbl, live_sql)
        self.assertIn("(life_state IS DISTINCT FROM prev_life)", comp_sql)
        self.assertNotIn("LAG(", live_sql)

    def test_one_dead_entity_cannot_match_two_metadata_lanes_and_flags_ambiguity(self) -> None:
        """Reproduces Codex's counterexample: 1 dead entity vs 2 metadata lanes must match at most 1."""
        rows = [
            {"kind": "t1", "tick": 1, "entity_index": 100, "delta_type": "create", "team": 3, "health": 5000, "max_health": 5000, "life_state": 0, "lane": 6},
            {"kind": "t1", "tick": 64 * 400, "entity_index": 100, "delta_type": "update", "team": 3, "health": 0, "max_health": 5000, "life_state": 2, "lane": 6},
        ]
        meta_objs = [
            {"team": "Team1", "team_objective": "Tier1Lane4", "destroyed_time_s": 400},
            {"team": "Team1", "team_objective": "Tier1Lane1", "destroyed_time_s": 402},
        ]
        rep = analyze_completed_match_lifecycle(1001, rows, meta_objs)
        t12 = rep["t1_t2_one_to_one"]
        self.assertEqual(t12["total_meta_events"], 2)
        self.assertEqual(t12["matched_count"], 1)
        self.assertEqual(t12["unmatched_meta_count"], 1)
        self.assertEqual(t12["ambiguous_entity_count"], 1)
        self.assertTrue(t12["matches"][0]["ambiguous_within_tolerance"])

    def test_pause_clock_correction_resolves_offset_for_guardians_and_barrack_second_statue(self) -> None:
        # 30-second pause occurred before tick 64*1000 -> offset = 30.0s
        clock = ClockTransform.from_samples([
            {"tick": 64, "observed_seconds": 1.0, "paused": False},
            {"tick": 64 * 1000, "observed_seconds": 970.0, "paused": False},
        ], tick_rate=64.0)
        rows = [
            {"kind": "t2", "tick": 1, "entity_index": 10, "delta_type": "create", "team": 2, "health": 6000, "max_health": 6000, "life_state": 0, "lane": 4},
            {"kind": "t2", "tick": 64 * 1030, "entity_index": 10, "delta_type": "update", "team": 2, "health": 0, "max_health": 6000, "life_state": 2, "lane": 4},
            # Two BarrackBoss statues in lane 4 (-> Lane3); statue 1 dies at raw 1100 (corr 1070), statue 2 at raw 1130 (corr 1100)
            {"kind": "barrack", "tick": 1, "entity_index": 20, "delta_type": "create", "team": 2, "health": 4000, "max_health": 4000, "life_state": 0, "lane": 4},
            {"kind": "barrack", "tick": 1, "entity_index": 21, "delta_type": "create", "team": 2, "health": 4000, "max_health": 4000, "life_state": 0, "lane": 4},
            {"kind": "barrack", "tick": 64 * 1100, "entity_index": 20, "delta_type": "update", "team": 2, "health": 0, "max_health": 4000, "life_state": 2, "lane": 4},
            {"kind": "barrack", "tick": 64 * 1130, "entity_index": 21, "delta_type": "update", "team": 2, "health": 0, "max_health": 4000, "life_state": 2, "lane": 4},
        ]
        meta_objs = [
            {"team": "Team0", "team_objective": "Tier2Lane3", "destroyed_time_s": 1000},
            {"team": "Team0", "team_objective": "BarrackBossLane3", "destroyed_time_s": 1100},
        ]
        rep = analyze_completed_match_lifecycle(1002, rows, meta_objs, clock=clock)
        m = rep["t1_t2_one_to_one"]["matches"][0]
        self.assertEqual(m["raw_delta_s"], 30.0)
        self.assertEqual(m["corrected_delta_s"], 0.0)
        self.assertEqual(m["clock_offset_s"], 30.0)
        bc = rep["barrack_two_statue_checks"][0]
        self.assertTrue(bc["exactly_two_statues"])
        self.assertEqual(bc["delta_vs_first_corrected_s"], -30.0)
        self.assertEqual(bc["delta_vs_second_corrected_s"], 0.0)
        self.assertEqual(bc["delta_vs_second_raw_s"], 30.0)

    def test_delete_without_death_signal_is_not_treated_as_verified_destruction(self) -> None:
        rows = [
            {"kind": "t1", "tick": 1, "entity_index": 50, "delta_type": "create", "team": 3, "health": 5000, "max_health": 5000, "life_state": 0, "lane": 1},
            {"kind": "t1", "tick": 64 * 500, "entity_index": 50, "delta_type": "delete", "team": 3, "health": 5000, "max_health": 5000, "life_state": 0, "lane": 1},
        ]
        meta_objs = [{"team": "Team1", "team_objective": "Tier1Lane1", "destroyed_time_s": 500}]
        rep = analyze_completed_match_lifecycle(1003, rows, meta_objs)
        self.assertEqual(len(rep["delete_without_death_signal"]), 1)
        self.assertEqual(rep["t1_t2_one_to_one"]["matched_count"], 0)
        self.assertEqual(rep["t1_t2_one_to_one"]["unmatched_meta_count"], 1)

    def test_cross_kind_entity_index_reuse_is_flagged(self) -> None:
        rows = [
            {"kind": "t1", "tick": 1, "entity_index": 77, "delta_type": "create", "team": 2, "health": 5000, "max_health": 5000, "life_state": 0, "lane": 1},
            {"kind": "t2", "tick": 64 * 500, "entity_index": 77, "delta_type": "create", "team": 2, "health": 6000, "max_health": 6000, "life_state": 0, "lane": 1},
        ]
        rep = analyze_completed_match_lifecycle(1004, rows, [])
        self.assertEqual(rep["cross_kind_entity_index_reuse"], {"77": ["t1", "t2"]})

    def test_live_standing_reconstruction_deduplicates_creates_filters_dead_and_missing_life(self) -> None:
        live_rows = [
            # Repeated keyframe creates for same standing t2 entity 10
            {"kind": "t2", "tick": 100, "entity_index": 10, "delta_type": "create", "m_iTeamNum": 2, "m_iHealth": 6000, "m_iMaxHealth": 6000, "m_lifeState": 0, "m_iLane": 1},
            {"kind": "t2", "tick": 3940, "entity_index": 10, "delta_type": "create", "m_iTeamNum": 2, "m_iHealth": 5500, "m_iMaxHealth": 6000, "m_lifeState": 0, "m_iLane": 1},
            # Dead t1 entity 11 (hp=0, lifeState=2) must NOT be counted as standing
            {"kind": "t1", "tick": 100, "entity_index": 11, "delta_type": "create", "m_iTeamNum": 3, "m_iHealth": 0, "m_iMaxHealth": 5000, "m_lifeState": 2, "m_iLane": 6},
            # Missing lifeState on barrack entity 12 must NOT be counted as standing
            {"kind": "barrack", "tick": 100, "entity_index": 12, "delta_type": "create", "m_iTeamNum": 2, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": None, "m_iLane": 4},
            # Standing barrack entity 13 that gets deleted later
            {"kind": "barrack", "tick": 100, "entity_index": 13, "delta_type": "create", "m_iTeamNum": 3, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": 4},
            {"kind": "barrack", "tick": 200, "entity_index": 13, "delta_type": "delete"},
            # Core entity with team=0 ignored for team defense counts
            {"kind": "core", "tick": 250, "entity_index": 99, "delta_type": "create", "m_iTeamNum": 0, "m_iHealth": 0, "m_iMaxHealth": 0, "m_lifeState": None, "m_iLane": None},
        ]
        res = reconstruct_standing_entities_from_live_rows(live_rows)
        self.assertEqual(res["standing_counts_by_kind_team"], {"t2:team2": 1})
        self.assertEqual(res["entities_missing_life_fields"], 1)


if __name__ == "__main__":
    unittest.main()
