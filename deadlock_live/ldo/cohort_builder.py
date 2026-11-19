"""Candidate discovery, prior-ID exclusion, and bounded cohort collection for LDO-v1.

Strictly preserves all existing live-v2 artifacts, ledgers, and caches.
Uses ``make_experiment_client()`` so every byte is charged against the shared
durable ledger AND bounded by the 2,000,000,000-byte experiment subcap.
"""

from __future__ import annotations

import csv
import datetime
import json
from collections import Counter
from pathlib import Path
from typing import Any

from deadlock_live.ldo import LIVE_V2_ROOT, PROJECT_ROOT, VERSION_DIR
from deadlock_live.ldo.objective_pilot import fetch_bulk_metadata_with_objectives
from deadlock_live.ldo.transport import make_experiment_client
from deadlock_live.v2.budget import atomic_write_json, utc_now
from deadlock_live.v2.historical import (
    CohortCollector,
    MatchMetadataClient,
    ReplayAvailabilityChecker,
    check_ranked_completed_eligibility,
)

CUTOFF_AFTER_COHORT500_UTC = "2026-11-18T14:55:17+00:00"
CUTOFF_AFTER_COHORT500_UNIX = int(datetime.datetime(2026, 11, 18, 14, 55, 18, tzinfo=datetime.timezone.utc).timestamp())


def _read_ids_csv(path: Path) -> set[int]:
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as f:
        r = csv.DictReader(f)
        return {int(row["match_id"]) for row in r if row.get("match_id") and str(row["match_id"]).isdigit()}


def build_prior_exclusion_inventory() -> dict[str, Any]:
    ict324_root = Path(r"D:\SCHOOL DOCs\ICT 324\Deadlock Project")
    sources: dict[str, set[int]] = {
        "ict324_obj_exp_dev": _read_ids_csv(ict324_root / "data-study" / "objective-experiment" / "development.csv"),
        "ict324_obj_exp_fresh": _read_ids_csv(ict324_root / "data-study" / "objective-experiment" / "fresh_test.csv"),
        "ict324_obj_exp_audit": _read_ids_csv(ict324_root / "data-study" / "objective-experiment" / "match_audit.csv"),
        "local_models_clean": _read_ids_csv(PROJECT_ROOT / "models" / "clean_matches.csv"),
        "comeback_20m": _read_ids_csv(PROJECT_ROOT / "experiments" / "comeback-20m" / "matched-checkpoints.csv"),
    }
    m500_path = LIVE_V2_ROOT / "cohort-500" / "cohort_manifest.json"
    if m500_path.exists():
        m500 = json.loads(m500_path.read_text(encoding="utf-8"))
        sources["live_v2_cohort500"] = {int(r["match_id"]) for r in m500.get("matches", [])}
    else:
        sources["live_v2_cohort500"] = set()
    p20_dir = LIVE_V2_ROOT / "pilot-20" / "matches"
    sources["live_v2_pilot20"] = {int(p.stem) for p in p20_dir.glob("*.json")} if p20_dir.exists() else set()

    all_ids = sorted(set().union(*sources.values()))
    payload = {
        "generated_at_utc": utc_now(),
        "counts_by_source": {k: len(v) for k, v in sources.items()},
        "total_unique_excluded_from_final": len(all_ids),
        "excluded_match_ids": all_ids,
    }
    out_path = VERSION_DIR / "manifests" / "prior_exclusion_inventory.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(out_path, payload)
    return payload


