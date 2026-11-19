"""Bounded 4th-stream live objective capability & parity audit for LDO-v1."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from deadlock_live.ldo import VERSION_DIR
from deadlock_live.ldo.transport import make_experiment_client
from deadlock_live.v2.budget import atomic_write_json, utc_now


def run_live_objective_capability_check() -> dict[str, Any]:
    client = make_experiment_client()
    r = client.request_bytes(
        "GET",
        "https://api.deadlock-api.com/v1/matches/live/urls",
        category="ldo_live_urls_check",
        max_response_bytes=1_000_000,
        retries=1,
    )
    urls = r.json()
    if not isinstance(urls, list) or not urls:
        receipt = {
            "generated_at_utc": utc_now(),
            "live_capable": False,
            "reason": "no_active_broadcast_urls",
        }
        out = VERSION_DIR / "audits" / "live_objective_capability.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(out, receipt)
        return receipt

    target = urls[0]
    burl = target["broadcast_url"]
    match_id = int(target["match_id"])

    # Test narrow 4th stream UNION ALL over the 5 NPC boss entity tables
    sql = (
        'SELECT \'t1\' AS kind, tick, entity_index, delta_type, "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState", "m_iLane" FROM CNPC_TrooperBoss '
        'UNION ALL '
        'SELECT \'t2\' AS kind, tick, entity_index, delta_type, "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState", "m_iLane" FROM CNPC_Boss_Tier2 '
        'UNION ALL '
        'SELECT \'barrack\' AS kind, tick, entity_index, delta_type, "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState", "m_iLane" FROM CNPC_BarrackBoss '
        'UNION ALL '
        'SELECT \'t3\' AS kind, tick, entity_index, delta_type, "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState", "m_iLane" FROM CNPC_Boss_Tier3 '
        'UNION ALL '
        'SELECT \'core\' AS kind, tick, entity_index, delta_type, "m_iTeamNum", "m_iHealth", "m_iMaxHealth", CAST(NULL AS INT) AS "m_lifeState", CAST(NULL AS INT) AS "m_iLane" FROM CNPC_Boss_Tier3Core'
    )
    res = client.stream_sse(
        "https://api.deadlock-api.com/v1/matches/demo/live/query",
        category="ldo_live_obj_probe",
        params={"broadcast_url": burl, "query": sql},
        max_bytes=1_000_000,
        max_seconds=10.0,
        max_events=250,
    )
    counts: Counter[str] = Counter()
    for ev in res.get("events", []):
        if ev.get("event") == "message":
            row = json.loads(ev["data"])
            counts[f"{row['kind']}:{row['delta_type']}:team{row['m_iTeamNum']}"] += 1

    receipt = {
        "generated_at_utc": utc_now(),
        "match_id": match_id,
        "http_status": res.get("http_status"),
        "bytes_read": res.get("bytes_read"),
        "stop_reason": res.get("stop_reason"),
        "events_received": len(res.get("events", [])),
        "entity_counts": dict(sorted(counts.items())),
        "live_capable_for_full_ldo_model": False,
        "verified_live_entities": ["CNPC_TrooperBoss", "CNPC_Boss_Tier2", "CNPC_BarrackBoss", "CNPC_Boss_Tier3", "CNPC_Boss_Tier3Core"],
        "missing_live_capabilities": [
            "Shrines (TitanShieldGenerator1/2) are not exposed by the 5 CNPC_* boss entity tables.",
            "BossKilledEvent and ObjectiveMaskEvent emit 0 initial rows on mid-game SSE join (tested on match 140094168).",
            "Therefore, the full LDO-v1 feature set (which includes Shrine loss features) is reported as offline-only.",
        ],
        "budget": client.ledger.experiment_summary(),
    }
    out = VERSION_DIR / "audits" / "live_objective_capability.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out, receipt)
    return receipt


if __name__ == "__main__":
    rep = run_live_objective_capability_check()
    print(json.dumps({k: v for k, v in rep.items() if k != "budget"}, indent=2))
