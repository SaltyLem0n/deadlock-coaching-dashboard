"""20-match objective pilot & schema/mask/causality verification.

Uses ``make_experiment_client()`` (shared durable live-v2 ledger + 2 GB subcap +
DiskCache). Never touches the frozen 100-match v2 test partition.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from deadlock_live.ldo import LIVE_V2_ROOT, VERSION_DIR
from deadlock_live.ldo.transport import make_experiment_client
from deadlock_live.v2.budget import DiskCache, atomic_write_json, utc_now
from deadlock_live.v2.historical import CapabilityAuditor, DEFAULT_API_BASE, HistoricalQueryClient, PATH_MATCHES_METADATA

# Verified mapping from provider sources (ECitadelTeamObjective / match-metadata.ts)
# Team0 = team_a (Hidden King), Team1 = team_b (The Archmother).
# An objective event's `team` is the OWNER that LOST the structure.
OBJECTIVE_PREFIX_TO_KIND: tuple[tuple[str, str], ...] = (
    ("Tier1", "guardian"),
    ("Tier2", "walker"),
    ("BarrackBoss", "base_guardian_group"),
    ("TitanShieldGenerator", "shrine"),
    ("Titan", "patron_stage1"),
    ("Core", "patron_core"),
)


def classify_objective_kind(team_objective: str | None) -> str | None:
    if not isinstance(team_objective, str):
        return None
    if team_objective == "Core":
        return "patron_core"
    if team_objective == "Titan":
        return "patron_stage1"
    for prefix, kind in OBJECTIVE_PREFIX_TO_KIND:
        if team_objective.startswith(prefix):
            return kind
    return None


def team_to_side(team_raw: Any) -> str | None:
    if team_raw in ("Team0", 0, "0", 2, "2", "team_a"):
        return "team_a"
    if team_raw in ("Team1", 1, "1", 3, "3", "team_b"):
        return "team_b"
    return None


def select_representative_20_dev_matches(
    *,
    manifest_path: Path = LIVE_V2_ROOT / "cohort-500" / "cohort_manifest.json",
    protocol_path: Path = LIVE_V2_ROOT / "models" / "live-v2-20261119-ranked500" / "frozen_protocol.json",
) -> list[dict[str, Any]]:
    proto = json.loads(protocol_path.read_text(encoding="utf-8"))
    dev_ids = {int(m) for k in ("fit", "tune", "calibrate") for m in proto["split_manifest"]["splits"][k]}
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    dev_rows = [r for r in manifest["matches"] if int(r["match_id"]) in dev_ids]
    dev_rows.sort(key=lambda r: (r["start_time_utc"], int(r["match_id"])))

    buckets: dict[str, list[dict[str, Any]]] = {
        "short_lt_20m": [r for r in dev_rows if r["duration_s"] < 1200],
        "band_20_30m": [r for r in dev_rows if 1200 <= r["duration_s"] < 1800],
        "band_30_40m": [r for r in dev_rows if 1800 <= r["duration_s"] < 2400],
        "band_40p_m": [r for r in dev_rows if r["duration_s"] >= 2400],
    }
    selected: list[dict[str, Any]] = []
    seen: set[int] = set()
    # Pick 4 from short (or all if <=4), 5 from 20-30, 6 from 30-40, 5 from 40+
    quotas = [("short_lt_20m", 4), ("band_20_30m", 5), ("band_30_40m", 6), ("band_40p_m", 5)]
    for bname, q in quotas:
        pool = buckets[bname]
        # Balance Team0/Team1 wins where possible
        w0 = [r for r in pool if r["team_a_win"] == 1]
        w1 = [r for r in pool if r["team_a_win"] == 0]
        picked: list[dict[str, Any]] = []
        i = 0
        while len(picked) < q and (i < len(w0) or i < len(w1)):
            if i < len(w0) and len(picked) < q:
                picked.append(w0[i])
            if i < len(w1) and len(picked) < q:
                picked.append(w1[i])
            i += 1
        for r in picked:
            mid = int(r["match_id"])
            if mid not in seen:
                seen.add(mid)
                selected.append(r)
    return selected[:20]


def fetch_bulk_metadata_with_objectives(
    match_ids: list[int],
    *,
    http: Any = None,
    batch_size: int = 50,
    api_base: str = DEFAULT_API_BASE,
) -> dict[int, dict[str, Any]]:
    client = http or make_experiment_client()
    out: dict[int, dict[str, Any]] = {}
    for i in range(0, len(match_ids), batch_size):
        chunk = [int(m) for m in match_ids[i : i + batch_size]]
        csv_ids = ",".join(str(m) for m in chunk)
        params = {
            "match_ids": csv_ids,
            "include_info": "true",
            "include_objectives": "true",
            "include_mid_boss": "true",
            "include_player_info": "true",
            "limit": len(chunk),
        }
        cache_key = DiskCache.make_key("ldo_meta_obj_v1", json.dumps(params, sort_keys=True))
        res = client.request_bytes(
            "GET",
            api_base.rstrip("/") + PATH_MATCHES_METADATA,
            category="ldo_metadata_objectives",
            params=params,
            cache_key=cache_key,
            max_response_bytes=15_000_000,
            retries=2,
        )
        records = res.json()
        if not isinstance(records, list):
            raise RuntimeError(f"Unexpected metadata list payload: {type(records).__name__}")
        for rec in records:
            if not isinstance(rec, dict) or rec.get("match_id") is None:
                continue
            # Strip any PII / rank fields before storing or returning
            for pl in rec.get("players") or []:
                if isinstance(pl, dict):
                    pl.pop("account_id", None)
                    for k in [kk for kk in list(pl.keys()) if kk.startswith("player_rank")]:
                        pl.pop(k, None)
            out[int(rec["match_id"])] = rec
    return out


def run_pilot_20() -> dict[str, Any]:
    client = make_experiment_client()
    selected = select_representative_20_dev_matches()
    ids = [int(r["match_id"]) for r in selected]
    records = fetch_bulk_metadata_with_objectives(ids, http=client, batch_size=20)

    raw_dir = VERSION_DIR / "raw" / "pilot_20"
    raw_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(raw_dir / "pilot_20_metadata.json", {"match_ids": ids, "records": list(records.values())})

    # Audit objective semantics across the 20 pilot matches
    kind_counts: Counter[str] = Counter()
    zero_time_counts: Counter[str] = Counter()
    lane_ids_seen: Counter[str] = Counter()
    missing_core_matches: list[dict[str, Any]] = []
    walker_before_guardian: list[dict[str, Any]] = []
    per_match_summary: list[dict[str, Any]] = []

    for r in selected:
        mid = int(r["match_id"])
        rec = records.get(mid)
        if rec is None:
            per_match_summary.append({"match_id": mid, "missing": True})
            continue
        objs = rec.get("objectives") or []
        win_side = team_to_side(rec.get("winning_team"))
        dur_s = int(rec.get("duration_s") or 0)
        pos_events: list[dict[str, Any]] = []
        zero_events = 0
        guardian_times: dict[tuple[str, str], int] = {}
        walker_times: dict[tuple[str, str], int] = {}
        saw_losing_core = False

        for o in objs:
            raw_name = o.get("team_objective")
            kind = classify_objective_kind(raw_name)
            side = team_to_side(o.get("team"))
            t_dest = int(o.get("destroyed_time_s") or 0)
            if t_dest <= 0:
                zero_events += 1
                zero_time_counts[f"{kind or raw_name}"] += 1
                continue
            kind_counts[f"{kind}"] += 1
            if isinstance(raw_name, str) and "Lane" in raw_name:
                lane_ids_seen[raw_name.split("Lane")[-1]] += 1
            pos_events.append({"side": side, "kind": kind, "raw": raw_name, "t": t_dest})
            if kind == "guardian" and side and isinstance(raw_name, str) and "Lane" in raw_name:
                guardian_times[(side, raw_name.split("Lane")[-1])] = t_dest
            if kind == "walker" and side and isinstance(raw_name, str) and "Lane" in raw_name:
                walker_times[(side, raw_name.split("Lane")[-1])] = t_dest
            if kind == "patron_core" and win_side and side != win_side:
                saw_losing_core = True

        for (side, lane), wt in walker_times.items():
            gt = guardian_times.get((side, lane))
            if gt is None or gt > wt:
                walker_before_guardian.append({"match_id": mid, "side": side, "lane": lane, "walker_t": wt, "guardian_t": gt})

        if not saw_losing_core:
            missing_core_matches.append({"match_id": mid, "duration_s": dur_s, "winning_team": rec.get("winning_team"), "pos_obj_count": len(pos_events)})

        per_match_summary.append({
            "match_id": mid,
            "duration_s": dur_s,
            "winning_side": win_side,
            "positive_objective_events": len(pos_events),
            "zero_time_excluded": zero_events,
            "saw_losing_core": saw_losing_core,
            "mid_boss_events": len(rec.get("mid_boss") or []),
        })

    # Probe demo BossKilledEvent & ObjectiveMaskEvent on 2 pilot matches (1 short/mid + 1 40+m)
    openapi = CapabilityAuditor(client).fetch_openapi()
    qclient = HistoricalQueryClient(client, openapi)
    demo_probes: dict[str, Any] = {}
    probe_ids = [ids[0], ids[-1]]
    for pid in probe_ids:
        demo_probes[str(pid)] = {}
        for tname, sql in [
            ("BossKilledEvent", f"SELECT tick, objective_team, objective_mask_change, entity_killed, entity_killed_class, gametime, bosses_remaining FROM BossKilledEvent ORDER BY tick"),
            ("ObjectiveMaskEvent", f"SELECT tick, objective_mask_team0, objective_mask_team1 FROM ObjectiveMaskEvent ORDER BY tick"),
        ]:
            try:
                qres = qclient.submit_and_fetch(pid, f"ldo_probe_{tname}", sql, max_result_bytes=10_000_000)
                demo_probes[str(pid)][tname] = {
                    "row_count": len(qres.rows),
                    "bytes_charged": qres.bytes_charged,
                    "from_cache": qres.from_cache,
                    "rows": qres.rows[:40],
                }
            except Exception as exc:
                demo_probes[str(pid)][tname] = {"error": f"{type(exc).__name__}: {exc}"}

    report = {
        "generated_at_utc": utc_now(),
        "pilot_match_count": len(selected),
        "records_returned": len(records),
        "positive_kind_counts": dict(kind_counts),
        "zero_time_excluded_counts": dict(zero_time_counts),
        "lane_ids_seen": dict(lane_ids_seen),
        "walker_before_guardian_anomalies": walker_before_guardian,
        "unconventional_no_losing_core_matches": missing_core_matches,
        "per_match_summary": per_match_summary,
        "demo_event_probes": demo_probes,
        "budget": client.ledger.experiment_summary(),
    }
    out_path = VERSION_DIR / "audits" / "objective_pilot_20.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out_path, report)
    return report


if __name__ == "__main__":
    rep = run_pilot_20()
    print(json.dumps({k: v for k, v in rep.items() if k not in ("per_match_summary", "demo_event_probes")}, indent=2))
    for pid, p in rep["demo_event_probes"].items():
        print("DEMO PROBE", pid, {k: (v.get("row_count"), v.get("error")) for k, v in p.items()})
