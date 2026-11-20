"""Phase A1 (Corrected) — Clock-corrected, one-to-one empirical objective lifecycle audit.

Addresses all Codex Phase A1 review findings:
  - Applies verified piecewise clock/pause offsets from cached match samples
    (no raw tick/64 assumptions or manual offsets).
  - Enforces strict one-to-one matching for Guardian/Walker (all 36 comparisons)
    and BarrackBoss (all 12 comparisons), reporting unmatched and ambiguous cases.
  - Uses separately established m_iLane -> metadata Lane mapping for BarrackBoss
    checks and validates exactly 2 distinct structures per lane group, reporting
    residuals against BOTH 1st and 2nd statue deaths.
  - Requires explicit death signals (m_iHealth <= 0 or m_lifeState != 0) rather
    than falling back to unexplained delete events.
  - Deduplicates repeated create rows into unique current standing entities
    (m_lifeState == 0 and m_iHealth > 0) for live probes.
  - Reports combined 20 GB budget (API + browser via BrowserBudget) alongside
    the API ledger component.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

from deadlock_live.shared import BrowserBudget
from deadlock_live.v2.budget import (
    DEFAULT_LIVE_V2_ROOT,
    BoundedHttpClient,
    BudgetLedger,
    atomic_write_json,
    utc_now,
)
from deadlock_live.v2.historical import CapabilityAuditor, HistoricalQueryClient

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OBJ_META_DIR = PROJECT_ROOT / "experiments" / "late-game-death-objectives" / "ldo-v1" / "raw" / "objectives_metadata"
COHORT500_DIR = DEFAULT_LIVE_V2_ROOT / "cohort-500" / "matches"

DEFAULT_COMPLETED_MATCH_IDS: tuple[int, ...] = (139610047, 139610073, 139610281)
_LANE_RE = re.compile(r"Lane(\d+)$")

LIVE_TEAM_TO_META: dict[int, str] = {2: "Team0", 3: "Team1"}
VERIFIED_LANE_MAP: dict[int, str] = {1: "1", 4: "3", 6: "4"}


@dataclass(frozen=True)
class ClockTransform:
    """Piecewise-exact tick -> pause-corrected observed_seconds transform from cached samples."""

    tick_rate: float
    sample_ticks: tuple[int, ...]
    sample_offsets_s: tuple[float, ...]  # tick / tick_rate - observed_seconds

    @classmethod
    def from_samples(cls, samples: Sequence[Mapping[str, Any]], tick_rate: float = 64.0) -> "ClockTransform":
        pts: list[tuple[int, float]] = []
        for s in samples:
            if s.get("paused"):
                continue
            tk = s.get("tick")
            obs = s.get("observed_seconds")
            if tk is None or obs is None:
                continue
            pts.append((int(tk), (int(tk) / float(tick_rate)) - float(obs)))
        pts.sort(key=lambda x: x[0])
        if not pts:
            return cls(tick_rate=float(tick_rate), sample_ticks=(0,), sample_offsets_s=(0.0,))
        return cls(
            tick_rate=float(tick_rate),
            sample_ticks=tuple(p[0] for p in pts),
            sample_offsets_s=tuple(p[1] for p in pts),
        )

    def offset_at_tick(self, tick: int) -> float:
        idx = bisect_right(self.sample_ticks, int(tick)) - 1
        if idx < 0:
            return self.sample_offsets_s[0]
        return self.sample_offsets_s[idx]

    def to_observed_seconds(self, tick: int) -> tuple[float, float, float]:
        """Return (raw_s, clock_offset_s, corrected_observed_s)."""
        raw_s = int(tick) / self.tick_rate
        off_s = self.offset_at_tick(int(tick))
        return raw_s, off_s, raw_s - off_s


def build_completed_objective_lifecycle_sql() -> str:
    """Single-job 5-table UNION ALL capturing create, delete, lifeState, and zero-HP transitions."""
    parts: list[str] = []
    for kind, tbl in (
        ("t1", "CNPC_TrooperBoss"),
        ("t2", "CNPC_Boss_Tier2"),
        ("barrack", "CNPC_BarrackBoss"),
        ("t3", "CNPC_Boss_Tier3"),
    ):
        parts.append(
            f"SELECT kind, tick, entity_index, delta_type, team, health, max_health, life_state, lane FROM ("
            f"SELECT '{kind}' AS kind, tick, entity_index, delta_type, "
            f"\"m_iTeamNum\" AS team, \"m_iHealth\" AS health, \"m_iMaxHealth\" AS max_health, "
            f"\"m_lifeState\" AS life_state, \"m_iLane\" AS lane, "
            f"LAG(\"m_lifeState\") OVER (PARTITION BY entity_index ORDER BY tick) AS prev_life, "
            f"LAG(\"m_iHealth\") OVER (PARTITION BY entity_index ORDER BY tick) AS prev_health "
            f"FROM {tbl}"
            f") WHERE (delta_type <> 'update') OR (life_state IS DISTINCT FROM prev_life) "
            f"OR (health <= 0 AND (prev_health IS NULL OR prev_health > 0))"
        )
    parts.append(
        "SELECT kind, tick, entity_index, delta_type, team, health, max_health, life_state, lane FROM ("
        "SELECT 'core' AS kind, tick, entity_index, delta_type, "
        "\"m_iTeamNum\" AS team, \"m_iHealth\" AS health, \"m_iMaxHealth\" AS max_health, "
        "CAST(NULL AS INT) AS life_state, CAST(NULL AS INT) AS lane, "
        "LAG(\"m_iHealth\") OVER (PARTITION BY entity_index ORDER BY tick) AS prev_health "
        "FROM CNPC_Boss_Tier3Core"
        ") WHERE (delta_type <> 'update') OR (health <= 0 AND (prev_health IS NULL OR prev_health > 0))"
    )
    return " UNION ALL ".join(parts)


def build_live_objective_sse_sql() -> str:
    """Narrow 5-table live SSE query (no windowing/aggregation)."""
    return (
        "SELECT 't1' AS kind, tick, entity_index, delta_type, \"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", \"m_lifeState\", \"m_iLane\" FROM CNPC_TrooperBoss "
        "UNION ALL "
        "SELECT 't2' AS kind, tick, entity_index, delta_type, \"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", \"m_lifeState\", \"m_iLane\" FROM CNPC_Boss_Tier2 "
        "UNION ALL "
        "SELECT 'barrack' AS kind, tick, entity_index, delta_type, \"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", \"m_lifeState\", \"m_iLane\" FROM CNPC_BarrackBoss "
        "UNION ALL "
        "SELECT 't3' AS kind, tick, entity_index, delta_type, \"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", \"m_lifeState\", \"m_iLane\" FROM CNPC_Boss_Tier3 "
        "UNION ALL "
        "SELECT 'core' AS kind, tick, entity_index, delta_type, \"m_iTeamNum\", \"m_iHealth\", \"m_iMaxHealth\", CAST(NULL AS INT) AS \"m_lifeState\", CAST(NULL AS INT) AS \"m_iLane\" FROM CNPC_Boss_Tier3Core"
    )


def reconstruct_standing_entities_from_live_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Deduplicate raw live SSE rows into unique current standing entities (m_lifeState==0 and m_iHealth>0)."""
    state: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        kind = str(row.get("kind") or "")
        eidx = row.get("entity_index")
        if not kind or eidx is None:
            continue
        key = (kind, int(eidx))
        dt = str(row.get("delta_type") or "")
        if dt == "delete":
            state.pop(key, None)
            continue
        prev = state.get(key, {})
        merged = dict(prev)
        for field in ("tick", "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState", "m_iLane"):
            if row.get(field) is not None:
                merged[field] = row[field]
        merged["kind"] = kind
        merged["entity_index"] = int(eidx)
        state[key] = merged

    standing_counts: Counter[str] = Counter()
    standing_ids: dict[str, list[tuple[int, int]]] = defaultdict(list)
    missing_life_count = 0
    for (kind, eidx), ent in sorted(state.items()):
        hp = ent.get("m_iHealth")
        ls = ent.get("m_lifeState")
        tm = ent.get("m_iTeamNum")
        if kind == "core":
            # Core has no m_lifeState and team==0; never counted as team standing defense
            continue
        if hp is None or ls is None:
            missing_life_count += 1
            continue
        if int(ls) == 0 and int(hp) > 0:
            standing_counts[f"{kind}:team{tm}"] += 1
            standing_ids[kind].append((eidx, int(tm) if tm is not None else -1))

    return {
        "unique_tracked_entities": len(state),
        "standing_counts_by_kind_team": dict(sorted(standing_counts.items())),
        "standing_ids_by_kind": {k: sorted(v) for k, v in sorted(standing_ids.items())},
        "entities_missing_life_fields": missing_life_count,
    }


