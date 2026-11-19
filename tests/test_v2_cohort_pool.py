"""Deterministic unit tests for bounded CohortCollector worker pool (--concurrent-jobs 1..4).

All payloads and sessions in this file are synthetic local test fixtures; zero network
calls are made and no production live-v2 files, ledgers, or caches are read or mutated.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from deadlock_live.v2.budget import BoundedHttpClient, BudgetLedger, HttpClientError
from deadlock_live.v2.cli import build_parser
from deadlock_live.v2.historical import CohortCollector, HistoricalQueryClient
from deadlock_live.v2.schema import OpenApiWireAdapter


class _FakeStreamResponse:
    """Minimal thread-safe fake requests.Response for scripted tests."""

    def __init__(self, status_code: int = 200, *, body: bytes = b"", headers: dict[str, str] | None = None):
        self.status_code = status_code
        self._chunks = [body] if body else []
        self.headers = dict(headers or {})
        self.closed = False

    def iter_content(self, chunk_size: int = 65536):
        for chunk in self._chunks:
            yield chunk

    def close(self) -> None:
        self.closed = True


class _ThreadSafeScriptedSession:
    """Per-worker fake session recording calls and thread usage cleanly."""

    def __init__(self, session_id: int, handler, shared_log: list[dict], log_lock: threading.Lock):
        self.session_id = session_id
        self._handler = handler
        self._shared_log = shared_log
        self._log_lock = log_lock
        self.calls: list[dict] = []
        self.closed = False
        self._active_guard = threading.Lock()
        self.concurrent_reentry_detected = False

    def request(self, method, url, params=None, json=None, headers=None, stream=True, timeout=None):
        acquired = self._active_guard.acquire(blocking=False)
        if not acquired:
            self.concurrent_reentry_detected = True
            self._active_guard.acquire()
        try:
            call = {
                "session_id": self.session_id,
                "thread_id": threading.get_ident(),
                "method": method,
                "url": url,
                "params": params,
                "json": json,
                "headers": dict(headers or {}),
            }
            with self._log_lock:
                self._shared_log.append(call)
                idx = len(self._shared_log)
            self.calls.append(call)
            return self._handler(call, idx)
        finally:
            self._active_guard.release()

    def close(self) -> None:
        self.closed = True


def _make_openapi_fixture() -> dict:
    return {
        "openapi": "3.1.0",
        "info": {"title": "Synthetic Deadlock API Fixture", "version": "test-1.0"},
        "components": {
            "schemas": {
                "DemoQueryRequest": {
                    "type": "object",
                    "required": ["match_id", "query"],
                    "properties": {
                        "match_id": {"type": "integer"},
                        "query": {"type": "string"},
                        "format": {"type": "string", "enum": ["parquet", "jsonl", "json", "csv"]},
                    },
                },
                "DemoQueryJob": {
                    "type": "object",
                    "properties": {
                        "job_id": {"type": "string"},
                        "status": {"type": "string"},
                        "download_url": {"type": "string"},
                    },
                },
            }
        },
        "paths": {
            "/v1/matches/demo/schema": {
                "get": {
                    "parameters": [
                        {"name": "match_id", "in": "query", "required": False, "schema": {"type": "integer"}}
                    ],
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/v1/matches/demo/query": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/DemoQueryRequest"}}},
                    },
                    "responses": {
                        "202": {
                            "description": "Accepted",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/DemoQueryJob"}}},
                        }
                    },
                }
            },
            "/v1/matches/demo/query/{job_id}": {
                "get": {
                    "parameters": [
                        {"name": "job_id", "in": "path", "required": True, "schema": {"type": "string"}}
                    ],
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/DemoQueryJob"}}},
                        }
                    },
                }
            },
            "/v1/matches/metadata": {"get": {"responses": {"200": {"description": "OK"}}}},
            "/v1/matches/{match_id}/metadata": {"get": {"responses": {"200": {"description": "OK"}}}},
        },
    }


def _make_demo_schema_fixture() -> dict:
    return {
        "match_id": 9990001,
        "patch": "fixture-patch",
        "tables": [
            {
                "name": "CCitadelPlayerController",
                "columns": [
                    {"name": "m_iTeamNum", "data_type": "Int32", "nullable": False},
                    {"name": "m_PlayerDataGlobal__m_nHeroID", "data_type": "Int32", "nullable": True},
                    {"name": "m_unLobbyPlayerSlot", "data_type": "Binary", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_iGoldNetWorth", "data_type": "Int32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_iPlayerKills", "data_type": "Int32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_iDeaths", "data_type": "Int32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_iPlayerAssists", "data_type": "Int32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_flRespawnTime", "data_type": "Float32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_iHealth", "data_type": "Int32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_iGold", "data_type": "Int32", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_vecAbilityUpgradeState__m_ItemID", "data_type": "List<Binary>", "nullable": True},
                    {"name": "m_PlayerDataGlobal__m_vecAbilityUpgradeState__m_nUpgradeInfo", "data_type": "List<Binary>", "nullable": True},
                    {"name": "m_hPawn", "data_type": "UInt32", "nullable": True},
                    {"name": "m_iConnected", "data_type": "Int32", "nullable": True},
                ],
            },
            {
                "name": "CCitadelPlayerPawn",
                "columns": [
                    {"name": "m_lifeState", "data_type": "UInt8", "nullable": True},
                    {"name": "m_flDeathTime", "data_type": "Float32", "nullable": True},
                    {"name": "m_flRespawnTime", "data_type": "Float32", "nullable": True},
                    {"name": "m_iHealth", "data_type": "Int32", "nullable": True},
                    {"name": "m_iTeamNum", "data_type": "Int32", "nullable": True},
                    {"name": "m_hController", "data_type": "UInt32", "nullable": True},
                ],
            },
            {
                "name": "CCitadelGameRulesProxy",
                "columns": [
                    {"name": "m_pGameRules__m_flGameStartTime", "data_type": "Float32", "nullable": True},
                    {"name": "m_pGameRules__m_nMatchClockUpdateTick", "data_type": "Int32", "nullable": True},
                    {"name": "m_pGameRules__m_flMatchClockAtLastUpdate", "data_type": "Float32", "nullable": True},
                    {"name": "m_pGameRules__m_nTotalPausedTicks", "data_type": "Int32", "nullable": True},
                    {"name": "m_pGameRules__m_nPauseStartTick", "data_type": "Int32", "nullable": True},
                    {"name": "m_pGameRules__m_bGamePaused", "data_type": "Boolean", "nullable": True},
                    {"name": "m_pGameRules__m_bServerPaused", "data_type": "Boolean", "nullable": True},
                    {"name": "m_pGameRules__m_eGameState", "data_type": "Int32", "nullable": True},
                ],
            },
        ],
    }


def _make_unified_ndjson(match_id: int) -> bytes:
    rows: list[dict] = []
    for tick in (640, 960):
        rows.append({
            "_src": "clock",
            "tick": tick,
            "entity_index": 1,
            "delta_type": "create" if tick == 640 else "update",
            "game_start_time": 0.0,
            "clock_tick": tick,
            "clock_seconds": tick / 64.0,
            "total_paused_ticks": 0,
            "pause_start_tick": 0,
            "paused": False,
            "server_paused": False,
            "game_state": 7,
        })
        for slot in range(12):
            ctrl_idx = 10 + slot
            pawn_idx = 100 + slot
            team = 2 if slot < 6 else 3
            rows.append({
                "_src": "controller",
                "tick": tick,
                "entity_index": ctrl_idx,
                "delta_type": "create" if tick == 640 else "update",
                "team": team,
                "hero_id": 1 + slot,
                "lobby_slot": f"{slot:02x}",
                "souls": 1000 + slot * 100 + (tick // 10) + (match_id % 17),
                "kills": 1 if slot == 0 else 0,
                "deaths": 0,
                "assists": 1,
                "controller_gold_raw": 250,
                "pawn_handle": (1 << 14) | pawn_idx,
                "controller_respawn_time": 0.0,
                "controller_health": 600,
                "connected_state": 0,
            })
            rows.append({
                "_src": "pawn",
                "tick": tick,
                "entity_index": pawn_idx,
                "delta_type": "create" if tick == 640 else "update",
                "pawn_team": team,
                "pawn_controller_handle": (1 << 14) | ctrl_idx,
                "pawn_life_state": 0,
                "pawn_health": 600,
                "pawn_death_time": 0.0,
                "pawn_respawn_time": 0.0,
            })
    return ("\n".join(json.dumps(r) for r in rows) + "\n").encode("utf-8")


def _write_test_inputs(root: Path, match_specs: list[tuple[int, int, str]]) -> tuple[Path, Path]:
    receipt = root / "pilot_receipt.json"
    receipt.write_text(
        json.dumps({"approved_for_cohort_expansion": True, "pilot_matches_evaluated": 20}),
        encoding="utf-8",
    )
    records = []
    for idx, (match_id, duration_s, winning_team) in enumerate(match_specs):
        records.append({
            "match_id": match_id,
            "start_time_utc": f"2026-11-18T10:{idx:02d}:00+00:00",
            "duration_s": duration_s,
            "game_mode": "Normal",
            "match_mode": "Ranked",
            "match_outcome": "TeamWin",
            "winning_team": winning_team,
            "team_a_win": 1 if winning_team == "Team0" else 0,
            "not_scored": False,
            "distinct_accounts": True,
            "retrieved_at_utc": "2026-11-18T18:00:00+00:00",
            "players": [
                {"team": "Team0" if i < 6 else "Team1", "player_slot": i, "hero_id": i + 1}
                for i in range(12)
            ],
        })
    meta_file = root / "meta.json"
    meta_file.write_text(json.dumps(records), encoding="utf-8")
    return receipt, meta_file


class TestV2CohortPool(unittest.TestCase):
    def test_failed_submission_never_retries_post_under_one_pacing_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            slots = []
            session = _ThreadSafeScriptedSession(
                0, lambda call, idx: _FakeStreamResponse(500, body=b'provider error'),
                calls, threading.Lock(),
            )
            http = BoundedHttpClient(live_v2_root=Path(tmp), session=session, max_retries=3)
            client = HistoricalQueryClient(http, OpenApiWireAdapter(_make_openapi_fixture()))
            with self.assertRaises(HttpClientError):
                client.submit_and_fetch(
                    9901, 'clock', 'SELECT 1',
                    submission_pacing_callback=lambda: slots.append('permit'),
                )
            self.assertEqual(len(slots), 1)
            self.assertEqual([c['method'] for c in calls], ['POST'])
            self.assertEqual(http.ledger.summary()['total_downloaded_bytes'], len(b'provider error'))

    def test_cli_concurrent_jobs_bounds_and_production_target_default(self):
        parser = build_parser()
        default_args = parser.parse_args(["collect-cohort", "--pilot-review-receipt", "receipt.json"])
        self.assertEqual(default_args.concurrent_jobs, 1)
        self.assertGreaterEqual(default_args.target_matches, 500)

        args4 = parser.parse_args(["collect-cohort", "--pilot-review-receipt", "receipt.json", "--concurrent-jobs", "4"])
        self.assertEqual(args4.concurrent_jobs, 4)

        for bad in ("0", "5"):
            with self.assertRaises(SystemExit):
                parser.parse_args(["collect-cohort", "--pilot-review-receipt", "receipt.json", "--concurrent-jobs", bad])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, _meta = _write_test_inputs(root, [(1001, 1400, "Team0")])
            http = BoundedHttpClient(live_v2_root=root, session=_ThreadSafeScriptedSession(0, lambda c, n: _FakeStreamResponse(404), [], threading.Lock()))
            collector = CohortCollector(http, cohort_dir=root / "cohort")
            for invalid in (0, 5, True):
                with self.assertRaises(ValueError):
                    collector.collect(pilot_review_receipt_path=receipt, target_matches=1, concurrent_jobs=invalid)

    def test_max_concurrency_session_isolation_and_out_of_order_preserves_candidate_order(self):
        match_specs = [
            (1001, 900, "Team0"),   # short game
            (1002, 1500, "Team1"),
            (1003, 1800, "Team0"),
            (1004, 1100, "Team1"),  # short game
            (1005, 1600, "Team0"),
            (1006, 1700, "Team1"),  # beyond target_matches=5, must not be submitted
        ]
        openapi_bytes = json.dumps(_make_openapi_fixture()).encode("utf-8")
        schema_bytes = json.dumps(_make_demo_schema_fixture()).encode("utf-8")

        def run_with_concurrency(conc: int, tmp_dir: Path) -> tuple[dict, int, list[int], list[int]]:
            receipt, meta_file = _write_test_inputs(tmp_dir, match_specs)
            shared_log: list[dict] = []
            log_lock = threading.Lock()
            sessions: list[_ThreadSafeScriptedSession] = []
            counter_lock = threading.Lock()
            inflight_count = 0
            peak_inflight = 0
            first_four_barrier = threading.Barrier(4, timeout=5.0) if conc == 4 else None
            # Force reverse completion order across the initial 4 concurrent matches: 1004, 1003, 1002, 1001
            order_gates = {mid: threading.Event() for mid in (1001, 1002, 1003, 1004)}

            def make_session() -> _ThreadSafeScriptedSession:
                with counter_lock:
                    sid = len(sessions)
                    sess = _ThreadSafeScriptedSession(sid, handler, shared_log, log_lock)
                    sessions.append(sess)
                    return sess

            def handler(call: dict, _idx: int) -> _FakeStreamResponse:
                nonlocal inflight_count, peak_inflight
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    mid = int(call["json"]["match_id"])
                    with counter_lock:
                        inflight_count += 1
                        peak_inflight = max(peak_inflight, inflight_count)
                    if first_four_barrier is not None and mid in (1001, 1002, 1003, 1004):
                        first_four_barrier.wait()
                    return _FakeStreamResponse(202, body=json.dumps({"job_id": f"job-{mid}", "status": "pending"}).encode("utf-8"))
                if call["method"] == "GET" and "/v1/matches/demo/query/job-" in url:
                    mid = int(url.rsplit("job-", 1)[1])
                    if conc == 4 and mid in (1001, 1002, 1003):
                        next_mid = mid + 1
                        order_gates[next_mid].wait(timeout=5.0)
                    return _FakeStreamResponse(200, body=json.dumps({
                        "status": "completed",
                        "download_url": f"https://cdn.example.test/artifacts/{mid}.ndjson",
                    }).encode("utf-8"))
                if "cdn.example.test/artifacts/" in url:
                    mid = int(url.rsplit("/", 1)[1].split(".")[0])
                    with counter_lock:
                        inflight_count -= 1
                    if conc == 4 and mid in order_gates:
                        order_gates[mid].set()
                    return _FakeStreamResponse(200, body=_make_unified_ndjson(mid))
                raise AssertionError(f"Unexpected HTTP call: {call}")

            base_sess = make_session()
            http = BoundedHttpClient(live_v2_root=tmp_dir, session=base_sess)
            collector = CohortCollector(
                http,
                cohort_dir=tmp_dir / "cohort",
                worker_session_factory=make_session if conc > 1 else None,
            )
            manifest = collector.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=5,
                use_salts_check=False,
                concurrent_jobs=conc,
            )
            posted_mids = [
                int(c["json"]["match_id"])
                for c in shared_log
                if c["method"] == "POST" and c["url"].endswith("/v1/matches/demo/query")
            ]
            if conc > 1:
                worker_sessions = sessions[1:]
                self.assertEqual(len(worker_sessions), conc)
                self.assertTrue(all(s.closed for s in worker_sessions))
                self.assertFalse(any(s.concurrent_reentry_detected for s in worker_sessions))
            return manifest, peak_inflight, posted_mids, [m["match_id"] for m in manifest["matches"]]

        with tempfile.TemporaryDirectory() as tmp_serial, tempfile.TemporaryDirectory() as tmp_conc:
            serial_manifest, serial_peak, serial_posts, serial_ids = run_with_concurrency(1, Path(tmp_serial))
            conc_manifest, conc_peak, conc_posts, conc_ids = run_with_concurrency(4, Path(tmp_conc))

            self.assertEqual(serial_peak, 1)
            self.assertEqual(conc_peak, 4)
            self.assertEqual(serial_ids, [1001, 1002, 1003, 1004, 1005])
            self.assertEqual(conc_ids, [1001, 1002, 1003, 1004, 1005])
            self.assertNotIn(1006, conc_posts)
            self.assertEqual(len(conc_posts), 5)
            self.assertEqual(conc_manifest["collected_matches"], 5)
            self.assertEqual(conc_manifest["concurrent_jobs"], 4)
            self.assertEqual(conc_manifest["short_games_le_1200s"], serial_manifest["short_games_le_1200s"])
            self.assertEqual(conc_manifest["total_samples"], serial_manifest["total_samples"])
            self.assertEqual(
                [m["sample_count"] for m in conc_manifest["matches"]],
                [m["sample_count"] for m in serial_manifest["matches"]],
            )
            self.assertEqual(
                conc_manifest["chronological_split_preview_60_10_10_20"],
                serial_manifest["chronological_split_preview_60_10_10_20"],
            )
            progress = json.loads((Path(tmp_conc) / "cohort" / "cohort_progress.json").read_text(encoding="utf-8"))
            self.assertEqual(progress["status"], "complete")
            self.assertEqual(progress["concurrent_jobs"], 4)
            self.assertEqual(progress["collected_matches"], 5)

    def test_failure_pending_job_resume_without_duplicate_post(self):
        match_specs_p1 = [
            (2002, 1500, "Team1"),  # Submitted -> saved pending job_id -> interrupted by 429 on 2003 -> resumed via GET
            (2003, 1600, "Team0"),  # 429 Retry-After: 120 in Phase 1 -> succeeds in Phase 2
            (2004, 1700, "Team1"),  # Must not be POSTed in Phase 1 after fatal 429; completes in Phase 2
        ]
        match_specs_p2 = [
            (2001, 1400, "Team0"),  # 404 NoReplayAvailableError (non-fatal)
            *match_specs_p1,
        ]
        openapi_bytes = json.dumps(_make_openapi_fixture()).encode("utf-8")
        schema_bytes = json.dumps(_make_demo_schema_fixture()).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, meta_file = _write_test_inputs(root, match_specs_p1)
            shared_log_p1: list[dict] = []
            lock_p1 = threading.Lock()
            clock_now = [10_000.0]
            gate_2002_polled = threading.Event()
            gate_2003_rate_limited = threading.Event()

            def handler_p1(call: dict, _idx: int) -> _FakeStreamResponse:
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    mid = int(call["json"]["match_id"])
                    if mid == 2002:
                        return _FakeStreamResponse(202, body=json.dumps({"job_id": "job-2002", "status": "pending"}).encode("utf-8"))
                    if mid == 2003:
                        gate_2002_polled.wait(timeout=5.0)
                        gate_2003_rate_limited.set()
                        return _FakeStreamResponse(429, headers={"Retry-After": "120"}, body=b'{"error": "rate limited"}')
                    raise AssertionError(f"Unexpected POST in Phase 1 for match {mid}")
                if call["method"] == "GET" and url.endswith("/v1/matches/demo/query/job-2002"):
                    gate_2002_polled.set()
                    gate_2003_rate_limited.wait(timeout=5.0)
                    return _FakeStreamResponse(200, body=json.dumps({"status": "pending"}).encode("utf-8"))
                raise AssertionError(f"Unexpected call in Phase 1: {call}")

            http_p1 = BoundedHttpClient(
                live_v2_root=root,
                session=_ThreadSafeScriptedSession(0, handler_p1, shared_log_p1, lock_p1),
                clock_fn=lambda: clock_now[0],
            )
            collector_p1 = CohortCollector(
                http_p1,
                cohort_dir=root / "cohort",
                clock_fn=lambda: clock_now[0],
                worker_session_factory=lambda: _ThreadSafeScriptedSession(1, handler_p1, shared_log_p1, lock_p1),
            )
            manifest_p1 = collector_p1.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=3,
                use_salts_check=False,
                concurrent_jobs=2,
            )

            self.assertEqual(manifest_p1["status"], "partial")
            self.assertIn("RateLimitError", manifest_p1["stopped_reason"])
            self.assertEqual(http_p1.ledger.summary()["active_reserved_bytes"], 0)
            pending_files = list((root / "cohort" / "pending-jobs").glob("2002_unified_*.json"))
            self.assertEqual(len(pending_files), 1)
            self.assertEqual(json.loads(pending_files[0].read_text(encoding="utf-8"))["job_id"], "job-2002")
            posts_p1 = [int(c["json"]["match_id"]) for c in shared_log_p1 if c["method"] == "POST"]
            self.assertEqual(sorted(posts_p1), [2002, 2003])
            self.assertNotIn(2004, posts_p1)
            sched_before = json.loads((root / "cohort" / "submission_window.json").read_text(encoding="utf-8"))
            self.assertEqual(sched_before["total_recorded_submissions"], 2)

            # Advance clock past the 120s Retry-After cooldown and resume (with non-fatal 404 on 2001).
            clock_now[0] += 200.0
            _write_test_inputs(root, match_specs_p2)
            shared_log_p2: list[dict] = []
            lock_p2 = threading.Lock()

            def handler_p2(call: dict, _idx: int) -> _FakeStreamResponse:
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    mid = int(call["json"]["match_id"])
                    if mid == 2001:
                        return _FakeStreamResponse(404, body=b'{"error": "no replay"}')
                    if mid == 2002:
                        raise AssertionError("Resumed pending job 2002 must NOT re-POST /v1/matches/demo/query")
                    return _FakeStreamResponse(202, body=json.dumps({"job_id": f"job-{mid}", "status": "pending"}).encode("utf-8"))
                if call["method"] == "GET" and "/v1/matches/demo/query/job-" in url:
                    mid = int(url.rsplit("job-", 1)[1])
                    return _FakeStreamResponse(200, body=json.dumps({
                        "status": "completed",
                        "download_url": f"https://cdn.example.test/artifacts/{mid}.ndjson",
                    }).encode("utf-8"))
                if "cdn.example.test/artifacts/" in url:
                    mid = int(url.rsplit("/", 1)[1].split(".")[0])
                    return _FakeStreamResponse(200, body=_make_unified_ndjson(mid))
                raise AssertionError(f"Unexpected call in Phase 2: {call}")

            http_p2 = BoundedHttpClient(
                live_v2_root=root,
                session=_ThreadSafeScriptedSession(0, handler_p2, shared_log_p2, lock_p2),
                clock_fn=lambda: clock_now[0],
            )
            collector_p2 = CohortCollector(
                http_p2,
                cohort_dir=root / "cohort",
                clock_fn=lambda: clock_now[0],
                worker_session_factory=lambda: _ThreadSafeScriptedSession(2, handler_p2, shared_log_p2, lock_p2),
            )
            manifest_p2 = collector_p2.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=3,
                use_salts_check=False,
                concurrent_jobs=3,
            )
            self.assertEqual(manifest_p2["status"], "complete")
            self.assertEqual([m["match_id"] for m in manifest_p2["matches"]], [2002, 2003, 2004])
            self.assertTrue(any(f["match_id"] == 2001 and f["category"] == "no_replay_available" for f in manifest_p2["failures"]))
            posts_p2 = [int(c["json"]["match_id"]) for c in shared_log_p2 if c["method"] == "POST"]
            self.assertEqual(sorted(posts_p2), [2001, 2003, 2004])
            self.assertEqual(list((root / "cohort" / "pending-jobs").glob("2002_unified_*.json")), [])
            sched_after = json.loads((root / "cohort" / "submission_window.json").read_text(encoding="utf-8"))
            self.assertEqual(sched_after["total_recorded_submissions"], sched_before["total_recorded_submissions"] + 3)

    def test_shared_hourly_submission_bound_across_workers(self):
        match_specs = [(3001 + i, 1300 + i * 10, "Team0" if i % 2 == 0 else "Team1") for i in range(4)]
        openapi_bytes = json.dumps(_make_openapi_fixture()).encode("utf-8")
        schema_bytes = json.dumps(_make_demo_schema_fixture()).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, meta_file = _write_test_inputs(root, match_specs)
            post_times: list[float] = []
            shared_log: list[dict] = []
            log_lock = threading.Lock()

            def handler(call: dict, _idx: int) -> _FakeStreamResponse:
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    mid = int(call["json"]["match_id"])
                    with log_lock:
                        post_times.append(time.time())
                    return _FakeStreamResponse(202, body=json.dumps({"job_id": f"job-{mid}", "status": "pending"}).encode("utf-8"))
                if call["method"] == "GET" and "/v1/matches/demo/query/job-" in url:
                    mid = int(url.rsplit("job-", 1)[1])
                    return _FakeStreamResponse(200, body=json.dumps({
                        "status": "completed",
                        "download_url": f"https://cdn.example.test/artifacts/{mid}.ndjson",
                    }).encode("utf-8"))
                if "cdn.example.test/artifacts/" in url:
                    mid = int(url.rsplit("/", 1)[1].split(".")[0])
                    return _FakeStreamResponse(200, body=_make_unified_ndjson(mid))
                raise AssertionError(f"Unexpected call: {call}")

            http = BoundedHttpClient(
                live_v2_root=root,
                session=_ThreadSafeScriptedSession(0, handler, shared_log, log_lock),
            )
            collector = CohortCollector(
                http,
                cohort_dir=root / "cohort",
                max_submissions_per_hour=2,
                worker_session_factory=lambda: _ThreadSafeScriptedSession(1, handler, shared_log, log_lock),
            )
            # Exercise actual concurrent POST timing in a short real window.
            # A virtual clock advanced by independent sleeping threads can move
            # an hour between another thread's permit and request entry.
            collector.scheduler.window_seconds = 0.25
            manifest = collector.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=4,
                max_wait_seconds_per_turn=5.0,
                use_salts_check=False,
                concurrent_jobs=4,
            )
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual([m["match_id"] for m in manifest["matches"]], [3001, 3002, 3003, 3004])
            self.assertEqual(len(post_times), 4)
            # Every trailing test window must have <=2 POSTs across all 4 workers.
            post_times.sort()
            for idx, ts in enumerate(post_times):
                in_window = [t for t in post_times[: idx + 1] if t > ts - 0.25]
                self.assertLessEqual(len(in_window), 2)
            sched_state = json.loads((root / "cohort" / "submission_window.json").read_text(encoding="utf-8"))
            self.assertEqual(sched_state["total_recorded_submissions"], 4)
            progress = json.loads((root / "cohort" / "cohort_progress.json").read_text(encoding="utf-8"))
            self.assertEqual(progress["status"], "complete")

    def test_fatal_schema_stop_and_subcap_avoids_blind_four_by_40mb_reservations(self):
        # Part A: SchemaContractError (HTTP 400) stops pool without new POSTs.
        openapi_bytes = json.dumps(_make_openapi_fixture()).encode("utf-8")
        schema_bytes = json.dumps(_make_demo_schema_fixture()).encode("utf-8")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, meta_file = _write_test_inputs(
                root,
                [(4001, 1400, "Team0"), (4002, 1500, "Team1"), (4003, 1600, "Team0"), (4004, 1700, "Team1")],
            )
            shared_log: list[dict] = []
            log_lock = threading.Lock()

            def schema_err_handler(call: dict, _idx: int) -> _FakeStreamResponse:
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    return _FakeStreamResponse(400, body=b'{"error": "bad sql"}')
                raise AssertionError(f"Unexpected call: {call}")

            http = BoundedHttpClient(live_v2_root=root, session=_ThreadSafeScriptedSession(0, schema_err_handler, shared_log, log_lock))
            collector = CohortCollector(
                http,
                cohort_dir=root / "cohort",
                worker_session_factory=lambda: _ThreadSafeScriptedSession(1, schema_err_handler, shared_log, log_lock),
            )
            manifest = collector.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=4,
                use_salts_check=False,
                concurrent_jobs=3,
            )
            self.assertEqual(manifest["status"], "partial")
            self.assertTrue(any(f["category"] == "schema_or_sql_error" for f in manifest["failures"]))
            self.assertEqual(http.ledger.summary()["active_reserved_bytes"], 0)

        # Part B: Near cohort subcap (90MB with 40MB max_bytes_per_job) must NOT reserve 4 * 40MB concurrently.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, meta_file = _write_test_inputs(
                root,
                [(5001, 1400, "Team0"), (5002, 1500, "Team1"), (5003, 1600, "Team0"), (5004, 1700, "Team1")],
            )
            ledger = BudgetLedger(root / "budget")
            shared_log = []
            log_lock = threading.Lock()
            state_lock = threading.Lock()
            inflight = 0
            peak_inflight = 0
            peak_reserved = 0
            two_barrier = threading.Barrier(2, timeout=5.0)
            phase_one_ids = {5001, 5002}

            def subcap_handler(call: dict, _idx: int) -> _FakeStreamResponse:
                nonlocal inflight, peak_inflight, peak_reserved
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    mid = int(call["json"]["match_id"])
                    with state_lock:
                        inflight += 1
                        peak_inflight = max(peak_inflight, inflight)
                        peak_reserved = max(peak_reserved, ledger.active_reserved_bytes)
                    if mid in phase_one_ids:
                        two_barrier.wait()
                    return _FakeStreamResponse(202, body=json.dumps({"job_id": f"job-{mid}", "status": "pending"}).encode("utf-8"))
                if call["method"] == "GET" and "/v1/matches/demo/query/job-" in url:
                    mid = int(url.rsplit("job-", 1)[1])
                    return _FakeStreamResponse(200, body=json.dumps({
                        "status": "completed",
                        "download_url": f"https://cdn.example.test/artifacts/{mid}.ndjson",
                    }).encode("utf-8"))
                if "cdn.example.test/artifacts/" in url:
                    mid = int(url.rsplit("/", 1)[1].split(".")[0])
                    with state_lock:
                        inflight -= 1
                    return _FakeStreamResponse(200, body=_make_unified_ndjson(mid))
                raise AssertionError(f"Unexpected call: {call}")

            http = BoundedHttpClient(
                live_v2_root=root,
                ledger=ledger,
                session=_ThreadSafeScriptedSession(0, subcap_handler, shared_log, log_lock),
            )
            collector = CohortCollector(
                http,
                cohort_dir=root / "cohort",
                cohort_budget_bytes=90_000_000,
                worker_session_factory=lambda: _ThreadSafeScriptedSession(1, subcap_handler, shared_log, log_lock),
            )
            manifest = collector.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=4,
                max_bytes_per_job=40_000_000,
                use_salts_check=False,
                concurrent_jobs=4,
            )
            self.assertEqual(manifest["status"], "complete")
            self.assertEqual([m["match_id"] for m in manifest["matches"]], [5001, 5002, 5003, 5004])
            self.assertEqual(peak_inflight, 2)
            self.assertLessEqual(peak_reserved, 90_000_000)

        # Part C: Below single-job max (25MB < 40MB), cap single worker reservation at 25MB and peak_inflight == 1.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            receipt, meta_file = _write_test_inputs(root, [(6001, 1400, "Team0"), (6002, 1500, "Team1")])
            ledger = BudgetLedger(root / "budget")
            shared_log = []
            log_lock = threading.Lock()
            peak_reserved_small = 0
            small_lock = threading.Lock()

            def small_subcap_handler(call: dict, _idx: int) -> _FakeStreamResponse:
                nonlocal peak_reserved_small
                url = call["url"]
                if url.endswith("/openapi.json"):
                    return _FakeStreamResponse(200, body=openapi_bytes)
                if "/v1/matches/demo/schema" in url:
                    return _FakeStreamResponse(200, body=schema_bytes)
                if call["method"] == "POST" and url.endswith("/v1/matches/demo/query"):
                    mid = int(call["json"]["match_id"])
                    with small_lock:
                        peak_reserved_small = max(peak_reserved_small, ledger.active_reserved_bytes)
                    return _FakeStreamResponse(202, body=json.dumps({"job_id": f"job-{mid}", "status": "pending"}).encode("utf-8"))
                if call["method"] == "GET" and "/v1/matches/demo/query/job-" in url:
                    mid = int(url.rsplit("job-", 1)[1])
                    return _FakeStreamResponse(200, body=json.dumps({
                        "status": "completed",
                        "download_url": f"https://cdn.example.test/artifacts/{mid}.ndjson",
                    }).encode("utf-8"))
                if "cdn.example.test/artifacts/" in url:
                    mid = int(url.rsplit("/", 1)[1].split(".")[0])
                    return _FakeStreamResponse(200, body=_make_unified_ndjson(mid))
                raise AssertionError(f"Unexpected call: {call}")

            http = BoundedHttpClient(
                live_v2_root=root,
                ledger=ledger,
                session=_ThreadSafeScriptedSession(0, small_subcap_handler, shared_log, log_lock),
            )
            collector = CohortCollector(
                http,
                cohort_dir=root / "cohort",
                cohort_budget_bytes=25_000_000,
                worker_session_factory=lambda: _ThreadSafeScriptedSession(1, small_subcap_handler, shared_log, log_lock),
            )
            manifest = collector.collect(
                pilot_review_receipt_path=receipt,
                metadata_file=meta_file,
                target_matches=2,
                max_bytes_per_job=40_000_000,
                use_salts_check=False,
                concurrent_jobs=4,
            )
            self.assertEqual(manifest["status"], "complete")
            self.assertLessEqual(peak_reserved_small, 25_000_000)


if __name__ == "__main__":
    unittest.main()
