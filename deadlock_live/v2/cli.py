"""Explicit CLI entrypoint for Deadlock Live v2 capability audit, replay checks, match probes, and pilot collection.

No network traffic occurs on import; every download requires an explicit subcommand.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Sequence

from .budget import (
    DEFAULT_LIVE_V2_ROOT,
    HARD_CAP_BYTES,
    BoundedHttpClient,
    BudgetError,
    BudgetLedger,
    HttpClientError,
    RateLimitError,
    atomic_write_json,
)
from .decoding import TIME_ORIGIN_MATCH_RELATIVE, ItemCatalog
from .historical import (
    DEFAULT_PILOT_BUDGET_BYTES,
    CacheOnlyReconstructor,
    CohortCollector,
    HistoricalJobError,
    HistoricalQueryClient,
    LakeDiscoveryClient,
    MatchMetadataClient,
    MatchProbeRunner,
    NoReplayAvailableError,
    PilotCollector,
    ReplayAvailabilityChecker,
    check_ranked_completed_eligibility,
    load_seed_match_ids,
)
from .live_probe import MAX_SAFE_LIVE_CONCURRENT_STREAMS, LiveBroadcastProber
from .schema import (
    DEFAULT_API_BASE,
    CapabilityAuditor,
    SchemaContractError,
    build_game_event_sql,
    build_item_entities_union_sql,
)
from .semantics import (
    build_semantics_draft_manifest,
    publish_verified_semantics,
    verify_cached_replay_semantics,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m deadlock_live.v2",
        description="ICT 336 Deadlock Live v2 budgeted capability audit, replay probes, and pilot collector",
    )
    parser.add_argument(
        "--live-v2-root",
        default=str(DEFAULT_LIVE_V2_ROOT),
        help="Root directory for live-v2 budget ledger, cache, audits, and pilot artifacts",
    )
    parser.add_argument(
        "--api-base",
        default=DEFAULT_API_BASE,
        help="Base URL for Deadlock API (default: https://api.deadlock-api.com)",
    )
    parser.add_argument(
        "--cap-bytes",
        type=int,
        default=HARD_CAP_BYTES,
        help=f"Download byte cap (cannot exceed HARD_CAP_BYTES={HARD_CAP_BYTES:,})",
    )

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("budget-status", help="Print durable download budget, reservation, and cache accounting summary")

    audit = sub.add_parser(
        "capability-audit",
        help="Capture OpenAPI spec, /v1/matches/demo/schema, and same-host /v1/assets/* item/hero catalogs",
    )
    audit.add_argument("--match-id", type=int, default=None, help="Optional match ID for match-specific demo schema")
    audit.add_argument("--include-assets", action="store_true", help="Also audit same-host /v1/assets/items, heroes, client-versions")
    audit.add_argument("--assets-base", default=None, help="Optional alternate assets base URL (defaults to --api-base)")
    audit.add_argument("--client-version", type=int, default=None, help="Optional patch/client_version filter for assets catalog")
    audit.add_argument("--refresh", action="store_true", help="Bypass cached responses and coordinator files and re-fetch")
    audit.add_argument(
        "--no-reuse-coordinator-files",
        action="store_true",
        help="Do not reuse local live-v2/audit/coordinator-openapi.json or coordinator-schema.json",
    )

    replays = sub.add_parser(
        "check-ranked-replays",
        help="Bounded availability check via GET /v1/matches/{id}/salts?disable_steam=true with persistent negative cache",
    )
    replays.add_argument(
        "--match-ids",
        default=None,
        help="Comma-separated ranked match IDs to check (e.g. 119201386,119201388,119201398,119506629)",
    )
    replays.add_argument(
        "--seed-file",
        default=None,
        help="Read-only JSON or CSV file to extract Ranked-only match IDs from",
    )
    replays.add_argument(
        "--discover-older-hours",
        type=float,
        default=None,
        help="Optional: discover completed ranked candidates at least N hours old via /v1/matches/metadata",
    )
    replays.add_argument("--discover-limit", type=int, default=20)
    replays.add_argument("--max-checks", type=int, default=15, help="Max network salts checks in this run")
    replays.add_argument("--stop-after-available", type=int, default=None, help="Stop once N replay-ready IDs are found")
    replays.add_argument("--recheck-unavailable", action="store_true", help="Re-check previously cached negative match IDs")

    probe = sub.add_parser(
        "probe-match",
        help="Run a single-match retrospective SQL probe and empirical timing/packing/identity audit",
    )
    probe_src = probe.add_mutually_exclusive_group(required=True)
    probe_src.add_argument("--match-id", type=int, help="Explicit completed match ID to probe")
    probe_src.add_argument(
        "--metadata-file",
        default=None,
        help="Read-only sanitized ranked metadata JSON file (e.g. live-v2/audit/coordinator-older-ranked-metadata.json)",
    )
    probe_src.add_argument(
        "--discover-latest-ranked",
        action="store_true",
        help="Pick one eligible replay-ready completed ranked match from /v1/matches/metadata (short games included)",
    )
    probe.add_argument(
        "--query-mode",
        choices=("separate", "unified"),
        default="separate",
        help="separate=3 narrow jobs/match; unified=1 hosted UNION ALL job/match",
    )
    probe.add_argument(
        "--strategy",
        choices=("asof", "full", "sample-limit"),
        default="asof",
        help="Historical SQL projection strategy for separate mode (default: asof 5s buckets + transitions)",
    )
    probe.add_argument("--bucket-ticks", type=int, default=320, help="Bucket width in ticks for asof/unified mode")
    probe.add_argument(
        "--list-transition-mode",
        choices=("cast_varchar", "array_length"),
        default="cast_varchar",
        help="How as-of SQL detects list changes (cast_varchar catches same-length swaps)",
    )
    probe.add_argument("--no-salts-check", action="store_true", help="Skip salts pre-check when selecting from candidates")
    probe.add_argument("--max-availability-checks", type=int, default=15)
    probe.add_argument("--max-bytes-per-job", type=int, default=50_000_000)
    probe.add_argument("--poll-interval", type=float, default=2.0)
    probe.add_argument("--max-poll-seconds", type=float, default=180.0)

    pilot = sub.add_parser(
        "collect-pilot",
        help="Collect the budgeted 20-completed-ranked-match pilot (single-owner lease, short games included)",
    )
    pilot.add_argument("--target-matches", type=int, default=20)
    pilot.add_argument("--candidate-limit", type=int, default=50)
    pilot.add_argument("--query-mode", choices=("separate", "unified"), default="separate")
    pilot.add_argument("--strategy", choices=("asof", "full"), default="asof")
    pilot.add_argument("--bucket-ticks", type=int, default=320)
    pilot.add_argument(
        "--list-transition-mode",
        choices=("cast_varchar", "array_length"),
        default="cast_varchar",
    )
    pilot.add_argument("--pilot-budget-bytes", type=int, default=DEFAULT_PILOT_BUDGET_BYTES)
    pilot.add_argument("--max-bytes-per-job", type=int, default=40_000_000)
    pilot.add_argument(
        "--metadata-file",
        default=None,
        help="Read-only sanitized ranked metadata JSON file to reuse at 0 metadata bytes",
    )
    pilot.add_argument(
        "--candidates-file",
        default=None,
        help="Pre-discovered replay-ready candidates JSON (e.g. coordinator-ranked-replay-candidates.json)",
    )
    pilot.add_argument(
        "--discover-lake",
        action="store_true",
        help="Discover replay-ready ranked matches via /v1/sql (match_player INNER JOIN match_salts)",
    )
    pilot.add_argument(
        "--include-short",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Ensure <20m short ranked matches are included/stratified",
    )
    pilot.add_argument(
        "--min-short-matches",
        type=int,
        default=2,
        help="Minimum number of <=1200s short matches to prioritize when available",
    )
    pilot.add_argument(
        "--seed-match-ids-file",
        default=None,
        help="Optional read-only local JSON/CSV file containing Ranked-only candidate match_ids",
    )
    pilot.add_argument("--min-age-hours", type=float, default=None, help="Discover ranked matches at least N hours old")
    pilot.add_argument("--max-age-hours", type=float, default=None, help="Discover ranked matches at most N hours old")
    pilot.add_argument("--no-salts-check", action="store_true")
    pilot.add_argument("--max-availability-checks", type=int, default=40)
    pilot.add_argument("--dry-run", action="store_true", help="Discover and check eligibility/availability without running SQL jobs")

    lake = sub.add_parser(
        "discover-ranked-candidates",
        help="Bounded DuckDB /v1/sql replay-ready ranked candidate discovery (including <20m short games)",
    )
    lake.add_argument("--limit", type=int, default=50)
    lake.add_argument("--min-start-time", default="2026-11-15 00:00:00+00")
    lake.add_argument("--include-short", action=argparse.BooleanOptionalAction, default=True)
    lake.add_argument("--short-limit", type=int, default=20)
    lake.add_argument("--output", default=None, help="Output JSON path under live-v2/audit/")

    verify_cached = sub.add_parser(
        "verify-cached-semantics",
        help="Offline 0-byte verification of cached replay rows against metadata and shop catalog",
    )
    verify_cached.add_argument("--rows-file", default=None)
    verify_cached.add_argument("--metadata-file", default=None)
    verify_cached.add_argument("--catalog-file", default=None)
    verify_cached.add_argument("--output", default=None)

    events_probe = sub.add_parser(
        "probe-events",
        help="Run bounded historical SQL probes for purchase/acquired game events or item entity tables",
    )
    events_probe.add_argument("--match-id", type=int, required=True)
    events_probe.add_argument(
        "--tables",
        default="ItemPurchaseNotificationEvent,ItemAcquiredEvent",
        help="Comma-separated schema-verified event table names",
    )
    events_probe.add_argument(
        "--item-entities-limit",
        type=int,
        default=0,
        help="Optional positive limit on item/upgrade entity tables to UNION ALL probe",
    )
    events_probe.add_argument("--max-bytes-per-job", type=int, default=25_000_000)
    events_probe.add_argument("--output", default=None)

    live = sub.add_parser(
        "probe-live",
        help="Safely probe an already-published live broadcast URL (zero spectate calls, strictly bounded)",
    )
    live_src = live.add_mutually_exclusive_group(required=True)
    live_src.add_argument(
        "--discover-published",
        action="store_true",
        help="Read GET /v1/matches/live/urls (no spectate call) and probe the first live /sync broadcast",
    )
    live_src.add_argument("--broadcast-url", default=None, help="Explicit Valve broadcast URL to probe")
    live_src.add_argument(
        "--from-saved-cache",
        default=None,
        help="Read-only path to an existing broadcast-cache.json (will verify /sync and never fake liveness)",
    )
    live.add_argument("--match-id", type=int, default=None, help="Optional match ID filter/check")
    live.add_argument("--skip-pawn", action="store_true", help="Probe clock and controller only, skipping pawn stream")
    live.add_argument("--sequential", action="store_true", help="Disable concurrent clock+controller+pawn streaming")
    live.add_argument("--max-concurrent", type=int, default=4, help="Concurrent live SSE streams (capped at 16)")
    live.add_argument("--max-seconds", type=float, default=95.0)
    live.add_argument("--max-events", type=int, default=0, help="0 means bounded by --max-seconds and --max-bytes")
    live.add_argument("--max-bytes", type=int, default=8_000_000)

    draft_sem = sub.add_parser(
        "build-semantics-draft",
        help="Offline generate semantics_status_draft.json with real file SHA-256 hashes (gold remains pending until verified)",
    )
    draft_sem.add_argument("--patch-version", type=int, default=6861)
    draft_sem.add_argument("--output", default=None)

    pub_sem = sub.add_parser(
        "publish-semantics",
        help="Validate proof files, SHA-256 hashes, gold proof, and pilot review receipt before writing verified_semantics.json",
    )
    pub_sem.add_argument("--gold-proof", required=True, help="Path to empirical m_iGold vs purchase-event proof JSON")
    pub_sem.add_argument("--pilot-review-receipt", required=True, help="Path to approved >=20-match pilot review receipt JSON")
    pub_sem.add_argument("--patch-version", type=int, default=6861)
    pub_sem.add_argument("--output", default=None)

    recon_cache = sub.add_parser(
        "reconstruct-cache",
        help="Offline cache-only reconstruction and evaluation of collected matches (0 network calls)",
    )
    recon_cache.add_argument("--matches-dir", default=None, help="Input matches dir (default: <live-v2-root>/pilot-20/matches)")
    recon_cache.add_argument("--cache-dir", default=None, help="Cache dir (default: <live-v2-root>/cache)")
    recon_cache.add_argument("--semantics-manifest", default=None, help="Optional draft or verified semantics manifest JSON")
    recon_cache.add_argument("--item-catalog", default=None, help="Optional item catalog JSON path")
    recon_cache.add_argument("--write-output-dir", default=None, help="Optional directory to write rebuilt match JSONs cleanly")
    recon_cache.add_argument("--output", default=None, help="Evaluation report output path")

    cohort = sub.add_parser(
        "collect-cohort",
        help="Resumable >=500-match collector gated by explicit --pilot-review-receipt and <=200 submissions/hr scheduler",
    )
    cohort.add_argument("--pilot-review-receipt", required=True, help="Required reviewed >=20-match pilot approval receipt JSON")
    cohort.add_argument("--target-matches", type=int, default=500)
    cohort.add_argument("--semantics-manifest", default=None)
    cohort.add_argument("--item-catalog", default=None)
    cohort.add_argument("--metadata-file", default=None)
    cohort.add_argument("--cohort-dir", default=None)
    cohort.add_argument("--pilot-dir", default=None)
    cohort.add_argument("--batch-limit", type=int, default=100)
    cohort.add_argument("--max-pages", type=int, default=25)
    cohort.add_argument("--min-unix-timestamp", type=int, default=None)
    cohort.add_argument("--max-unix-timestamp", type=int, default=None)
    cohort.add_argument("--no-salts-check", action="store_true")
    cohort.add_argument("--query-mode", choices=("unified", "separate"), default="unified")
    cohort.add_argument("--strategy", choices=("asof", "full"), default="asof")
    cohort.add_argument("--bucket-ticks", type=int, default=320)
    cohort.add_argument("--list-transition-mode", choices=("cast_varchar", "array_length", "none"), default="cast_varchar")
    cohort.add_argument("--max-bytes-per-job", type=int, default=40_000_000)
    cohort.add_argument("--cohort-budget-bytes", type=int, default=2_500_000_000)
    cohort.add_argument("--max-submissions-per-hour", type=int, default=200)
    cohort.add_argument("--max-wait-seconds-per-turn", type=float, default=3600.0)
    cohort.add_argument(
        "--concurrent-jobs",
        type=int,
        choices=(1, 2, 3, 4),
        default=1,
        help="Bounded concurrent independent match jobs (1..4, default: 1)",
    )
    cohort.add_argument("--dry-run", action="store_true")

    return parser


def _print_json(payload: object) -> None:
    print(json.dumps(payload, indent=2, allow_nan=False))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.live_v2_root)
    ledger = BudgetLedger(root / "budget", cap_bytes=args.cap_bytes)

    if args.command == "budget-status":
        _print_json(ledger.summary())
        return 0

    if args.command == "verify-cached-semantics":
        rows_path = Path(args.rows_file) if args.rows_file else (root / "audit" / "coordinator-cached-replay-rows.json")
        meta_path = Path(args.metadata_file) if args.metadata_file else (root / "audit" / "coordinator-ranked-ready-metadata-full.json")
        cat_path = Path(args.catalog_file) if args.catalog_file else (root / "catalog" / "items.json")
        tables = json.loads(rows_path.read_text(encoding="utf-8"))
        meta_raw = json.loads(meta_path.read_text(encoding="utf-8"))
        meta_match = meta_raw[0] if isinstance(meta_raw, list) else meta_raw
        catalog = ItemCatalog.from_catalog_file(cat_path)
        report = verify_cached_replay_semantics(
            tables,
            meta_match,
            catalog,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
        )
        if args.output:
            atomic_write_json(Path(args.output), report)
        _print_json(report)
        return 0

    if args.command == "build-semantics-draft":
        draft = build_semantics_draft_manifest(root, patch_version=args.patch_version)
        out_path = Path(args.output) if args.output else (root / "audit" / "semantics_status_draft.json")
        atomic_write_json(out_path, draft)
        _print_json({
            "output_path": str(out_path),
            "schema_version": draft["schema_version"],
            "status": draft["status"],
            "ready_for_training": draft["ready_for_training"],
            "death_respawn_verified": draft["groups"]["death_respawn"]["verified"],
            "connected_inventory_verified": draft["groups"]["inventory_unspent"]["connected_inventory_verified"],
            "gold_is_verified_unspent": draft["groups"]["inventory_unspent"]["gold_is_verified_unspent"],
        })
        return 0

    if args.command == "publish-semantics":
        try:
            res = publish_verified_semantics(
                root,
                gold_proof_path=args.gold_proof,
                pilot_review_receipt_path=args.pilot_review_receipt,
                output_path=args.output,
                patch_version=args.patch_version,
            )
            _print_json({
                "published": res["published"],
                "output_path": res["output_path"],
                "status": res["manifest"]["status"],
                "verified_at_utc": res["manifest"]["verified_at_utc"],
            })
            return 0
        except (ValueError, OSError) as err:
            print(json.dumps({"error_type": type(err).__name__, "message": str(err)}, indent=2), file=sys.stderr)
            return 2

    if args.command == "reconstruct-cache":
        recon = CacheOnlyReconstructor(
            root,
            cache_dir=args.cache_dir,
            semantics_manifest_path=args.semantics_manifest,
            item_catalog_path=args.item_catalog,
            # The reconstructor still requires a verified manifest; draft/absent
            # contracts keep currency unknown. Enable published verified fields.
            gold_is_verified_unspent=True,
        )
        in_dir = Path(args.matches_dir) if args.matches_dir else (root / "pilot-20" / "matches")
        out_report = Path(args.output) if args.output else (root / "audit" / "pilot20_cache_reconstruction_report.json")
        try:
            report = recon.reconstruct_directory(
                in_dir,
                output_matches_dir=args.write_output_dir,
                report_path=out_report,
            )
        except ValueError as err:
            print(json.dumps({"error_type": type(err).__name__, "message": str(err)}, indent=2), file=sys.stderr)
            return 2
        _print_json({
            "offline_cache_only": report["offline_cache_only"],
            "bytes_charged": report["bytes_charged"],
            "report_path": report["report_path"],
            "matches_discovered_on_disk": report["matches_discovered_on_disk"],
            "matches_reconstructed": report["matches_reconstructed"],
            "matches_missing_cache": report["matches_missing_cache"],
            "matches_failed": report["matches_failed"],
            "total_raw_samples": report["total_raw_samples"],
            "total_samples": report["total_samples"],
            "total_excluded_samples": report["total_excluded_samples"],
            "excluded_frames_by_reason": report["excluded_frames_by_reason"],
            "invariants": report["invariants"],
            "player_coverage": report["player_coverage"],
            "semantics_contract": report["semantics_contract"],
        })
        return 0

    max_conc = 1
    if args.command == "probe-live" and not bool(args.sequential):
        max_conc = max(1, min(MAX_SAFE_LIVE_CONCURRENT_STREAMS, int(args.max_concurrent)))

    http = BoundedHttpClient(live_v2_root=root, ledger=ledger, max_concurrent=max_conc)

    try:
        if args.command == "capability-audit":
            auditor = CapabilityAuditor(
                http,
                api_base=args.api_base,
                assets_base=args.assets_base,
            )
            receipt = auditor.run_audit(
                match_id=args.match_id,
                include_assets=bool(args.include_assets),
                client_version=args.client_version,
                refresh=bool(args.refresh),
                reuse_coordinator_files=not bool(args.no_reuse_coordinator_files),
            )
            _print_json(receipt)
            return 0

        if args.command == "check-ranked-replays":
            candidate_ids: list[int] = []
            if args.match_ids:
                for token in str(args.match_ids).split(","):
                    text = token.strip()
                    if text:
                        candidate_ids.append(int(text))
            if args.seed_file:
                candidate_ids.extend(load_seed_match_ids(args.seed_file, ranked_only=True))
            if args.discover_older_hours is not None:
                now_ts = int(time.time())
                max_ts = int(now_ts - float(args.discover_older_hours) * 3600)
                min_ts = max_ts - 24 * 3600
                meta_client = MatchMetadataClient(http, api_base=args.api_base)
                discovered = meta_client.discover_recent_ranked_matches(
                    limit=args.discover_limit,
                    min_unix_timestamp=min_ts,
                    max_unix_timestamp=max_ts,
                    include_player_stats=False,
                )
                for rec in discovered:
                    if check_ranked_completed_eligibility(rec) is None and rec.get("match_id"):
                        candidate_ids.append(int(rec["match_id"]))
            if not candidate_ids:
                raise ValueError("Provide --match-ids, --seed-file, or --discover-older-hours")
            checker = ReplayAvailabilityChecker(http, api_base=args.api_base)
            report = checker.check_candidates(
                candidate_ids,
                max_checks=args.max_checks,
                stop_after_available=args.stop_after_available,
                recheck_unavailable=bool(args.recheck_unavailable),
            )
            _print_json({
                "candidates_supplied": report["candidates_supplied"],
                "network_checks_performed": report["network_checks_performed"],
                "available_count": report["available_count"],
                "unavailable_count": report["unavailable_count"],
                "available_match_ids": report["available_match_ids"],
                "unavailable_match_ids": report["unavailable_match_ids"],
                "stopped_reason": report["stopped_reason"],
                "store_summary": checker.store.summary(),
                "budget_used_bytes": report["budget"]["total_downloaded_bytes"],
                "budget_remaining_bytes": report["budget"]["remaining_bytes"],
            })
            return 0

        if args.command == "probe-match":
            runner = MatchProbeRunner(http, api_base=args.api_base)
            report = runner.probe_match(
                match_id=args.match_id,
                discover_latest_ranked=bool(args.discover_latest_ranked),
                metadata_file=args.metadata_file,
                strategy=args.strategy,
                query_mode=args.query_mode,
                bucket_ticks=args.bucket_ticks,
                list_transition_mode=args.list_transition_mode,
                max_bytes_per_job=args.max_bytes_per_job,
                poll_interval_seconds=args.poll_interval,
                max_poll_seconds=args.max_poll_seconds,
                use_salts_check=not bool(args.no_salts_check),
                max_availability_checks=args.max_availability_checks,
            )
            compact = {
                "match_id": report["match_id"],
                "query_mode": report["query_mode"],
                "strategy": report["strategy"],
                "list_transition_mode": report.get("list_transition_mode"),
                "time_origin": report.get("time_origin"),
                "report_path": report["report_path"],
                "schema_match_specific": report["schema_match_specific"],
                "duration_s": (report.get("match_metadata") or {}).get("duration_s"),
                "query_row_counts": {
                    k: (v["coverage"]["row_count"] if (v and "coverage" in v) else (v.get("total_rows") if v else None))
                    for k, v in report["queries"].items()
                },
                "query_bytes_charged": {
                    k: (v.get("bytes_charged") if v else None)
                    for k, v in report["queries"].items()
                },
                "gold_vs_net_worth_evidence": report["gold_vs_net_worth_evidence"],
                "death_transitions_captured": report["death_and_identity_diagnostics"]["observed_death_transitions_captured"],
                "observer_swap_suspects_on_death": report["death_and_identity_diagnostics"]["observer_swap_suspects_on_death"],
                "sample_count": report["causal_reconstruction"]["sample_count"],
                "first_observed_seconds": report["causal_reconstruction"]["first_observed_seconds"],
                "last_observed_seconds": report["causal_reconstruction"]["last_observed_seconds"],
                "sample_trigger_counts": report["causal_reconstruction"]["sample_trigger_counts"],
                "all_samples_have_12_players": report["causal_reconstruction"]["all_samples_have_12_players"],
                "budget_used_bytes": report["budget"]["total_downloaded_bytes"],
                "budget_remaining_bytes": report["budget"]["remaining_bytes"],
            }
            _print_json(compact)
            return 0

        if args.command == "collect-pilot":
            collector = PilotCollector(
                http,
                api_base=args.api_base,
                pilot_budget_bytes=args.pilot_budget_bytes,
            )
            manifest = collector.collect(
                target_matches=args.target_matches,
                candidate_limit=args.candidate_limit,
                strategy=args.strategy,
                query_mode=args.query_mode,
                bucket_ticks=args.bucket_ticks,
                list_transition_mode=args.list_transition_mode,
                max_bytes_per_job=args.max_bytes_per_job,
                seed_match_ids_file=args.seed_match_ids_file,
                candidates_file=args.candidates_file,
                metadata_file=args.metadata_file,
                discover_lake=bool(args.discover_lake),
                include_short=bool(args.include_short),
                min_short_matches=args.min_short_matches,
                min_age_hours=args.min_age_hours,
                max_age_hours=args.max_age_hours,
                use_salts_check=not bool(args.no_salts_check),
                max_availability_checks=args.max_availability_checks,
                dry_run=bool(args.dry_run),
            )
            _print_json({
                "status": manifest.get("status", "dry_run"),
                "query_mode": manifest.get("query_mode"),
                "list_transition_mode": manifest.get("list_transition_mode"),
                "stopped_reason": manifest.get("stopped_reason"),
                "target_matches": manifest.get("target_matches"),
                "collected_matches": manifest.get("collected_matches", manifest.get("replay_ready_count", manifest.get("eligible_count"))),
                "short_games_le_1200s": manifest.get("short_games_le_1200s", manifest.get("short_games_eligible_le_1200s")),
                "total_samples": manifest.get("total_samples"),
                "failures_count": len(manifest.get("failures") or []),
                "budget_used_bytes": manifest["budget"]["total_downloaded_bytes"],
                "budget_remaining_bytes": manifest["budget"]["remaining_bytes"],
            })
            return 0

        if args.command == "discover-ranked-candidates":
            lake_client = LakeDiscoveryClient(http, api_base=args.api_base)
            report = lake_client.discover_ranked_replay_candidates(
                limit=args.limit,
                min_start_time_utc=args.min_start_time,
                include_short=bool(args.include_short),
                short_limit=args.short_limit,
            )
            out_path = Path(args.output) if args.output else (root / "audit" / "lake-ranked-candidates.json")
            atomic_write_json(out_path, report)
            _print_json({
                "output_path": str(out_path),
                "general_count": report["general_count"],
                "short_stratum_count": report["short_stratum_count"],
                "total_unique_candidates": report["total_unique_candidates"],
                "short_candidates_count": report["short_candidates_count"],
                "budget_used_bytes": report["budget"]["total_downloaded_bytes"],
                "budget_remaining_bytes": report["budget"]["remaining_bytes"],
            })
            return 0

        if args.command == "probe-events":
            auditor = CapabilityAuditor(http, api_base=args.api_base)
            openapi = auditor.fetch_openapi()
            schema, _schema_meta = auditor.fetch_demo_schema(openapi, match_id=args.match_id)
            qclient = HistoricalQueryClient(http, openapi, api_base=args.api_base)
            results: dict[str, Any] = {}
            for raw_name in str(args.tables).split(","):
                tname = raw_name.strip()
                if not tname:
                    continue
                sql = build_game_event_sql(schema, tname)
                res = qclient.submit_and_fetch(
                    args.match_id,
                    f"event_{tname}",
                    sql,
                    max_result_bytes=args.max_bytes_per_job,
                )
                results[tname] = {
                    "sql": sql,
                    "row_count": len(res.rows),
                    "bytes_charged": res.bytes_charged,
                    "from_cache": res.from_cache,
                    "sample_rows": res.rows[:15],
                }
            if args.item_entities_limit and args.item_entities_limit > 0:
                union_sql = build_item_entities_union_sql(schema, max_tables=args.item_entities_limit)
                res = qclient.submit_and_fetch(
                    args.match_id,
                    f"item_entities_{args.item_entities_limit}",
                    union_sql,
                    max_result_bytes=args.max_bytes_per_job,
                )
                results["item_entities_union"] = {
                    "sql_bytes": len(union_sql.encode("utf-8")),
                    "max_tables": args.item_entities_limit,
                    "row_count": len(res.rows),
                    "bytes_charged": res.bytes_charged,
                    "from_cache": res.from_cache,
                    "sample_rows": res.rows[:10],
                }
            out_path = Path(args.output) if args.output else (root / "audit" / f"events_probe_{args.match_id}.json")
            payload = {
                "match_id": args.match_id,
                "results": results,
                "budget": ledger.summary(),
            }
            atomic_write_json(out_path, payload)
            _print_json({
                "match_id": args.match_id,
                "output_path": str(out_path),
                "tables": {k: {"row_count": v["row_count"], "bytes_charged": v["bytes_charged"]} for k, v in results.items()},
                "budget_used_bytes": ledger.total_downloaded_bytes,
                "budget_remaining_bytes": ledger.remaining_bytes(),
            })
            return 0

        if args.command == "collect-cohort":
            collector = CohortCollector(
                http,
                api_base=args.api_base,
                cohort_dir=args.cohort_dir,
                pilot_dir=args.pilot_dir,
                cohort_budget_bytes=args.cohort_budget_bytes,
                max_submissions_per_hour=args.max_submissions_per_hour,
            )
            manifest = collector.collect(
                pilot_review_receipt_path=args.pilot_review_receipt,
                target_matches=args.target_matches,
                semantics_manifest_path=args.semantics_manifest,
                item_catalog_path=args.item_catalog,
                metadata_file=args.metadata_file,
                batch_limit=args.batch_limit,
                max_pages=args.max_pages,
                min_unix_timestamp=args.min_unix_timestamp,
                max_unix_timestamp=args.max_unix_timestamp,
                use_salts_check=not bool(args.no_salts_check),
                query_mode=args.query_mode,
                strategy=args.strategy,
                bucket_ticks=args.bucket_ticks,
                list_transition_mode=args.list_transition_mode,
                max_bytes_per_job=args.max_bytes_per_job,
                max_wait_seconds_per_turn=args.max_wait_seconds_per_turn,
                concurrent_jobs=args.concurrent_jobs,
                dry_run=bool(args.dry_run),
            )
            _print_json({
                "status": manifest.get("status", "dry_run"),
                "stopped_reason": manifest.get("stopped_reason"),
                "concurrent_jobs": manifest.get("concurrent_jobs", args.concurrent_jobs),
                "target_matches": manifest.get("target_matches"),
                "collected_matches": manifest.get("collected_matches", manifest.get("eligible_candidates")),
                "pilot_cache_reused_count": manifest.get("pilot_cache_reused_count"),
                "short_games_le_1200s": manifest.get("short_games_le_1200s"),
                "total_samples": manifest.get("total_samples"),
                "excluded_reasons": manifest.get("excluded_reasons"),
                "failures_count": len(manifest.get("failures") or []),
                "budget_used_bytes": manifest["budget"]["total_downloaded_bytes"],
                "budget_remaining_bytes": manifest["budget"]["remaining_bytes"],
            })
            return 0

        if args.command == "probe-live":
            prober = LiveBroadcastProber(http, api_base=args.api_base)
            receipt = prober.probe_broadcast(
                broadcast_url=args.broadcast_url,
                discover_published=bool(args.discover_published),
                saved_cache_path=args.from_saved_cache,
                match_id=args.match_id,
                include_pawn=not bool(args.skip_pawn),
                concurrent=not bool(args.sequential),
                max_seconds_per_stream=args.max_seconds,
                max_events_per_stream=args.max_events if args.max_events > 0 else None,
                max_bytes_per_stream=args.max_bytes,
            )
            _print_json({
                "match_id": receipt.get("match_id"),
                "selection_source": receipt.get("selection_source"),
                "spectate_endpoint_called": receipt.get("spectate_endpoint_called"),
                "live_feature_proof": receipt.get("live_feature_proof"),
                "verdict_reasons": receipt.get("verdict_reasons"),
                "sync_reachable": (receipt.get("sync") or {}).get("reachable"),
                "v2_controller_field_summary": (receipt.get("streams") or {}).get("v2_controller_field_summary"),
                "live_causal_parity": (receipt.get("streams") or {}).get("live_causal_parity"),
                "report_path": receipt.get("report_path"),
                "budget_used_bytes": receipt["budget"]["total_downloaded_bytes"],
                "budget_remaining_bytes": receipt["budget"]["remaining_bytes"],
            })
            return 0

    except (
        BudgetError,
        RateLimitError,
        NoReplayAvailableError,
        SchemaContractError,
        HistoricalJobError,
        HttpClientError,
        ValueError,
    ) as error:
        print(json.dumps({"error_type": type(error).__name__, "message": str(error)}, indent=2), file=sys.stderr)
        return 2

    return 1