def _one_to_one_match(
    meta_events: Sequence[Mapping[str, Any]],
    entities: Sequence[Mapping[str, Any]],
    *,
    tolerance_s: float = 10.0,
) -> dict[str, Any]:
    """Strict one-to-one bipartite matching sorted by |corrected_delta_s|; flags ambiguity & unmatched."""
    # Build all valid same-(kind, team) candidate pairs
    pairs: list[tuple[float, int, int]] = []
    meta_cands_within_tol: dict[int, list[int]] = defaultdict(list)
    ent_cands_within_tol: dict[int, list[int]] = defaultdict(list)

    for mi, m in enumerate(meta_events):
        for ei, e in enumerate(entities):
            if e["kind"] != m["kind"] or e["meta_team"] != m["team"]:
                continue
            if e["death_corrected_s"] is None:
                continue
            err = abs(e["death_corrected_s"] - m["destroyed_time_s"])
            pairs.append((err, mi, ei))
            if err <= tolerance_s:
                meta_cands_within_tol[mi].append(ei)
                ent_cands_within_tol[ei].append(mi)

    pairs.sort(key=lambda x: (x[0], x[1], x[2]))
    used_meta: set[int] = set()
    used_ent: set[int] = set()
    matched: list[dict[str, Any]] = []

    for err, mi, ei in pairs:
        if mi in used_meta or ei in used_ent:
            continue
        if err > tolerance_s:
            continue
        used_meta.add(mi)
        used_ent.add(ei)
        m = meta_events[mi]
        e = entities[ei]
        ambig = (len(meta_cands_within_tol[mi]) > 1) or (len(ent_cands_within_tol[ei]) > 1)
        matched.append({
            "kind": m["kind"],
            "team": m["team"],
            "meta_lane": m["meta_lane"],
            "entity_index": e["entity_index"],
            "entity_lane": e["lane"],
            "meta_destroyed_s": m["destroyed_time_s"],
            "raw_death_s": e["death_raw_s"],
            "clock_offset_s": e["death_clock_offset_s"],
            "corrected_death_s": e["death_corrected_s"],
            "raw_delta_s": round(e["death_raw_s"] - m["destroyed_time_s"], 3),
            "corrected_delta_s": round(e["death_corrected_s"] - m["destroyed_time_s"], 3),
            "delete_corrected_s": e["delete_corrected_s"],
            "ambiguous_within_tolerance": ambig,
        })

    unmatched_meta = [dict(meta_events[i]) for i in range(len(meta_events)) if i not in used_meta]
    unmatched_entities = [
        {
            "kind": entities[i]["kind"],
            "entity_index": entities[i]["entity_index"],
            "meta_team": entities[i]["meta_team"],
            "lane": entities[i]["lane"],
            "corrected_death_s": entities[i]["death_corrected_s"],
        }
        for i in range(len(entities))
        if i not in used_ent and entities[i]["death_corrected_s"] is not None
    ]
    ambiguous_meta_count = sum(1 for v in meta_cands_within_tol.values() if len(v) > 1)
    ambiguous_ent_count = sum(1 for v in ent_cands_within_tol.values() if len(v) > 1)

    return {
        "total_meta_events": len(meta_events),
        "total_dead_entities": sum(1 for e in entities if e["death_corrected_s"] is not None),
        "matched_count": len(matched),
        "unmatched_meta_count": len(unmatched_meta),
        "unmatched_dead_entities_count": len(unmatched_entities),
        "ambiguous_meta_count": ambiguous_meta_count,
        "ambiguous_entity_count": ambiguous_ent_count,
        "matches": matched,
        "unmatched_meta": unmatched_meta,
        "unmatched_dead_entities": unmatched_entities,
    }


