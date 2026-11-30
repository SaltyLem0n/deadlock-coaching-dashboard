"""End-to-end verification engine for live tower health, cues, and objective kill events.

Provides reusable OOP components orchestrated by ``scripts/run_tower_health_verification.py``:
  - ``ProtectionAuditor``: verifies frozen model sources, protected files, and source fingerprints.
  - ``SavedCaptureReplayer``: replays real saved session JSONL captures + controlled failure fixtures.
  - ``ReadinessMatrixBuilder``: builds the honest 42-feature readiness matrix (main model stays gated).
  - ``LiveTowerEventCollector``: bounded, schema-checked live capture within combined 20 GB & run caps.
  - ``TruthReconciler``: conservative completed-metadata polling and independent truth reconciliation.
"""

from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

import requests

from deadlock_live.api import BASE, DeadlockApi, MAX_LIVE_STREAMS, build_stream_queries, check_broadcast_url
from deadlock_live.bulk.features import GROUPS
from deadlock_live.coaching import build_coaching_advice
from deadlock_live.main_model import MainModelRuntime, VERSION as MAIN_MODEL_VERSION
from deadlock_live.map_poi import MapPoiTracker, POI_KINDS
from deadlock_live.objective_events import (
    BOSS_KILLED_TABLE,
    OBJECTIVE_EVENT_MAPPING_VERSION,
    OBJECTIVE_MASK_TABLE,
    SHRINE_CANDIDATE_TABLE,
    ObjectiveEventTracker,
    ShrineCandidateTracker,
    build_boss_killed_event_query,
    build_objective_mask_event_query,
    build_shrine_candidate_query,
    classify_boss_killed_class,
)
from deadlock_live.objectives_live import (
    CombinedBudgetObjectiveStream,
    LiveObjectiveTracker,
    build_live_objective_and_poi_query,
)
from deadlock_live.runner import MatchRunner
from deadlock_live.shared import BrowserBudget, shared_root
from deadlock_live.state import MatchState
from deadlock_live.tower_health import TowerCueConfig, TowerCueEngine, parse_valid_float, parse_valid_int
from deadlock_live.tower_reconstruction import TowerReconstructionAdapter, decode_game_mode
from deadlock_live.v2.budget import (
    DEFAULT_LIVE_V2_ROOT,
    HARD_CAP_BYTES,
    BoundedHttpClient,
    BudgetExceededError,
    BudgetLedger,
    DiskCache,
    HttpClientError,
    atomic_write_json,
    utc_now,
)
from deadlock_live.v2.schema import DemoSchemaCatalog, OpenApiWireAdapter

PROJECT = Path(__file__).resolve().parents[1]

# Metadata team_objective_id -> canonical name verified against Deadlock API completed metadata
META_OBJECTIVE_ID_NAMES: dict[int, tuple[str, str]] = {
    0: ("Core", "patron_core"),
    1: ("Tier1Lane1", "guardian"),
    2: ("Tier1Lane2", "guardian"),
    3: ("Tier1Lane3", "guardian"),
    4: ("Tier1Lane4", "guardian"),
    5: ("Tier2Lane1", "walker"),
    6: ("Tier2Lane2", "walker"),
    7: ("Tier2Lane3", "walker"),
    8: ("Tier2Lane4", "walker"),
    9: ("Titan", "patron_stage1"),
    10: ("TitanShieldGenerator1", "shrine"),
    11: ("TitanShieldGenerator2", "shrine"),
    12: ("BarrackBossLane1", "base_paired"),
    13: ("BarrackBossLane2", "base_paired"),
    14: ("BarrackBossLane3", "base_paired"),
    15: ("BarrackBossLane4", "base_paired"),
}

PROTECTED_EXTRA_FILES: tuple[str, ...] = (
    "main-model.json",
    "shared-config.json",
    "handoffs/TOWER_DATA_HANDOFF.md",
    "runtime/tower-handoff-review/REVIEW.md",
    "runtime/tower-handoff-review/receipt.json",
    "runtime/tower-handoff-review/check_handoff.py",
    "runtime/tower-handoff-review/focused-tests.log",
    "runtime/codex-tower-poi-review/STEPS_1_TO_3_REVIEW.md",
    "models/manifest.json",
    "model/model_info.json",
    "model/comeback_pipeline.joblib",
    "Module9_Applied_ML_Project_Presentation.pdf",
)

PRODUCTION_FINGERPRINT_FILES: tuple[str, ...] = (
    "deadlock_live/tower_health.py",
    "deadlock_live/objective_events.py",
    "deadlock_live/objectives_live.py",
    "deadlock_live/tower_reconstruction.py",
    "deadlock_live/map_poi.py",
    "deadlock_live/coaching.py",
    "deadlock_live/runner.py",
    "deadlock_live/api.py",
    "deadlock_live/v2/schema.py",
    "web/desk_shared.js",
    "web/app.js",
    "web/coaching.js",
    "web/index.html",
    "web/coaching.html",
)


def sha256_file(path: Path) -> str | None:
    if not path.exists() or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sanitize_broadcast_url(url: str | None) -> str | None:
    """Redact private/match-specific broadcast URLs for sanitized review artifacts."""
    if not url:
        return None
    parsed = urlparse(str(url))
    host = parsed.hostname or "unknown-host"
    return f"{parsed.scheme or 'https'}://{host}/tv/<redacted>"