def discover_multiday_and_future_candidates(
    *,
    per_day_target: int = 46,
    final_target: int = 230,
) -> dict[str, Any]:
    """Discover replay-available completed ranked matches across >=7 days + strictly-later holdout."""
    inv = build_prior_exclusion_inventory()
    prior_ids = set(inv["excluded_match_ids"])

    client = make_experiment_client()
    mc = MatchMetadataClient(client)
    rc = ReplayAvailabilityChecker(client)
    excluded_reasons: Counter[str] = Counter()

    # 1. Earlier 7 days: 2026-11-11 through 2026-11-17 (centered around 12:00 UTC each day)
    earlier_candidates: list[dict[str, Any]] = []
    seen_ids: set[int] = set(prior_ids)

    for day_str in ["2026-11-11", "2026-11-12", "2026-11-13", "2026-11-14", "2026-11-15", "2026-11-16", "2026-11-17"]:
        day_dt = datetime.datetime.fromisoformat(day_str + "T16:00:00+00:00")
        cursor_max = int(day_dt.timestamp())
        day_min = int(datetime.datetime.fromisoformat(day_str + "T00:00:00+00:00").timestamp())
        day_picked: list[dict[str, Any]] = []
        for _page in range(4):
            if len(day_picked) >= per_day_target:
                break
            batch = mc.discover_recent_ranked_matches(limit=100, min_unix_timestamp=day_min, max_unix_timestamp=cursor_max)
            if not batch:
                break
            page_min_ts: int | None = None
            for cand in batch:
                mid = int(cand["match_id"])
                dt = datetime.datetime.fromisoformat(cand["start_time_utc"])
                ts = int(dt.timestamp())
                page_min_ts = ts if page_min_ts is None else min(page_min_ts, ts)
                if mid in seen_ids:
                    excluded_reasons["already_in_prior_or_seen"] += 1
                    continue
                err = check_ranked_completed_eligibility(cand, allow_pre_sanitized=False)
                if err is not None:
                    excluded_reasons[f"early_{err}"] += 1
                    continue
                avail = rc.check_match(mid)
                if not avail.get("available"):
                    excluded_reasons["early_no_replay"] += 1
                    continue
                seen_ids.add(mid)
                day_picked.append(cand)
                if len(day_picked) >= per_day_target:
                    break
            if page_min_ts is None or page_min_ts >= cursor_max:
                break
            cursor_max = page_min_ts - 1
        earlier_candidates.extend(day_picked)
        print(f"Day {day_str}: picked {len(day_picked)} replay-ready ranked matches", flush=True)

    # 2. Strictly-later untouched final-test candidates: > 2026-11-18T14:55:17Z up to 2026-11-19T06:00:00Z
    future_max = int(datetime.datetime(2026, 11, 19, 6, 0, 0, tzinfo=datetime.timezone.utc).timestamp())
    future_min = CUTOFF_AFTER_COHORT500_UNIX
    future_candidates: list[dict[str, Any]] = []
    cursor_max = future_max
    for _page in range(10):
        if len(future_candidates) >= final_target:
            break
        batch = mc.discover_recent_ranked_matches(limit=100, min_unix_timestamp=future_min, max_unix_timestamp=cursor_max)
        if not batch:
            break
        page_min_ts = None
        for cand in batch:
            mid = int(cand["match_id"])
            dt = datetime.datetime.fromisoformat(cand["start_time_utc"])
            ts = int(dt.timestamp())
            page_min_ts = ts if page_min_ts is None else min(page_min_ts, ts)
            if mid in seen_ids:
                excluded_reasons["future_prior_or_seen"] += 1
                continue
            err = check_ranked_completed_eligibility(cand, allow_pre_sanitized=False)
            if err is not None:
                excluded_reasons[f"future_{err}"] += 1
                continue
            avail = rc.check_match(mid)
            if not avail.get("available"):
                excluded_reasons["future_no_replay"] += 1
                continue
            seen_ids.add(mid)
            future_candidates.append(cand)
            if len(future_candidates) >= final_target:
                break
        if page_min_ts is None or page_min_ts >= cursor_max:
            break
        cursor_max = page_min_ts - 1

    print(f"Future (> {CUTOFF_AFTER_COHORT500_UTC}): picked {len(future_candidates)} replay-ready ranked matches", flush=True)

    # 3. Fetch bulk metadata with objectives for ALL 500 existing + all new candidates
    m500 = json.loads((LIVE_V2_ROOT / "cohort-500" / "cohort_manifest.json").read_text(encoding="utf-8"))
    cohort500_ids = [int(r["match_id"]) for r in m500["matches"]]
    new_ids = [int(r["match_id"]) for r in earlier_candidates] + [int(r["match_id"]) for r in future_candidates]
    all_target_ids = list(dict.fromkeys(cohort500_ids + new_ids))

    obj_meta = fetch_bulk_metadata_with_objectives(all_target_ids, http=client, batch_size=50)
    obj_dir = VERSION_DIR / "raw" / "objectives_metadata"
    obj_dir.mkdir(parents=True, exist_ok=True)
    for mid, rec in obj_meta.items():
        atomic_write_json(obj_dir / f"{mid}.json", rec)

    # Save candidate metadata files in format CohortCollector expects (pre_sanitized)
    for c_list in (earlier_candidates, future_candidates):
        for c in c_list:
            c["distinct_accounts"] = True

    manifest = {
        "generated_at_utc": utc_now(),
        "cohort500_reused_count": len(cohort500_ids),
        "earlier_candidates_count": len(earlier_candidates),
        "future_candidates_count": len(future_candidates),
        "total_target_matches": len(all_target_ids),
        "objectives_metadata_fetched": len(obj_meta),
        "excluded_reasons": dict(excluded_reasons),
        "earlier_candidates": earlier_candidates,
        "future_candidates": future_candidates,
        "budget": client.ledger.experiment_summary(),
    }
    atomic_write_json(VERSION_DIR / "manifests" / "discovered_candidates.json", manifest)
    return manifest


if __name__ == "__main__":
    res = discover_multiday_and_future_candidates()
    print(json.dumps({k: v for k, v in res.items() if k not in ("earlier_candidates", "future_candidates", "budget")}, indent=2))
    print("Budget used:", res["budget"]["experiment_used_bytes"], "remaining:", res["budget"]["experiment_remaining_bytes"])