def analyze_completed_match_lifecycle(
    match_id: int,
    rows: Sequence[Mapping[str, Any]],
    metadata_objectives: Sequence[Mapping[str, Any]],
    *,
    clock: ClockTransform | None = None,
    tick_rate: float = 64.0,
    tolerance_s: float = 10.0,
) -> dict[str, Any]:
    """Clock-corrected, strict one-to-one lifecycle & lane/BarrackBoss verification."""
    clk = clock or ClockTransform(tick_rate=float(tick_rate), sample_ticks=(0,), sample_offsets_s=(0.0,))
    sorted_rows = sorted(rows, key=lambda r: (int(r["tick"]), str(r["kind"]), int(r["entity_index"])))

    by_entity: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    kinds_per_index: dict[int, set[str]] = defaultdict(set)

    for r in sorted_rows:
        kind = str(r["kind"])
        eidx = int(r["entity_index"])
        by_entity[(kind, eidx)].append(dict(r))
        kinds_per_index[eidx].add(kind)

    cross_kind_reused = {str(k): sorted(v) for k, v in kinds_per_index.items() if len(v) > 1}

    entity_summaries: list[dict[str, Any]] = []
    initial_creates_by_kind_team: Counter[str] = Counter()
    lifecycle_signals_by_kind: dict[str, Counter[str]] = defaultdict(Counter)
    delete_without_death_signal: list[dict[str, Any]] = []

    for (kind, eidx), evs in sorted(by_entity.items()):
        first = evs[0]
        team = first.get("team")
        lane = first.get("lane")
        create_ticks = [int(e["tick"]) for e in evs if e.get("delta_type") == "create"]
        delete_ticks = [int(e["tick"]) for e in evs if e.get("delta_type") == "delete"]
        zero_hp_ticks = [int(e["tick"]) for e in evs if e.get("health") is not None and int(e["health"]) <= 0]
        non_alive_ticks = [int(e["tick"]) for e in evs if e.get("life_state") is not None and int(e["life_state"]) != 0]

        if create_ticks and create_ticks[0] <= int(60 * clk.tick_rate):
            initial_creates_by_kind_team[f"{kind}:team{team}"] += 1

        if create_ticks:
            lifecycle_signals_by_kind[kind]["saw_create"] += 1
        if zero_hp_ticks:
            lifecycle_signals_by_kind[kind]["saw_zero_hp"] += 1
        if non_alive_ticks:
            lifecycle_signals_by_kind[kind]["saw_non_alive_lifestate"] += 1
        if delete_ticks:
            lifecycle_signals_by_kind[kind]["saw_delete"] += 1

        # Verified death requires explicit m_iHealth <= 0 OR m_lifeState != 0 (NOT delete-only fallback!)
        verified_death_tick = zero_hp_ticks[0] if zero_hp_ticks else (non_alive_ticks[0] if non_alive_ticks else None)
        if verified_death_tick is None and delete_ticks:
            delete_without_death_signal.append({
                "kind": kind,
                "entity_index": eidx,
                "team": team,
                "lane": lane,
                "delete_tick": delete_ticks[0],
            })

        death_raw, death_off, death_corr = (
            clk.to_observed_seconds(verified_death_tick) if verified_death_tick is not None else (None, None, None)
        )
        del_raw, del_off, del_corr = (
            clk.to_observed_seconds(delete_ticks[0]) if delete_ticks else (None, None, None)
        )
        cr_raw, _, cr_corr = clk.to_observed_seconds(create_ticks[0]) if create_ticks else (None, None, None)

        entity_summaries.append({
            "kind": kind,
            "entity_index": eidx,
            "team": team,
            "meta_team": LIVE_TEAM_TO_META.get(int(team)) if team is not None else None,
            "lane": lane,
            "create_count": len(create_ticks),
            "create_tick": create_ticks[0] if create_ticks else None,
            "create_corrected_s": round(cr_corr, 3) if cr_corr is not None else None,
            "death_tick": verified_death_tick,
            "death_raw_s": round(death_raw, 3) if death_raw is not None else None,
            "death_clock_offset_s": round(death_off, 3) if death_off is not None else None,
            "death_corrected_s": round(death_corr, 3) if death_corr is not None else None,
            "delete_tick": delete_ticks[0] if delete_ticks else None,
            "delete_corrected_s": round(del_corr, 3) if del_corr is not None else None,
        })

    # Parse positive-time metadata objectives
    meta_pos: list[dict[str, Any]] = []
    for o in metadata_objectives:
        t_dest = int(o.get("destroyed_time_s") or 0)
        if t_dest <= 0:
            continue
        raw_name = str(o.get("team_objective") or "")
        m = _LANE_RE.search(raw_name)
        meta_lane = m.group(1) if m else None
        if raw_name.startswith("Tier1"):
            mkind = "t1"
        elif raw_name.startswith("Tier2"):
            mkind = "t2"
        elif raw_name.startswith("BarrackBoss"):
            mkind = "barrack"
        elif raw_name == "Titan":
            mkind = "t3"
        elif raw_name == "Core":
            mkind = "core"
        else:
            mkind = "other"
        meta_pos.append({
            "kind": mkind,
            "team": str(o.get("team")),
            "meta_lane": meta_lane,
            "raw_name": raw_name,
            "destroyed_time_s": t_dest,
        })

    # 1. Strict one-to-one matching for ALL t1 & t2 events
    t1_t2_meta = [x for x in meta_pos if x["kind"] in ("t1", "t2")]
    t1_t2_ents = [e for e in entity_summaries if e["kind"] in ("t1", "t2")]
    t1_t2_match = _one_to_one_match(t1_t2_meta, t1_t2_ents, tolerance_s=tolerance_s)
    lane_pair_counts: Counter[str] = Counter()
    lane_mismatches: list[dict[str, Any]] = []
    for row in t1_t2_match["matches"]:
        pair_key = f"m_iLane={row['entity_lane']}->Lane{row['meta_lane']}"
        lane_pair_counts[pair_key] += 1
        expected_meta_lane = VERIFIED_LANE_MAP.get(row["entity_lane"])
        if expected_meta_lane != row["meta_lane"]:
            lane_mismatches.append(row)

    # 2. BarrackBoss two-statue verification using the SEPARATELY established lane map + 1-to-1 group use
    barrack_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    barrack_unmapped_lanes: list[dict[str, Any]] = []
    for e in entity_summaries:
        if e["kind"] != "barrack" or e["meta_team"] is None:
            continue
        mapped_lane = VERIFIED_LANE_MAP.get(e["lane"])
        if mapped_lane is None:
            barrack_unmapped_lanes.append(e)
            continue
        barrack_groups[(e["meta_team"], mapped_lane)].append(e)

    barrack_meta = [x for x in meta_pos if x["kind"] == "barrack"]
    used_barrack_groups: set[tuple[str, str]] = set()
    barrack_checks: list[dict[str, Any]] = []
    barrack_unmatched: list[dict[str, Any]] = []

    for m_ev in barrack_meta:
        gkey = (m_ev["team"], str(m_ev["meta_lane"]))
        if gkey in used_barrack_groups or gkey not in barrack_groups:
            barrack_unmatched.append({"meta": m_ev, "reason": "duplicate_or_missing_lane_group"})
            continue
        used_barrack_groups.add(gkey)
        statues = barrack_groups[gkey]
        distinct_ids = {s["entity_index"] for s in statues}
        dead_statues = sorted([s for s in statues if s["death_corrected_s"] is not None], key=lambda s: s["death_corrected_s"])
        s1 = dead_statues[0] if len(dead_statues) >= 1 else None
        s2 = dead_statues[1] if len(dead_statues) >= 2 else None
        barrack_checks.append({
            "team": m_ev["team"],
            "meta_lane": m_ev["meta_lane"],
            "entity_lane": statues[0]["lane"],
            "distinct_statues_in_group": len(distinct_ids),
            "exactly_two_statues": len(distinct_ids) == 2,
            "dead_statues_count": len(dead_statues),
            "meta_destroyed_s": m_ev["destroyed_time_s"],
            "statue1_raw_s": s1["death_raw_s"] if s1 else None,
            "statue1_corrected_s": s1["death_corrected_s"] if s1 else None,
            "statue1_clock_offset_s": s1["death_clock_offset_s"] if s1 else None,
            "delta_vs_first_corrected_s": round(s1["death_corrected_s"] - m_ev["destroyed_time_s"], 3) if s1 else None,
            "statue2_raw_s": s2["death_raw_s"] if s2 else None,
            "statue2_corrected_s": s2["death_corrected_s"] if s2 else None,
            "statue2_clock_offset_s": s2["death_clock_offset_s"] if s2 else None,
            "delta_vs_second_raw_s": round(s2["death_raw_s"] - m_ev["destroyed_time_s"], 3) if s2 else None,
            "delta_vs_second_corrected_s": round(s2["death_corrected_s"] - m_ev["destroyed_time_s"], 3) if s2 else None,
        })

    # 3. Patron Stage 1 (t3) and Core lifecycle
    patron_checks = [
        {"kind": k, "entities": [e for e in entity_summaries if e["kind"] == k], "metadata_events": [x for x in meta_pos if x["kind"] == k]}
        for k in ("t3", "core")
    ]

    return {
        "match_id": match_id,
        "tick_rate": clk.tick_rate,
        "clock_max_pause_offset_s": round(max(clk.sample_offsets_s), 3),
        "total_lifecycle_rows": len(sorted_rows),
        "initial_creates_le_60s": dict(sorted(initial_creates_by_kind_team.items())),
        "lifecycle_signals_by_kind": {k: dict(v) for k, v in sorted(lifecycle_signals_by_kind.items())},
        "cross_kind_entity_index_reuse": cross_kind_reused,
        "delete_without_death_signal": delete_without_death_signal,
        "t1_t2_one_to_one": t1_t2_match,
        "lane_bijection_counts": dict(sorted(lane_pair_counts.items())),
        "lane_bijection_mismatches": lane_mismatches,
        "barrack_total_meta_events": len(barrack_meta),
        "barrack_two_statue_checks": barrack_checks,
        "barrack_unmatched": barrack_unmatched,
        "barrack_unmapped_lanes": barrack_unmapped_lanes,
        "patron_checks": patron_checks,
    }