def sanitize_event_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Strip any potential account/player/URL fields from an event row for review artifacts."""
    banned = ("account_id", "steam_id", "player_name", "persona_name", "broadcast_url", "api_key", "x-api-key")
    out: dict[str, Any] = {}
    for k, v in row.items():
        kl = str(k).lower()
        if any(b in kl for b in banned):
            continue
        out[str(k)] = v
    return out


class ProtectionAuditor:
    """Checks frozen sources, protected artifacts, main-model gate, and production fingerprints."""

    def __init__(self, project_root: Path = PROJECT) -> None:
        self.root = Path(project_root)

    def _load_freeze(self) -> dict[str, Any]:
        freeze_path = shared_root() / "models" / MAIN_MODEL_VERSION / "candidate-freeze.json"
        return json.loads(freeze_path.read_text(encoding="utf-8"))

    def production_source_fingerprint(self) -> dict[str, Any]:
        files: dict[str, str | None] = {}
        h = hashlib.sha256()
        for rel in PRODUCTION_FINGERPRINT_FILES:
            digest = sha256_file(self.root / rel)
            files[rel] = digest
            h.update(f"{rel}:{digest}\n".encode("utf-8"))
        return {
            "combined_sha256": h.hexdigest(),
            "files": files,
        }

    def audit(self, *, baseline: Mapping[str, Any] | None = None) -> dict[str, Any]:
        freeze = self._load_freeze()
        expected_frozen = dict(freeze.get("source_hashes") or {})
        frozen_results: dict[str, dict[str, Any]] = {}
        all_frozen_ok = True
        for rel, exp in sorted(expected_frozen.items()):
            actual = sha256_file(self.root / rel)
            ok = actual == exp
            if not ok:
                all_frozen_ok = False
            frozen_results[rel] = {"expected": exp, "actual": actual, "ok": ok}

        protected_hashes: dict[str, str | None] = {
            rel: sha256_file(self.root / rel) for rel in PROTECTED_EXTRA_FILES
        }
        baseline_protected = (baseline or {}).get("protected_hashes") if isinstance(baseline, Mapping) else None
        protected_drifts: list[str] = []
        if isinstance(baseline_protected, Mapping):
            for rel, prev_hash in baseline_protected.items():
                if protected_hashes.get(rel) != prev_hash:
                    protected_drifts.append(rel)

        # Verify main model pointer & gate stay unchanged
        mm_cfg = json.loads((self.root / "main-model.json").read_text(encoding="utf-8"))
        cand_path = shared_root() / "models" / MAIN_MODEL_VERSION / "candidate.joblib"
        cand_sha = sha256_file(cand_path)
        main_gate_ok = bool(
            mm_cfg.get("version") == MAIN_MODEL_VERSION
            and mm_cfg.get("arm") == "additive"
            and mm_cfg.get("production_approved") is False
            and cand_sha == mm_cfg.get("candidate_sha256") == freeze.get("candidate_sha256")
        )

        # Check MainModelRuntime rejects live scoring (stays gated!)
        rt = MainModelRuntime()
        live_attempt = rt.predict(None, mode="live")
        live_gated_ok = bool(live_attempt.get("available") is False and live_attempt.get("production_approved") is False)

        return {
            "checked_at_utc": utc_now(),
            "frozen_source_count": len(frozen_results),
            "frozen_sources_all_unchanged": all_frozen_ok,
            "frozen_sources": frozen_results,
            "protected_extra_count": len(protected_hashes),
            "protected_extra_hashes": protected_hashes,
            "protected_extra_drifts": protected_drifts,
            "main_model_gate_ok": main_gate_ok and live_gated_ok,
            "main_model_candidate_sha256": cand_sha,
            "production_approved": mm_cfg.get("production_approved"),
            "passed": bool(all_frozen_ok and not protected_drifts and main_gate_ok and live_gated_ok),
        }


class SavedCaptureReplayer:
    """Replays existing saved real captures and controlled failure fixtures through production code."""

    def __init__(self, project_root: Path = PROJECT) -> None:
        self.root = Path(project_root)

    def _find_saved_sessions(self) -> list[Path]:
        sess_root = self.root / "sessions"
        if not sess_root.exists():
            return []
        found = []
        for folder in sorted(sess_root.iterdir()):
            if folder.is_dir() and (folder / "objectives.jsonl").exists() and (folder / "clock.jsonl").exists():
                found.append(folder)
        return found

    def replay_saved_session(self, session_dir: Path, *, max_obj_rows: int = 250_000) -> dict[str, Any]:
        """Replay one real saved capture directory through production MatchState, LiveObjectiveTracker, and TowerReconstructionAdapter."""
        meta = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
        match_id = int(meta["match_id"])

        # Load clock timeline into MatchState so observed_seconds uses real pause-adjusted clock
        state = MatchState(match_id)
        broadcast_path = session_dir / "broadcast.json"
        if broadcast_path.exists():
            try:
                bdata = json.loads(broadcast_path.read_text(encoding="utf-8"))
                tps = (bdata.get("sync") or {}).get("tps")
                if isinstance(tps, (int, float)) and tps > 0:
                    state.tick_rate = float(tps)
            except ValueError:
                pass

        clock_rows = 0
        game_mode_val: int | None = None
        with (session_dir / "clock.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if rec.get("event") == "message" and isinstance(rec.get("data"), dict):
                    d = rec["data"]
                    if isinstance(d.get("tick"), int):
                        state.apply("clock", d)
                        clock_rows += 1
                    if "game_mode" in d and d.get("game_mode") is not None:
                        gm = decode_game_mode(d.get("game_mode"))
                        if gm is not None:
                            game_mode_val = gm

        tracker = LiveObjectiveTracker(tick_rate=state.tick_rate)
        tracker.mark_connected()
        recon = TowerReconstructionAdapter()
        if game_mode_val is not None:
            recon.set_game_mode(game_mode_val)

        rows_total = 0
        rows_accepted = 0
        rows_by_kind: dict[str, int] = {}
        hp_changes = 0
        under_attack_events = 0
        last_hp_by_key: dict[tuple[str, int], int] = {}
        barrack_lanes_observed: set[int] = set()
        max_tick: int | None = None
        min_tick: int | None = None
        under_attack_examples: list[dict[str, Any]] = []
        seen_ua_keys: set[tuple[str, int]] = set()

        with (session_dir / "objectives.jsonl").open(encoding="utf-8") as fh:
            for line in fh:
                if rows_total >= max_obj_rows:
                    break
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if rec.get("event") != "message" or not isinstance(rec.get("data"), dict):
                    continue
                d = rec["data"]
                kind = str(d.get("kind") or "")
                if kind not in ("t1", "t2", "barrack", "t3"):
                    continue
                rows_total += 1
                rows_by_kind[kind] = rows_by_kind.get(kind, 0) + 1
                tick = parse_valid_int(d.get("tick"), min_value=0)
                if tick is None:
                    continue
                if min_tick is None or tick < min_tick:
                    min_tick = tick
                if max_tick is None or tick > max_tick:
                    max_tick = tick
                obs_s = state._elapsed(tick)
                if obs_s is not None and obs_s < 0:
                    obs_s = None

                accepted = tracker.apply_row(d, received_at_utc=rec.get("received_at_utc"), observed_seconds=obs_s)
                recon.apply_row(d, observed_seconds=obs_s)
                if not accepted:
                    continue
                rows_accepted += 1

                eidx = parse_valid_int(d.get("entity_index"), min_value=0)
                hp = parse_valid_int(d.get("m_iHealth"))
                lane = parse_valid_int(d.get("m_iLane"))
                if kind == "barrack" and lane is not None:
                    barrack_lanes_observed.add(lane)
                if eidx is not None and hp is not None:
                    key = (kind, eidx)
                    prev_hp = last_hp_by_key.get(key)
                    if prev_hp is not None and hp != prev_hp:
                        hp_changes += 1
                    last_hp_by_key[key] = hp

                    # Check causal under-attack status on non-t3 structures
                    if kind in ("t1", "t2", "barrack") and key in tracker._structure_records:
                        rec_obj = tracker._structure_records[key]
                        dmg = rec_obj.compute_recent_damage(
                            at_game_time_s=obs_s if obs_s is not None else (tick / state.tick_rate),
                            at_tick=tick,
                        )
                        if dmg["under_attack"]:
                            under_attack_events += 1
                            if key not in seen_ua_keys and len(under_attack_examples) < 6:
                                seen_ua_keys.add(key)
                                under_attack_examples.append({
                                    "kind": kind,
                                    "entity_index": eidx,
                                    "side": rec_obj.side,
                                    "api_lane": rec_obj.api_lane,
                                    "tick": tick,
                                    "observed_seconds": round(obs_s, 1) if obs_s is not None else None,
                                    "health": rec_obj.health,
                                    "max_health": rec_obj.max_health,
                                    "recent_drop_pct": dmg["recent_drop_pct"],
                                })

        final_state = tracker.state_at_tick(max_tick, tick_rate=state.tick_rate) if max_tick is not None else tracker.state_at_tick()
        final_recon = recon.reconstruct_at_tick(max_tick) if max_tick is not None else recon.reconstruct_at_tick()
        return {
            "session_folder_name": session_dir.name,
            "match_id": match_id,
            "evidence_type": "saved_capture_replay",
            "tick_rate": state.tick_rate,
            "clock_rows": clock_rows,
            "game_mode_decoded": game_mode_val,
            "objective_rows_scanned": rows_total,
            "objective_rows_accepted": rows_accepted,
            "rejected_stale_rows": tracker.rejected_stale_rows,
            "rows_by_kind": rows_by_kind,
            "tick_range": [min_tick, max_tick],
            "hp_change_transitions": hp_changes,
            "under_attack_trigger_ticks": under_attack_events,
            "under_attack_examples": under_attack_examples,
            "barrack_api_lanes_observed": sorted(barrack_lanes_observed),
            "confirmed_in_session_destructions": len(tracker._observed_destructions),
            "observed_destructions": copy.deepcopy(tracker._observed_destructions),
            "final_structure_summary": final_state.get("structure_health_summary"),
            "final_observed_standing": final_state.get("observed_standing"),
            "reconstruction_verification_state": final_recon.get("verification_state"),
            "reconstruction_inferred_view": final_recon.get("inferred_view"),
            "delete_without_death_count": final_recon.get("delete_without_death_count"),
        }

    def run_controlled_failure_fixtures(self) -> dict[str, Any]:
        """Run deterministic failure-case fixtures verifying all handoff-correction invariants."""
        results: dict[str, Any] = {}

        # Case 1: Partial HP-only update without repeated m_iMaxHealth retains max HP, zero false deaths
        t1 = LiveObjectiveTracker()
        t1.mark_connected()
        t1.apply_row({
            "kind": "t1", "tick": 1000, "entity_index": 7, "delta_type": "create",
            "m_iTeamNum": 2, "m_iHealth": 1000, "m_iMaxHealth": 1000, "m_lifeState": 0, "m_iLane": 1,
        }, observed_seconds=100.0)
        t1.apply_row({
            "kind": "t1", "tick": 1064, "entity_index": 7, "delta_type": "update", "m_iHealth": 900,
        }, observed_seconds=101.0)
        s1 = t1.state_at_tick(1064)
        st1 = s1["structures"][0]
        results["partial_hp_update_retains_max_hp"] = {
            "passed": bool(
                st1["health"] == 900
                and st1["max_health"] == 1000
                and st1["health_pct"] == 90.0
                and st1["status"] == "standing"
                and len(s1["observed_destructions"]) == 0
            ),
            "health": st1["health"],
            "max_health": st1["max_health"],
            "health_pct": st1["health_pct"],
            "confirmed_destructions": len(s1["observed_destructions"]),
        }

        # Case 2: Unexplained delete is NOT confirmed gameplay destruction
        t2 = LiveObjectiveTracker()
        t2.mark_connected()
        t2.apply_row({
            "kind": "t1", "tick": 1000, "entity_index": 7, "delta_type": "create",
            "m_iTeamNum": 2, "m_iHealth": 1000, "m_iMaxHealth": 1000, "m_lifeState": 0, "m_iLane": 1,
        }, observed_seconds=100.0)
        t2.apply_row({"kind": "t1", "tick": 1064, "entity_index": 7, "delta_type": "delete"}, observed_seconds=101.0)
        s2 = t2.state_at_tick(1064)
        st2 = s2["structures"][0]
        results["unexplained_delete_not_confirmed_kill"] = {
            "passed": bool(st2["status"] == "removed_unexplained" and len(s2["observed_destructions"]) == 0),
            "status": st2["status"],
            "confirmed_destructions": len(s2["observed_destructions"]),
        }

        # Case 3: Healing & max-HP scaling produce zero false under-attack cues
        t3 = LiveObjectiveTracker()
        t3.mark_connected()
        t3.apply_row({
            "kind": "t2", "tick": 5000, "entity_index": 9, "delta_type": "create",
            "m_iTeamNum": 2, "m_iHealth": 5000, "m_iMaxHealth": 5000, "m_lifeState": 0, "m_iLane": 4,
        }, observed_seconds=300.0)
        t3.apply_row({
            "kind": "t2", "tick": 5064, "entity_index": 9, "delta_type": "update",
            "m_iHealth": 5000, "m_iMaxHealth": 7000,
        }, observed_seconds=301.0)
        s3 = t3.state_at_tick(5064)
        results["max_hp_scaling_no_false_damage"] = {
            "passed": bool(s3["structures"][0]["under_attack"] is False),
            "under_attack": s3["structures"][0]["under_attack"],
            "recent_drop_pct": s3["structures"][0]["recent_drop_pct"],
        }

        # Case 4: BossKilledEvent Patron stage 1 vs Core vs ambiguous tier3/weakpoint + unverified int ID
        c_titan = classify_boss_killed_class("Titan")
        c_core = classify_boss_killed_class("CNPC_Boss_Tier3Core")
        c_amb = classify_boss_killed_class("CNPC_Boss_Tier3")
        c_int = classify_boss_killed_class(99)
        results["boss_killed_event_class_safety"] = {
            "passed": bool(
                c_titan["category"] == "patron_stage1"
                and c_core["category"] == "patron_core"
                and c_amb["category"] == "ambiguous_patron_related"
                and c_int["category"] == "unknown"
            ),
            "categories": {
                "Titan": c_titan["category"],
                "CNPC_Boss_Tier3Core": c_core["category"],
                "CNPC_Boss_Tier3": c_amb["category"],
                "int_99": c_int["category"],
            },
        }

        all_passed = all(v["passed"] for v in results.values())
        return {"passed": all_passed, "fixtures": results}

    def run_all(self) -> dict[str, Any]:
        sessions = self._find_saved_sessions()
        replays = [self.replay_saved_session(s) for s in sessions]
        fixtures = self.run_controlled_failure_fixtures()
        return {
            "saved_sessions_replayed": len(replays),
            "replays": replays,
            "controlled_fixtures": fixtures,
            "passed": bool(fixtures["passed"] and len(replays) > 0),
        }


class ReadinessMatrixBuilder:
    """Builds the 42-feature field-level readiness matrix for the frozen additive model."""

    def __init__(self, project_root: Path = PROJECT) -> None:
        self.root = Path(project_root)

    def build(self, *, live_summary: Mapping[str, Any] | None = None, truth_summary: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        live = dict(live_summary or {})
        truth = dict(truth_summary or {})

        live_matches_captured = int(live.get("live_matches_captured", 0))
        live_hp_changes = int(live.get("total_hp_changes_observed", 0))
        live_bke_rows = int(live.get("total_boss_killed_events", 0))
        shrine_verified = bool(truth.get("shrine_mapping_verified", False))
        patron_stage1_verified = bool(truth.get("patron_stage1_verified", False))
        truth_paired_new = int(truth.get("new_live_truth_paired_count", 0))
        pre_join_replayed = bool(live.get("pre_join_replay_observed", False))

        additive_cols: list[tuple[str, str]] = (
            [(c, "base") for c in GROUPS["base"]]
            + [(c, "death") for c in GROUPS["death"]]
            + [(c, "objectives") for c in GROUPS["objectives"]]
        )
        assert len(additive_cols) == 42, f"Expected 42 frozen additive features, got {len(additive_cols)}"

        rows: list[dict[str, Any]] = []
        for col, group in additive_cols:
            if group == "base":
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Frozen coarse-snapshot economy/combat/time group (180s exact growth lookback, structural null when unavailable).",
                    "formula_unit_verified": "verified",
                    "captured_observations": "verified_saved_and_live_core",
                    "independent_truth_agreement": "1_saved_capture_formula_parity_only",
                    "temporal_completeness": "requires_continuous_180s_history",
                    "cadence_parity": "unverified_live_vs_metadata_cadence",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Unchanged; tower HP updates do not establish economy/death cadence parity.",
                    "remaining_blockers": "Empirical live-vs-metadata cadence & disconnect parity across multi-patch matches; main model stays gated.",
                })
            elif group == "death":
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Cumulative death count increase since previous actual coarse snapshot + actual interval (NOT live respawn timers).",
                    "formula_unit_verified": "verified",
                    "captured_observations": "verified_saved_and_live_core",
                    "independent_truth_agreement": "1_saved_capture_formula_parity_only",
                    "temporal_completeness": "structural_null_on_first_observation",
                    "cadence_parity": "unverified_live_vs_metadata_cadence",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Unchanged; frequent tower HP updates do not replace coarse death-delta cadence.",
                    "remaining_blockers": "Live-vs-metadata coarse death-interval cadence parity remains unverified; main model stays gated.",
                })
            elif col.startswith(("guardian_lost_", "walker_lost_")):
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Cumulative as-of Tier1/Tier2 losses per side (0..3) and team_a - team_b diff.",
                    "formula_unit_verified": "verified",
                    "captured_observations": f"live_hp_changes={live_hp_changes}; live_matches={live_matches_captured}; bke_rows={live_bke_rows}",
                    "independent_truth_agreement": f"2_prior_live_matches_plus_{truth_paired_new}_new_live_paired",
                    "temporal_completeness": "pre_join_replayed" if pre_join_replayed else "late_join_inferred_normal_mode_only_times_unknown",
                    "cadence_parity": "live_event_vs_metadata_checked_separately",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Per-structure HP & game-time damage cues integrated; BossKilledEvent capture tested.",
                    "remaining_blockers": "Pre-join completeness on arbitrary late joins, raw-class mapping, and multi-patch live truth coverage; main model stays gated.",
                })
            elif col.startswith("base_lost_"):
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Paired Base Guardian lane clears (BarrackBossLane{L}: 0..3; 2 statues in one lane = 1 base_lost unit).",
                    "formula_unit_verified": "verified_paired_unit_not_single_statue",
                    "captured_observations": f"individual_statue_hp_observed_lanes_1_4_6; live_matches={live_matches_captured}",
                    "independent_truth_agreement": f"2_prior_live_matches_plus_{truth_paired_new}_new_live_paired",
                    "temporal_completeness": "pre_join_replayed" if pre_join_replayed else "late_join_inferred_normal_mode_only_times_unknown",
                    "cadence_parity": "live_event_vs_metadata_checked_separately",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Individual Base Guardian statue HP kept strictly separate from paired 0..3 lane-loss unit; verified API lanes 1, 4, 6.",
                    "remaining_blockers": "Broader multi-patch live truth pairing and pre-join completeness; main model stays gated.",
                })
            elif col.startswith("shrine_lost_"):
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Cumulative as-of TitanShieldGenerator1/2 losses per side (0..2) and diff.",
                    "formula_unit_verified": "verified_against_bulk_features",
                    "captured_observations": f"shrine_candidate_rows_probed; bke_rows={live_bke_rows}",
                    "independent_truth_agreement": "verified" if shrine_verified else "unverified_blocked",
                    "temporal_completeness": "unverified",
                    "cadence_parity": "unverified",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Added bounded schema-checked CCitadel_Destroyable_Building candidate capture without relabelling all entities as Shrines.",
                    "remaining_blockers": "Independent completed-metadata Shrine kill parity not yet certified; main model stays gated.",
                })
            elif col.startswith("patron_lost_"):
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Metadata Titan (Patron Stage 1) loss (0..1) and diff; final Core kill is NOT a substitute (111s later in match 143042704).",
                    "formula_unit_verified": "verified_stage1_distinct_from_core",
                    "captured_observations": f"bke_rows={live_bke_rows}; tier3_entity_dies_at_core",
                    "independent_truth_agreement": "verified" if patron_stage1_verified else "unverified_blocked",
                    "temporal_completeness": "unverified",
                    "cadence_parity": "unverified",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Refused blind tier3/weakpoint/titan collapse; kept Patron Stage 1 and final Core strictly distinct in classifier.",
                    "remaining_blockers": "Requires captured live Patron Stage 1 transition reconciled against metadata Titan timestamp; main model stays gated.",
                })
            else:
                # base_exposed_a / base_exposed_b / base_exposed_diff
                rows.append({
                    "column": col,
                    "feature_group": group,
                    "bulk_formula_semantics": "Derived indicator: float(any(base_lost, shrine_lost, patron_lost) > 0) per side and diff.",
                    "formula_unit_verified": "verified",
                    "captured_observations": "depends_on_base_shrine_patron",
                    "independent_truth_agreement": "partially_blocked_by_shrine_and_patron",
                    "temporal_completeness": "blocked_until_shrine_and_patron_complete",
                    "cadence_parity": "unverified",
                    "live_ml_ready": False,
                    "resolved_by_this_run": "Preserved exact dependency on paired base_lost, shrine_lost, and patron_lost (never zero-filled).",
                    "remaining_blockers": "Blocked until paired Base, Shrine, and Patron Stage 1 histories are verified; main model stays gated.",
                })
        return rows

    @staticmethod
    def write_csv(rows: Sequence[Mapping[str, Any]], path: Path) -> None:
        if not rows:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = list(rows[0].keys())
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow(r)


class LiveTowerEventCollector:
    """Bounded live acquisition for tower HP, BossKilledEvent, Shrine candidates, and reconnect checks."""

    def __init__(
        self,
        *,
        run_dir: Path,
        max_network_bytes: int,
        wall_deadline_mono: float,
        per_match_seconds: float = 420.0,
        api_key: str | None = None,
        live_v2_root: Path | None = None,
    ) -> None:
        self.run_dir = Path(run_dir)
        self.raw_dir = self.run_dir / "raw"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.max_network_bytes = max(1_000_000, int(max_network_bytes))
        self.wall_deadline_mono = float(wall_deadline_mono)
        self.per_match_seconds = max(30.0, float(per_match_seconds))
        self.api_key = api_key if api_key is not None else os.environ.get("DEADLOCK_API_KEY", "")
        self.v2_root = Path(live_v2_root) if live_v2_root is not None else DEFAULT_LIVE_V2_ROOT
        self.ledger = BudgetLedger(self.v2_root / "budget")
        self.browser_budget = BrowserBudget()
        self.cache = DiskCache(self.v2_root / "cache")
        self.client = BoundedHttpClient(
            ledger=self.ledger,
            cache=self.cache,
            api_key=self.api_key,
        )
        self.start_downloaded_bytes = int(self.ledger.summary()["total_downloaded_bytes"])
        self.network_events: list[dict[str, Any]] = []

    def run_bytes_spent(self) -> int:
        return max(0, int(self.ledger.summary()["total_downloaded_bytes"]) - self.start_downloaded_bytes)

    def remaining_run_bytes(self) -> int:
        bstatus = self.browser_budget.status()
        combined_rem = max(0, HARD_CAP_BYTES - int(bstatus["combined_incoming_bytes"]))
        run_rem = max(0, self.max_network_bytes - self.run_bytes_spent())
        return min(combined_rem, run_rem)

    def remaining_wall_seconds(self) -> float:
        return max(0.0, self.wall_deadline_mono - time.monotonic())

    def _record_net(self, label: str, *, status: int | None, bytes_charged: int, from_cache: bool = False, note: str | None = None) -> None:
        self.network_events.append({
            "at_utc": utc_now(),
            "label": label,
            "status": status,
            "bytes_charged": int(bytes_charged),
            "from_cache": bool(from_cache),
            "note": note,
        })

    def inspect_provider_docs_and_schema(self) -> dict[str, Any]:
        """Fetch current OpenAPI spec and global /v1/matches/demo/schema within budget."""
        out: dict[str, Any] = {
            "checked_at_utc": utc_now(),
            "openapi_ok": False,
            "schema_ok": False,
            "live_query_doc": None,
            "boss_killed_event_schema": None,
            "objective_mask_event_schema": None,
            "shrine_candidate_schema": None,
            "objective_poi_supported": {},
            "pawn_deduced_lane_present": False,
            "tier3_phase_col_present": False,
            "errors": [],
        }

        # 1. Current OpenAPI doc (cached or bounded fetch)
        if self.remaining_run_bytes() < 1_000_000:
            out["errors"].append("Insufficient remaining byte budget for OpenAPI fetch.")
            return out
        try:
            r_oa = self.client.request_bytes(
                "GET",
                f"{BASE}/openapi.json",
                category="tower_health_verify_openapi",
                cache_key="tower_health_openapi_20261130",
                max_response_bytes=min(3_000_000, self.remaining_run_bytes()),
                allow_status_codes=(200, 429),
                timeout=(10.0, 25.0),
            )
            self._record_net("openapi_json", status=r_oa.status_code, bytes_charged=r_oa.bytes_charged, from_cache=r_oa.from_cache)
            if r_oa.status_code == 200:
                spec = r_oa.json()
                adapter = OpenApiWireAdapter(spec)
                live_op = adapter.inspect_operation("/v1/matches/demo/live/query", "get")
                raw_op = adapter.get_operation("/v1/matches/demo/live/query", "get") or {}
                out["openapi_ok"] = bool(live_op.get("exists"))
                out["live_query_doc"] = {
                    "exists": live_op.get("exists"),
                    "summary": live_op.get("summary"),
                    "description_excerpt": str(raw_op.get("description") or "")[:900],
                    "query_params": live_op.get("query_params"),
                    "openapi_version": spec.get("openapi"),
                    "api_version": (spec.get("info") or {}).get("version"),
                }
        except Exception as exc:
            out["errors"].append(f"OpenAPI inspect failed: {exc}")

        # 2. Current /v1/matches/demo/schema
        if self.remaining_run_bytes() < 6_000_000:
            # Try cached global schema if live fetch wouldn't fit
            cached_schema = self.v2_root / "audit" / "current-global-schema.json"
            if cached_schema.exists():
                schema_payload = json.loads(cached_schema.read_text(encoding="utf-8"))
                out["schema_source"] = "local_cached_audit_schema"
            else:
                out["errors"].append("Insufficient remaining byte budget for demo/schema fetch.")
                return out
        else:
            try:
                r_sc = self.client.request_bytes(
                    "GET",
                    f"{BASE}/v1/matches/demo/schema",
                    category="tower_health_verify_schema",
                    cache_key="tower_health_demo_schema_20261130",
                    max_response_bytes=min(12_000_000, self.remaining_run_bytes()),
                    allow_status_codes=(200, 429, 503),
                    timeout=(10.0, 35.0),
                )
                self._record_net("demo_schema", status=r_sc.status_code, bytes_charged=r_sc.bytes_charged, from_cache=r_sc.from_cache)
                if r_sc.status_code == 200:
                    schema_payload = r_sc.json()
                    out["schema_source"] = "live_api_cached" if r_sc.from_cache else "live_api_fresh"
                else:
                    out["errors"].append(f"demo/schema returned HTTP {r_sc.status_code}")
                    return out
            except Exception as exc:
                out["errors"].append(f"demo/schema fetch failed: {exc}")
                return out

        out["schema_ok"] = True
        self._schema_payload = schema_payload
        _, bke_info = build_boss_killed_event_query(schema_payload)
        _, mask_info = build_objective_mask_event_query(schema_payload)
        _, shrine_info = build_shrine_candidate_query(schema_payload)
        _, poi_sup = build_live_objective_and_poi_query(schema_payload)
        cat = DemoSchemaCatalog.from_payload(schema_payload)
        pawn_tbl = cat.find_table("CCitadelPlayerPawn")
        t3_tbl = cat.find_table("CNPC_Boss_Tier3")

        out["total_tables"] = len(cat.tables)
        out["boss_killed_event_schema"] = bke_info
        out["objective_mask_event_schema"] = mask_info
        out["shrine_candidate_schema"] = shrine_info
        out["objective_poi_supported"] = poi_sup
        out["pawn_deduced_lane_present"] = bool(pawn_tbl and pawn_tbl.get_column("m_nDeducedLane") is not None)
        out["tier3_phase_col_present"] = bool(t3_tbl and t3_tbl.get_column("m_ePhase") is not None)
        return out

    def select_candidate_matches(
        self,
        *,
        explicit_match_id: int | None = None,
        auto_select_normal: bool = False,
        max_matches: int = 2,
    ) -> list[dict[str, Any]]:
        """Select up to ``max_matches`` verified Normal-mode live matches without wasting spectate quota."""
        max_matches = max(1, min(2, int(max_matches)))
        if explicit_match_id is not None:
            return [{"match_id": int(explicit_match_id), "selection_basis": "explicit_cli_match_id"}]
        if not auto_select_normal:
            return []

        published_by_id: dict[int, str] = {}
        try:
            r_urls = self.client.request_bytes(
                "GET",
                f"{BASE}/v1/matches/live/urls",
                category="tower_health_verify_live_urls",
                max_response_bytes=min(1_000_000, self.remaining_run_bytes()),
                allow_status_codes=(200, 404, 429),
                timeout=(8.0, 20.0),
            )
            self._record_net("live_urls_registry", status=r_urls.status_code, bytes_charged=r_urls.bytes_charged)
            if r_urls.status_code == 200:
                for item in r_urls.json() or []:
                    if isinstance(item, Mapping) and item.get("match_id") and item.get("broadcast_url"):
                        published_by_id[int(item["match_id"])] = str(item["broadcast_url"])
        except Exception as exc:
            self._record_net("live_urls_registry", status=None, bytes_charged=0, note=str(exc))

        active_normal: list[dict[str, Any]] = []
        try:
            r_act = self.client.request_bytes(
                "GET",
                f"{BASE}/v1/matches/active",
                category="tower_health_verify_active",
                max_response_bytes=min(2_000_000, self.remaining_run_bytes()),
                allow_status_codes=(200, 404, 429),
                timeout=(8.0, 20.0),
            )
            self._record_net("active_matches", status=r_act.status_code, bytes_charged=r_act.bytes_charged)
            if r_act.status_code == 200:
                for m in r_act.json() or []:
                    if not isinstance(m, Mapping):
                        continue
                    if m.get("game_mode") != 1:
                        continue  # Normal 3-lane mode only!
                    mid = parse_valid_int(m.get("match_id"), min_value=1)
                    if mid is None:
                        continue
                    nw_total = int(m.get("net_worth_team_0") or 0) + int(m.get("net_worth_team_1") or 0)
                    m0 = int(m.get("objectives_mask_team0") or 65535)
                    m1 = int(m.get("objectives_mask_team1") or 65535)
                    active_normal.append({
                        "match_id": mid,
                        "game_mode_registry": 1,
                        "broadcast_url_published": published_by_id.get(mid),
                        "has_published_url": mid in published_by_id,
                        "net_worth_total": nw_total,
                        "objectives_mask_team0": m0,
                        "objectives_mask_team1": m1,
                        "has_prior_losses": (m0 < 65535 or m1 < 65535),
                        "selection_basis": "auto_select_normal_active_registry",
                    })
        except Exception as exc:
            self._record_net("active_matches", status=None, bytes_charged=0, note=str(exc))

        # Prefer active mid-game matches (120k-300k combined net worth: ~12-24 min where towers actively take damage & fall)
        # while prioritizing published URLs first to conserve spectate quota.
        mid_game = [
            m for m in active_normal
            if 100_000 <= m["net_worth_total"] <= 320_000
        ]
        pool = mid_game if mid_game else active_normal
        pool.sort(
            key=lambda m: (
                0 if m["has_published_url"] else 1,
                0 if m["has_prior_losses"] else 1,
                abs(m["net_worth_total"] - 200_000),
            )
        )
        # Fallback: if /v1/matches/active returned empty, use published URLs directly (mode verified on clock stream!)
        if not pool and published_by_id:
            for mid, burl in list(published_by_id.items())[:max_matches]:
                pool.append({
                    "match_id": mid,
                    "game_mode_registry": None,
                    "broadcast_url_published": burl,
                    "has_published_url": True,
                    "selection_basis": "auto_select_published_registry_fallback",
                })
        return pool[:max_matches]

    def _resolve_broadcast_url(self, match_id: int, published_url: str | None = None) -> tuple[str | None, str | None, float | None]:
        """Resolve broadcast URL once; returns (url, error_msg, retry_after_epoch)."""
        if published_url:
            try:
                return check_broadcast_url(published_url, match_id), None, None
            except ValueError:
                pass
        try:
            r = self.client.request_bytes(
                "GET",
                f"{BASE}/v1/matches/{match_id}/live/url",
                category="tower_health_verify_live_url",
                max_response_bytes=min(100_000, self.remaining_run_bytes()),
                allow_status_codes=(200, 404, 429, 500, 503),
                timeout=(8.0, 15.0),
            )
            self._record_net(f"live_url_{match_id}", status=r.status_code, bytes_charged=r.bytes_charged)
            if r.status_code == 200:
                burl = (r.json() or {}).get("broadcast_url")
                if burl:
                    return check_broadcast_url(burl, match_id), None, None
                return None, "Provider returned 200 without broadcast_url.", None
            if r.status_code == 429:
                wait_s = 60.0
                try:
                    body = r.json()
                    if isinstance(body, Mapping):
                        err = body.get("error")
                        w = body.get("next_request_in")
                        if isinstance(err, Mapping):
                            w = err.get("next_request_in", w)
                        if isinstance(w, (int, float)) and w > 0:
                            wait_s = float(w)
                except Exception:
                    pass
                ra = r.headers.get("Retry-After")
                if ra and ra.isdigit():
                    wait_s = max(wait_s, float(ra))
                return None, f"Provider rate limited (HTTP 429); next_request_in={wait_s:.0f}s.", time.time() + wait_s
            return None, f"live/url returned HTTP {r.status_code}.", None
        except Exception as exc:
            return None, f"live/url failed: {exc}", None

    def capture_match(
        self,
        candidate: Mapping[str, Any],
        *,
        do_reconnect: bool = True,
        on_progress: Any = None,
    ) -> dict[str, Any]:
        """Capture bounded live tower HP, BossKilledEvent, and Shrine candidates for one match."""
        match_id = int(candidate["match_id"])
        started_utc = utc_now()
        match_start_mono = time.monotonic()
        match_deadline = min(self.wall_deadline_mono, match_start_mono + self.per_match_seconds)
        start_bytes = self.run_bytes_spent()

        result: dict[str, Any] = {
            "match_id": match_id,
            "evidence_type": "actual_live_capture",
            "selection_basis": candidate.get("selection_basis"),
            "started_at_utc": started_utc,
            "finished_at_utc": None,
            "status": "inconclusive",
            "reason": None,
            "broadcast_url_sanitized": None,
            "tick_rate": None,
            "game_mode_verified": None,
            "is_normal_mode": None,
            "clock_rows_received": 0,
            "objective_rows_received": 0,
            "poi_rows_received": 0,
            "hp_changes_observed": 0,
            "under_attack_triggers": 0,
            "confirmed_tower_destructions": 0,
            "delete_without_death_count": 0,
            "barrack_api_lanes_observed": [],
            "boss_killed_event_capture": {
                "status": "not_run",
                "raw_rows_received": 0,
                "unique_events": 0,
                "pre_join_replay_status": "inconclusive_no_events",
                "categories_observed": {},
                "unmapped_raw_classes": [],
                "sanitized_examples": [],
                "stream_error": None,
            },
            "shrine_candidate_capture": {
                "status": "not_run",
                "rows_received": 0,
                "unique_entities": 0,
                "transitions": [],
                "mapping_verified": False,
            },
            "reconnect_verification": {
                "attempted": False,
                "passed": False,
                "gen0_rows": 0,
                "gen1_rows": 0,
                "pre_keyframe_gap_stale": None,
            },
            "observed_destructions": [],
            "sanitized_hp_drop_examples": [],
            "reconstruction_summary": None,
            "bytes_spent": 0,
            "raw_capture_files": {},
            "retry_after_epoch": None,
        }

        if self.remaining_run_bytes() < 500_000 or self.remaining_wall_seconds() < 15.0:
            result["status"] = "inconclusive"
            result["reason"] = "Insufficient remaining byte or wall-time budget before starting match capture."
            result["finished_at_utc"] = utc_now()
            return result

        burl, err_msg, retry_at = self._resolve_broadcast_url(
            match_id, candidate.get("broadcast_url_published")
        )
        if not burl:
            result["status"] = "inconclusive"
            result["reason"] = err_msg or "Broadcast URL unavailable."
            result["retry_after_epoch"] = retry_at
            result["bytes_spent"] = self.run_bytes_spent() - start_bytes
            result["finished_at_utc"] = utc_now()
            return result
        result["broadcast_url_sanitized"] = sanitize_broadcast_url(burl)

        # Fetch relay /sync for actual tick_rate (never assume 64 without checking)
        tick_rate = 64.0
        try:
            r_sync = self.client.request_bytes(
                "GET",
                burl + "/sync",
                category="tower_health_verify_sync",
                max_response_bytes=min(100_000, self.remaining_run_bytes()),
                allow_status_codes=(200, 404, 405, 502, 503, 504),
                timeout=(8.0, 15.0),
            )
            self._record_net(f"sync_{match_id}", status=r_sync.status_code, bytes_charged=r_sync.bytes_charged)
            if r_sync.status_code == 200:
                tps = (r_sync.json() or {}).get("tps")
                if isinstance(tps, (int, float)) and 0 < tps <= 256:
                    tick_rate = float(tps)
        except Exception as exc:
            self._record_net(f"sync_{match_id}", status=None, bytes_charged=0, note=str(exc))
        result["tick_rate"] = tick_rate

        schema_payload = getattr(self, "_schema_payload", None)
        queries, schema_info = build_stream_queries(schema_payload, enable_pawn=False, enable_objectives=True, enable_boss_events=True)
        obj_sql = queries.get("objectives")
        clk_sql = queries.get("clock")
        bke_sql = queries.get("boss_events")
        shrine_sql, shrine_info = build_shrine_candidate_query(schema_payload)

        if not obj_sql or not clk_sql:
            result["status"] = "unsupported"
            result["reason"] = "Schema-verified clock or objectives SQL unavailable."
            result["finished_at_utc"] = utc_now()
            return result

        # Trackers (production classes!)
        match_state = MatchState(match_id, tick_rate=tick_rate)
        obj_tracker = LiveObjectiveTracker(tick_rate=tick_rate)
        recon = TowerReconstructionAdapter()
        poi_tracker = MapPoiTracker()
        poi_tracker.configure_schema_support(schema_info.get("poi_tables_enabled"))
        bke_tracker = ObjectiveEventTracker()
        bke_tracker.configure_schema(schema_info.get("boss_events_schema"))
        shrine_tracker = ShrineCandidateTracker()

        raw_clock_path = self.raw_dir / f"match-{match_id}-clock.jsonl"
        raw_obj_path = self.raw_dir / f"match-{match_id}-objectives.jsonl"
        raw_bke_path = self.raw_dir / f"match-{match_id}-boss-events.jsonl"
        raw_shrine_path = self.raw_dir / f"match-{match_id}-shrine-candidates.jsonl"
        result["raw_capture_files"] = {
            "clock": str(raw_clock_path),
            "objectives": str(raw_obj_path),
            "boss_events": str(raw_bke_path),
            "shrine_candidates": str(raw_shrine_path),
        }
        result["sync_context"] = {
            "tick_rate": tick_rate,
            "captured_at_utc": utc_now(),
        }

        # Shared stop event & queue for 3 bounded concurrent streams (clock + objectives + boss_events <= 4!)
        stop = threading.Event()
        ev_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue(maxsize=4096)
        per_stream_cap = min(15_000_000, max(1_000_000, self.remaining_run_bytes() // 4))

        def _run_stream(kind: str, sql: str, cap_bytes: int, stream_stop: threading.Event) -> None:
            stream = CombinedBudgetObjectiveStream(
                api_key=self.api_key,
                live_v2_root=self.v2_root,
                ledger=self.ledger,
                browser_budget=self.browser_budget,
                session_max_bytes=cap_bytes,
                chunk_reservation_bytes=min(1_000_000, cap_bytes),
                max_retries=1,
                read_timeout_seconds=120.0 if kind == "boss_events" else 30.0,
            )
            try:
                for rec in stream.stream(burl, sql, stream_stop):
                    if stream_stop.is_set():
                        break
                    try:
                        ev_queue.put((kind, rec), timeout=1.0)
                    except queue.Full:
                        pass
            except Exception as exc:
                try:
                    ev_queue.put((kind, {"event": "error", "data": {"message": str(exc)}}), timeout=0.5)
                except queue.Full:
                    pass

        threads: list[threading.Thread] = []
        active_streams: list[tuple[str, str, int]] = [
            ("clock", clk_sql, min(2_000_000, per_stream_cap)),
            ("objectives", obj_sql, per_stream_cap),
        ]
        if bke_sql:
            active_streams.append(("boss_events", bke_sql, min(4_000_000, per_stream_cap)))
        else:
            result["boss_killed_event_capture"]["status"] = "unsupported"
            result["boss_killed_event_capture"]["stream_error"] = (schema_info.get("boss_events_schema") or {}).get("reason")

        for skind, ssql, scap in active_streams:
            t = threading.Thread(target=_run_stream, args=(skind, ssql, scap, stop), daemon=True)
            threads.append(t)
            t.start()

        game_mode_val: int | None = None
        last_hp_by_key: dict[tuple[str, int], int] = {}
        barrack_lanes: set[int] = set()
        hp_drop_examples: list[dict[str, Any]] = []
        seen_drop_keys: set[tuple[str, int]] = set()
        latest_tick: int | None = None
        last_progress_mono = time.monotonic()
        mode_rejected = False
        bke_stream_error: str | None = None
        obj_stream_ended = False

        # Phase 1: Main capture loop (bounded by match_deadline and periodic budget check;
        # CombinedBudgetObjectiveStream already enforces exact byte caps on every chunk reservation,
        # so avoid scanning disk via BrowserBudget.status() on every SSE row!).
        phase1_deadline = match_deadline - (35.0 if do_reconnect else 18.0)
        cached_rem_bytes = self.remaining_run_bytes()
        last_budget_check_mono = time.monotonic()
        clock_seq = 0
        obj_seq = 0
        bke_seq = 0
        with (
            raw_clock_path.open("w", encoding="utf-8") as f_clk,
            raw_obj_path.open("w", encoding="utf-8") as f_obj,
            raw_bke_path.open("w", encoding="utf-8") as f_bke,
        ):
            while time.monotonic() < phase1_deadline and cached_rem_bytes > 500_000:
                now_m = time.monotonic()
                if now_m - last_budget_check_mono >= 5.0:
                    cached_rem_bytes = self.remaining_run_bytes()
                    last_budget_check_mono = now_m
                    if cached_rem_bytes <= 500_000:
                        break
                try:
                    skind, rec = ev_queue.get(timeout=0.5)
                except queue.Empty:
                    if time.monotonic() - last_progress_mono >= 15.0:
                        last_progress_mono = time.monotonic()
                        if callable(on_progress):
                            on_progress({
                                "match_id": match_id,
                                "elapsed_s": round(time.monotonic() - match_start_mono, 1),
                                "objective_rows": result["objective_rows_received"],
                                "hp_changes": result["hp_changes_observed"],
                                "confirmed_destructions": len(obj_tracker._observed_destructions),
                                "boss_events": bke_tracker.raw_rows_received,
                                "bytes_spent": self.run_bytes_spent() - start_bytes,
                            })
                    if obj_stream_ended:
                        break
                    continue

                ev_name = rec.get("event")
                data = rec.get("data") if isinstance(rec.get("data"), dict) else {}

                if skind == "clock":
                    if ev_name == "message" and isinstance(data.get("tick"), int):
                        clock_seq += 1
                        clk_sanitized = sanitize_event_row(data)
                        clk_sanitized["_receive_seq"] = clock_seq
                        clk_sanitized["_stream_generation"] = 0
                        clk_sanitized["_received_at_utc"] = utc_now()
                        f_clk.write(json.dumps(clk_sanitized) + "\n")
                        match_state.apply("clock", data)
                        result["clock_rows_received"] += 1
                        if "game_mode" in data and data.get("game_mode") is not None:
                            gm = decode_game_mode(data.get("game_mode"))
                            if gm is not None:
                                game_mode_val = gm
                                recon.set_game_mode(gm, at_tick=data.get("tick"))
                                result["game_mode_verified"] = gm
                                result["is_normal_mode"] = (gm == 1)
                                if gm != 1 and candidate.get("selection_basis") != "explicit_cli_match_id":
                                    mode_rejected = True
                                    break
                        clk_obs = match_state._elapsed(data["tick"])
                        poi_tracker.apply_gamerules(data, observed_seconds=clk_obs, tick=data["tick"])

                elif skind == "objectives":
                    if ev_name == "connection":
                        obj_tracker.mark_connected()
                        poi_tracker.mark_connected()
                    elif ev_name == "message":
                        obj_seq += 1
                        obj_sanitized = sanitize_event_row(data)
                        obj_sanitized["_receive_seq"] = obj_seq
                        obj_sanitized["_stream_generation"] = obj_tracker.stream_generation
                        f_obj.write(json.dumps(obj_sanitized) + "\n")
                        rk = str(data.get("kind") or "")
                        rtick = parse_valid_int(data.get("tick"), min_value=0)
                        obs_s = match_state._elapsed(rtick) if rtick is not None else None
                        if obs_s is not None and obs_s < 0:
                            obs_s = None
                        if rtick is not None:
                            latest_tick = max(latest_tick or 0, rtick)
                            bke_tracker.set_join_reference_tick(rtick)
                        if rk in POI_KINDS:
                            if poi_tracker.apply_row(data, observed_seconds=obs_s):
                                result["poi_rows_received"] += 1
                        elif rk in ("t1", "t2", "barrack", "t3"):
                            if obj_tracker.apply_row(data, observed_seconds=obs_s):
                                result["objective_rows_received"] += 1
                            recon.apply_row(data, observed_seconds=obs_s)
                            if rtick is not None:
                                poi_tracker.record_progress_tick(rtick, observed_seconds=obs_s)
                            eidx = parse_valid_int(data.get("entity_index"), min_value=0)
                            hp = parse_valid_int(data.get("m_iHealth"))
                            lane = parse_valid_int(data.get("m_iLane"))
                            if rk == "barrack" and lane is not None:
                                barrack_lanes.add(lane)
                            if eidx is not None and hp is not None:
                                key = (rk, eidx)
                                prev_hp = last_hp_by_key.get(key)
                                if prev_hp is not None and hp != prev_hp:
                                    result["hp_changes_observed"] += 1
                                last_hp_by_key[key] = hp
                                if rk in ("t1", "t2", "barrack") and key in obj_tracker._structure_records:
                                    srec = obj_tracker._structure_records[key]
                                    dmg = srec.compute_recent_damage(
                                        at_game_time_s=obs_s if obs_s is not None else (rtick / tick_rate if rtick is not None else None),
                                        at_tick=rtick,
                                    )
                                    if dmg["under_attack"]:
                                        result["under_attack_triggers"] += 1
                                        if key not in seen_drop_keys and len(hp_drop_examples) < 8:
                                            seen_drop_keys.add(key)
                                            hp_drop_examples.append({
                                                "kind": rk,
                                                "entity_index": eidx,
                                                "side": srec.side,
                                                "api_lane": srec.api_lane,
                                                "tick": rtick,
                                                "observed_seconds": round(obs_s, 1) if obs_s is not None else None,
                                                "health": srec.health,
                                                "max_health": srec.max_health,
                                                "recent_drop_pct": dmg["recent_drop_pct"],
                                            })
                    elif ev_name in ("end", "error", "budget_stopped"):
                        obj_stream_ended = True

                elif skind == "boss_events":
                    if ev_name == "connection":
                        bke_tracker.mark_connected(join_tick=latest_tick)
                    elif ev_name == "message":
                        bke_seq += 1
                        bke_sanitized = sanitize_event_row(data)
                        bke_sanitized["_receive_seq"] = bke_seq
                        bke_sanitized["_stream_generation"] = bke_tracker.stream_generation
                        f_bke.write(json.dumps(bke_sanitized) + "\n")
                        rtick = parse_valid_int(data.get("tick"), min_value=0)
                        obs_s = match_state._elapsed(rtick) if rtick is not None else None
                        ev = bke_tracker.apply_row(data, observed_seconds=obs_s)
                        if ev is not None and ev.get("entity_killed") is not None:
                            cat_to_kind = {"guardian": "t1", "walker": "t2", "base_guardian_statue": "barrack"}
                            mk = cat_to_kind.get(ev.get("category"))
                            if mk is not None:
                                eidx_kill = ev.get("entity_killed_index")
                                obj_tracker.corroborate_kill_event(
                                    event_id=ev["event_id"],
                                    tick=ev["tick"],
                                    entity_index=eidx_kill if eidx_kill is not None else ev["entity_killed"],
                                    kind=mk,
                                    side=ev.get("side"),
                                    stream_generation=obj_tracker.stream_generation,
                                    entity_handle=ev.get("entity_killed"),
                                    observed_seconds=ev.get("observed_seconds"),
                                )
                    elif ev_name in ("error", "budget_stopped"):
                        bke_stream_error = str(data.get("message") or data.get("error") or ev_name)
                        bke_tracker.mark_inconclusive(bke_stream_error, status="error" if ev_name == "error" else "budget_stopped")

                # Periodic progress update & early-stop check when rich live evidence is already collected
                if time.monotonic() - last_progress_mono >= 15.0:
                    last_progress_mono = time.monotonic()
                    if callable(on_progress):
                        on_progress({
                            "match_id": match_id,
                            "elapsed_s": round(time.monotonic() - match_start_mono, 1),
                            "objective_rows": result["objective_rows_received"],
                            "hp_changes": result["hp_changes_observed"],
                            "confirmed_destructions": len(obj_tracker._observed_destructions),
                            "boss_events": bke_tracker.raw_rows_received,
                            "bytes_spent": self.run_bytes_spent() - start_bytes,
                        })

                # Early stop once we have BOTH real HP changes + at least 1 real destruction AND >= 1 BossKilledEvent (or 45s after destruction)
                if (
                    result["objective_rows_received"] >= 50
                    and result["hp_changes_observed"] >= 10
                    and len(obj_tracker._observed_destructions) >= 1
                    and bke_tracker.raw_rows_received >= 1
                    and (time.monotonic() - match_start_mono) >= 25.0
                ):
                    break

        stop.set()
        for t in threads:
            t.join(timeout=4.0)

        if mode_rejected:
            result["status"] = "inconclusive"
            result["reason"] = f"Match {match_id} verified non-Normal game_mode={game_mode_val}; skipped."
            result["bytes_spent"] = self.run_bytes_spent() - start_bytes
            result["finished_at_utc"] = utc_now()
            return result

        # Snapshot Phase 1 reconstruction BEFORE Phase 3 reconnect resets recon!
        phase1_recon = recon.reconstruct_at_tick(latest_tick) if latest_tick is not None else recon.reconstruct_at_tick()

        # Phase 2: Bounded Shrine-candidate probe (CCitadel_Destroyable_Building) if supported and time/budget allow
        shrine_stream_error: str | None = None
        if shrine_sql and time.monotonic() < match_deadline - 12.0 and self.remaining_run_bytes() > 500_000:
            shrine_stop = threading.Event()
            shrine_cap = min(1_500_000, self.remaining_run_bytes() // 2)
            shrine_stream = CombinedBudgetObjectiveStream(
                api_key=self.api_key,
                live_v2_root=self.v2_root,
                ledger=self.ledger,
                browser_budget=self.browser_budget,
                session_max_bytes=shrine_cap,
                chunk_reservation_bytes=min(500_000, shrine_cap),
                max_retries=0,
                read_timeout_seconds=15.0,
            )
            s_deadline = min(match_deadline - 10.0, time.monotonic() + 15.0)
            with raw_shrine_path.open("w", encoding="utf-8") as f_sh:
                for rec in shrine_stream.stream(burl, shrine_sql, shrine_stop):
                    if time.monotonic() >= s_deadline:
                        shrine_stop.set()
                        break
                    if rec.get("event") == "message" and isinstance(rec.get("data"), dict):
                        d = rec["data"]
                        f_sh.write(json.dumps(sanitize_event_row(d)) + "\n")
                        rtick = parse_valid_int(d.get("tick"), min_value=0)
                        obs_s = match_state._elapsed(rtick) if rtick is not None else None
                        shrine_tracker.apply_row(d, observed_seconds=obs_s)
                        if shrine_tracker.rows_received >= 120:
                            shrine_stop.set()
                            break
                    elif rec.get("event") in ("error", "end", "budget_stopped"):
                        if rec.get("event") == "error":
                            d_err = rec.get("data") if isinstance(rec.get("data"), dict) else {}
                            shrine_stream_error = str(d_err.get("message") or d_err.get("error") or "stream_error")
                        break
            sh_sum = shrine_tracker.summary()
            result["shrine_candidate_capture"] = {
                "status": (
                    "captured_unverified_candidates"
                    if sh_sum["rows_received"] > 0
                    else ("error" if shrine_stream_error else "inconclusive_no_rows")
                ),
                "rows_received": sh_sum["rows_received"],
                "unique_entities": sh_sum["unique_entities"],
                "entities": sh_sum["entities"][:16],
                "transitions": sh_sum["transitions"][:16],
                "mapping_verified": False,
                "stream_error": shrine_stream_error,
            }
        elif not shrine_sql:
            result["shrine_candidate_capture"]["status"] = "unsupported"

        # Phase 3: Controlled reconnect verification (gen 0 -> gen 1) if enabled and time/budget allow
        if do_reconnect and result["objective_rows_received"] > 0 and time.monotonic() < match_deadline - 6.0 and self.remaining_run_bytes() > 500_000:
            result["reconnect_verification"]["attempted"] = True
            result["reconnect_verification"]["gen0_rows"] = result["objective_rows_received"]
            obj_tracker.reset_on_reconnect()
            poi_tracker.mark_reconnecting("Controlled verification reconnect")
            poi_tracker.reset_on_reconnect()
            poi_tracker.mark_connected()
            recon.reset_on_reconnect()

            # Pre-keyframe gap check: must be bootstrapping / stale with 0 active POI cues
            mid_obj = obj_tracker.state_at_tick(latest_tick)
            mid_poi = poi_tracker.build_snapshot(
                observed_seconds=match_state._elapsed(latest_tick) if latest_tick is not None else None,
                mode="live", status="live", target_tick=latest_tick, tick_rate=tick_rate,
            )
            result["reconnect_verification"]["pre_keyframe_gap_stale"] = bool(
                mid_obj.get("aligned") is False and mid_poi.get("stale") is True
            )

            gen1_stop = threading.Event()
            gen1_cap = min(1_500_000, self.remaining_run_bytes() // 2)
            gen1_stream = CombinedBudgetObjectiveStream(
                api_key=self.api_key,
                live_v2_root=self.v2_root,
                ledger=self.ledger,
                browser_budget=self.browser_budget,
                session_max_bytes=gen1_cap,
                chunk_reservation_bytes=min(500_000, gen1_cap),
                max_retries=0,
                read_timeout_seconds=12.0,
            )
            g1_deadline = min(match_deadline, time.monotonic() + 12.0)
            gen1_rows = 0
            for rec in gen1_stream.stream(burl, obj_sql, gen1_stop):
                if time.monotonic() >= g1_deadline:
                    gen1_stop.set()
                    break
                if rec.get("event") == "message" and isinstance(rec.get("data"), dict):
                    d = rec["data"]
                    if str(d.get("kind") or "") in ("t1", "t2", "barrack", "t3"):
                        rtick = parse_valid_int(d.get("tick"), min_value=0)
                        obs_s = match_state._elapsed(rtick) if rtick is not None else None
                        if obj_tracker.apply_row(d, observed_seconds=obs_s):
                            gen1_rows += 1
                        if gen1_rows >= 25:
                            gen1_stop.set()
                            break
                elif rec.get("event") in ("error", "end", "budget_stopped"):
                    break
            result["reconnect_verification"]["gen1_rows"] = gen1_rows
            result["reconnect_verification"]["passed"] = bool(
                result["reconnect_verification"]["pre_keyframe_gap_stale"] is True and gen1_rows > 0
            )

        bke_state = bke_tracker.state_at_tick(None)
        if bke_sql:
            bke_status = (
                "events_observed"
                if bke_state["unique_events_count"] > 0
                else ("error" if bke_stream_error else "inconclusive_zero_events")
            )
            result["boss_killed_event_capture"] = {
                "status": bke_status,
                "raw_rows_received": bke_state["raw_rows_received"],
                "unique_events": bke_state["unique_events_count"],
                "duplicates_dropped": bke_state["duplicates_dropped"],
                "pre_join_replay_status": bke_state["pre_join_replay_status"],
                "pre_join_events_count": bke_state["pre_join_events_count"],
                "post_join_events_count": bke_state["post_join_events_count"],
                "counts_by_side": bke_state["counts_by_side"],
                "unmapped_raw_classes": bke_state["unmapped_raw_classes"],
                "sanitized_examples": [sanitize_event_row(e) for e in bke_state["events"][:20]],
                "stream_error": bke_stream_error,
            }

        final_recon = phase1_recon
        result["confirmed_tower_destructions"] = len(obj_tracker._observed_destructions)
        result["observed_destructions"] = copy.deepcopy(obj_tracker._observed_destructions)
        result["delete_without_death_count"] = int(final_recon.get("delete_without_death_count") or 0)
        result["barrack_api_lanes_observed"] = sorted(barrack_lanes)
        result["sanitized_hp_drop_examples"] = hp_drop_examples
        result["reconstruction_summary"] = {
            "verification_state": final_recon.get("verification_state"),
            "provenance": final_recon.get("provenance"),
            "join_observed_seconds_bound": final_recon.get("join_observed_seconds_bound"),
            "inferred_view": final_recon.get("inferred_view"),
        }
        result["bytes_spent"] = self.run_bytes_spent() - start_bytes
        result["finished_at_utc"] = utc_now()
        if result["objective_rows_received"] > 0:
            result["status"] = "captured"
            result["reason"] = None
        else:
            result["status"] = "inconclusive"
            result["reason"] = "Zero objective rows arrived within bounded capture window."
        return result


class TruthReconciler:
    """Reconciles captured live destructions, kill events, and Shrine candidates against completed metadata."""

    def __init__(
        self,
        *,
        client: BoundedHttpClient,
        clock_tolerance_seconds: float = 10.0,
        api_key: str | None = None,
    ) -> None:
        self.client = client
        self.clock_tolerance_seconds = float(clock_tolerance_seconds)
        self.api_key = api_key

    def fetch_completed_metadata(self, match_id: int, *, remaining_bytes: int) -> tuple[dict[str, Any] | None, str, float | None]:
        """Conservatively query ``/v1/matches/{match_id}/metadata``. Returns (payload, status, retry_after_epoch)."""
        if remaining_bytes < 500_000:
            return None, "budget_insufficient", None
        try:
            r = self.client.request_bytes(
                "GET",
                f"{BASE}/v1/matches/{int(match_id)}/metadata",
                category="tower_health_verify_metadata",
                cache_key=f"tower_health_meta_{int(match_id)}",
                max_response_bytes=min(4_000_000, remaining_bytes),
                allow_status_codes=(200, 404, 429, 500, 503),
                timeout=(10.0, 25.0),
            )
        except Exception as exc:
            return None, f"error: {exc}", None

        if r.status_code == 200:
            payload = r.json()
            if isinstance(payload, Mapping) and (payload.get("match_info") or payload.get("objectives") or payload.get("duration_s")):
                return dict(payload), "available", None
            return None, "awaiting_truth", None
        if r.status_code == 404:
            return None, "awaiting_truth", None
        if r.status_code == 429:
            wait_s = 60.0
            ra = r.headers.get("Retry-After")
            if ra and ra.isdigit():
                wait_s = max(wait_s, float(ra))
            return None, "rate_limited", time.time() + wait_s
        return None, f"http_{r.status_code}", None

    @staticmethod
    def extract_metadata_objectives(payload: Mapping[str, Any]) -> dict[str, Any]:
        """Extract normalized destroyed objective list from completed-match metadata."""
        info = payload.get("match_info") if isinstance(payload.get("match_info"), Mapping) else payload
        raw_objs = info.get("objectives") or []
        parsed: list[dict[str, Any]] = []
        for item in raw_objs:
            if not isinstance(item, Mapping):
                continue
            dt = parse_valid_float(item.get("destroyed_time_s"))
            if dt is None or dt <= 0:
                continue
            oid = parse_valid_int(item.get("team_objective_id"))
            raw_name = item.get("team_objective")
            if raw_name:
                obj_name = str(raw_name)
                cat = "unknown"
                for prefix, c in (
                    ("TitanShieldGenerator", "shrine"),
                    ("BarrackBoss", "base_paired"),
                    ("Tier1", "guardian"),
                    ("Tier2", "walker"),
                    ("Titan", "patron_stage1"),
                    ("Core", "patron_core"),
                ):
                    if obj_name.startswith(prefix):
                        cat = c
                        break
            elif oid is not None and oid in META_OBJECTIVE_ID_NAMES:
                obj_name, cat = META_OBJECTIVE_ID_NAMES[oid]
            else:
                obj_name, cat = f"id_{oid}", "unknown"

            raw_team = item.get("team")
            if raw_team in (0, "Team0", "team_a"):
                side = "team_a"
            elif raw_team in (1, "Team1", "team_b"):
                side = "team_b"
            else:
                side = None

            meta_api_lane = None
            if obj_name.endswith("Lane1"):
                meta_api_lane = 1
            elif obj_name.endswith("Lane3"):
                meta_api_lane = 4
            elif obj_name.endswith("Lane4"):
                meta_api_lane = 6

            parsed.append({
                "meta_index": len(parsed),
                "objective_name": obj_name,
                "team_objective_id": oid,
                "category": cat,
                "side": side,
                "api_lane": meta_api_lane,
                "destroyed_time_s": round(dt, 2),
            })
        parsed.sort(key=lambda x: x["destroyed_time_s"])
        for idx, item in enumerate(parsed):
            item["meta_index"] = idx
        return {
            "match_id": info.get("match_id"),
            "duration_s": info.get("duration_s"),
            "game_mode": info.get("game_mode"),
            "winning_team": info.get("winning_team"),
            "destroyed_objectives": parsed,
        }

    def reconcile_match(
        self,
        capture: Mapping[str, Any],
        metadata_payload: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        """Compare one live capture against independent completed metadata.

        Strictly separates:
          - ``metadata_available``: whether completed metadata was retrieved
          - ``comparison_count`` / ``verified_match_count`` / ``mismatch_count`` / ``unverifiable_unit_count``
          - ``truth_status``:
              * ``awaiting_truth`` — completed metadata unavailable
              * ``mismatch`` — one or more verifiable comparisons disagreed with independent metadata
              * ``verified_match`` — zero mismatches and >= 1 verifiable comparison agreed within tolerance
              * ``inconclusive`` — metadata available and 0 mismatches, but 0 verifiable comparisons
        """
        match_id = int(capture["match_id"])
        if metadata_payload is None:
            return {
                "match_id": match_id,
                "metadata_available": False,
                "truth_status": "awaiting_truth",
                "comparison_count": 0,
                "verified_match_count": 0,
                "mismatch_count": 0,
                "unverifiable_unit_count": 0,
                "clock_tolerance_seconds": self.clock_tolerance_seconds,
                "tower_destruction_comparisons": [],
                "boss_event_comparisons": [],
                "shrine_candidate_comparisons": [],
                "late_join_inferred_reconciliation": None,
                "shrine_mapping_verified": False,
                "patron_stage1_verified": False,
                "note": "Independent completed metadata not yet available; unknown mismatch counts are NOT zero.",
            }

        meta = self.extract_metadata_objectives(metadata_payload)
        meta_objs = meta["destroyed_objectives"]
        tol = self.clock_tolerance_seconds

        comparison_count = 0
        verified_match_count = 0
        mismatch_count = 0
        unverifiable_unit_count = 0

        # 1. Compare observed in-session tower destructions against independent metadata (strict 1:1!)
        #    Never reuse one metadata event across multiple destructions, and NEVER equate an
        #    individual Base Guardian statue directly to a paired BarrackBossLane* lane-clear event.
        tower_comps: list[dict[str, Any]] = []
        used_tower_meta_indices: set[int] = set()
        kind_to_meta_cat = {"t1": "guardian", "t2": "walker", "t3": "patron_core"}

        observed_destructions = list(capture.get("observed_destructions") or [])
        barrack_by_lane: dict[tuple[str | None, int | None], list[Mapping[str, Any]]] = {}
        non_barrack_obs: list[Mapping[str, Any]] = []
        for obs in observed_destructions:
            if str(obs.get("kind") or "") == "barrack":
                obs_side = obs.get("side")
                obs_lane = parse_valid_int(obs.get("api_lane"), min_value=1)
                barrack_by_lane.setdefault((obs_side, obs_lane), []).append(obs)
            else:
                non_barrack_obs.append(obs)

        def _match_unused_meta(
            *,
            obs_side: str | None,
            obs_cat: str,
            obs_lane: int | None,
            obs_s: float | None,
            used_set: set[int],
        ) -> tuple[dict[str, Any] | None, float | None]:
            if obs_s is None or obs_cat == "unknown":
                return None, None
            best_mo = None
            best_dt = None
            for mo in meta_objs:
                if mo["meta_index"] in used_set:
                    continue
                if mo["side"] != obs_side or mo["category"] != obs_cat:
                    continue
                if obs_lane is not None and mo.get("api_lane") is not None and mo["api_lane"] != obs_lane:
                    continue
                diff = abs(mo["destroyed_time_s"] - obs_s)
                if best_dt is None or diff < best_dt:
                    best_dt = diff
                    best_mo = mo
            return best_mo, best_dt

        for obs in non_barrack_obs:
            obs_s = parse_valid_float(obs.get("observed_seconds"))
            obs_side = obs.get("side")
            obs_kind = str(obs.get("kind") or "")
            obs_lane = parse_valid_int(obs.get("api_lane"), min_value=1)
            obs_cat = kind_to_meta_cat.get(obs_kind, "unknown")

            if obs_cat == "unknown" or obs_s is None or obs_side is None:
                unverifiable_unit_count += 1
                tower_comps.append({
                    "observed_kind": obs.get("kind"),
                    "side": obs_side,
                    "api_lane": obs_lane,
                    "entity_index": obs.get("entity_index"),
                    "unit_scope": "unverifiable_incomplete_observation",
                    "observed_seconds": obs_s,
                    "matched_metadata": None,
                    "delta_seconds": None,
                    "within_tolerance": None,
                    "comparison_status": "inconclusive_incomplete_observation",
                })
                continue

            best, best_dt = _match_unused_meta(
                obs_side=obs_side,
                obs_cat=obs_cat,
                obs_lane=obs_lane,
                obs_s=obs_s,
                used_set=used_tower_meta_indices,
            )
            comparison_count += 1
            within = bool(best is not None and best_dt is not None and best_dt <= tol)
            if within and best is not None:
                used_tower_meta_indices.add(int(best["meta_index"]))
                verified_match_count += 1
                comp_status = "verified_match"
            else:
                mismatch_count += 1
                comp_status = "mismatch_time_exceeded" if best is not None else "mismatch_no_unused_metadata_event"
            tower_comps.append({
                "observed_kind": obs.get("kind"),
                "side": obs_side,
                "api_lane": obs_lane,
                "entity_index": obs.get("entity_index"),
                "unit_scope": "direct_1to1_structure",
                "observed_seconds": obs_s,
                "matched_metadata": best,
                "delta_seconds": round(best_dt, 2) if best_dt is not None else None,
                "within_tolerance": within,
                "comparison_status": comp_status,
            })

        # Base Guardian statues: NEVER equate a single statue destruction to a paired lane-clear!
        # Only when two distinct statues in the same verified (side, api_lane) are destroyed can
        # the second statue's timestamp be compared 1:1 against a paired BarrackBossLane* entry.
        for (obs_side, obs_lane), group in barrack_by_lane.items():
            distinct_entities: dict[Any, Mapping[str, Any]] = {}
            for item in group:
                ekey = (item.get("entity_index"), item.get("incarnation", 0))
                if ekey not in distinct_entities:
                    distinct_entities[ekey] = item
            items = sorted(
                distinct_entities.values(),
                key=lambda x: parse_valid_float(x.get("observed_seconds")) or 0.0,
            )
            if obs_side is not None and obs_lane is not None and len(items) >= 2:
                second = items[1]
                obs_s = parse_valid_float(second.get("observed_seconds"))
                best, best_dt = _match_unused_meta(
                    obs_side=obs_side,
                    obs_cat="base_paired",
                    obs_lane=obs_lane,
                    obs_s=obs_s,
                    used_set=used_tower_meta_indices,
                )
                comparison_count += 1
                within = bool(best is not None and best_dt is not None and best_dt <= tol)
                if within and best is not None:
                    used_tower_meta_indices.add(int(best["meta_index"]))
                    verified_match_count += 1
                    comp_status = "verified_match"
                else:
                    mismatch_count += 1
                    comp_status = "mismatch_time_exceeded" if best is not None else "mismatch_no_unused_metadata_event"
                tower_comps.append({
                    "observed_kind": "barrack",
                    "side": obs_side,
                    "api_lane": obs_lane,
                    "entity_indices": [x.get("entity_index") for x in items[:2]],
                    "unit_scope": "paired_lane_clear_2_statues",
                    "observed_seconds": obs_s,
                    "matched_metadata": best,
                    "delta_seconds": round(best_dt, 2) if best_dt is not None else None,
                    "within_tolerance": within,
                    "comparison_status": comp_status,
                })
            else:
                for item in items:
                    unverifiable_unit_count += 1
                    tower_comps.append({
                        "observed_kind": "barrack",
                        "side": obs_side,
                        "api_lane": obs_lane,
                        "entity_index": item.get("entity_index"),
                        "unit_scope": "individual_base_guardian_statue",
                        "observed_seconds": parse_valid_float(item.get("observed_seconds")),
                        "matched_metadata": None,
                        "delta_seconds": None,
                        "within_tolerance": None,
                        "comparison_status": "not_equated_single_statue_to_paired_lane",
                    })

        # 2. Compare captured BossKilledEvent rows against metadata (1:1 for mapped categories;
        #    diagnostic-only for unmapped numeric class IDs and single Base Guardian statues).
        bke_comps: list[dict[str, Any]] = []
        used_bke_meta_indices: set[int] = set()
        patron_stage1_matched = False
        shrine_matched_bke = False
        bke_cat_to_meta = {
            "guardian": "guardian",
            "walker": "walker",
            "shrine": "shrine",
            "patron_stage1": "patron_stage1",
            "patron_core": "patron_core",
        }
        for ev in (capture.get("boss_killed_event_capture") or {}).get("sanitized_examples") or []:
            ev_s = parse_valid_float(ev.get("observed_seconds"))
            if ev_s is None:
                ev_s = parse_valid_float(ev.get("event_gametime_s"))
            ev_side = ev.get("side")
            ev_cat = str(ev.get("category") or "unknown")
            target_meta_cat = bke_cat_to_meta.get(ev_cat)

            if target_meta_cat is not None and ev_side is not None and ev_s is not None:
                best, best_dt = _match_unused_meta(
                    obs_side=ev_side,
                    obs_cat=target_meta_cat,
                    obs_lane=None,
                    obs_s=ev_s,
                    used_set=used_bke_meta_indices,
                )
                comparison_count += 1
                within = bool(best is not None and best_dt is not None and best_dt <= tol)
                if within and best is not None:
                    used_bke_meta_indices.add(int(best["meta_index"]))
                    verified_match_count += 1
                    comp_status = "verified_match"
                    if best["category"] == "patron_stage1":
                        patron_stage1_matched = True
                    if best["category"] == "shrine":
                        shrine_matched_bke = True
                else:
                    mismatch_count += 1
                    comp_status = "mismatch_time_exceeded" if best is not None else "mismatch_no_unused_metadata_event"
            else:
                # Unmapped numeric class ID or non-paired unit: diagnostic closest match only (never counts as verified!).
                unverifiable_unit_count += 1
                best = None
                best_dt = None
                for mo in meta_objs:
                    if ev_s is not None and (ev_side is None or mo["side"] == ev_side):
                        diff = abs(mo["destroyed_time_s"] - ev_s)
                        if best_dt is None or diff < best_dt:
                            best_dt = diff
                            best = mo
                within = None
                comp_status = (
                    "not_equated_single_statue_to_paired_lane"
                    if ev_cat == "base_guardian_statue"
                    else "diagnostic_unmapped_class"
                )
            bke_comps.append({
                "event_id": ev.get("event_id"),
                "raw_entity_killed_class": ev.get("raw_entity_killed_class"),
                "classified_category": ev_cat,
                "raw_objective_team": ev.get("raw_objective_team"),
                "side": ev_side,
                "observed_seconds": ev_s,
                "objective_mask_change": ev.get("objective_mask_change"),
                "closest_metadata": best,
                "delta_seconds": round(best_dt, 2) if best_dt is not None else None,
                "within_tolerance": within,
                "comparison_status": comp_status,
            })

        # 3. Compare CCitadel_Destroyable_Building transitions against metadata TitanShieldGenerator1/2 (1:1)
        shrine_comps: list[dict[str, Any]] = []
        used_shrine_meta_indices: set[int] = set()
        shrine_candidate_verified = False
        for tr in (capture.get("shrine_candidate_capture") or {}).get("transitions") or []:
            tr_s = parse_valid_float(tr.get("observed_seconds"))
            tr_side = {2: "team_a", 3: "team_b"}.get(tr.get("team"))
            best, best_dt = _match_unused_meta(
                obs_side=tr_side,
                obs_cat="shrine",
                obs_lane=None,
                obs_s=tr_s,
                used_set=used_shrine_meta_indices,
            )
            within = bool(best is not None and best_dt is not None and best_dt <= tol)
            if tr_s is not None and tr_side is not None:
                comparison_count += 1
                if within and best is not None:
                    used_shrine_meta_indices.add(int(best["meta_index"]))
                    verified_match_count += 1
                    comp_status = "verified_match"
                    shrine_candidate_verified = True
                else:
                    mismatch_count += 1
                    comp_status = "mismatch_time_exceeded" if best is not None else "mismatch_no_unused_metadata_event"
            else:
                unverifiable_unit_count += 1
                within = None
                comp_status = "inconclusive_incomplete_observation"
            shrine_comps.append({
                "entity_index": tr.get("entity_index"),
                "event": tr.get("event"),
                "side": tr_side,
                "observed_seconds": tr_s,
                "closest_metadata_shrine": best,
                "delta_seconds": round(best_dt, 2) if best_dt is not None else None,
                "within_tolerance": within,
                "comparison_status": comp_status,
            })

        # 4. Compare late-join inferred tower counts (at join_observed_seconds_bound) against independent metadata
        inferred_reconcile: dict[str, Any] | None = None
        recon_sum = capture.get("reconstruction_summary") or {}
        join_s = parse_valid_float(recon_sum.get("join_observed_seconds_bound"))
        inv = recon_sum.get("inferred_view")
        if join_s is not None and isinstance(inv, Mapping):
            side_checks: dict[str, Any] = {}
            all_exact = True
            for side in ("team_a", "team_b"):
                iv = inv.get(side) if isinstance(inv.get(side), Mapping) else {}
                meta_g = sum(1 for mo in meta_objs if mo["side"] == side and mo["category"] == "guardian" and mo["destroyed_time_s"] <= join_s + tol)
                meta_w = sum(1 for mo in meta_objs if mo["side"] == side and mo["category"] == "walker" and mo["destroyed_time_s"] <= join_s + tol)
                meta_b = sum(1 for mo in meta_objs if mo["side"] == side and mo["category"] == "base_paired" and mo["destroyed_time_s"] <= join_s + tol)
                obs_g = iv.get("guardian_lost")
                obs_w = iv.get("walker_lost")
                obs_b = iv.get("base_lost_paired")
                ok_g = (obs_g == meta_g)
                ok_w = (obs_w == meta_w)
                ok_b = (obs_b == meta_b)
                if not (ok_g and ok_w and ok_b):
                    all_exact = False
                side_checks[side] = {
                    "inferred_guardian_lost": obs_g, "metadata_guardian_lost": meta_g, "guardian_match": ok_g,
                    "inferred_walker_lost": obs_w, "metadata_walker_lost": meta_w, "walker_match": ok_w,
                    "inferred_base_lost_paired": obs_b, "metadata_base_lost_paired": meta_b, "base_match": ok_b,
                }
            comparison_count += 1
            if all_exact:
                verified_match_count += 1
            else:
                mismatch_count += 1
            inferred_reconcile = {
                "join_observed_seconds_bound": round(join_s, 2),
                "all_exact_match": all_exact,
                "sides": side_checks,
            }

        if mismatch_count > 0:
            truth_status = "mismatch"
        elif verified_match_count > 0:
            truth_status = "verified_match"
        else:
            truth_status = "inconclusive"

        return {
            "match_id": match_id,
            "metadata_available": True,
            "truth_status": truth_status,
            "comparison_count": comparison_count,
            "verified_match_count": verified_match_count,
            "mismatch_count": mismatch_count,
            "unverifiable_unit_count": unverifiable_unit_count,
            "metadata_duration_s": meta.get("duration_s"),
            "metadata_game_mode": meta.get("game_mode"),
            "metadata_destroyed_objectives_count": len(meta_objs),
            "clock_tolerance_seconds": tol,
            "tower_destruction_comparisons": tower_comps,
            "boss_event_comparisons": bke_comps,
            "shrine_candidate_comparisons": shrine_comps,
            "late_join_inferred_reconciliation": inferred_reconcile,
            "shrine_mapping_verified": bool(shrine_matched_bke or shrine_candidate_verified),
            "patron_stage1_verified": bool(patron_stage1_matched),
        }
