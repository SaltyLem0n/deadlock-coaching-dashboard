"""Unit and integration tests for Live v2 offline trainer, calibration, and serving adapter.

All tests run strictly offline on synthetic causal match fixtures inside temporary directories.
Private fixture overrides (``_allow_fixture_min_matches``, ``_allow_external_temp_output``) are
used ONLY inside this test suite and are never exposed on the production CLI.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from deadlock_live.v2.budget import PROJECT
from deadlock_live.v2.model import (
    BundleIntegrityError,
    CoveragePolicy,
    FEATURE_GROUPS,
    FULL_FEATURE_ORDER,
    FeatureValidationError,
    FitOnlyPreprocessor,
    LiveV2ModelAdapter,
    PREPROCESSOR_MODE_HGB,
    PREPROCESSOR_MODE_LR,
    REQUIRED_FEATURE_GROUPS,
    SigmoidCalibrator,
    TEAM_A_KEY,
    TEAM_B_KEY,
    TIME_BAND_NAMES,
    assemble_causal_features,
)
from deadlock_live.v2.training import (
    CheckpointReuseError,
    ClassPriorBaseline,
    DEFAULT_MODELS_ROOT,
    FeatureVerificationError,
    FinalTestAlreadyEvaluatedError,
    InsufficientDataError,
    ProtectedPathError,
    ProtocolMismatchError,
    REPRODUCTION_MAX_ABS_TOL,
    SEMANTICS_SCHEMA_VERSION,
    SemanticsVerificationError,
    SoulLeadLogisticBaseline,
    _fit_stage_in_memory,
    assign_chronological_match_splits,
    build_arg_parser,
    evaluate_final_test,
    fit_and_select,
    freeze_protocol,
    load_and_validate_semantics_manifest,
    load_dataset,
    main as training_cli_main,
    predict_soul_lead_sign_baseline,
    reproduce_final_test,
    select_best_candidate,
    train,
    validate_version_output_dir,
)


def _make_semantics_manifest(
    *,
    synthetic_fixture: bool = True,
    death_verified: bool = True,
    clock_basis: str = "paused_adjusted_server_time",
    inventory_verified: bool = True,
) -> dict:
    return {
        "schema_version": SEMANTICS_SCHEMA_VERSION,
        "verified_at_utc": "2026-11-18T12:00:00+00:00",
        "synthetic_fixture": synthetic_fixture,
        "groups": {
            "time": {
                "verified": True,
                "verification_status": "verified",
                "source_reference": "synthetic-test-fixture:clock-spec",
                "empirical_proof": {
                    "proof_summary": "Synthetic causal test clock aligned to game_start_time.",
                    "verified_fields": ["elapsed_seconds"],
                },
            },
            "economy_kda_core": {
                "verified": True,
                "verification_status": "verified",
                "source_reference": "synthetic-test-fixture:economy-spec",
                "empirical_proof": {
                    "proof_summary": "Synthetic 12-player economy and KDA controller stats.",
                    "verified_fields": ["souls", "kills", "deaths", "assists"],
                },
            },
            "death_respawn": {
                "verified": death_verified,
                "verification_status": "verified" if death_verified else "unverified",
                "source_reference": "synthetic-test-fixture:life-state-spec",
                "clock_basis": clock_basis,
                "life_state_mapping": {"alive": [0], "dead": [2]},
                "empirical_proof": {
                    "proof_summary": "Synthetic verified life state and respawn timers.",
                    "verified_fields": ["m_lifeState", "m_flRespawnTime"],
                },
            },
            "inventory_unspent": {
                "verified": inventory_verified,
                "verification_status": "verified" if inventory_verified else "unverified",
                "source_reference": "synthetic-test-fixture:inventory-spec",
                "slot_positions_available": False,
                "inventory_encoding": {
                    "item_ids": "uint32_le",
                    "upgrade_info": "synthetic_owned_flag",
                    "catalog_source": "synthetic_shop_catalog",
                },
                "empirical_proof": {
                    "proof_summary": "Synthetic verified shop item counts, values, tiers, and unspent souls.",
                    "verified_fields": [
                        "m_vecAbilityUpgradeState__m_ItemID",
                        "m_vecAbilityUpgradeState__m_nUpgradeInfo",
                        "m_iGoldNetWorth",
                    ],
                },
            },
        },
    }


def _build_synthetic_match_record(
    *,
    match_id: int,
    start_dt: datetime,
    duration_s: int,
    team_a_win: int,
    rng: np.random.Generator,
    sample_step_s: int = 90,
    null_inventory_all: bool = False,
    constant_death_all: bool = False,
    partial_missing_inventory_rate: float = 0.0,
    patch_tag: str = "patch-2026-11",
) -> dict:
    """Create a realistic sanitized per-match JSON record matching historical.py output shape."""
    winning_team = "Team0" if team_a_win == 1 else "Team1"
    retrieved_dt = start_dt + timedelta(seconds=duration_s + 180)
    sign = 1.0 if team_a_win == 1 else -1.0

    meta_players = []
    for slot in range(12):
        team_str = "Team0" if slot < 6 else "Team1"
        side_str = TEAM_A_KEY if slot < 6 else TEAM_B_KEY
        meta_players.append({
            "team": team_str,
            "side": side_str,
            "player_slot": slot,
            "hero_id": 10 + slot,
        })

    # Causal timestamps strictly < duration_s, starting at 60s.
    obs_times = list(range(60, duration_s, sample_step_s))
    if not obs_times:
        obs_times = [max(5, duration_s // 2)]

    samples = []
    prev_souls_by_slot: dict[int, tuple[float, int]] = {}
    for obs_sec in obs_times:
        frac = obs_sec / max(float(duration_s), 1.0)
        # Signal strengthens realistically over match time with noise so models stay non-degenerate.
        advantage = sign * (650.0 + 3800.0 * frac) + float(rng.normal(0.0, 1400.0))

        players = []
        for slot in range(12):
            is_team_a = slot < 6
            team_num = 2 if is_team_a else 3
            side = TEAM_A_KEY if is_team_a else TEAM_B_KEY
            role_factor = 1.18 - 0.06 * (slot % 6)
            base_souls = int(max(300, (1200.0 + 20.0 * obs_sec) * role_factor + (0.16 * advantage if is_team_a else -0.16 * advantage) + rng.normal(0.0, 260.0)))
            kills = int(max(0, round(0.004 * obs_sec + (0.0012 * obs_sec if (is_team_a == bool(team_a_win)) else 0.0) + rng.normal(0.0, 1.0))))
            deaths = int(max(0, round(0.003 * obs_sec + (0.0012 * obs_sec if (is_team_a != bool(team_a_win)) else 0.0) + rng.normal(0.0, 1.0))))
            assists = int(max(0, round(0.005 * obs_sec + rng.normal(0.0, 1.2))))

            if constant_death_all:
                alive = True
                respawn_rem = 0.0
            else:
                # Losing side has slightly higher probability of being dead on a frame.
                dead_prob = 0.14 if (is_team_a == bool(team_a_win)) else 0.24
                alive = bool(rng.random() >= dead_prob)
                respawn_rem = 0.0 if alive else round(float(rng.uniform(5.0, 15.0 + 35.0 * frac)), 2)

            if null_inventory_all or (partial_missing_inventory_rate > 0.0 and rng.random() < partial_missing_inventory_rate):
                unspent = None
                inv_dict = {
                    "availability": "raw_unverified",
                    "owned_item_ids": None,
                    "owned_item_count": None,
                    "owned_item_value": None,
                    "tier_counts": None,
                    "unknown_item_ids": [],
                    "non_shop_ids_filtered": None,
                    "slot_positions_available": False,
                    "unresolved_reasons": ["unverified"],
                }
            else:
                t1 = int(min(4, max(0, round(1.5 + 1.5 * frac + rng.integers(0, 2)))))
                t2 = int(min(4, max(0, round(2.2 * frac + (0.4 if is_team_a == bool(team_a_win) else 0.0) + rng.integers(0, 2)))))
                t3 = int(min(3, max(0, round(max(0.0, frac - 0.25) * 2.5 + (0.4 if is_team_a == bool(team_a_win) else 0.0)))))
                t4 = int(min(2, max(0, round(max(0.0, frac - 0.55) * 2.2 + (0.3 if is_team_a == bool(team_a_win) else 0.0)))))
                owned_count = t1 + t2 + t3 + t4
                owned_value = t1 * 800 + t2 * 1600 + t3 * 3200 + t4 * 6400
                unspent = int(max(0, base_souls - owned_value + rng.integers(50, 900)))
                inv_dict = {
                    "availability": "verified",
                    "owned_item_ids": list(range(100, 100 + owned_count)),
                    "owned_item_count": owned_count,
                    "owned_item_value": owned_value,
                    "tier_counts": {"1": t1, "2": t2, "3": t3, "4": t4},
                    "unknown_item_ids": [],
                    "non_shop_ids_filtered": 4,
                    "slot_positions_available": False,
                    "unresolved_reasons": ["Numbered inventory slot positions are not established"],
                }

            players.append({
                "slot": slot,
                "entity_index": 20 + slot,
                "team": team_num,
                "side": side,
                "hero_id": 10 + slot,
                "souls": base_souls,
                "kills": kills,
                "deaths": deaths,
                "assists": assists,
                "unspent_souls": unspent,
                "pawn_linked": True,
                "pawn_entity_index": 50 + slot,
                "pawn_link_strategy": "m_hPawn_verified_hero_table",
                "pawn_observer_suspect": False,
                "life": {
                    "availability": "verified",
                    "alive": alive,
                    "respawn_remaining_s": respawn_rem,
                    "controller_health": 600 if alive else 0,
                    "pawn_health": 600 if alive else 0,
                    "pawn_life_state": 0 if alive else 2,
                    "controller_respawn_time": respawn_rem,
                    "pawn_respawn_time": respawn_rem,
                    "pawn_death_time": None,
                    "unresolved_reasons": [],
                },
                "inventory": inv_dict,
            })

        # Compute flat features matching historical._compute_features (leaving tier counts to be
        # derived by the shared assembler from verified players[].inventory.tier_counts).
        feat: dict = {
            "elapsed_seconds": float(obs_sec),
            "is_paused": 0,
        }
        for side, tnum in ((TEAM_A_KEY, 2), (TEAM_B_KEY, 3)):
            roster = sorted((p for p in players if p["team"] == tnum), key=lambda p: (-p["souls"], p["slot"]))
            for col in ("souls", "kills", "deaths", "assists"):
                feat[f"{side}_{col}"] = sum(p[col] for p in roster)
            total_s = feat[f"{side}_souls"]
            feat[f"{side}_soul_spread"] = roster[0]["souls"] - roster[-1]["souls"]
            for rank, p in enumerate(roster, 1):
                feat[f"{side}_rank_{rank}_souls"] = p["souls"]
                feat[f"{side}_rank_{rank}_soul_share"] = round(p["souls"] / total_s, 8) if total_s else None
                prev_info = prev_souls_by_slot.get(p["slot"])
                if prev_info is not None and obs_sec >= 180 and obs_sec > prev_info[0]:
                    dt = obs_sec - prev_info[0]
                    feat[f"{side}_rank_{rank}_soul_growth_per_minute"] = round((p["souls"] - prev_info[1]) * 60.0 / dt, 6)
                else:
                    feat[f"{side}_rank_{rank}_soul_growth_per_minute"] = None

            unsp = [p["unspent_souls"] for p in roster if p["unspent_souls"] is not None]
            feat[f"{side}_unspent_souls_known_count"] = len(unsp)
            feat[f"{side}_unspent_souls"] = sum(unsp) if len(unsp) == 6 else None

            alive_ps = [p for p in roster if p["life"]["alive"] is True]
            dead_ps = [p for p in roster if p["life"]["alive"] is False]
            feat[f"{side}_alive_known_count"] = 6
            feat[f"{side}_alive_count"] = len(alive_ps)
            feat[f"{side}_dead_count"] = len(dead_ps)
            feat[f"{side}_dead_unavailable_souls"] = sum(p["souls"] for p in dead_ps)
            feat[f"{side}_respawn_total_s"] = round(sum(float(p["life"]["respawn_remaining_s"]) for p in dead_ps), 3)

            inv_ver = [p for p in roster if p["inventory"]["availability"] == "verified"]
            feat[f"{side}_inventory_known_count"] = len(inv_ver)
            if len(inv_ver) == 6:
                feat[f"{side}_owned_item_count"] = sum(p["inventory"]["owned_item_count"] for p in roster)
                feat[f"{side}_owned_item_value"] = sum(p["inventory"]["owned_item_value"] for p in roster)
            else:
                feat[f"{side}_owned_item_count"] = None
                feat[f"{side}_owned_item_value"] = None

        for col in ("souls", "kills", "deaths", "assists"):
            feat[f"{col}_difference"] = feat[f"team_a_{col}"] - feat[f"team_b_{col}"]
        feat["alive_count_difference"] = feat["team_a_alive_count"] - feat["team_b_alive_count"]
        feat["dead_unavailable_souls_difference"] = (
            feat["team_a_dead_unavailable_souls"] - feat["team_b_dead_unavailable_souls"]
        )
        if feat["team_a_owned_item_value"] is not None and feat["team_b_owned_item_value"] is not None:
            feat["owned_item_value_difference"] = feat["team_a_owned_item_value"] - feat["team_b_owned_item_value"]
        else:
            feat["owned_item_value_difference"] = None

        for p in players:
            prev_souls_by_slot[p["slot"]] = (float(obs_sec), int(p["souls"]))

        samples.append({
            "match_id": match_id,
            "tick": int(obs_sec * 64),
            "observed_seconds": float(obs_sec),
            "paused": False,
            "players": players,
            "features": feat,
        })

    return {
        "match_id": match_id,
        "collected_at_utc": retrieved_dt.isoformat(),
        "strategy": "asof",
        "metadata": {
            "match_id": match_id,
            "start_time_utc": start_dt.isoformat(),
            "duration_s": duration_s,
            "game_mode": "Normal",
            "match_mode": "Ranked",
            "match_outcome": "TeamWin",
            "winning_team": winning_team,
            "team_a_win": team_a_win,
            "not_scored": False,
            "average_badge": 72,
            "version_info": {"patch": patch_tag},
            "distinct_accounts": True,
            "retrieved_at_utc": retrieved_dt.isoformat(),
            "players": meta_players,
        },
        "samples": samples,
    }


def _write_synthetic_dataset(
    dataset_dir: Path,
    *,
    n_matches: int = 40,
    seed: int = 123,
    null_inventory_all: bool = False,
    constant_death_all: bool = False,
    partial_missing_inventory_rate: float = 0.0,
    tie_indices: tuple[int, ...] = (),
) -> list[dict]:
    """Write ``n_matches`` chronological synthetic ranked matches covering short (<20m) and >30m bands."""
    dataset_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    base_time = datetime(2026, 11, 1, 12, 0, 0, tzinfo=UTC)
    # Mix durations across <15m, 15-20m, 20-30m, and >30m so ALL 5 time bands have matches in every split.
    duration_cycle = (840, 1080, 1560, 2160, 2280, 960, 1680, 2400)
    records: list[dict] = []

    tie_time = base_time + timedelta(hours=23)
    for idx in range(n_matches):
        mid = 900000 + idx
        start_dt = tie_time if idx in tie_indices else (base_time + timedelta(hours=idx))
        duration_s = duration_cycle[idx % len(duration_cycle)]
        label = idx % 2  # balanced alternating labels ensure both classes in every chronological split
        rec = _build_synthetic_match_record(
            match_id=mid,
            start_dt=start_dt,
            duration_s=duration_s,
            team_a_win=label,
            rng=rng,
            sample_step_s=120,
            null_inventory_all=null_inventory_all,
            constant_death_all=constant_death_all,
            partial_missing_inventory_rate=partial_missing_inventory_rate,
            patch_tag="patch-2026-11a" if idx < n_matches // 2 else "patch-2026-11b",
        )
        (dataset_dir / f"{mid}.json").write_text(json.dumps(rec), encoding="utf-8")
        records.append(rec)
    return records


class TestLiveV2TrainingAndAdapter(unittest.TestCase):
    """Test suite verifying Live v2 data hygiene, causal training, calibration, and serving gates."""

    def test_load_dataset_eligibility_includes_short_games_and_enforces_min500(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds_dir = Path(tmp) / "matches"
            recs = _write_synthetic_dataset(ds_dir, n_matches=12, seed=11)

            # Add an ineligible non-ranked match, an incomplete match, a PII-leaking match, and a bad-label match.
            bad_mode = json.loads(json.dumps(recs[0]))
            bad_mode["match_id"] = 990001
            bad_mode["metadata"]["match_id"] = 990001
            bad_mode["metadata"]["match_mode"] = "Unranked"
            (ds_dir / "990001.json").write_text(json.dumps(bad_mode), encoding="utf-8")

            bad_pii = json.loads(json.dumps(recs[0]))
            bad_pii["match_id"] = 990002
            bad_pii["metadata"]["match_id"] = 990002
            bad_pii["metadata"]["players"][0]["account_id"] = 123456
            (ds_dir / "990002.json").write_text(json.dumps(bad_pii), encoding="utf-8")

            bad_incomplete = json.loads(json.dumps(recs[0]))
            bad_incomplete["match_id"] = 990003
            bad_incomplete["metadata"]["match_id"] = 990003
            bad_incomplete["metadata"]["retrieved_at_utc"] = bad_incomplete["metadata"]["start_time_utc"]
            (ds_dir / "990003.json").write_text(json.dumps(bad_incomplete), encoding="utf-8")

            bad_label = json.loads(json.dumps(recs[0]))
            bad_label["match_id"] = 990004
            bad_label["metadata"]["match_id"] = 990004
            bad_label["metadata"]["winning_team"] = "Team0"
            bad_label["metadata"]["team_a_win"] = 0
            (ds_dir / "990004.json").write_text(json.dumps(bad_label), encoding="utf-8")

            # Production default requires >= 500 matches.
            with self.assertRaises(InsufficientDataError):
                load_dataset(ds_dir)

            # With private test threshold, loads 12 eligible matches INCLUDING short (<20m) games.
            ds = load_dataset(ds_dir, min_unique_matches=10)
            self.assertEqual(ds.n_unique_matches, 12)
            self.assertEqual(len(ds.rejected_matches), 4)
            self.assertGreater(ds.short_game_count_lt_20m, 0)
            self.assertGreater(ds.long_game_count_ge_20m, 0)
            for match in ds.matches:
                expected_label = 1 if match.winning_team == "Team0" else 0
                self.assertEqual(match.team_a_win, expected_label)
                self.assertTrue(all(t < match.duration_s for t in match.observed_seconds))

    def test_forbidden_fields_non_causal_timestamps_and_zero_fabrication_fail_closed(self) -> None:
        rng = np.random.default_rng(7)
        rec = _build_synthetic_match_record(
            match_id=800001,
            start_dt=datetime(2026, 11, 5, 10, 0, 0, tzinfo=UTC),
            duration_s=1500,
            team_a_win=1,
            rng=rng,
        )
        valid_sample = rec["samples"][2]
        assembled = assemble_causal_features(valid_sample, duration_s=1500, strict=True)
        self.assertEqual(assembled.observed_seconds, valid_sample["observed_seconds"])
        # Shared assembler derives verified inventory tier counts from players[].inventory.tier_counts.
        self.assertIsNotNone(assembled.features["team_a_owned_tier_1_count"])
        self.assertIsNotNone(assembled.features["owned_tier_3_plus_difference"])

        forbidden_examples = (
            ("team_a_win", 1),
            ("winning_team", "Team0"),
            ("match_id", 800001),
            ("duration_s", 1500),
            ("remaining_duration", 300),
            ("final_souls", 50000),
            ("future_kills", 12),
            ("manual_roles", "m1_carry"),
            ("coach_item_targets", 2),
            ("core_item_milestones", 1),
            ("account_id", 9999),
        )
        for bad_key, bad_val in forbidden_examples:
            bad = json.loads(json.dumps(valid_sample))
            bad["features"][bad_key] = bad_val
            with self.assertRaises(FeatureValidationError, msg=f"Failed to reject forbidden key {bad_key}"):
                assemble_causal_features(bad, duration_s=1500, strict=True)

        # Unknown extra key rejected in strict mode.
        stray = json.loads(json.dumps(valid_sample))
        stray["features"]["unexpected_custom_column"] = 42
        with self.assertRaises(FeatureValidationError):
            assemble_causal_features(stray, duration_s=1500, strict=True)

        # Non-causal timestamp (elapsed_seconds >= duration_s) rejected.
        post_game = json.loads(json.dumps(valid_sample))
        post_game["observed_seconds"] = 1500.0
        post_game["features"]["elapsed_seconds"] = 1500.0
        with self.assertRaises(FeatureValidationError):
            assemble_causal_features(post_game, duration_s=1500, strict=True)

        # Fabricating 0 inventory when players snapshot is raw_unverified fails closed.
        fabricated_zero = json.loads(json.dumps(valid_sample))
        fabricated_zero["players"][0]["inventory"]["availability"] = "raw_unverified"
        fabricated_zero["players"][0]["inventory"]["owned_item_count"] = None
        fabricated_zero["features"]["team_a_owned_item_count"] = 0
        with self.assertRaises(FeatureValidationError):
            assemble_causal_features(fabricated_zero, duration_s=1500, strict=True)

    def test_match_grouped_chronological_splits_and_boundary_tie_policies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds_dir = Path(tmp) / "matches"
            # Place a 3-match timestamp tie right across the 60% fit|tune boundary (indices 23, 24, 25 of 40).
            _write_synthetic_dataset(ds_dir, n_matches=40, seed=21, tie_indices=(23, 24, 25))
            ds = load_dataset(ds_dir, min_unique_matches=20)
            by_id = ds.matches_by_id()

            # Policy 1: group_ties keeps the equal-timestamp tie group wholly inside ONE split.
            grouped = assign_chronological_match_splits(ds.matches, tie_policy="group_ties")
            self.assertEqual(grouped.tie_policy_applied, "group_ties")
            self.assertEqual(grouped.boundary_summary["boundary_ties"], [])
            tied_mids = (900023, 900024, 900025)
            tied_splits = {grouped.match_to_split[mid] for mid in tied_mids}
            self.assertEqual(len(tied_splits), 1)

            # Verify zero match overlap and strict chronological order across all 4 splits.
            all_ids = [mid for ids in grouped.splits.values() for mid in ids]
            self.assertEqual(len(all_ids), len(set(all_ids)))
            self.assertEqual(len(all_ids), 40)
            for left, right in (("fit", "tune"), ("tune", "calibrate"), ("calibrate", "test")):
                max_left = max(by_id[m].start_epoch_s for m in grouped.splits[left])
                min_right = min(by_id[m].start_epoch_s for m in grouped.splits[right])
                self.assertLess(max_left, min_right)

            # Policy 2: deterministic_order documents the exact boundary tie group transparently.
            det = assign_chronological_match_splits(ds.matches, tie_policy="deterministic_order")
            self.assertEqual(det.tie_policy_applied, "deterministic_order")
            self.assertEqual(len(det.boundary_summary["boundary_ties"]), 1)
            self.assertEqual(det.boundary_summary["boundary_ties"][0]["boundary"], "fit|tune")

    def test_match_balanced_weights_prevent_long_match_domination(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds_dir = Path(tmp) / "matches"
            ds_dir.mkdir(parents=True, exist_ok=True)
            rng = np.random.default_rng(55)
            t0 = datetime(2026, 11, 2, 12, 0, 0, tzinfo=UTC)

            # Match 1: short winning game (600s, step 120s -> ~5 frames).
            short_win = _build_synthetic_match_record(
                match_id=700001, start_dt=t0, duration_s=600, team_a_win=1, rng=rng, sample_step_s=120
            )
            # Match 2: long losing game (3600s, step 120s -> ~30 frames).
            long_loss = _build_synthetic_match_record(
                match_id=700002, start_dt=t0 + timedelta(hours=1), duration_s=3600, team_a_win=0, rng=rng, sample_step_s=120
            )
            (ds_dir / "700001.json").write_text(json.dumps(short_win), encoding="utf-8")
            (ds_dir / "700002.json").write_text(json.dumps(long_loss), encoding="utf-8")

            ds = load_dataset(ds_dir, min_unique_matches=2)
            split = ds.build_split_data("fit", [700001, 700002], FULL_FEATURE_ORDER)
            short_mask = split.match_ids == 700001
            long_mask = split.match_ids == 700002
            self.assertGreater(int(np.sum(long_mask)), int(np.sum(short_mask)) * 4)
            self.assertAlmostEqual(float(np.sum(split.weights_match_balanced[short_mask])), 1.0, places=10)
            self.assertAlmostEqual(float(np.sum(split.weights_match_balanced[long_mask])), 1.0, places=10)

            prior = ClassPriorBaseline().fit(split.y, split.weights_match_balanced)
            self.assertAlmostEqual(prior.prior_prob_, 0.5, places=10)

    def test_fit_only_preprocessing_no_zero_imputation_and_no_split_leakage(self) -> None:
        X_fit = np.array(
            [
                [600.0, 12.0, 24000.0],
                [900.0, 18.0, 36000.0],
                [1200.0, np.nan, 48000.0],
                [1500.0, 24.0, np.nan],
            ],
            dtype=np.float64,
        )
        w_fit = np.array([1.0, 1.0, 1.0, 1.0], dtype=np.float64)
        X_val_with_missing = np.array([[1000.0, np.nan, np.nan]], dtype=np.float64)

        # LR mode: imputes missing with fit-only weighted median (18.0 and 36000.0, NOT 0.0!) + indicator == 1.0.
        lr_prep = FitOnlyPreprocessor(("elapsed_seconds", "team_a_owned_item_count", "team_a_owned_item_value"), mode=PREPROCESSOR_MODE_LR)
        lr_prep.fit(X_fit, sample_weight=w_fit)
        self.assertAlmostEqual(float(lr_prep.medians_[1]), 18.0, places=8)
        self.assertAlmostEqual(float(lr_prep.medians_[2]), 36000.0, places=8)
        transformed_lr = lr_prep.transform(X_val_with_missing)
        self.assertEqual(transformed_lr.shape, (1, 6))
        self.assertFalse(np.isnan(transformed_lr).any())
        # Missing indicators for cols 1 and 2 must be 1.0, col 0 must be 0.0.
        self.assertEqual(transformed_lr[0, 3], 0.0)
        self.assertEqual(transformed_lr[0, 4], 1.0)
        self.assertEqual(transformed_lr[0, 5], 1.0)
        # Imputed scaled value must reflect fit median (18.0), NOT zero!
        expected_scaled_col1 = (18.0 - float(lr_prep.means_[1])) / float(lr_prep.stds_[1])
        zero_scaled_col1 = (0.0 - float(lr_prep.means_[1])) / float(lr_prep.stds_[1])
        self.assertAlmostEqual(float(transformed_lr[0, 1]), expected_scaled_col1, places=10)
        self.assertNotAlmostEqual(float(transformed_lr[0, 1]), zero_scaled_col1, places=2)

        # HGB mode: preserves np.nan natively (never replaces unknown inventory with 0.0) + missing indicators.
        hgb_prep = FitOnlyPreprocessor(("elapsed_seconds", "team_a_owned_item_count", "team_a_owned_item_value"), mode=PREPROCESSOR_MODE_HGB)
        hgb_prep.fit(X_fit, sample_weight=w_fit)
        transformed_hgb = hgb_prep.transform(X_val_with_missing)
        self.assertTrue(np.isnan(transformed_hgb[0, 1]))
        self.assertTrue(np.isnan(transformed_hgb[0, 2]))
        self.assertEqual(transformed_hgb[0, 3], 0.0)
        self.assertEqual(transformed_hgb[0, 4], 1.0)
        self.assertEqual(transformed_hgb[0, 5], 1.0)

        # All-null column in fit fails closed.
        X_all_null = np.array([[600.0, np.nan], [900.0, np.nan]], dtype=np.float64)
        with self.assertRaises(FeatureValidationError):
            FitOnlyPreprocessor(("elapsed_seconds", "team_a_owned_item_count"), mode=PREPROCESSOR_MODE_LR).fit(X_all_null)

    def test_missing_semantics_and_missing_or_constant_feature_groups_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. Missing semantics manifest file fails closed.
            with self.assertRaises(SemanticsVerificationError):
                load_and_validate_semantics_manifest(root / "does_not_exist.json")

            # 2. Unverified death_respawn / unverified clock_basis fails closed.
            with self.assertRaises(SemanticsVerificationError):
                load_and_validate_semantics_manifest(_make_semantics_manifest(death_verified=False), allow_synthetic_fixture=True)
            with self.assertRaises(SemanticsVerificationError):
                load_and_validate_semantics_manifest(_make_semantics_manifest(clock_basis="unverified"), allow_synthetic_fixture=True)

            # 3. Synthetic fixture semantics manifest refused in production mode.
            with self.assertRaises(SemanticsVerificationError):
                load_and_validate_semantics_manifest(_make_semantics_manifest(synthetic_fixture=True), allow_synthetic_fixture=False)

            # 4. Dataset with 100% null inventory_unspent fails closed during freeze/train.
            null_inv_dir = root / "null_inv_ds"
            _write_synthetic_dataset(null_inv_dir, n_matches=24, seed=31, null_inventory_all=True)
            with self.assertRaises(FeatureVerificationError):
                train(
                    dataset_dir=null_inv_dir,
                    semantics_manifest=_make_semantics_manifest(synthetic_fixture=True),
                    version_dir=root / "v_null_inv",
                    model_version="v-null-inv",
                    n_bootstrap=20,
                    _allow_fixture_min_matches=20,
                    _allow_external_temp_output=True,
                )

            # 5. Dataset with constant (no usable variation) death_respawn fails closed.
            const_death_dir = root / "const_death_ds"
            _write_synthetic_dataset(const_death_dir, n_matches=24, seed=32, constant_death_all=True)
            with self.assertRaises(FeatureVerificationError):
                train(
                    dataset_dir=const_death_dir,
                    semantics_manifest=_make_semantics_manifest(synthetic_fixture=True),
                    version_dir=root / "v_const_death",
                    model_version="v-const-death",
                    n_bootstrap=20,
                    _allow_fixture_min_matches=20,
                    _allow_external_temp_output=True,
                )

    def test_candidate_tie_breaking_favors_lr_then_deterministic_complexity(self) -> None:
        tied_lr_vs_hgb = [
            {
                "candidate_id": "hgb_leaves_15",
                "model_family": "hist_gradient_boosting",
                "family_tie_rank": 1,
                "complexity_rank": 0,
                "tune_metrics": {"match_balanced": {"brier": 0.18000000}},
            },
            {
                "candidate_id": "lr_c_10.0",
                "model_family": "logistic_regression",
                "family_tie_rank": 0,
                "complexity_rank": 2,
                "tune_metrics": {"match_balanced": {"brier": 0.18000000}},
            },
            {
                "candidate_id": "lr_c_0.1",
                "model_family": "logistic_regression",
                "family_tie_rank": 0,
                "complexity_rank": 0,
                "tune_metrics": {"match_balanced": {"brier": 0.18000000}},
            },
        ]
        chosen = select_best_candidate(tied_lr_vs_hgb)
        self.assertEqual(chosen["candidate_id"], "lr_c_0.1")

        tied_hgb = [
            {
                "candidate_id": "hgb_leaves_31",
                "model_family": "hist_gradient_boosting",
                "family_tie_rank": 1,
                "complexity_rank": 1,
                "tune_metrics": {"match_balanced": {"brier": 0.15000000}},
            },
            {
                "candidate_id": "hgb_leaves_15",
                "model_family": "hist_gradient_boosting",
                "family_tie_rank": 1,
                "complexity_rank": 0,
                "tune_metrics": {"match_balanced": {"brier": 0.15000000}},
            },
            {
                "candidate_id": "lr_c_1.0",
                "model_family": "logistic_regression",
                "family_tie_rank": 0,
                "complexity_rank": 1,
                "tune_metrics": {"match_balanced": {"brier": 0.17000000}},
            },
        ]
        chosen_hgb = select_best_candidate(tied_hgb)
        self.assertEqual(chosen_hgb["candidate_id"], "hgb_leaves_15")

    def test_calibration_isolation_and_zero_test_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ds_a = root / "ds_a"
            ds_b = root / "ds_b"
            recs = _write_synthetic_dataset(ds_a, n_matches=40, seed=42)
            ds_b.mkdir(parents=True, exist_ok=True)
            for rec in recs:
                (ds_b / f"{rec['match_id']}.json").write_text(json.dumps(rec), encoding="utf-8")

            manifest = _make_semantics_manifest(synthetic_fixture=True)
            frozen_a = freeze_protocol(
                dataset_dir=ds_a,
                semantics_manifest=manifest,
                version_dir=root / "v_a",
                model_version="v-cal-iso-a",
                _allow_fixture_min_matches=20,
                _allow_external_temp_output=True,
            )

            # Mutate ONLY calibrate partition (flip labels on calibrate matches) AND regenerate test partition
            # with completely different features and flipped labels while preserving valid causal schema.
            cal_ids = set(frozen_a["split_manifest"]["splits"]["calibrate"])
            test_ids = set(frozen_a["split_manifest"]["splits"]["test"])
            for mid in cal_ids:
                p = ds_b / f"{mid}.json"
                obj = json.loads(p.read_text(encoding="utf-8"))
                flipped = 1 - obj["metadata"]["team_a_win"]
                obj["metadata"]["team_a_win"] = flipped
                obj["metadata"]["winning_team"] = "Team0" if flipped == 1 else "Team1"
                p.write_text(json.dumps(obj), encoding="utf-8")
            alt_rng = np.random.default_rng(9999)
            for mid in test_ids:
                p = ds_b / f"{mid}.json"
                obj = json.loads(p.read_text(encoding="utf-8"))
                start_dt = datetime.fromisoformat(obj["metadata"]["start_time_utc"])
                flipped = 1 - obj["metadata"]["team_a_win"]
                rebuilt = _build_synthetic_match_record(
                    match_id=mid,
                    start_dt=start_dt,
                    duration_s=int(obj["metadata"]["duration_s"]),
                    team_a_win=flipped,
                    rng=alt_rng,
                    sample_step_s=120,
                )
                p.write_text(json.dumps(rebuilt), encoding="utf-8")

            loaded_a = load_dataset(ds_a, min_unique_matches=20)
            loaded_b = load_dataset(ds_b, min_unique_matches=20)
            fit_a = _fit_stage_in_memory(dataset=loaded_a, frozen_protocol=frozen_a, seed=42)
            fit_b = _fit_stage_in_memory(dataset=loaded_b, frozen_protocol=frozen_a, seed=42)

            # Fit & tune stages MUST be bit-for-bit identical despite calibrate & test mutations!
            self.assertEqual(fit_a["selected_spec"].candidate_id, fit_b["selected_spec"].candidate_id)
            np.testing.assert_array_equal(fit_a["selected_preprocessor"].medians_, fit_b["selected_preprocessor"].medians_)
            np.testing.assert_array_equal(fit_a["selected_preprocessor"].means_, fit_b["selected_preprocessor"].means_)
            np.testing.assert_array_equal(fit_a["selected_preprocessor"].stds_, fit_b["selected_preprocessor"].stds_)

            # Uncalibrated predictions on fit split must be identical, while calibrator parameters MUST differ!
            fit_ids = frozen_a["split_manifest"]["splits"]["fit"]
            probe_X = loaded_a.build_split_data("fit", fit_ids, FULL_FEATURE_ORDER).X
            raw_a = fit_a["selected_estimator"].predict_proba(fit_a["selected_preprocessor"].transform(probe_X))
            raw_b = fit_b["selected_estimator"].predict_proba(fit_b["selected_preprocessor"].transform(probe_X))
            np.testing.assert_array_equal(raw_a, raw_b)
            cal_a = fit_a["selected_calibrator"]
            cal_b = fit_b["selected_calibrator"]
            self.assertTrue(
                abs(cal_a.slope_ - cal_b.slope_) > 1e-3 or abs(cal_a.intercept_ - cal_b.intercept_) > 1e-3,
                "Expected calibrator parameters to change when calibration partition labels flipped",
            )

    def test_soul_lead_baselines_return_exact_half_on_tie(self) -> None:
        diffs = np.array([-3000.0, -500.0, 0.0, 500.0, 3000.0], dtype=np.float64)
        y = np.array([0, 0, 1, 1, 1], dtype=np.int64)
        w = np.ones_like(diffs)

        sign_probs = predict_soul_lead_sign_baseline(diffs)
        self.assertEqual(sign_probs.tolist(), [0.0, 0.0, 0.5, 1.0, 1.0])

        log_base = SoulLeadLogisticBaseline().fit(diffs, y, w)
        log_probs = log_base.predict_proba(diffs)
        self.assertEqual(float(log_probs[2]), 0.5)
        self.assertLess(float(log_probs[0]), 0.5)
        self.assertGreater(float(log_probs[4]), 0.5)

    def test_baseline_and_manifest_roundtrip_preserve_exact_float_contract(self) -> None:
        """Verify learned baseline/calibrator/preprocessor/policy params round-trip through JSON with zero drift."""
        # Non-terminating decimal weighted class prior (7 / 13) catches any 6-8 digit rounding drift.
        y_prior = np.array([1, 1, 0, 0], dtype=np.int64)
        w_prior = np.array([3.0, 4.0, 2.0, 4.0], dtype=np.float64)
        prior_orig = ClassPriorBaseline().fit(y_prior, w_prior)
        prior_json = json.loads(json.dumps(prior_orig.to_manifest_dict()))
        prior_rt = ClassPriorBaseline.from_manifest_dict(prior_json)
        self.assertEqual(prior_rt.prior_prob_, prior_orig.prior_prob_)
        np.testing.assert_array_equal(prior_rt.predict_proba(5), prior_orig.predict_proba(5))

        # SoulLeadLogisticBaseline with irrational RMS scale and fitted slope catches scale/slope truncation drift.
        rng = np.random.default_rng(2026)
        train_diffs = rng.normal(0.0, 4123.7, size=120)
        train_y = (train_diffs + rng.normal(0.0, 2800.0, size=120) > 0.0).astype(np.int64)
        train_w = rng.uniform(0.05, 0.5, size=120)
        soul_orig = SoulLeadLogisticBaseline().fit(train_diffs, train_y, train_w)
        soul_json = json.loads(json.dumps(soul_orig.to_manifest_dict()))
        soul_rt = SoulLeadLogisticBaseline.from_manifest_dict(soul_json)
        self.assertEqual(soul_rt.scale_, soul_orig.scale_)
        self.assertEqual(soul_rt.slope_, soul_orig.slope_)
        self.assertEqual(soul_rt.l2_reg, soul_orig.l2_reg)
        self.assertEqual(soul_rt.clip_eps, soul_orig.clip_eps)

        eval_diffs = np.array([-18500.0, -4321.5, -1.0, 0.0, 1.0, 4321.5, 18500.0], dtype=np.float64)
        p_orig = soul_orig.predict_proba(eval_diffs)
        p_rt = soul_rt.predict_proba(eval_diffs)
        self.assertEqual(float(np.max(np.abs(p_orig - p_rt))), 0.0)
        self.assertEqual(float(p_rt[3]), 0.5)

        # SigmoidCalibrator, FitOnlyPreprocessor, and CoveragePolicy preserve full exact float precision in JSON.
        raw_cal = np.clip(rng.uniform(0.05, 0.95, size=80), 1e-6, 1.0 - 1e-6)
        y_cal = (raw_cal + rng.normal(0.0, 0.25, size=80) > 0.5).astype(np.int64)
        w_cal = rng.uniform(0.1, 1.0, size=80)
        cal = SigmoidCalibrator().fit(raw_cal, y_cal, sample_weight=w_cal)
        cal_json = json.loads(json.dumps(cal.to_manifest_dict()))
        self.assertEqual(cal_json["slope"], cal.slope_)
        self.assertEqual(cal_json["intercept"], cal.intercept_)
        self.assertEqual(cal_json["fit_weight_sum"], cal.fit_weight_sum_)

        X_prep = np.column_stack([rng.normal(123.456789, 17.3, size=30), rng.normal(5000.1, 912.7, size=30)])
        prep = FitOnlyPreprocessor(("elapsed_seconds", "souls_difference"), mode=PREPROCESSOR_MODE_LR).fit(
            X_prep, sample_weight=rng.uniform(0.1, 1.0, size=30)
        )
        prep_json = json.loads(json.dumps(prep.to_manifest_dict()))
        self.assertEqual(prep_json["per_feature_fit_stats"]["elapsed_seconds"]["fit_median"], float(prep.medians_[0]))
        self.assertEqual(prep_json["per_feature_fit_stats"]["elapsed_seconds"]["fit_mean"], float(prep.means_[0]))
        self.assertEqual(prep_json["per_feature_fit_stats"]["elapsed_seconds"]["fit_std"], float(prep.stds_[0]))

        policy = CoveragePolicy(
            min_observed_seconds=0.0,
            max_trained_observed_seconds=2395.123456,
            p99_trained_observed_seconds=2210.987654,
            trained_time_band_matches={"0-9": 10, "9-15": 10, "15-20": 8, "20-30": 6, "30+": 4},
        )
        policy_rt = CoveragePolicy.from_dict(json.loads(json.dumps(policy.to_dict())))
        self.assertEqual(policy_rt, policy)

    def test_end_to_end_train_guards_reproduction_and_serving_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ds_dir = root / "matches"
            recs = _write_synthetic_dataset(
                ds_dir,
                n_matches=40,
                seed=77,
                partial_missing_inventory_rate=0.05,
            )
            sem_path = root / "verified_semantics.json"
            sem_path.write_text(json.dumps(_make_semantics_manifest(synthetic_fixture=True)), encoding="utf-8")
            ver_dir = root / "live_v2_test_version"

            summary = train(
                dataset_dir=ds_dir,
                semantics_manifest=sem_path,
                version_dir=ver_dir,
                model_version="v2-test-001",
                n_bootstrap=40,
                _allow_fixture_min_matches=20,
                _allow_external_temp_output=True,
            )
            self.assertEqual(summary["release_status"], "synthetic_test_fixture_only")

            # Verify required exported artifacts exist.
            for fname in (
                "frozen_protocol.json",
                "candidate_selection.json",
                "model_bundle.joblib",
                "ablation_without_death_respawn.joblib",
                "ablation_without_inventory.joblib",
                "model_manifest.json",
                "final_test_receipt.json",
                "MODEL_CARD.md",
            ):
                self.assertTrue((ver_dir / fname).exists(), f"Missing exported artifact: {fname}")

            manifest = json.loads((ver_dir / "model_manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(manifest["production_approved"])
            self.assertTrue(manifest["final_test_evaluated"])
            self.assertEqual(manifest["feature_order"], list(FULL_FEATURE_ORDER))

            receipt = json.loads((ver_dir / "final_test_receipt.json").read_text(encoding="utf-8"))
            for key in (
                "full_calibrated",
                "full_uncalibrated",
                "baseline_class_prior",
                "baseline_soul_lead_logistic",
                "baseline_soul_lead_sign",
                "ablation_without_death_respawn",
                "ablation_without_inventory",
            ):
                self.assertIn(key, receipt["evaluations"])
                ev = receipt["evaluations"][key]
                self.assertEqual(len(ev["calibration_10_bins"]["bins"]), 10)
                self.assertEqual(
                    sum(b["row_count"] for b in ev["calibration_10_bins"]["bins"]),
                    receipt["test_prediction_count"],
                )
                for band in TIME_BAND_NAMES:
                    self.assertIn(band, ev["time_bands"])

            # Verify continuous >20m test coverage in 20-30 and 30+ bands as well as <20m bands.
            band_matches = receipt["validity_assessment"]["test_time_band_unique_matches"]
            for band in TIME_BAND_NAMES:
                self.assertGreater(band_matches[band], 0, f"Expected test matches in band {band}")

            # Verify complement identity on every saved test prediction.
            self.assertEqual(len(receipt["test_predictions"]), receipt["test_prediction_count"])
            for pred_row in receipt["test_predictions"]:
                self.assertAlmostEqual(
                    pred_row["prob_team_a_full"] + pred_row["prob_team_b_full"],
                    1.0,
                    places=9,
                )

            # Guard 1: Candidate checkpoint reuse fails closed.
            with self.assertRaises(CheckpointReuseError):
                train(
                    dataset_dir=ds_dir,
                    semantics_manifest=sem_path,
                    version_dir=ver_dir,
                    model_version="v2-test-001",
                    n_bootstrap=20,
                    _allow_fixture_min_matches=20,
                    _allow_external_temp_output=True,
                )
            with self.assertRaises(CheckpointReuseError):
                fit_and_select(
                    dataset_dir=ds_dir,
                    semantics_manifest=sem_path,
                    version_dir=ver_dir,
                    _allow_fixture_min_matches=20,
                    _allow_external_temp_output=True,
                )

            # Guard 2: Final test cannot be re-evaluated in place.
            with self.assertRaises(FinalTestAlreadyEvaluatedError):
                evaluate_final_test(
                    dataset_dir=ds_dir,
                    version_dir=ver_dir,
                    n_bootstrap=40,
                    _allow_fixture_min_matches=20,
                    _allow_external_temp_output=True,
                )

            # Guard 3: Strict deterministic reproduction passes with exact parity across all models & baselines.
            repro = reproduce_final_test(
                dataset_dir=ds_dir,
                semantics_manifest=sem_path,
                version_dir=ver_dir,
                _allow_fixture_min_matches=20,
                _allow_external_temp_output=True,
            )
            self.assertTrue(repro["deterministic_parity_passed"])
            self.assertLessEqual(repro["max_abs_prediction_diff"], REPRODUCTION_MAX_ABS_TOL)
            self.assertIn("max_abs_diff_by_key", repro)
            self.assertIn("parameter_abs_diffs", repro)
            for key, diff in repro["max_abs_diff_by_key"].items():
                self.assertLessEqual(diff, REPRODUCTION_MAX_ABS_TOL, f"Prediction drift on {key}: {diff}")
            for pkey, pdiff in repro["parameter_abs_diffs"].items():
                self.assertLessEqual(pdiff, REPRODUCTION_MAX_ABS_TOL, f"Parameter drift on {pkey}: {pdiff}")
            self.assertTrue((ver_dir / "reproduction_receipt.json").exists())

            # Serving adapter: load bundle, verify complement, continuous >20m, and availability/time gates.
            adapter = LiveV2ModelAdapter.load(ver_dir / "model_bundle.joblib")
            # Pick a long match with samples both <20m and >30m (e.g. duration 2400s).
            long_rec = next(r for r in recs if r["metadata"]["duration_s"] >= 2280)
            early_sample = long_rec["samples"][0]  # 60s (< 180s, so soul_growth_per_minute is legitimately None!)
            late_sample = next(s for s in long_rec["samples"] if s["observed_seconds"] >= 1800)  # 30+ band!

            # Make sure late_sample has full verified inventory for full-gate test.
            if late_sample["features"].get("team_a_owned_item_count") is None or late_sample["features"].get("team_b_owned_item_count") is None:
                late_sample = next(
                    s for r in recs if r["metadata"]["duration_s"] >= 2160
                    for s in r["samples"]
                    if s["observed_seconds"] >= 1800
                    and s["features"].get("team_a_owned_item_count") is not None
                    and s["features"].get("team_b_owned_item_count") is not None
                )

            res_a = adapter.predict(late_sample, coached_team=TEAM_A_KEY)
            res_b = adapter.predict(late_sample, coached_team="The Archmother")
            self.assertTrue(res_a.available)
            self.assertEqual(res_a.time_band, "30+")
            self.assertEqual(res_a.model_version, "v2-test-001")
            self.assertEqual(res_a.coverage_status, "full")
            self.assertFalse(hasattr(res_a, "predicted_class"))
            self.assertIsNotNone(res_a.prob_team_a)
            self.assertIsNotNone(res_a.prob_team_b)
            assert res_a.prob_team_a is not None and res_a.prob_team_b is not None
            self.assertAlmostEqual(res_a.prob_team_a + res_a.prob_team_b, 1.0, places=12)
            self.assertAlmostEqual(res_a.prob_coached_team, res_a.prob_team_a, places=12)
            self.assertAlmostEqual(res_b.prob_coached_team, res_a.prob_team_b, places=12)
            self.assertAlmostEqual(res_b.prob_opponent_team, res_a.prob_team_a, places=12)
            self.assertEqual(res_a.coached_team_name, "Hidden King")
            self.assertEqual(res_b.coached_team_name, "The Archmother")

            # Early <180s frame with null soul_growth_per_minute still predicts cleanly when groups verified.
            verified_early = next(
                s for r in recs for s in r["samples"]
                if s["observed_seconds"] < 180
                and s["features"].get("team_a_owned_item_count") is not None
                and s["features"].get("team_b_owned_item_count") is not None
            )
            res_early = adapter.predict(verified_early)
            self.assertTrue(res_early.available)
            self.assertEqual(res_early.time_band, "0-9")

            # Stale telemetry gate blocks live prediction.
            res_stale = adapter.predict(late_sample, is_stale=True)
            self.assertFalse(res_stale.available)
            self.assertEqual(res_stale.coverage_status, "blocked_stale")
            self.assertIsNone(res_stale.prob_team_a)

            # Missing verified inventory group is gated unless allow_partial_optional_groups=True.
            missing_inv = json.loads(json.dumps(late_sample))
            missing_inv["players"][0]["inventory"]["availability"] = "unavailable"
            missing_inv["players"][0]["inventory"]["owned_item_count"] = None
            missing_inv["players"][0]["inventory"]["owned_item_value"] = None
            missing_inv["players"][0]["inventory"]["tier_counts"] = None
            missing_inv["features"]["team_a_owned_item_count"] = None
            missing_inv["features"]["team_a_owned_item_value"] = None
            missing_inv["features"]["owned_item_value_difference"] = None

            res_gated = adapter.predict(missing_inv, allow_partial_optional_groups=False)
            self.assertFalse(res_gated.available)
            self.assertEqual(res_gated.coverage_status, "blocked_missing_verified_groups")

            res_degraded = adapter.predict(missing_inv, allow_partial_optional_groups=True)
            self.assertTrue(res_degraded.available)
            self.assertEqual(res_degraded.coverage_status, "degraded_partial_groups")

            # Far-future timestamp triggers time extrapolation warning or block.
            beyond_max = json.loads(json.dumps(late_sample))
            beyond_max["observed_seconds"] = 7200.0
            beyond_max["features"]["elapsed_seconds"] = 7200.0
            res_extrap_blocked = adapter.predict(beyond_max, allow_time_extrapolation=False)
            self.assertFalse(res_extrap_blocked.available)
            self.assertEqual(res_extrap_blocked.coverage_status, "blocked_time_coverage")
            res_extrap_warn = adapter.predict(beyond_max, allow_time_extrapolation=True)
            self.assertTrue(res_extrap_warn.available)
            self.assertEqual(res_extrap_warn.time_coverage_status, "extrapolated_beyond_trained_max")

            # Tampering with dataset causes reproduction to fail closed with ProtocolMismatchError.
            first_match_path = ds_dir / f"{recs[0]['match_id']}.json"
            tampered = json.loads(first_match_path.read_text(encoding="utf-8"))
            tampered["metadata"]["average_badge"] = 999
            first_match_path.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaises(ProtocolMismatchError):
                reproduce_final_test(
                    dataset_dir=ds_dir,
                    semantics_manifest=sem_path,
                    version_dir=ver_dir,
                    _allow_fixture_min_matches=20,
                    _allow_external_temp_output=True,
                )

            # Tampering with bundle manifest SHA causes BundleIntegrityError on load.
            bad_manifest = dict(manifest)
            bad_manifest["bundle_sha256"] = "0" * 64
            (ver_dir / "model_manifest.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
            with self.assertRaises(BundleIntegrityError):
                LiveV2ModelAdapter.load(ver_dir / "model_bundle.joblib")

    def test_production_cli_cannot_bypass_min500_or_write_protected_paths(self) -> None:
        parser = build_arg_parser()
        help_text = parser.format_help()
        for forbidden_flag in ("min-matches", "allow-fixture", "allow-synthetic", "bypass"):
            self.assertNotIn(forbidden_flag, help_text.lower())

        # Protected paths always refused even with allow_external_temp=True.
        for bad_path in (
            PROJECT / "models" / "overwrite_attempt",
            PROJECT / "model" / "overwrite_attempt",
            PROJECT / "data" / "overwrite_attempt",
            PROJECT / "examples" / "overwrite_attempt",
        ):
            with self.assertRaises(ProtectedPathError):
                validate_version_output_dir(bad_path, allow_external_temp=True)

        # Outside live-v2/ refused in production mode.
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ProtectedPathError):
                validate_version_output_dir(Path(tmp) / "escape", allow_external_temp=False)

            ds_dir = Path(tmp) / "small_ds"
            _write_synthetic_dataset(ds_dir, n_matches=16, seed=99)
            sem_path = Path(tmp) / "real_looking_sem.json"
            sem_path.write_text(json.dumps(_make_semantics_manifest(synthetic_fixture=False)), encoding="utf-8")

            # Production CLI fails closed on < 500 matches (using a non-existent live-v2 path; fails before writing).
            rejected_version = "should-never-be-created-under-500"
            with self.assertRaises(InsufficientDataError):
                training_cli_main([
                    "freeze",
                    "--dataset-dir",
                    str(ds_dir),
                    "--semantics-manifest",
                    str(sem_path),
                    "--version",
                    rejected_version,
                ])
            self.assertFalse((DEFAULT_MODELS_ROOT / rejected_version).exists())


if __name__ == "__main__":
    unittest.main()