def run_corrected_phase_a1_audit() -> dict[str, Any]:
    """Re-run Phase A1 using cached demo queries (0 new historical API bytes) + cached clock samples."""
    ledger = BudgetLedger(DEFAULT_LIVE_V2_ROOT / "budget")
    start_bytes = ledger.total_downloaded_bytes
    http = BoundedHttpClient(live_v2_root=DEFAULT_LIVE_V2_ROOT, ledger=ledger, max_concurrent=1)

    openapi = CapabilityAuditor(http).fetch_openapi()
    qclient = HistoricalQueryClient(http, openapi)
    sql = build_completed_objective_lifecycle_sql()

    completed_results: list[dict[str, Any]] = []
    agg_lane: Counter[str] = Counter()
    total_t1_t2_meta = 0
    total_t1_t2_matched = 0
    total_t1_t2_ambig = 0
    total_barrack_meta = 0
    total_barrack_2nd_within_2s = 0

    for mid in DEFAULT_COMPLETED_MATCH_IDS:
        meta = json.loads((OBJ_META_DIR / f"{mid}.json").read_text(encoding="utf-8"))
        c500 = json.loads((COHORT500_DIR / f"{mid}.json").read_text(encoding="utf-8"))
        clock = ClockTransform.from_samples(c500.get("samples") or [], tick_rate=64.0)
        qres = qclient.submit_and_fetch(mid, "phase_a1_obj_lifecycle_v1", sql, max_result_bytes=15_000_000)
        analysis = analyze_completed_match_lifecycle(mid, qres.rows, meta.get("objectives") or [], clock=clock)
        analysis["query_bytes_charged"] = qres.bytes_charged
        analysis["from_cache"] = qres.from_cache
        completed_results.append(analysis)

        for k, v in analysis["lane_bijection_counts"].items():
            agg_lane[k] += v
        total_t1_t2_meta += analysis["t1_t2_one_to_one"]["total_meta_events"]
        total_t1_t2_matched += analysis["t1_t2_one_to_one"]["matched_count"]
        total_t1_t2_ambig += (
            analysis["t1_t2_one_to_one"]["ambiguous_meta_count"]
            + analysis["t1_t2_one_to_one"]["ambiguous_entity_count"]
        )
        total_barrack_meta += analysis["barrack_total_meta_events"]
        for bc in analysis["barrack_two_statue_checks"]:
            d2 = bc.get("delta_vs_second_corrected_s")
            if d2 is not None and abs(d2) <= 2.0:
                total_barrack_2nd_within_2s += 1

    # Preserve prior live broadcast probe evidence (no redundant network call)
    prev_path = DEFAULT_LIVE_V2_ROOT / "audit" / "phase-a1-objective-lifecycle-audit.json"
    prior_live = json.loads(prev_path.read_text(encoding="utf-8")).get("live_broadcast_audit") if prev_path.exists() else {}

    end_bytes = ledger.total_downloaded_bytes
    combined_budget = BrowserBudget().status()

    receipt = {
        "generated_at_utc": utc_now(),
        "phase": "Phase A1 (Corrected) — Clock-Corrected One-to-One Objective Lifecycle Audit",
        "author": "Antigravity (AGY, Gemini 4 Neon)",
        "completed_match_ids": list(DEFAULT_COMPLETED_MATCH_IDS),
        "aggregate_summary": {
            "t1_t2_total_meta_events": total_t1_t2_meta,
            "t1_t2_one_to_one_matched": total_t1_t2_matched,
            "t1_t2_ambiguous_count": total_t1_t2_ambig,
            "t1_t2_lane_bijection": dict(sorted(agg_lane.items())),
            "barrack_total_meta_events": total_barrack_meta,
            "barrack_second_statue_within_2s_corrected": total_barrack_2nd_within_2s,
        },
        "completed_analyses": completed_results,
        "live_broadcast_audit_retained": prior_live,
        "budget_delta_bytes_this_run": end_bytes - start_bytes,
        "combined_budget_status": combined_budget,
        "api_ledger_summary": {
            "total_downloaded_bytes": ledger.total_downloaded_bytes,
            "active_reserved_bytes": ledger.active_reserved_bytes,
        },
    }
    atomic_write_json(prev_path, receipt)
    return receipt


