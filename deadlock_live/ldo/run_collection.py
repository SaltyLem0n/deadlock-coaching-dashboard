"""Bounded resumable cohort collection for LDO-v1 new matches (earlier 7d + future holdout)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deadlock_live.ldo import LIVE_V2_ROOT, VERSION_DIR
from deadlock_live.ldo.transport import make_experiment_client
from deadlock_live.v2.budget import atomic_write_json, utc_now
from deadlock_live.v2.historical import CohortCollector


def run_ldo_collection(*, concurrent_jobs: int = 4, max_matches: int | None = None) -> dict[str, Any]:
    cand_path = VERSION_DIR / "manifests" / "discovered_candidates.json"
    if not cand_path.exists():
        raise FileNotFoundError(f"Missing {cand_path}; run deadlock_live.ldo.cohort_builder first")
    cand_data = json.loads(cand_path.read_text(encoding="utf-8"))
    all_cands = list(cand_data["earlier_candidates"]) + list(cand_data["future_candidates"])
    if max_matches is not None:
        all_cands = all_cands[: int(max_matches)]

    cand_file = VERSION_DIR / "manifests" / "collection_candidates_input.json"
    atomic_write_json(cand_file, all_cands)

    cohort_dir = VERSION_DIR / "cohort"
    cohort_dir.mkdir(parents=True, exist_ok=True)
    # Use a fresh scheduler file under ldo-v1/cohort so we don't touch live-v2/cohort-500
    client = make_experiment_client(max_concurrent=1)
    collector = CohortCollector(
        client,
        cohort_dir=cohort_dir,
        pilot_dir=LIVE_V2_ROOT / "pilot-20",
        cohort_budget_bytes=1_500_000_000,
        max_submissions_per_hour=195,
    )
    pilot_receipt = LIVE_V2_ROOT / "audit" / "pilot20_review_receipt.json"
    if not pilot_receipt.exists():
        # Fallback to any pilot review receipt in live-v2/audit
        for p in (LIVE_V2_ROOT / "audit").glob("*pilot*review*.json"):
            pilot_receipt = p
            break

    manifest = collector.collect(
        pilot_review_receipt_path=pilot_receipt,
        target_matches=len(all_cands),
        semantics_manifest_path=LIVE_V2_ROOT / "audit" / "verified_semantics.json",
        item_catalog_path=LIVE_V2_ROOT / "audit" / "item_catalog.json",
        metadata_file=cand_file,
        use_salts_check=False,
        query_mode="unified",
        strategy="asof",
        bucket_ticks=320,
        concurrent_jobs=concurrent_jobs,
    )
    return {
        "generated_at_utc": utc_now(),
        "status": manifest.get("status"),
        "stopped_reason": manifest.get("stopped_reason"),
        "target_matches": manifest.get("target_matches"),
        "collected_matches": manifest.get("collected_matches"),
        "failures_count": len(manifest.get("failures") or []),
        "budget": client.ledger.experiment_summary(),
    }


if __name__ == "__main__":
    res = run_ldo_collection()
    print(json.dumps({k: v for k, v in res.items() if k != "budget"}, indent=2))
    print("Experiment bytes used:", res["budget"]["experiment_used_bytes"])