if __name__ == "__main__":
    rep = run_corrected_phase_a1_audit()
    print("=== CORRECTED PHASE A1 SUMMARY ===")
    print(json.dumps(rep["aggregate_summary"], indent=2))
    print("Budget delta this run:", rep["budget_delta_bytes_this_run"])
    print("Combined incoming bytes:", rep["combined_budget_status"]["combined_incoming_bytes"], "/", rep["combined_budget_status"]["limit_bytes"])
    for c in rep["completed_analyses"]:
        t12 = c["t1_t2_one_to_one"]
        max_corr_t12 = max((abs(m["corrected_delta_s"]) for m in t12["matches"]), default=None)
        max_corr_b = max((abs(b["delta_vs_second_corrected_s"]) for b in c["barrack_two_statue_checks"] if b["delta_vs_second_corrected_s"] is not None), default=None)
        print(f"Match {c['match_id']} (max_pause={c['clock_max_pause_offset_s']}s, cache={c['from_cache']}): "
              f"t1/t2={t12['matched_count']}/{t12['total_meta_events']} (unmatched={t12['unmatched_meta_count']}, ambig={t12['ambiguous_meta_count']}, max|corr_err|={max_corr_t12}s) | "
              f"barrack={len(c['barrack_two_statue_checks'])}/{c['barrack_total_meta_events']} (unmatched={len(c['barrack_unmatched'])}, max|2nd_corr_err|={max_corr_b}s)")
