"""Unit tests for Deadlock Live v2 budget, decoding, schema, historical, and live-probe helpers.

ALL test payloads in this module are SYNTHETIC UNIT-TEST FIXTURES, not verified live or
historical provider data. Unproven provider bit layouts, timer bases, and numbered item
slots are explicitly NOT asserted as real-API truth.
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

try:
    from compression import zstd as _stdlib_zstd
except ImportError:  # pragma: no cover
    _stdlib_zstd = None

import requests

from deadlock_live.v2.budget import (
    ACCOUNTING_BASIS,
    HARD_CAP_BYTES,
    BoundedHttpClient,
    BudgetExceededError,
    BudgetLedger,
    DiskCache,
    HttpClientError,
    OwnerLease,
    OwnerLeaseError,
    RateLimitError,
    ResponseTooLargeError,
    parse_retry_after,
    sanitize_url,
)
from deadlock_live.core_items import evaluate_player_core_items
from deadlock_live.v2.cli import main as v2_cli_main
from deadlock_live.v2.decoding import (
    TIME_ORIGIN_MATCH_RELATIVE,
    TIME_ORIGIN_SERVER_ABSOLUTE,
    BinaryDecodeError,
    ClockContext,
    ControllerUpgradesSpec,
    HeroPawnResolver,
    InventoryDecoder,
    ItemCatalog,
    ItemDefinition,
    LifeStateDecoder,
    TimingSemanticsSpec,
    UpgradeInfoSpec,
    decode_arrow_binary,
    decode_connected_state,
    decode_controller_upgrades_inventory,
    decode_entity_handle,
    decode_game_state,
    decode_le_uint,
    decode_lobby_slot,
    decode_uint_array,
    parse_optional_bool,
    parse_optional_float,
    parse_optional_int,
)
from deadlock_live.v2.historical import (
    CacheOnlyReconstructor,
    CausalMatchReconstructor,
    CohortCollector,
    HistoricalJobError,
    HistoricalQueryClient,
    HourlySubmissionScheduler,
    LakeDiscoveryClient,
    NoReplayAvailableError,
    ReplayAvailabilityChecker,
    ReplayAvailabilityStore,
    UnsupportedResultFormatError,
    assign_chronological_splits,
    check_ranked_completed_eligibility,
    diagnose_death_transitions,
    load_seed_match_ids,
    parse_query_result_payload,
    parse_query_result_payload_detailed,
    sanitize_match_metadata,
    select_verified_table_projections,
    split_unified_rows,
)
from deadlock_live.v2.live_probe import (
    LiveBroadcastProber,
    assert_live_safe_sql,
    load_saved_broadcast_entries,
    sanitize_live_row,
    validate_valve_broadcast_url,
)
from deadlock_live.v2.model import FULL_FEATURE_ORDER, assemble_causal_features
from deadlock_live.v2.schema import (
    DEFAULT_API_BASE,
    DEFAULT_ASSETS_BASE,
    CapabilityAuditor,
    DemoSchemaCatalog,
    OpenApiWireAdapter,
    SchemaContractError,
    build_game_event_sql,
    build_historical_asof_sql,
    build_historical_unified_sql,
    build_item_entities_union_sql,
    build_live_projection_sql,
)
from deadlock_live.v2.semantics import (
    CausalFeatureAdapter,
    build_connected_upgrades_spec,
    build_semantics_draft_manifest,
    build_unpaused_life_semantics_spec,
    build_verified_life_semantics_spec,
    compute_file_sha256,
    load_semantics_contract,
    publish_verified_semantics,
)

FIXTURE_SOURCE_TAG = "SYNTHETIC_UNIT_TEST_FIXTURE_NOT_VERIFIED_PROVIDER_DATA"


class FakeStreamResponse:
    """Deterministic fake requests.Response supporting chunked bytes, SSE lines, and mid-stream failures."""

    def __init__(
        self,
        status_code: int = 200,
        *,
        chunks: list[bytes] | None = None,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        fail_after_chunk: int | None = None,
        fail_exc: Exception | None = None,
    ):
        self.status_code = status_code
        if chunks is not None:
            self._chunks = list(chunks)
        elif body is not None:
            self._chunks = [body]
        else:
            self._chunks = []
        self.headers = dict(headers or {})
        self._fail_after_chunk = fail_after_chunk
        self._fail_exc = fail_exc
        self.closed = False

    def iter_content(self, chunk_size: int = 65536):
        for idx, chunk in enumerate(self._chunks):
            yield chunk
            if self._fail_after_chunk is not None and idx == self._fail_after_chunk:
                raise (self._fail_exc or requests.ConnectionError("Simulated mid-stream drop"))

    def iter_lines(self, chunk_size=None):
        raw = b"".join(self._chunks)
        for line in raw.splitlines():
            yield line

    def close(self):
        self.closed = True


class ScriptedSession:
    """Fake requests.Session returning scripted responses and recording every request."""

    def __init__(self, handler):
        self._handler = handler
        self.calls: list[dict] = []

    def request(self, method, url, params=None, json=None, headers=None, stream=True, timeout=None):
        call = {
            "method": method,
            "url": url,
            "params": params,
            "json": json,
            "headers": dict(headers or {}),
            "stream": stream,
            "timeout": timeout,
        }
        self.calls.append(call)
        return self._handler(call, len(self.calls))


def make_synthetic_openapi_fixture(*, use_one_of: bool = False) -> dict:
    """Synthetic OpenAPI 3.1 fixture modeled on documented Deadlock API endpoints."""
    query_req_schema = (
        {
            "oneOf": [
                {
                    "type": "object",
                    "required": ["match_id", "query"],
                    "properties": {
                        "match_id": {"type": "integer"},
                        "query": {"type": "string"},
                        "format": {"type": "string", "enum": ["parquet", "jsonl", "csv"]},
                    },
                },
                {
                    "type": "object",
                    "required": ["replay_url", "query"],
                    "properties": {
                        "replay_url": {"type": "string"},
                        "query": {"type": "string"},
                    },
                },
            ]
        }
        if use_one_of
        else {"$ref": "#/components/schemas/DemoQueryRequest"}
    )
    return {
        "openapi": "3.1.0",
        "info": {"title": "Synthetic Deadlock API Fixture", "version": "fixture-1.0"},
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
                        "content": {"application/json": {"schema": query_req_schema}},
                    },
                    "responses": {
                        "202": {
                            "description": "Accepted",
                            "content": {
                                "application/json": {"schema": {"$ref": "#/components/schemas/DemoQueryJob"}}
                            },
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
                            "content": {
                                "application/json": {"schema": {"$ref": "#/components/schemas/DemoQueryJob"}}
                            },
                        }
                    },
                }
            },
            "/v1/matches/demo/live/query": {
                "get": {
                    "parameters": [
                        {"name": "broadcast_url", "in": "query", "required": True, "schema": {"type": "string"}},
                        {"name": "query", "in": "query", "required": True, "schema": {"type": "string"}},
                    ],
                    "responses": {"200": {"description": "SSE stream"}},
                }
            },
            "/v1/matches/live/urls": {"get": {"responses": {"200": {"description": "OK"}}}},
            "/v1/matches/metadata": {"get": {"responses": {"200": {"description": "OK"}}}},
            "/v1/matches/{match_id}/metadata": {"get": {"responses": {"200": {"description": "OK"}}}},
        },
    }


def make_synthetic_demo_schema_fixture() -> dict:
    """Synthetic /v1/matches/demo/schema fixture containing planning candidate columns."""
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
                    {"name": "m_CCitadelAbilityComponent__m_vecAbilities", "data_type": "List<UInt32>", "nullable": True},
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
                ],
            },
        ],
    }


def make_synthetic_roster_rows(
    tick: int,
    *,
    souls_base: int = 1000,
    delta_type: str = "update",
    overrides_by_slot: dict[int, dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Build synthetic 12-player controller and hero pawn rows for a single tick."""
    overrides = overrides_by_slot or {}
    controllers = []
    pawns = []
    for slot in range(12):
        ctrl_idx = 10 + slot
        pawn_idx = 100 + slot
        team = 2 if slot < 6 else 3
        ctrl_row = {
            "tick": tick,
            "entity_index": ctrl_idx,
            "delta_type": delta_type,
            "team": team,
            "hero_id": 1 + slot,
            "lobby_slot": f"{slot:02x}",  # Arrow Binary hex little-endian byte
            "souls": souls_base + slot * 100,
            "kills": slot % 3,
            "deaths": 0,
            "assists": 1,
            "controller_gold_raw": 250,
            "pawn_handle": (1 << 14) | pawn_idx,
            "controller_respawn_time": 0.0,
            "controller_health": 600,
        }
        pawn_row = {
            "tick": tick,
            "entity_index": pawn_idx,
            "delta_type": delta_type,
            "pawn_team": team,
            "pawn_controller_handle": (1 << 14) | ctrl_idx,
            "pawn_life_state": 0,
            "pawn_health": 600,
            "pawn_death_time": 0.0,
            "pawn_respawn_time": 0.0,
        }
        if slot in overrides:
            ov = overrides[slot]
            if "controller" in ov:
                ctrl_row.update(ov["controller"])
            if "pawn" in ov:
                if ov["pawn"] is None:
                    pawn_row = None
                else:
                    pawn_row.update(ov["pawn"])
        controllers.append(ctrl_row)
        if pawn_row is not None:
            pawns.append(pawn_row)
    return controllers, pawns


def encode_u64_hex(value: int) -> str:
    """Encode an integer ID as 8-byte little-endian hex matching Arrow List(Binary) strings."""
    return int(value).to_bytes(8, "little").hex()


def make_12_player_tick_rows(
    tick: int,
    *,
    include_pawns: bool = True,
    pawn_life_state: int = 0,
    souls_base: int = 1000,
    delta_type: str = "update",
    overrides_by_slot: dict[int, dict] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Build synthetic 12-player controller and pawn rows using ``make_synthetic_roster_rows``."""
    merged_overrides: dict[int, dict] = {
        slot: {"pawn": {"pawn_life_state": pawn_life_state}}
        for slot in range(12)
    } if include_pawns else {slot: {"pawn": None} for slot in range(12)}
    if overrides_by_slot:
        for slot, ov in overrides_by_slot.items():
            entry = dict(merged_overrides.get(slot) or {})
            if "controller" in ov:
                entry["controller"] = dict(ov["controller"])
            if "pawn" in ov:
                if ov["pawn"] is None:
                    entry["pawn"] = None
                else:
                    base_pawn = dict(entry.get("pawn") or {})
                    base_pawn.update(ov["pawn"])
                    entry["pawn"] = base_pawn
            merged_overrides[slot] = entry
    return make_synthetic_roster_rows(
        tick,
        souls_base=souls_base,
        delta_type=delta_type,
        overrides_by_slot=merged_overrides,
    )


class BudgetAndCacheTests(unittest.TestCase):
    def test_hard_cap_cannot_be_exceeded_at_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                BudgetLedger(Path(tmp) / "budget", cap_bytes=HARD_CAP_BYTES + 1)

    def test_preflight_content_length_and_midstream_budget_abort(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = BudgetLedger(Path(tmp) / "budget", cap_bytes=100)
            session = ScriptedSession(
                lambda call, n: (
                    FakeStreamResponse(200, body=b"x" * 120, headers={"Content-Length": "120"})
                    if n == 1
                    else FakeStreamResponse(200, chunks=[b"a" * 60, b"b" * 60])
                )
            )
            client = BoundedHttpClient(live_v2_root=tmp, ledger=ledger, session=session, sleep_fn=lambda _: None)

            # 1. Content-Length pre-read rejection charges 0 body bytes and closes socket.
            with self.assertRaises(BudgetExceededError):
                client.request_bytes("GET", "https://api.deadlock-api.com/test1", category="metadata")
            self.assertEqual(ledger.total_downloaded_bytes, 0)
            self.assertEqual(ledger.summary()["requests_blocked_budget"], 1)

            # 2. Mid-stream chunk exceeding remaining cap aborts, charges received partial bytes, blocks next call.
            with self.assertRaises(BudgetExceededError):
                client.request_bytes("GET", "https://api.deadlock-api.com/test2", category="metadata")
            self.assertEqual(ledger.total_downloaded_bytes, 120)
            self.assertEqual(ledger.remaining_bytes(), 0)
            self.assertEqual(ledger.summary()["accounting_basis"], ACCOUNTING_BASIS)

            # 3. Pre-flight check blocks subsequent call with zero HTTP invocations.
            calls_before = len(session.calls)
            with self.assertRaises(BudgetExceededError):
                client.request_bytes("GET", "https://api.deadlock-api.com/test3", category="metadata")
            self.assertEqual(len(session.calls), calls_before)

    def test_oversized_response_guard_and_partial_failure_retry_accounting(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = BudgetLedger(Path(tmp) / "budget", cap_bytes=10_000)

            def handler(call, n):
                if call["url"].endswith("/too-big"):
                    return FakeStreamResponse(200, chunks=[b"1" * 40, b"2" * 40])
                if n == 2:
                    return FakeStreamResponse(200, chunks=[b"part", b"fail"], fail_after_chunk=0)
                return FakeStreamResponse(200, body=b'{"ok":true}')

            session = ScriptedSession(handler)
            client = BoundedHttpClient(live_v2_root=tmp, ledger=ledger, session=session, sleep_fn=lambda _: None)

            # Oversized single response aborts and charges partial bytes, not cached.
            with self.assertRaises(ResponseTooLargeError):
                client.request_bytes(
                    "GET",
                    "https://api.deadlock-api.com/too-big",
                    category="historical_job",
                    cache_key="big_key",
                    max_response_bytes=50,
                )
            self.assertEqual(ledger.total_downloaded_bytes, 80)
            self.assertIsNone(client.cache.get("big_key"))

            # Partial stream failure charges 4 partial bytes, then retry succeeds charging 11 bytes.
            res = client.request_bytes(
                "GET",
                "https://api.deadlock-api.com/flaky",
                category="historical_job",
                cache_key="flaky_key",
            )
            self.assertEqual(res.json(), {"ok": True})
            self.assertEqual(res.attempts, 2)
            self.assertEqual(ledger.total_downloaded_bytes, 80 + 4 + 11)
            self.assertEqual(ledger.summary()["failed_or_partial_bytes"], 80 + 4)

            # Cache hit charges 0 bytes and does not hit network.
            calls_before = len(session.calls)
            cached = client.request_bytes(
                "GET",
                "https://api.deadlock-api.com/flaky",
                category="historical_job",
                cache_key="flaky_key",
            )
            self.assertTrue(cached.from_cache)
            self.assertEqual(cached.bytes_charged, 0)
            self.assertEqual(len(session.calls), calls_before)
            self.assertEqual(ledger.total_downloaded_bytes, 80 + 4 + 11)
            self.assertEqual(ledger.summary()["cache_hits"], 1)

    def test_429_retry_after_accounting_and_api_key_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            slept: list[float] = []
            secret_key = "SUPER_SECRET_TEST_API_KEY_999"
            err_body = b'{"error":{"message":"Slow down","next_request_in":7}}'
            ok_body = b'{"ready":true}'

            def handler(call, n):
                self.assertEqual(call["headers"].get("X-API-KEY"), secret_key)
                if n == 1:
                    return FakeStreamResponse(
                        429,
                        body=err_body,
                        headers={"Retry-After": "9"},
                    )
                return FakeStreamResponse(200, body=ok_body)

            session = ScriptedSession(handler)
            client = BoundedHttpClient(
                live_v2_root=tmp,
                session=session,
                api_key=secret_key,
                sleep_fn=slept.append,
                clock_fn=lambda: 1000.0,
            )
            res = client.request_bytes(
                "GET",
                "https://api.deadlock-api.com/v1/test?api_key=INLINE_SECRET&ok=1",
                category="schema_audit",
                cooldown_scope="demo_query",
            )
            self.assertEqual(res.json(), {"ready": True})
            self.assertEqual(slept, [9.0])
            # Both the 429 error body and the retry body are accounted.
            self.assertEqual(client.ledger.total_downloaded_bytes, len(err_body) + len(ok_body))

            # Exhausted 429 raises RateLimitError and persists active cooldown blocking next call.
            always_429 = ScriptedSession(
                lambda call, n: FakeStreamResponse(429, body=b'{"error":"limit"}', headers={"Retry-After": "60"})
            )
            client_rl = BoundedHttpClient(
                live_v2_root=Path(tmp) / "rl",
                session=always_429,
                api_key=secret_key,
                max_retries=2,
                sleep_fn=lambda _: None,
                clock_fn=lambda: 2000.0,
            )
            with self.assertRaises(RateLimitError):
                client_rl.request_bytes("GET", "https://api.deadlock-api.com/v1/limited", category="schema_audit", cooldown_scope="hist")
            calls_after_429 = len(always_429.calls)
            with self.assertRaises(RateLimitError):
                client_rl.request_bytes("GET", "https://api.deadlock-api.com/v1/limited2", category="schema_audit", cooldown_scope="hist")
            self.assertEqual(len(always_429.calls), calls_after_429)

            # Confirm neither API key nor inline query secret was persisted anywhere under tmp.
            for path in Path(tmp).rglob("*"):
                if path.is_file():
                    text = path.read_text(encoding="utf-8", errors="ignore")
                    self.assertNotIn(secret_key, text)
                    self.assertNotIn("INLINE_SECRET", text)
            self.assertIn("redacted", sanitize_url("https://u:p@example.com/x?api_key=abc&a=1").lower())
            self.assertNotIn("u:p@", sanitize_url("https://u:p@example.com/x?api_key=abc&a=1"))

    def test_disk_cache_rejects_corrupted_payload_and_repeat_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = DiskCache(Path(tmp) / "cache")
            entry = cache.put("k1", b"original", {"status_code": 200})
            self.assertIsNotNone(cache.get("k1"))
            entry.data_path.write_bytes(b"tampered")
            self.assertIsNone(cache.get("k1"))

            session = ScriptedSession(lambda call, n: FakeStreamResponse(200, body=b"{}"))
            client = BoundedHttpClient(live_v2_root=tmp, session=session, max_identical_requests=2)
            client.request_bytes("GET", "https://api.deadlock-api.com/repeat", category="metadata")
            client.request_bytes("GET", "https://api.deadlock-api.com/repeat", category="metadata")
            with self.assertRaises(HttpClientError):
                client.request_bytes("GET", "https://api.deadlock-api.com/repeat", category="metadata")

    def test_ledger_crash_recovery_from_events_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            budget_dir = Path(tmp) / "budget"
            ledger = BudgetLedger(budget_dir, cap_bytes=5000)
            ledger.record_transfer(category="metadata", url="https://api.deadlock-api.com/a", status="ok", decoded_bytes=123)
            ledger.record_transfer(category="metadata", url="https://api.deadlock-api.com/a", status="cache_hit", decoded_bytes=0, cache_hit=True)
            # Delete ledger.json to simulate crash before atomic replace and verify recovery from jsonl.
            ledger.ledger_path.unlink()
            recovered = BudgetLedger(budget_dir, cap_bytes=5000)
            self.assertEqual(recovered.total_downloaded_bytes, 123)
            self.assertEqual(recovered.summary()["cache_hits"], 1)

    def test_sse_stream_bounded_and_accounted(self):
        with tempfile.TemporaryDirectory() as tmp:
            sse_body = (
                b'event: message\ndata: {"tick": 1}\n\n'
                b'event: message\ndata: {"tick": 2}\n\n'
                b'event: message\ndata: {"tick": 3}\n\n'
            )
            session = ScriptedSession(lambda call, n: FakeStreamResponse(200, body=sse_body))
            client = BoundedHttpClient(live_v2_root=tmp, session=session)
            result = client.stream_sse(
                "https://api.deadlock-api.com/v1/matches/demo/live/query",
                category="live_probe",
                max_events=2,
                max_bytes=10_000,
                max_seconds=10.0,
            )
            self.assertEqual(result["event_count"], 2)
            self.assertEqual(result["stop_reason"], "max_events_reached")
            self.assertGreater(client.ledger.total_downloaded_bytes, 0)


class NullableAndBinaryDecodingTests(unittest.TestCase):
    def test_nullable_primitives_never_zero_fill_or_accept_booleans(self):
        self.assertIsNone(parse_optional_int(None))
        self.assertIsNone(parse_optional_int(True))
        self.assertIsNone(parse_optional_float(float("nan")))
        self.assertIsNone(parse_optional_float(float("inf")))
        self.assertIsNone(parse_optional_bool(None))
        self.assertEqual(parse_optional_int("42"), 42)
        self.assertEqual(parse_optional_float("12.5"), 12.5)

    def test_arrow_binary_and_lobby_slot_decoding(self):
        self.assertEqual(decode_arrow_binary("0b00"), (b"\x0b\x00", "hex"))
        self.assertEqual(decode_le_uint("0b00"), 11)
        self.assertEqual(decode_le_uint([5, 0]), 5)
        self.assertEqual(decode_lobby_slot("07"), 7)
        self.assertIsNone(decode_lobby_slot(None))
        with self.assertRaises(BinaryDecodeError):
            decode_le_uint("")  # Empty binary must NOT decode to 0
        with self.assertRaises(BinaryDecodeError):
            decode_arrow_binary("abc")  # Odd hex length rejected
        with self.assertRaises(BinaryDecodeError):
            decode_lobby_slot(True)

    def test_packed_array_decoding_distinguishes_null_empty_and_unverified_width(self):
        null_arr = decode_uint_array(None)
        self.assertTrue(null_arr.is_null)
        self.assertIsNone(null_arr.values)

        empty_arr = decode_uint_array([])
        self.assertFalse(empty_arr.is_null)
        self.assertEqual(empty_arr.values, ())

        # Untyped hex blob refuses to guess packing width.
        blob_untyped = decode_uint_array("0100000002000000", element_width=None)
        self.assertIsNone(blob_untyped.values)
        self.assertEqual(blob_untyped.raw_bytes, b"\x01\x00\x00\x00\x02\x00\x00\x00")
        self.assertTrue(blob_untyped.errors)

        # Explicit 4-byte little-endian width decodes cleanly; misaligned length fails safely.
        blob_u32 = decode_uint_array("0100000002000000", element_width=4)
        self.assertEqual(blob_u32.values, (1, 2))
        blob_bad = decode_uint_array("010000", element_width=4)
        self.assertIsNone(blob_bad.values)
        self.assertTrue(blob_bad.errors)

        # List with null element preserves None without coercing to 0.
        mixed = decode_uint_array([101, None, "66000000"], element_width=4)
        self.assertEqual(mixed.values, (101, None, 102))

    def test_inventory_decoder_unverified_fails_safe_and_synthetic_spec_handles_lifecycle(self):
        # 1. Default unverified decoder NEVER fabricates owned items, counts, or slot numbers.
        unverified_decoder = InventoryDecoder()
        raw_state = unverified_decoder.decode([1001, 1002], [1, 1])
        self.assertEqual(raw_state.availability, "raw_unverified")
        self.assertIsNone(raw_state.owned_item_ids)
        self.assertIsNone(raw_state.owned_item_count)
        self.assertIsNone(raw_state.owned_item_value)
        self.assertFalse(raw_state.slot_positions_available)

        null_state = unverified_decoder.decode(None, None)
        self.assertEqual(null_state.availability, "unavailable")
        self.assertIsNone(null_state.owned_item_count)

        # 2. Explicit SYNTHETIC FIXTURE spec (NOT asserting real Deadlock m_nUpgradeInfo bits!).
        synthetic_catalog = ItemCatalog(
            {
                10: ItemDefinition(10, "Hero Ability 1", is_shop_item=False),
                1001: ItemDefinition(1001, "Fixture Tier 1 Item", is_shop_item=True, cost=800, tier=1),
                1002: ItemDefinition(1002, "Fixture Tier 2 Upgrade", is_shop_item=True, cost=1600, tier=2),
            },
            source=FIXTURE_SOURCE_TAG,
            verified=True,
        )
        synthetic_spec = UpgradeInfoSpec(
            verified=True,
            source_reference=FIXTURE_SOURCE_TAG,
            item_id_element_width=4,
            upgrade_info_element_width=4,
            # Synthetic rule for fixture testing only: info == 1 means currently owned; 2=sold, 3=consumed.
            is_owned_entry=lambda _item_id, info, _defn: info == 1,
            slot_positions_verified=False,
        )
        decoder = InventoryDecoder(upgrade_spec=synthetic_spec, catalog=synthetic_catalog)

        # Ability (10) filtered out; consumed component (1001, info=3) excluded; upgrade (1002, info=1) owned.
        state = decoder.decode([10, 1001, 1002], [1, 3, 1])
        self.assertEqual(state.availability, "verified")
        self.assertEqual(state.owned_item_ids, (1002,))
        self.assertEqual(state.owned_item_count, 1)
        self.assertEqual(state.owned_item_value, 1600)
        self.assertEqual(state.tier_counts, {2: 1})
        self.assertEqual(state.non_shop_ids_filtered, 1)
        self.assertFalse(state.slot_positions_available)

        # Unknown item ID leaves owned_item_value as None (never assumes cost 0).
        unknown_state = decoder.decode([1001, 99999], [1, 1])
        self.assertEqual(unknown_state.owned_item_ids, (1001, 99999))
        self.assertEqual(unknown_state.unknown_item_ids, (99999,))
        self.assertIsNone(unknown_state.owned_item_value)

        # Array length mismatch reports inconsistent without fabricating inventory.
        mismatch = decoder.decode([1001, 1002], [1])
        self.assertEqual(mismatch.availability, "inconsistent")
        self.assertIsNone(mismatch.owned_item_count)

    def test_entity_handle_and_observer_pawn_protection(self):
        handle = decode_entity_handle((5 << 14) | 123)
        assert handle is not None
        self.assertTrue(handle.is_valid)
        self.assertEqual(handle.entity_index, 123)
        self.assertEqual(handle.serial, 5)

        invalid = decode_entity_handle(0xFFFFFFFF)
        assert invalid is not None
        self.assertFalse(invalid.is_valid)
        self.assertIsNone(invalid.entity_index)

        resolver = HeroPawnResolver()
        hero_pawns = {100: {"pawn_team": 2, "pawn_life_state": 0}}
        ctrl_alive = {"team": 2, "pawn_handle": (1 << 14) | 100}
        res1 = resolver.resolve(10, ctrl_alive, hero_pawns)
        self.assertEqual(res1.pawn_entity_index, 100)
        self.assertFalse(res1.is_observer_suspect)

        # While dead, m_hPawn switches to observer entity 777 (not in CCitadelPlayerPawn).
        ctrl_observing = {"team": 2, "pawn_handle": (2 << 14) | 777}
        res2 = resolver.resolve(10, ctrl_observing, hero_pawns)
        self.assertTrue(res2.is_observer_suspect)
        self.assertEqual(res2.pawn_entity_index, 100)  # Retains verified hero pawn, NOT observer 777

        # If hero pawn 100 is deleted, sticky link is dropped cleanly (no stale entity kept).
        res3 = resolver.resolve(10, ctrl_observing, {})
        self.assertTrue(res3.is_observer_suspect)
        self.assertIsNone(res3.pawn_entity_index)
        self.assertIsNone(res3.pawn_row)


class SchemaCapabilityAndWireTests(unittest.TestCase):
    def test_openapi_wire_adapter_resolves_refs_and_oneof_without_guessing(self):
        adapter = OpenApiWireAdapter(make_synthetic_openapi_fixture(use_one_of=False))
        q, body = adapter.build_historical_query_request(12345, "SELECT tick FROM CCitadelGameRulesProxy")
        self.assertEqual(q, {})
        self.assertEqual(body["match_id"], 12345)
        self.assertEqual(body["format"], "jsonl")

        adapter_oneof = OpenApiWireAdapter(make_synthetic_openapi_fixture(use_one_of=True))
        q2, body2 = adapter_oneof.build_historical_query_request(67890, "SELECT tick FROM CCitadelGameRulesProxy")
        self.assertEqual(q2, {})
        self.assertEqual(body2["match_id"], 67890)

        # Missing required undocumented property must raise SchemaContractError rather than guess.
        broken_spec = make_synthetic_openapi_fixture()
        broken_spec["components"]["schemas"]["DemoQueryRequest"]["required"].append("mystery_required_token")
        broken_spec["components"]["schemas"]["DemoQueryRequest"]["properties"]["mystery_required_token"] = {"type": "string"}
        with self.assertRaises(SchemaContractError):
            OpenApiWireAdapter(broken_spec).build_historical_query_request(12345, "SELECT 1")

    def test_demo_schema_capability_detection_and_sql_builders(self):
        catalog = DemoSchemaCatalog.from_payload(make_synthetic_demo_schema_fixture())
        report = catalog.capability_report()
        self.assertEqual(report["schema_metadata"]["match_id"], 9990001)
        self.assertEqual(report["schema_metadata"]["patch"], "fixture-patch")
        self.assertTrue(report["key_tables"]["CCitadelPlayerController"]["present"])
        self.assertTrue(report["fields"]["controller_candidates"]["upgrade_item_ids"]["is_binary_or_packed"])
        self.assertEqual(
            report["fields"]["controller_candidates"]["controller_gold_raw"]["verification_status"],
            "schema_present_runtime_unverified",
        )
        # Absent column m_hHeroPawn is NOT included in verified projection.
        verified = catalog.available_fields(
            "CCitadelPlayerController",
            {"team": "m_iTeamNum", "hero_pawn_handle": "m_hHeroPawn"},
        )
        self.assertEqual(verified, {"team": "m_iTeamNum"})

        live_sql = build_live_projection_sql("CCitadelPlayerController", verified)
        assert_live_safe_sql(live_sql)
        self.assertIn('"m_iTeamNum" AS team', live_sql)
        self.assertIn("FROM CCitadelPlayerController", live_sql)

        asof_sql = build_historical_asof_sql("CCitadelPlayerController", verified, bucket_ticks=320)
        self.assertIn("delta_type <> 'update'", asof_sql)
        self.assertIn("ROW_NUMBER()", asof_sql)


class HistoricalWireAndCausalTests(unittest.TestCase):
    def test_historical_job_polling_download_url_cache_and_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            openapi = OpenApiWireAdapter(make_synthetic_openapi_fixture())
            jsonl_payload = b'{"tick": 64, "entity_index": 1, "delta_type": "create"}\n'

            def handler(call, n):
                if call["method"] == "POST" and call["url"].endswith("/v1/matches/demo/query"):
                    return FakeStreamResponse(202, body=b'{"job_id":"job-abc","status":"queued"}')
                if call["url"].endswith("/v1/matches/demo/query/job-abc"):
                    if n == 2:
                        return FakeStreamResponse(200, body=b'{"job_id":"job-abc","status":"running"}')
                    return FakeStreamResponse(
                        200,
                        body=b'{"job_id":"job-abc","status":"completed","download_url":"https://results.example.net/job-abc.jsonl.gz"}',
                    )
                if call["url"] == "https://results.example.net/job-abc.jsonl.gz":
                    # External result host must NOT receive X-API-KEY.
                    self.assertNotIn("X-API-KEY", call["headers"])
                    return FakeStreamResponse(200, body=gzip.compress(jsonl_payload))
                raise AssertionError(f"Unexpected call: {call}")

            session = ScriptedSession(handler)
            http = BoundedHttpClient(live_v2_root=tmp, session=session, api_key="SECRET", sleep_fn=lambda _: None)
            client = HistoricalQueryClient(http, openapi, sleep_fn=lambda _: None)

            res = client.submit_and_fetch(555, "clock", "SELECT tick, entity_index, delta_type FROM CCitadelGameRulesProxy")
            self.assertFalse(res.from_cache)
            self.assertEqual(res.job_id, "job-abc")
            self.assertEqual(res.poll_count, 2)
            self.assertEqual(res.wire_format, "ndjson_gzip")
            self.assertEqual(len(res.rows), 1)
            charged_first = http.ledger.total_downloaded_bytes
            self.assertGreater(charged_first, 0)

            # Second identical fetch hits cache at 0 additional bytes.
            calls_before = len(session.calls)
            res2 = client.submit_and_fetch(555, "clock", "SELECT tick, entity_index, delta_type FROM CCitadelGameRulesProxy")
            self.assertTrue(res2.from_cache)
            self.assertEqual(res2.bytes_charged, 0)
            self.assertEqual(len(session.calls), calls_before)
            self.assertEqual(http.ledger.total_downloaded_bytes, charged_first)

    def test_query_result_parsers_csv_nulls_and_parquet_blocker(self):
        csv_bytes = b"tick,entity_index,delta_type,unspent_souls,lobby_slot\n64,1,update,,0b\n"
        rows, fmt = parse_query_result_payload(csv_bytes, content_type="text/csv")
        self.assertEqual(fmt, "csv")
        self.assertIsNone(rows[0]["unspent_souls"])  # Empty CSV cell stays None, NOT 0
        self.assertEqual(rows[0]["lobby_slot"], "0b")

        with self.assertRaises(UnsupportedResultFormatError):
            parse_query_result_payload(b"PAR1fake_parquet_bytes")

        with tempfile.TemporaryDirectory() as tmp:
            openapi = OpenApiWireAdapter(make_synthetic_openapi_fixture())
            fail_session = ScriptedSession(
                lambda call, n: FakeStreamResponse(200, body=b'{"job_id":"job-bad","status":"failed","error":"replay expired"}')
            )
            http = BoundedHttpClient(live_v2_root=tmp, session=fail_session, sleep_fn=lambda _: None)
            with self.assertRaises(HistoricalJobError):
                HistoricalQueryClient(http, openapi, sleep_fn=lambda _: None).submit_and_fetch(
                    555, "clock", "SELECT tick FROM CCitadelGameRulesProxy"
                )

    def test_ranked_eligibility_includes_short_games_and_strips_steam_ids(self):
        short_match = {
            "match_id": 777001,
            "start_time": "2026-11-17 10:00:00",
            "duration_s": 840,  # 14-minute short game MUST be eligible!
            "game_mode": "Normal",
            "match_mode": "Ranked",
            "match_outcome": "TeamWin",
            "winning_team": "Team0",
            "not_scored": False,
            "players": [
                {"account_id": 1000 + i, "team": "Team0" if i < 6 else "Team1", "player_slot": i, "hero_id": i + 1}
                for i in range(12)
            ],
        }
        sanitized = sanitize_match_metadata(short_match, retrieved_at_utc="2026-11-17T12:00:00+00:00")
        self.assertIsNone(check_ranked_completed_eligibility(sanitized))
        self.assertNotIn("account_id", json.dumps(sanitized))
        self.assertEqual(sanitized["team_a_win"], 1)

        # Uncompleted match (retrieved before start + duration) is rejected.
        uncompleted = sanitize_match_metadata(short_match, retrieved_at_utc="2026-11-17T10:05:00+00:00")
        self.assertIsNotNone(check_ranked_completed_eligibility(uncompleted))

    def test_chronological_grouped_60_10_10_20_split(self):
        matches = [
            {"match_id": 1000 + i, "start_time_utc": f"2026-11-{(i % 20) + 1:02d}T{i // 20:02d}:00:00+00:00"}
            for i in range(20)
        ]
        splits = assign_chronological_splits(matches)
        counts = {name: sum(v == name for v in splits.values()) for name in ("fit", "tune", "calibrate", "test")}
        self.assertEqual(counts, {"fit": 12, "tune": 2, "calibrate": 2, "test": 4})

        # Verify strict chronological ordering across partitions.
        time_by_id = {m["match_id"]: m["start_time_utc"] for m in matches}
        max_fit = max(time_by_id[mid] for mid, s in splits.items() if s == "fit")
        min_tune = min(time_by_id[mid] for mid, s in splits.items() if s == "tune")
        max_tune = max(time_by_id[mid] for mid, s in splits.items() if s == "tune")
        min_cal = min(time_by_id[mid] for mid, s in splits.items() if s == "calibrate")
        max_cal = max(time_by_id[mid] for mid, s in splits.items() if s == "calibrate")
        min_test = min(time_by_id[mid] for mid, s in splits.items() if s == "test")
        self.assertLessEqual(max_fit, min_tune)
        self.assertLessEqual(max_tune, min_cal)
        self.assertLessEqual(max_cal, min_test)

    def test_causal_reconstruction_preserves_12_players_on_death_and_no_future_leakage(self):
        clock_rows = [
            {"tick": 0, "game_start_time": 0.0, "total_paused_ticks": 0, "paused": False, "server_paused": False},
            # Pause from tick 640 (10s) to tick 960 (15s) = 320 paused ticks.
            {"tick": 640, "paused": True, "pause_start_tick": 640},
            {"tick": 960, "paused": False, "pause_start_tick": 0, "total_paused_ticks": 320},
        ]
        ctrl_t5, pawn_t5 = make_synthetic_roster_rows(320, souls_base=1000, delta_type="create")
        # At tick 640 (10s): slot 0 dies, m_hPawn switches to observer entity 888, and pawn 100 is deleted!
        ctrl_t10, pawn_t10 = make_synthetic_roster_rows(
            640,
            souls_base=2000,
            overrides_by_slot={
                0: {
                    "controller": {"deaths": 1, "pawn_handle": (3 << 14) | 888, "controller_respawn_time": 35.0, "controller_health": 0},
                    "pawn": {"delta_type": "delete"},
                }
            },
        )
        # Future post-game row at tick 64000 (1000s >= duration_s=900) must be excluded.
        ctrl_post, pawn_post = make_synthetic_roster_rows(64000, souls_base=99999)

        # 1. Default UNVERIFIED timing/inventory specs MUST NOT fabricate alive/respawn/inventory!
        recon_unverified = CausalMatchReconstructor(1, duration_s=900, sample_interval_seconds=5.0)
        samples = recon_unverified.replay_tables(
            clock_rows=clock_rows,
            controller_rows=ctrl_t5 + ctrl_t10 + ctrl_post,
            pawn_rows=pawn_t5 + pawn_t10 + pawn_post,
        )
        self.assertEqual([s["observed_seconds"] for s in samples], [5.0, 10.0])
        self.assertTrue(all(len(s["players"]) == 12 for s in samples))
        # Earlier 5.0s snapshot MUST NOT see 10.0s souls or death.
        self.assertEqual(samples[0]["players"][0]["souls"], 1000)
        self.assertEqual(samples[0]["players"][0]["deaths"], 0)
        # Dead player at 10.0s is still present in 12-player roster, unlinked from observer pawn, and alive is None (unverified).
        dead_p = samples[1]["players"][0]
        self.assertEqual(dead_p["deaths"], 1)
        self.assertTrue(dead_p["pawn_observer_suspect"])
        self.assertFalse(dead_p["pawn_linked"])
        self.assertIsNone(dead_p["life"]["alive"])
        self.assertIsNone(samples[1]["features"]["team_a_alive_count"])
        self.assertIsNone(samples[1]["features"]["team_a_owned_item_count"])

        # 2. Explicit SYNTHETIC timing spec verifies dead unavailable economy & conflict detection.
        synthetic_timing = TimingSemanticsSpec(
            verified=True,
            source_reference=FIXTURE_SOURCE_TAG,
            alive_life_states=frozenset({0}),
            dead_life_states=frozenset({1, 2}),
            respawn_time_basis="paused_adjusted_server_time",
        )
        recon_verified = CausalMatchReconstructor(1, duration_s=900, sample_interval_seconds=5.0, timing_spec=synthetic_timing)
        v_samples = recon_verified.replay_tables(
            clock_rows=clock_rows,
            controller_rows=ctrl_t5 + ctrl_t10,
            pawn_rows=pawn_t5 + pawn_t10,
        )
        self.assertEqual(v_samples[0]["features"]["team_a_alive_count"], 6)
        self.assertEqual(v_samples[1]["features"]["team_a_alive_count"], 5)
        self.assertEqual(v_samples[1]["features"]["team_a_dead_count"], 1)
        self.assertEqual(v_samples[1]["features"]["team_a_dead_unavailable_souls"], 2000)
        self.assertEqual(v_samples[1]["features"]["team_a_respawn_total_s"], 25.0)

        # Conflict check: pawn claims alive while respawn timer > 0 -> availability="conflict", alive=None.
        conflict = LifeStateDecoder(timing_spec=synthetic_timing).decode(
            {"controller_respawn_time": 40.0},
            {"pawn_life_state": 0},
            ClockContext(tick=640, tick_rate=64.0, elapsed_seconds=10.0),
        )
        self.assertEqual(conflict.availability, "conflict")
        self.assertIsNone(conflict.alive)

        # Death diagnostic detects observer swap on death transition.
        diag = diagnose_death_transitions(
            clock_rows=clock_rows,
            controller_rows=ctrl_t5 + ctrl_t10,
            pawn_rows=pawn_t5 + pawn_t10,
        )
        self.assertEqual(diag["observed_death_transitions_captured"], 1)
        self.assertEqual(diag["observer_swap_suspects_on_death"], 1)


class LiveProbeSafetyTests(unittest.TestCase):
    def test_broadcast_url_validation_and_live_sql_guards(self):
        url, mid = validate_valve_broadcast_url("http://dist1-ord1.steamcontent.com/tv/139649815_486767026/")
        self.assertEqual(url, "http://dist1-ord1.steamcontent.com/tv/139649815_486767026")
        self.assertEqual(mid, 139649815)

        with self.assertRaises(ValueError):
            validate_valve_broadcast_url("https://evil.example.com/tv/139649815_123")
        with self.assertRaises(ValueError):
            validate_valve_broadcast_url("http://dist1-ord1.steamcontent.com/tv/139649815_123", match_id=999)
        with self.assertRaises(ValueError):
            assert_live_safe_sql("SELECT tick FROM CCitadelPlayerController ORDER BY tick")
        with self.assertRaises(ValueError):
            assert_live_safe_sql("SELECT tick FROM CCitadelPlayerController WHERE tick % 8 = 0")

        clean_row = sanitize_live_row(
            {"tick": 100, "entity_index": 1, "delta_type": "update", "souls": 500, "account_id": 12345, "persona_name": "secret"},
            ["souls"],
        )
        self.assertEqual(clean_row, {"tick": 100, "entity_index": 1, "delta_type": "update", "souls": 500})

    def test_ended_saved_broadcast_is_not_live_proof_and_never_calls_spectate(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "broadcast-cache.json"
            cache_file.write_text(
                json.dumps({"139649815": {"url": "http://dist1-ord1.steamcontent.com/tv/139649815_486767026", "saved_at": 100.0}}),
                encoding="utf-8",
            )
            entries = load_saved_broadcast_entries(cache_file, now=10_000.0)
            self.assertEqual(len(entries), 1)

            session = ScriptedSession(lambda call, n: FakeStreamResponse(404, body=b"Not Found"))
            http = BoundedHttpClient(live_v2_root=tmp, session=session, sleep_fn=lambda _: None)
            prober = LiveBroadcastProber(http)
            receipt = prober.probe_broadcast(saved_cache_path=cache_file)

            self.assertFalse(receipt["live_feature_proof"])
            self.assertFalse(receipt["spectate_endpoint_called"])
            self.assertFalse(receipt["sync"]["reachable"])
            # Confirm zero spectate endpoint calls were made.
            self.assertFalse(any("/live/url" in c["url"] and not c["url"].endswith("/live/urls") for c in session.calls))

    def test_live_probe_active_stream_and_empty_end_distinction(self):
        with tempfile.TemporaryDirectory() as tmp:
            openapi_bytes = json.dumps(make_synthetic_openapi_fixture()).encode("utf-8")
            schema_bytes = json.dumps(make_synthetic_demo_schema_fixture()).encode("utf-8")

            # Case 1: /sync returns 200 and schema returns 200, but SSE ends immediately -> NOT live proof!
            def ended_handler(call, n):
                if call["url"].endswith("/sync"):
                    return FakeStreamResponse(200, body=b'{"tps": 64, "tick": 1000}')
                if call["url"].endswith("/openapi.json"):
                    return FakeStreamResponse(200, body=openapi_bytes)
                if call["url"].endswith("/v1/matches/demo/schema"):
                    return FakeStreamResponse(200, body=schema_bytes)
                if call["url"].endswith("/v1/matches/demo/live/query"):
                    return FakeStreamResponse(200, body=b'event: end\ndata: {"reason":"ended"}\n\n')
                raise AssertionError(f"Unexpected call: {call}")

            http1 = BoundedHttpClient(live_v2_root=Path(tmp) / "r1", session=ScriptedSession(ended_handler))
            r1 = LiveBroadcastProber(http1).probe_broadcast(
                broadcast_url="http://dist1-ord1.steamcontent.com/tv/555555_999",
                include_pawn=False,
            )
            self.assertFalse(r1["live_feature_proof"])

            # Case 2: Active advancing SSE with >= 12 controller rows across 2 overlapping ticks + clock ticks -> live_feature_proof=True.
            ctrl_rows_1, _ = make_synthetic_roster_rows(1024, souls_base=1000)
            ctrl_rows_2, _ = make_synthetic_roster_rows(1088, souls_base=1200)
            ctrl_sse = b"".join(
                f"event: message\ndata: {json.dumps(r)}\n\n".encode("utf-8")
                for r in (ctrl_rows_1 + ctrl_rows_2)
            )
            clock_sse = (
                b'event: message\ndata: {"tick": 1024, "entity_index": 1, "delta_type": "update", "game_start_time": 0.0, "total_paused_ticks": 0, "paused": false, "game_state": 7}\n\n'
                b'event: message\ndata: {"tick": 1088, "entity_index": 1, "delta_type": "update", "game_start_time": 0.0, "total_paused_ticks": 0, "paused": false, "game_state": 7}\n\n'
            )

            def live_handler(call, n):
                if call["url"].endswith("/v1/matches/live/urls"):
                    return FakeStreamResponse(
                        200,
                        body=b'[{"match_id": 888888, "broadcast_url": "http://dist1-ord1.steamcontent.com/tv/888888_123"}]',
                    )
                if call["url"].endswith("/sync"):
                    return FakeStreamResponse(200, body=b'{"tps": 64, "tick": 1088}')
                if call["url"].endswith("/openapi.json"):
                    return FakeStreamResponse(200, body=openapi_bytes)
                if call["url"].endswith("/v1/matches/demo/schema"):
                    return FakeStreamResponse(200, body=schema_bytes)
                if call["url"].endswith("/v1/matches/demo/live/query"):
                    query = (call["params"] or {}).get("query", "")
                    if "CCitadelGameRulesProxy" in query:
                        return FakeStreamResponse(200, body=clock_sse)
                    return FakeStreamResponse(200, body=ctrl_sse)
                raise AssertionError(f"Unexpected call: {call}")

            sess2 = ScriptedSession(live_handler)
            http2 = BoundedHttpClient(live_v2_root=Path(tmp) / "r2", session=sess2, max_concurrent=4)
            r2 = LiveBroadcastProber(http2).probe_broadcast(discover_published=True, include_pawn=False)
            self.assertTrue(r2["live_feature_proof"])
            self.assertFalse(r2["spectate_endpoint_called"])
            self.assertIn("controller_gold_raw", r2["streams"]["v2_controller_field_summary"]["observed_non_null"])
            self.assertTrue(Path(r2["report_path"]).exists())

    def test_cli_budget_status_offline_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = v2_cli_main(["--live-v2-root", tmp, "budget-status"])
            self.assertEqual(code, 0)
            summary = json.loads(buf.getvalue())
            self.assertEqual(summary["hard_cap_bytes"], HARD_CAP_BYTES)
            self.assertEqual(summary["total_downloaded_bytes"], 0)


class ActualWireAndBudgetDurabilityRegressionTests(unittest.TestCase):
    """Regression tests covering actual coordinator receipts, zstd, same-host assets, and durable reservations."""

    def test_long_retry_after_preserves_true_deadline_and_never_retries_early(self):
        self.assertEqual(parse_retry_after("3600", now=1000.0), 3600.0)
        with tempfile.TemporaryDirectory() as tmp:
            slept: list[float] = []
            session = ScriptedSession(
                lambda call, n: FakeStreamResponse(
                    429,
                    body=b'{"error":"hourly limit"}',
                    headers={"Retry-After": "3600"},
                )
            )
            client = BoundedHttpClient(
                live_v2_root=tmp,
                session=session,
                max_retries=3,
                max_retry_sleep_seconds=60.0,
                sleep_fn=slept.append,
                clock_fn=lambda: 1000.0,
            )
            with self.assertRaises(RateLimitError) as ctx:
                client.request_bytes(
                    "GET",
                    "https://api.deadlock-api.com/v1/matches/demo/query",
                    category="historical_job",
                    cooldown_scope="demo_query",
                )
            # Must fail fast on long Retry-After: 1 HTTP call, 0 sleeps, TRUE retry_at=4600 preserved.
            self.assertEqual(len(session.calls), 1)
            self.assertEqual(slept, [])
            self.assertEqual(ctx.exception.retry_at, 4600.0)
            active = client.active_cooldown("demo_query")
            self.assertIsNotNone(active)
            assert active is not None
            self.assertEqual(active["retry_at"], 4600.0)

    def test_durable_reservation_kill_retention_crash_recovery_and_contention(self):
        with tempfile.TemporaryDirectory() as tmp:
            budget_dir = Path(tmp) / "budget"
            ledger_a = BudgetLedger(budget_dir, cap_bytes=200)
            ledger_b = BudgetLedger(budget_dir, cap_bytes=200)

            # Process A reserves 150 bytes and crashes before calling settle().
            res_a = ledger_a.reserve(category="historical_job", url="https://api.deadlock-api.com/a", requested_bytes=150)
            self.assertEqual(res_a.reserved_bytes, 150)

            # Process B immediately sees the durable reservation via cross-process lock + disk reload.
            self.assertEqual(ledger_b.active_reserved_bytes, 150)
            self.assertEqual(ledger_b.remaining_bytes(), 50)
            with self.assertRaises(BudgetExceededError):
                ledger_b.reserve(category="historical_job", url="https://api.deadlock-api.com/b", requested_bytes=100, min_bytes=60)

            # Process B can only reserve the remaining 50 bytes, keeping total committed <= cap (200).
            res_b = ledger_b.reserve(category="historical_job", url="https://api.deadlock-api.com/b", requested_bytes=100, min_bytes=1)
            self.assertEqual(res_b.reserved_bytes, 50)
            self.assertEqual(ledger_b.remaining_bytes(), 0)
            self.assertEqual(ledger_a.active_reserved_bytes, 200)

            # Crash recovery: deleting ledger.json rebuilds exact unsettled reservations from jsonl.
            ledger_a.ledger_path.unlink()
            ledger_c = BudgetLedger(budget_dir, cap_bytes=200)
            self.assertEqual(ledger_c.active_reserved_bytes, 200)
            self.assertEqual(ledger_c.remaining_bytes(), 0)

            # Settling B refunds B's unused 20 bytes while crashed A's 150 remains conservatively retained.
            ledger_b.settle(res_b, status="ok", decoded_bytes=30, http_status=200)
            self.assertEqual(ledger_c.total_downloaded_bytes, 30)
            self.assertEqual(ledger_c.active_reserved_bytes, 150)
            self.assertEqual(ledger_c.remaining_bytes(), 20)

    def test_existing_schema_v1_ledger_preserved_without_reset_and_owner_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            budget_dir = Path(tmp) / "budget"
            budget_dir.mkdir(parents=True, exist_ok=True)
            v1_ledger = {
                "schema_version": 1,
                "accounting_basis": ACCOUNTING_BASIS,
                "hard_cap_bytes": HARD_CAP_BYTES,
                "configured_cap_bytes": HARD_CAP_BYTES,
                "total_downloaded_bytes": 21_500_190,
                "total_on_disk_bytes": 11_528_528,
                "failed_or_partial_bytes": 388,
                "cache_hits": 2,
                "requests_succeeded": 16,
                "requests_failed": 8,
                "requests_blocked_budget": 0,
                "requests_blocked_oversize": 0,
                "events_count": 2,
                "by_category": {"schema_audit": {"downloaded_bytes": 21_500_190, "on_disk_bytes": 11_528_528, "cache_hits": 2, "events": 2, "failed_or_partial_bytes": 388}},
            }
            (budget_dir / "ledger.json").write_text(json.dumps(v1_ledger), encoding="utf-8")
            (budget_dir / "ledger-events.jsonl").write_text(
                '{"category":"schema_audit","status":"ok","decoded_bytes":10000000}\n'
                '{"category":"schema_audit","status":"ok","decoded_bytes":11500190}\n',
                encoding="utf-8",
            )
            ledger = BudgetLedger(budget_dir)
            self.assertEqual(ledger.total_downloaded_bytes, 21_500_190)
            res = ledger.reserve(category="metadata", url="https://api.deadlock-api.com/x", requested_bytes=500)
            ledger.settle(res, status="ok", decoded_bytes=100, http_status=200)
            self.assertEqual(ledger.total_downloaded_bytes, 21_500_290)
            self.assertEqual(ledger.active_reserved_bytes, 0)

            # OwnerLease enforces single owner and releases cleanly.
            with OwnerLease(budget_dir, owner_label="worker-1", timeout_seconds=0.0):
                with self.assertRaises(OwnerLeaseError):
                    OwnerLease(budget_dir, owner_label="worker-2", timeout_seconds=0.0).acquire()
            with OwnerLease(budget_dir, owner_label="worker-2", timeout_seconds=0.0):
                pass

    @unittest.skipIf(_stdlib_zstd is None, "Python 3.14 compression.zstd required for zstd artifact test")
    def test_actual_zstd_result_url_wire_and_le64_gold_guard(self):
        # Exact wire shape captured in live-v2/audit/coordinator-small-status.json & coordinator-small-rows.ndjson.
        real_row_line = (
            '{"tick":19201,"entity_index":1,"delta_type":"create","hero_id":11,'
            '"lobby_slot":"0100000000000000","team":2,"controller_health":894,'
            '"controller_respawn_time":0.0,"souls":22400,"controller_gold_raw":22400,'
            '"upgrade_item_ids":["57d027e000000000","7880197900000000"],'
            '"upgrade_info":["00000f0000000000","0000070000000000"]}\n'
        ).encode("utf-8")
        zst_bytes = _stdlib_zstd.compress(real_row_line)

        # Bounded zstd bomb protection rejects oversized decompressed stream.
        with self.assertRaises(HistoricalJobError):
            parse_query_result_payload_detailed(zst_bytes, max_decompressed_bytes=32)

        with tempfile.TemporaryDirectory() as tmp:
            spec = make_synthetic_openapi_fixture()
            spec["components"]["schemas"]["DemoQueryRequest"]["properties"]["format"]["enum"] = ["parquet", "ndjson"]
            openapi = OpenApiWireAdapter(spec)

            def handler(call, n):
                if call["method"] == "POST" and call["url"].endswith("/v1/matches/demo/query"):
                    self.assertEqual(call["json"]["format"], "ndjson")
                    return FakeStreamResponse(202, body=b'{"job_id":"4254efd6980566596251574e478fe568","status":"queued"}')
                if call["url"].endswith("/v1/matches/demo/query/4254efd6980566596251574e478fe568"):
                    return FakeStreamResponse(
                        200,
                        body=b'{"job_id":"4254efd6980566596251574e478fe568","status":"done","match_id":139655632,"format":"ndjson","result_url":"https://demo-extracts.deadlock-api.com/4254efd6980566596251574e478fe568.ndjson.zst"}',
                    )
                if call["url"].endswith(".ndjson.zst"):
                    return FakeStreamResponse(200, body=zst_bytes, headers={"Content-Type": "application/zstd"})
                raise AssertionError(f"Unexpected call: {call}")

            session = ScriptedSession(handler)
            http = BoundedHttpClient(live_v2_root=tmp, session=session, sleep_fn=lambda _: None)
            client = HistoricalQueryClient(http, openapi, sleep_fn=lambda _: None)
            res = client.submit_and_fetch(139655632, "controller", "SELECT tick FROM CCitadelPlayerController LIMIT 1")
            self.assertEqual(res.wire_format, "ndjson_zstd")
            self.assertEqual(res.compressed_bytes, len(zst_bytes))
            self.assertEqual(res.decompressed_bytes, len(real_row_line))
            self.assertEqual(len(res.rows), 1)
            row0 = res.rows[0]
            self.assertEqual(decode_lobby_slot(row0["lobby_slot"]), 1)
            decoded_items = decode_uint_array(row0["upgrade_item_ids"], element_width=8)
            decoded_ups = decode_uint_array(row0["upgrade_info"], element_width=8)
            self.assertEqual(decoded_items.length, 2)
            self.assertEqual(decoded_ups.values, (0x000F0000, 0x00070000))

            # Cache hit reuses stored zstd artifact at 0 additional bytes.
            calls_before = len(session.calls)
            res2 = client.submit_and_fetch(139655632, "controller", "SELECT tick FROM CCitadelPlayerController LIMIT 1")
            self.assertTrue(res2.from_cache)
            self.assertEqual(res2.bytes_charged, 0)
            self.assertEqual(len(session.calls), calls_before)

    def test_same_host_assets_catalog_and_upgrade_vs_ability_filtering(self):
        self.assertEqual(DEFAULT_ASSETS_BASE, DEFAULT_API_BASE)
        with tempfile.TemporaryDirectory() as tmp:
            spec = make_synthetic_openapi_fixture()
            spec["paths"]["/v1/assets/items"] = {
                "get": {
                    "parameters": [
                        {"name": "language", "in": "query", "schema": {"type": "string"}},
                        {"name": "client_version", "in": "query", "schema": {"type": "integer"}},
                    ],
                    "responses": {"200": {"description": "OK"}},
                }
            }
            spec["paths"]["/v1/assets/heroes"] = {"get": {"responses": {"200": {"description": "OK"}}}}
            spec["paths"]["/v1/assets/client-versions"] = {"get": {"responses": {"200": {"description": "OK"}}}}

            items_payload = [
                {"id": 1001, "type": "ability", "name": "Hero Ability", "class_name": "ability_1"},
                {"id": 1002, "type": "weapon", "name": "Primary Gun", "class_name": "weapon_1"},
                {"id": 2001, "type": "upgrade", "name": "Basic Magazine", "cost": 800, "item_tier": 1, "shopable": True, "item_slot_type": "weapon"},
                {"id": 2002, "type": "upgrade", "name": "Disabled Item", "cost": 1600, "item_tier": 2, "shopable": True, "disabled": True},
            ]

            def handler(call, n):
                self.assertTrue(call["url"].startswith("https://api.deadlock-api.com/"))
                if call["url"].endswith("/v1/assets/items"):
                    return FakeStreamResponse(200, body=json.dumps(items_payload).encode("utf-8"))
                if call["url"].endswith("/v1/assets/heroes"):
                    return FakeStreamResponse(200, body=b'[{"id": 1, "name": "Infernus", "class_name": "hero_inferno"}]')
                if call["url"].endswith("/v1/assets/client-versions"):
                    return FakeStreamResponse(200, body=b"[6510, 6518]")
                raise AssertionError(f"Unexpected call: {call}")

            http = BoundedHttpClient(live_v2_root=tmp, session=ScriptedSession(handler))
            auditor = CapabilityAuditor(http)
            adapter = OpenApiWireAdapter(spec)
            catalog, summary = auditor.fetch_assets_item_catalog(adapter=adapter)

            self.assertTrue(summary["same_host_as_api"])
            self.assertEqual(summary["shop_items"], 1)
            self.assertEqual(summary["non_shop_entries"], 3)
            self.assertEqual(summary["latest_client_version"], 6518)
            self.assertFalse(catalog.get(1001).is_shop_item)
            self.assertFalse(catalog.get(1002).is_shop_item)
            self.assertTrue(catalog.get(2001).is_shop_item)
            self.assertFalse(catalog.get(2002).is_shop_item)

            # Persisted catalog reloads cleanly offline.
            reloaded = ItemCatalog.from_dict(json.loads(Path(summary["item_catalog_file"]).read_text(encoding="utf-8")))
            self.assertEqual(len(reloaded), 4)
            self.assertTrue(reloaded.get(2001).is_shop_item)

    def test_replay_availability_404_vs_400_negative_cache_and_ranked_only_seed_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Mixed CSV strictly filters out Unranked IDs.
            mixed_csv = Path(tmp) / "mixed.csv"
            mixed_csv.write_text(
                "match_id,match_mode\n119201386,Ranked\n137794175,Unranked\n119201388,Ranked\n",
                encoding="utf-8",
            )
            self.assertEqual(load_seed_match_ids(mixed_csv, ranked_only=True), [119201386, 119201388])

            # 2. Pre-sanitized ranked metadata (without account_id) accepted only with allow_pre_sanitized=True.
            pre_sanitized = sanitize_match_metadata(
                {
                    "match_id": 139611607,
                    "start_time": "2026-11-18 11:11:36",
                    "duration_s": 900,
                    "game_mode": "Normal",
                    "match_mode": "Ranked",
                    "match_outcome": "TeamWin",
                    "winning_team": "Team1",
                    "players": [{"team": "Team0" if i < 6 else "Team1", "player_slot": i + 1, "hero_id": i + 1} for i in range(12)],
                },
                retrieved_at_utc="2026-11-18T15:00:00+00:00",
            )
            self.assertIsNone(pre_sanitized["distinct_accounts"])
            self.assertIsNotNone(check_ranked_completed_eligibility(pre_sanitized, allow_pre_sanitized=False))
            self.assertIsNone(check_ranked_completed_eligibility(pre_sanitized, allow_pre_sanitized=True))

            # 3. Salts checker persists negatives and skips repeated network probes; 404 vs 400 distinguished.
            def handler(call, n):
                if "/salts" in call["url"]:
                    self.assertEqual(call["params"], {"disable_steam": "true"})
                    if "/111/" in call["url"]:
                        return FakeStreamResponse(404, body=b'{"error":"No salts"}')
                    return FakeStreamResponse(200, body=b'{"match_id":222,"replay_salt":98765,"demo_url":"https://replay.valve.net/222.dem.bz2"}')
                if call["method"] == "POST" and call["url"].endswith("/v1/matches/demo/query"):
                    if call["json"]["match_id"] == 111:
                        return FakeStreamResponse(404, body=b'{"error":"No demo available"}')
                    return FakeStreamResponse(400, body=b'{"error":"Column foo not found"}')
                raise AssertionError(f"Unexpected call: {call}")

            session = ScriptedSession(handler)
            http = BoundedHttpClient(live_v2_root=tmp, session=session, sleep_fn=lambda _: None)
            checker = ReplayAvailabilityChecker(http)
            check1 = checker.check_candidates([111, 222], max_checks=5)
            self.assertEqual(check1["available_match_ids"], [222])
            self.assertEqual(check1["unavailable_match_ids"], [111])
            self.assertEqual(check1["network_checks_performed"], 2)

            # Second check hits persisted negative & positive availability cache with 0 network calls.
            calls_before = len(session.calls)
            check2 = checker.check_candidates([111, 222], max_checks=5)
            self.assertEqual(check2["network_checks_performed"], 0)
            self.assertEqual(len(session.calls), calls_before)

            # 404 -> NoReplayAvailableError; 400 -> SchemaContractError.
            qclient = HistoricalQueryClient(http, OpenApiWireAdapter(make_synthetic_openapi_fixture()))
            with self.assertRaises(NoReplayAvailableError):
                qclient.submit_and_fetch(111, "clock", "SELECT tick FROM CCitadelGameRulesProxy")
            with self.assertRaises(SchemaContractError):
                qclient.submit_and_fetch(222, "clock", "SELECT bad_col FROM CCitadelGameRulesProxy")

    def test_unified_union_all_sql_and_intra_bucket_transition_and_gold_unverified_guard(self):
        schema = DemoSchemaCatalog.from_payload(make_synthetic_demo_schema_fixture())
        projections = select_verified_table_projections(schema)
        unified_sql = build_historical_unified_sql(projections, bucket_ticks=320, include_transitions=True)
        self.assertIn("UNION ALL", unified_sql)
        self.assertIn("'controller' AS _src", unified_sql)
        self.assertIn("'pawn' AS _src", unified_sql)
        self.assertIn("'clock' AS _src", unified_sql)
        self.assertIn("IS DISTINCT FROM", unified_sql)
        self.assertIn('CAST("m_PlayerDataGlobal__m_vecAbilityUpgradeState__m_ItemID" AS VARCHAR)', unified_sql)

        unified_len_sql = build_historical_unified_sql(
            projections,
            bucket_ticks=320,
            include_transitions=True,
            list_transition_mode="array_length",
        )
        self.assertIn("ARRAY_LENGTH", unified_len_sql)

        # Build unified rows with a mid-bucket death at 7.5s (tick 480) between 5.0s (320) and 10.0s (640).
        ctrl_5, pawn_5 = make_synthetic_roster_rows(320, souls_base=1000, delta_type="create")
        ctrl_75, pawn_75 = make_synthetic_roster_rows(
            480,
            souls_base=1500,
            overrides_by_slot={0: {"controller": {"deaths": 1, "controller_respawn_time": 30.0}, "pawn": {"pawn_life_state": 2}}},
        )
        ctrl_10, pawn_10 = make_synthetic_roster_rows(
            640,
            souls_base=2000,
            overrides_by_slot={0: {"controller": {"deaths": 1, "controller_respawn_time": 30.0}, "pawn": {"pawn_life_state": 2}}},
        )
        unified_rows = (
            [{"_src": "clock", "tick": 0, "entity_index": 1, "delta_type": "create", "game_start_time": 0.0, "total_paused_ticks": 0, "paused": False}]
            + [{"_src": "controller", **r} for r in (ctrl_5 + ctrl_75 + ctrl_10)]
            + [{"_src": "pawn", **r} for r in (pawn_5 + pawn_75 + pawn_10)]
        )
        clock_r, ctrl_r, pawn_r = split_unified_rows(unified_rows, projections=projections)
        recon = CausalMatchReconstructor(42, duration_s=900, sample_interval_seconds=5.0)
        samples = recon.replay_tables(clock_rows=clock_r, controller_rows=ctrl_r, pawn_rows=pawn_r)

        # Mid-bucket death at 7.5s is preserved promptly with truthful observed interval!
        self.assertEqual([s["observed_seconds"] for s in samples], [5.0, 7.5, 10.0])
        self.assertEqual([s["sample_trigger"] for s in samples], ["initial", "transition", "periodic_5s"])
        self.assertEqual([s["seconds_since_previous_sample"] for s in samples], [None, 2.5, 2.5])
        self.assertIn("deaths_changed", samples[1]["transition_reasons"])
        self.assertIn("life_state_changed", samples[1]["transition_reasons"])
        # m_iGold is preserved raw but NOT auto-assumed to be verified unspent_souls!
        self.assertEqual(samples[0]["players"][0]["controller_gold_raw"], 250)
        self.assertIsNone(samples[0]["players"][0]["unspent_souls"])
        self.assertEqual(samples[0]["players"][0]["unspent_souls_availability"], "raw_unverified")
        self.assertIsNone(samples[0]["features"]["team_a_unspent_souls"])
        self.assertEqual(samples[0]["feature_coverage"]["controller_gold_raw_count"], 12)
        self.assertEqual(samples[0]["feature_coverage"]["unspent_souls_verified_count"], 0)


class SemanticsTimeOriginAndLakeTests(unittest.TestCase):
    def test_historical_vs_live_time_origin_parity_and_game_state_exclusion(self):
        # Match 139660720 empirical numbers: game_start_time=74.8125, death at tick 8790 (137.34375s),
        # pawn_death_time=212.10938, pawn_respawn_time=220.10938 (engine absolute time).
        game_start = 74.8125
        start_ticks = round(game_start * 64)  # 4788
        timing_spec = build_unpaused_life_semantics_spec(source_reference=FIXTURE_SOURCE_TAG)

        # Historical match_relative ticks (tick 0 == game_start_time).
        hist_clock = [
            {"tick": 1, "game_start_time": game_start, "clock_tick": 2867, "clock_seconds": -30.0, "total_paused_ticks": 0, "paused": False, "game_state": "0600000000000000"},
            {"tick": 2, "game_start_time": game_start, "clock_tick": 2867, "clock_seconds": -30.0, "total_paused_ticks": 0, "paused": False, "game_state": "0700000000000000"},
            # Post-game ended frame (game_state=8) must be excluded WITHOUT using duration_s!
            {"tick": 77714, "game_start_time": game_start, "clock_tick": 82500, "clock_seconds": 1214.25, "total_paused_ticks": 0, "paused": False, "game_state": "0800000000000000"},
        ]
        hist_c0, hist_p0 = make_synthetic_roster_rows(320, souls_base=1000, delta_type="create")
        hist_c1, hist_p1 = make_synthetic_roster_rows(
            8790,
            souls_base=2000,
            overrides_by_slot={
                0: {
                    "controller": {"deaths": 1, "controller_alive_raw": True, "controller_respawn_time": 0.0},
                    "pawn": {"pawn_life_state": 2, "pawn_health": 0, "pawn_death_time": 212.10938, "pawn_respawn_time": 220.10938},
                }
            },
        )
        hist_c_end, hist_p_end = make_synthetic_roster_rows(77760, souls_base=99999)

        hist_recon = CausalMatchReconstructor(
            139660720,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
            duration_s=None,  # Prove causal game_state excludes ended frame without duration_s!
            timing_spec=timing_spec,
        )
        hist_samples = hist_recon.replay_tables(
            clock_rows=hist_clock,
            controller_rows=hist_c0 + hist_c1 + hist_c_end,
            pawn_rows=hist_p0 + hist_p1 + hist_p_end,
        )
        self.assertEqual([s["observed_seconds"] for s in hist_samples], [5.0, 137.34375])
        self.assertEqual(hist_samples[1]["players"][0]["alive"], False)
        self.assertAlmostEqual(hist_samples[1]["players"][0]["respawn_remaining_s"], 220.10938 - (137.34375 + game_start), places=2)
        self.assertEqual(hist_samples[1]["features"]["team_a_alive_count"], 5)

        # Live server_absolute ticks (shifted by +4788 ticks) fed incrementally via apply_event/flush!
        live_recon = CausalMatchReconstructor(
            139660720,
            time_origin=TIME_ORIGIN_SERVER_ABSOLUTE,
            duration_s=None,
            timing_spec=timing_spec,
        )
        live_events = [
            (1 + start_ticks, "clock", {**hist_clock[0], "tick": 1 + start_ticks}),
            (2 + start_ticks, "clock", {**hist_clock[1], "tick": 2 + start_ticks}),
            *((320 + start_ticks, "pawn", {**r, "tick": 320 + start_ticks}) for r in hist_p0),
            *((320 + start_ticks, "controller", {**r, "tick": 320 + start_ticks}) for r in hist_c0),
            *((8790 + start_ticks, "pawn", {**r, "tick": 8790 + start_ticks}) for r in hist_p1),
            *((8790 + start_ticks, "controller", {**r, "tick": 8790 + start_ticks}) for r in hist_c1),
            (77714 + start_ticks, "clock", {**hist_clock[2], "tick": 77714 + start_ticks}),
            *((77760 + start_ticks, "pawn", {**r, "tick": 77760 + start_ticks}) for r in hist_p_end),
            *((77760 + start_ticks, "controller", {**r, "tick": 77760 + start_ticks}) for r in hist_c_end),
        ]
        for _t, kind, row in live_events:
            live_recon.apply_event(kind, row)
        live_samples = live_recon.flush()

        self.assertEqual([s["observed_seconds"] for s in live_samples], [5.0, 137.34375])
        self.assertEqual(live_samples[1]["features"], hist_samples[1]["features"])
        self.assertEqual(live_samples[1]["players"][0]["respawn_remaining_s"], hist_samples[1]["players"][0]["respawn_remaining_s"])

    def test_controller_lag_and_disconnected_freeze_and_pause_fail_closed(self):
        timing_spec = build_unpaused_life_semantics_spec(source_reference=FIXTURE_SOURCE_TAG, allow_controller_alive_fallback=True)
        decoder = LifeStateDecoder(timing_spec=timing_spec)
        clock = ClockContext(
            tick=9305,
            tick_rate=64.0,
            elapsed_seconds=9305 / 64.0,
            game_start_time=74.8125,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
            game_state=7,
        )
        # 1. At respawn tick 9305, pawn already respawned (life=0, resp=0.0) while controller lags by 4 ticks (resp=220.11).
        life_lag = decoder.decode(
            {"controller_alive_raw": False, "controller_respawn_time": 220.10938, "connected_state": "0000000000000000"},
            {"pawn_life_state": 0, "pawn_health": 756, "pawn_respawn_time": 0.0},
            clock,
        )
        self.assertEqual(life_lag.availability, "verified")
        self.assertTrue(life_lag.alive)
        self.assertEqual(life_lag.respawn_remaining_s, 0.0)

        # 2. Paused tick fails closed when require_unpaused=True.
        paused_clock = ClockContext(
            tick=9305,
            tick_rate=64.0,
            elapsed_seconds=9305 / 64.0,
            game_start_time=74.8125,
            paused=True,
            total_paused_ticks=64,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
        )
        life_paused = decoder.decode({"controller_alive_raw": True}, {"pawn_life_state": 0, "pawn_respawn_time": 0.0}, paused_clock)
        self.assertEqual(life_paused.availability, "raw_unverified")
        self.assertIsNone(life_paused.alive)
        self.assertIsNone(life_paused.respawn_remaining_s)

        # 3. Disconnected player (connected_state=8) invalidates frozen controller m_vecUpgrades.
        catalog = ItemCatalog(
            {
                8001: ItemDefinition(8001, "Extra Spirit", is_shop_item=True, cost=800, tier=1),
                8002: ItemDefinition(8002, "Rapid Recharge", is_shop_item=True, cost=3200, tier=3),
            },
            source=FIXTURE_SOURCE_TAG,
            verified=True,
        )
        up_spec = build_connected_upgrades_spec(source_reference=FIXTURE_SOURCE_TAG)
        hex_8001 = (8001).to_bytes(8, "little").hex()
        hex_8002 = (8002).to_bytes(8, "little").hex()

        inv_conn = decode_controller_upgrades_inventory(
            [hex_8001, hex_8002],
            spec=up_spec,
            catalog=catalog,
            connected_state=decode_connected_state("0000000000000000"),
        )
        self.assertEqual(inv_conn.availability, "verified")
        self.assertTrue(inv_conn.to_dict()["available"])
        self.assertEqual(inv_conn.owned_item_ids, (8001, 8002))
        self.assertEqual(inv_conn.tier_counts, {1: 1, 3: 1})

        inv_disc = decode_controller_upgrades_inventory(
            [hex_8001, hex_8002],
            spec=up_spec,
            catalog=catalog,
            connected_state=decode_connected_state("0800000000000000"),
        )
        self.assertEqual(inv_disc.availability, "stale_disconnected")
        self.assertFalse(inv_disc.to_dict()["available"])
        self.assertIsNone(inv_disc.owned_item_ids)

    def test_same_length_upgrade_swap_and_model_core_items_adapter_parity(self):
        catalog = ItemCatalog(
            {
                8001: ItemDefinition(8001, "Extra Charge", is_shop_item=True, cost=800, tier=1),
                8002: ItemDefinition(8002, "Rapid Recharge", is_shop_item=True, cost=3200, tier=3),
            },
            source=FIXTURE_SOURCE_TAG,
            verified=True,
        )
        hex_8001 = (8001).to_bytes(8, "little").hex()
        hex_8002 = (8002).to_bytes(8, "little").hex()
        clock_rows = [{"tick": 1, "game_start_time": 10.0, "paused": False, "total_paused_ticks": 0, "game_state": "0700000000000000"}]

        c0, p0 = make_synthetic_roster_rows(
            320,
            souls_base=1000,
            delta_type="create",
            overrides_by_slot={s: {"controller": {"controller_upgrades_raw": [hex_8001], "connected_state": 0}} for s in range(12)},
        )
        # Same length (1 -> 1) upgrade replacement at mid-bucket tick 480 (7.5s) MUST trigger transition!
        c1, p1 = make_synthetic_roster_rows(
            480,
            souls_base=4000,
            overrides_by_slot={
                0: {"controller": {"controller_upgrades_raw": [hex_8002], "connected_state": 0}},
                **{s: {"controller": {"controller_upgrades_raw": [hex_8001], "connected_state": 0}} for s in range(1, 12)},
            },
        )
        recon = CausalMatchReconstructor(
            99,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
            timing_spec=build_unpaused_life_semantics_spec(source_reference=FIXTURE_SOURCE_TAG),
            controller_upgrades_spec=build_connected_upgrades_spec(source_reference=FIXTURE_SOURCE_TAG),
            item_catalog=catalog,
        )
        samples = recon.replay_tables(clock_rows=clock_rows, controller_rows=c0 + c1, pawn_rows=p0 + p1)
        self.assertEqual([s["observed_seconds"] for s in samples], [5.0, 7.5])
        self.assertIn("inventory_or_upgrade_changed", samples[1]["transition_reasons"])

        # Shared adapter output validates cleanly through model.assemble_causal_features() AND core_items.py!
        assembled = assemble_causal_features(samples[1], duration_s=1200)
        self.assertEqual(set(assembled.features.keys()), set(FULL_FEATURE_ORDER))
        self.assertIsNone(assembled.features["team_a_rank_1_soul_growth_per_minute"])  # < 180s stays None
        self.assertEqual(assembled.features["team_a_owned_tier_3_count"], 1.0)
        self.assertEqual(assembled.features["owned_tier_3_plus_difference"], 1.0)
        self.assertIsNone(assembled.features["team_a_unspent_souls"])  # m_iGold unverified stays None

        core_eval = evaluate_player_core_items(
            samples[1]["players"][0],
            [{"item_id": 8002, "deadline_s": 600}],
            samples[1]["observed_seconds"],
            catalog={8002: {"id": 8002, "name": "Rapid Recharge", "cost": 3200, "item_tier": 3, "slot_type": "spirit"}},
        )
        self.assertEqual(core_eval["inventory_status"], "available")
        self.assertEqual(core_eval["owned_count"], 1)
        self.assertFalse(core_eval["unspent_known"])

    def test_lake_discovery_short_stratum_and_event_sql_builders(self):
        with tempfile.TemporaryDirectory() as tmp:
            slept: list[float] = []
            calls_sql: list[str] = []

            def handler(call, n):
                self.assertIn("/v1/sql", call["url"])
                q = call["params"]["query"]
                calls_sql.append(q)
                if "duration_s <= 1199" in q:
                    return FakeStreamResponse(200, body=json.dumps([{"match_id": 5002, "duration_s": 980}]).encode("utf-8"))
                return FakeStreamResponse(200, body=json.dumps([{"match_id": 5001, "duration_s": 1600}]).encode("utf-8"))

            now_val = [100.0]

            def mono():
                now_val[0] += 1.0
                return now_val[0]

            http = BoundedHttpClient(live_v2_root=tmp, session=ScriptedSession(handler), sleep_fn=slept.append)
            lake = LakeDiscoveryClient(http, min_interval_seconds=31.0, sleep_fn=slept.append, monotonic_fn=mono)
            res = lake.discover_ranked_replay_candidates(limit=10, include_short=True, short_limit=5)
            self.assertEqual(res["general_count"], 1)
            self.assertEqual(res["short_stratum_count"], 1)
            self.assertEqual(res["short_candidates_count"], 1)
            self.assertEqual([c["match_id"] for c in res["candidates"]], [5002, 5001])
            self.assertTrue(len(slept) == 1 and slept[0] >= 29.0)

            schema_payload = make_synthetic_demo_schema_fixture()
            schema_payload["tables"].append({
                "name": "ItemPurchaseNotificationEvent",
                "columns": [
                    {"name": "tick", "data_type": "Int32", "nullable": False},
                    {"name": "userid", "data_type": "Int32", "nullable": True},
                    {"name": "ability_id", "data_type": "UInt32", "nullable": True},
                    {"name": "sell", "data_type": "Boolean", "nullable": True},
                ],
            })
            schema_payload["tables"].append({
                "name": "CCitadel_WeaponUpgrade_GlassCannon",
                "columns": [
                    {"name": "tick", "data_type": "Int32", "nullable": False},
                    {"name": "entity_index", "data_type": "Int32", "nullable": False},
                    {"name": "delta_type", "data_type": "Utf8", "nullable": False},
                    {"name": "m_nSubclassID", "data_type": "Binary", "nullable": True},
                    {"name": "m_hOwnerEntity", "data_type": "UInt32", "nullable": True},
                    {"name": "m_eAbilitySlot", "data_type": "Binary", "nullable": True},
                    {"name": "m_nUpgradeInfo", "data_type": "Binary", "nullable": True},
                ],
            })
            schema = DemoSchemaCatalog.from_payload(schema_payload)
            ev_sql = build_game_event_sql(schema, "ItemPurchaseNotificationEvent")
            self.assertIn("FROM ItemPurchaseNotificationEvent", ev_sql)
            item_sql = build_item_entities_union_sql(schema)
            self.assertIn("FROM CCitadel_WeaponUpgrade_GlassCannon", item_sql)
            self.assertEqual(decode_game_state("0b00000000000000"), 11)


class StageGVerifiedSemanticsAndCohortTests(unittest.TestCase):
    """Regressions for Stage G paused timing, coalescing, semantics guard, cache-only eval, cohort, and live SSE."""

    def test_paused_adjusted_alignment_active_pause_dead_fail_closed_and_coalescing(self):
        # 1. Start at match_relative t=10.0s (tick 640), enter pause at tick 1280 (t=20.0s)
        #    while slot 0 is alive and slot 1 is dead (active timer during pause -> must fail closed).
        #    Emit TWO events that both evaluate to elapsed_seconds=20.0 (duplicate obs -> must coalesce).
        #    Resume post-pause at tick 1920 with total_paused_ticks=320 (elapsed=(1920-320)/64=25.0s)
        #    and post-duration tick 2304 (elapsed=31.0s >= duration_s=30 -> must be filtered).
        c0, p0 = make_12_player_tick_rows(tick=640, include_pawns=True, pawn_life_state=0, souls_base=3000)
        c1, p1 = make_12_player_tick_rows(
            tick=1280,
            include_pawns=True,
            pawn_life_state=0,
            souls_base=3500,
            overrides_by_slot={
                1: {
                    "controller": {"controller_alive_raw": False, "controller_respawn_time": 42.0},
                    "pawn": {"pawn_life_state": 2, "pawn_respawn_time": 42.0},
                }
            },
        )
        # During frozen active pause, tick 1408 with pause_start_tick=1280 stays elapsed=20.0s!
        c1_dup, p1_dup = make_12_player_tick_rows(
            tick=1408,
            include_pawns=True,
            pawn_life_state=0,
            souls_base=3500,
            overrides_by_slot={
                1: {
                    "controller": {"controller_alive_raw": False, "controller_respawn_time": 42.0},
                    "pawn": {"pawn_life_state": 2, "pawn_respawn_time": 42.0},
                },
                2: {"pawn": {"pawn_life_state": 2, "pawn_respawn_time": 45.0}},
            },
        )
        c2, p2 = make_12_player_tick_rows(
            tick=1920,
            include_pawns=True,
            pawn_life_state=0,
            souls_base=4000,
            overrides_by_slot={
                1: {
                    "controller": {"controller_alive_raw": False, "controller_respawn_time": 140.0},
                    "pawn": {"pawn_life_state": 2, "pawn_respawn_time": 140.0},
                }
            },
        )
        c3, p3 = make_12_player_tick_rows(tick=2304, include_pawns=True, pawn_life_state=0, souls_base=4500)

        clock_rows = [
            {"tick": 640, "game_start_time": 100.0, "total_paused_ticks": 0, "paused": False, "pause_start_tick": 0, "game_state": 7},
            {"tick": 1280, "game_start_time": 100.0, "total_paused_ticks": 0, "paused": True, "pause_start_tick": 1280, "game_state": 7},
            {"tick": 1408, "game_start_time": 100.0, "total_paused_ticks": 0, "paused": True, "pause_start_tick": 1280, "game_state": 7},
            {"tick": 1920, "game_start_time": 100.0, "total_paused_ticks": 320, "paused": False, "pause_start_tick": 0, "game_state": 7},
            {"tick": 2304, "game_start_time": 100.0, "total_paused_ticks": 320, "paused": False, "pause_start_tick": 0, "game_state": 7},
        ]

        recon = CausalMatchReconstructor(
            77001,
            duration_s=30,  # Integer-floored offline duration filter excludes t=31.0 even though game_state=7
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
            timing_spec=build_verified_life_semantics_spec(
                source_reference=FIXTURE_SOURCE_TAG,
                allow_controller_alive_fallback=True,
            ),
            controller_upgrades_spec=build_connected_upgrades_spec(source_reference=FIXTURE_SOURCE_TAG),
        )
        samples = recon.replay_tables(
            clock_rows=clock_rows,
            controller_rows=c0 + c1 + c1_dup + c2 + c3,
            pawn_rows=p0 + p1 + p1_dup + p2 + p3,
        )
        obs = [s["observed_seconds"] for s in samples]
        self.assertEqual(obs, [10.0, 20.0, 25.0])
        self.assertTrue(all(obs[i] > obs[i - 1] for i in range(1, len(obs))))
        self.assertEqual(samples[1]["coalesced_events_count"], 2)

        # Active pause sample (obs=20.0): alive slot 0 stays verified True, dead slot 1 fails closed.
        self.assertEqual(samples[1]["players"][0]["life"]["availability"], "verified")
        self.assertIs(samples[1]["players"][0]["life"]["alive"], True)
        self.assertEqual(samples[1]["players"][1]["life"]["availability"], "raw_unverified")
        self.assertIsNone(samples[1]["players"][1]["life"]["alive"])
        self.assertIsNone(samples[1]["players"][1]["life"]["respawn_remaining_s"])

        # Post-pause sample (obs=25.0, paused_adjusted_server_time=125.0): dead slot 1 aligns 140 - 125 = 15.0s!
        self.assertEqual(samples[2]["players"][1]["life"]["availability"], "verified")
        self.assertIs(samples[2]["players"][1]["life"]["alive"], False)
        self.assertEqual(samples[2]["players"][1]["life"]["respawn_remaining_s"], 15.0)

    def test_disconnected_controller_freeze_and_same_slot_item_swap(self):
        hex_a = encode_u64_hex(9101)
        hex_b = encode_u64_hex(9102)
        catalog = ItemCatalog({
            9101: ItemDefinition(item_id=9101, name="Item A", cost=1600, tier=2, is_shop_item=True),
            9102: ItemDefinition(item_id=9102, name="Item B", cost=1600, tier=2, is_shop_item=True),
        }, source=FIXTURE_SOURCE_TAG, verified=True, client_version=6861)

        c0, p0 = make_12_player_tick_rows(
            tick=320,
            include_pawns=True,
            overrides_by_slot={
                0: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 0}},
                1: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 0}},
            },
        )
        # Swap slot 0 item same-length/same-tier while connected; disconnect slot 1 (connected_state=8).
        c1, p1 = make_12_player_tick_rows(
            tick=448,
            include_pawns=True,
            overrides_by_slot={
                0: {"controller": {"controller_upgrades_raw": [hex_b], "connected_state": 0}},
                1: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 8}},
            },
        )
        clock_rows = [
            {"tick": 320, "game_start_time": 10.0, "total_paused_ticks": 0, "paused": False, "game_state": 7},
            {"tick": 448, "game_start_time": 10.0, "total_paused_ticks": 0, "paused": False, "game_state": 7},
        ]
        recon = CausalMatchReconstructor(
            77002,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
            timing_spec=build_verified_life_semantics_spec(source_reference=FIXTURE_SOURCE_TAG),
            controller_upgrades_spec=build_connected_upgrades_spec(source_reference=FIXTURE_SOURCE_TAG),
            item_catalog=catalog,
        )
        samples = recon.replay_tables(clock_rows=clock_rows, controller_rows=c0 + c1, pawn_rows=p0 + p1)
        self.assertEqual([s["observed_seconds"] for s in samples], [5.0, 7.0])
        self.assertIn("inventory_or_upgrade_changed", samples[1]["transition_reasons"])
        self.assertEqual(samples[1]["players"][0]["inventory"]["owned_item_ids"], [9102])
        self.assertIs(samples[1]["players"][1]["controller_stale"], True)
        self.assertEqual(samples[1]["feature_coverage"]["causal_core_fresh"], False)
        self.assertEqual(samples[1]["feature_coverage"]["core_complete"], False)
        self.assertIn("mandatory_core_stale", samples[1]["feature_coverage"]["invalid_reasons"])
        self.assertEqual(len(samples[1]["players"]), 12)
        self.assertEqual(samples[1]["players"][1]["inventory"]["availability"], "stale_disconnected")
        self.assertEqual(samples[1]["feature_coverage"]["disconnected_controller_count"], 1)

        filtered = CausalFeatureAdapter.filter_valid_training_samples(samples)
        self.assertEqual(filtered["raw_sample_count"], 2)
        self.assertEqual(filtered["valid_sample_count"], 1)
        self.assertEqual(filtered["excluded_counts_by_reason"], {"mandatory_core_stale": 1})
        self.assertEqual(filtered["excluded_time_coverage_by_reason"]["mandatory_core_stale"]["excluded_frame_count"], 1)

    def test_semantics_draft_and_publish_guard_rejects_incomplete_or_tampered_proofs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "audit").mkdir()
            (root / "catalog").mkdir()
            (root / "catalog" / "items.json").write_text('[{"id": 9101, "name": "Item A", "cost": 1600, "item_tier": 2, "shopable": true}]', encoding="utf-8")
            (root / "audit" / "item_catalog.json").write_text(
                json.dumps({"client_version": 6861, "items": {"9101": {"id": 9101, "name": "Item A", "cost": 1600, "tier": 2, "is_shop_item": True}}}),
                encoding="utf-8",
            )
            for name in (
                "coordinator-replay-semantics-proof.json",
                "coordinator-paused-timing-proof.json",
                "coordinator-item-entity-ownership-proof.json",
                "coordinator-live-item-union-probe.json",
            ):
                (root / "audit" / name).write_text(json.dumps({"proof": name}), encoding="utf-8")
            (root / "audit" / "live-transition-139698672-1795017797").mkdir()
            (root / "audit" / "live-transition-139698672-1795017797" / "causal-proof.json").write_text(
                json.dumps({"match_id": 139698672, "sample_count": 60, "max_abs_timer_error_seconds": 0.067125}),
                encoding="utf-8",
            )

            draft = build_semantics_draft_manifest(root)
            self.assertEqual(draft["proof_artifacts"]["live_probe"]["path"], "audit/live-transition-139698672-1795017797/causal-proof.json")
            self.assertEqual(draft["schema_version"], "live-v2-semantics-1")
            self.assertEqual(draft["status"], "draft_pending_gold_and_pilot_review")
            self.assertFalse(draft["ready_for_training"])
            self.assertFalse(draft["groups"]["inventory_unspent"]["verified"])
            self.assertFalse(draft["groups"]["inventory_unspent"]["gold_is_verified_unspent"])

            contract = load_semantics_contract(draft)
            self.assertTrue(contract.life_verified)
            self.assertTrue(contract.connected_inventory_verified)
            self.assertFalse(contract.gold_is_verified_unspent)
            self.assertFalse(contract.verified_for_training)

            gold_path = root / "audit" / "coordinator-gold-event-proof.json"
            pilot_path = root / "audit" / "pilot_review.json"
            gold_path.write_text(json.dumps({"verified": True, "purchase_events_checked": 0}), encoding="utf-8")
            pilot_path.write_text(json.dumps({"approved_for_verified_semantics": True, "pilot_matches_evaluated": 10}), encoding="utf-8")

            with self.assertRaises(ValueError):
                publish_verified_semantics(root, gold_proof_path=gold_path, pilot_review_receipt_path=pilot_path)

            gold_path.write_text(
                json.dumps({"verified": True, "purchase_events_checked": 126, "sale_events_checked": 2}),
                encoding="utf-8",
            )
            pilot_path.write_text(json.dumps({"approved_for_verified_semantics": True, "pilot_matches_evaluated": 20}), encoding="utf-8")
            res = publish_verified_semantics(root, gold_proof_path=gold_path, pilot_review_receipt_path=pilot_path)
            self.assertTrue(res["published"])
            self.assertEqual(Path(res["output_path"]).name, "verified_semantics.json")
            self.assertEqual(Path(res["output_path"]).parent.name, "audit")
            pub_contract = load_semantics_contract(res["output_path"])
            self.assertTrue(pub_contract.verified_for_training)
            self.assertTrue(pub_contract.gold_is_verified_unspent)

    @unittest.skipIf(_stdlib_zstd is None, "Python 3.14 compression.zstd required for cached zstd evaluation test")
    def test_cache_only_reconstructor_without_sql_hash_match_or_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = DiskCache(root / "cache")
            hex_a = encode_u64_hex(9101)
            (root / "audit").mkdir(parents=True, exist_ok=True)
            (root / "audit" / "item_catalog.json").write_text(
                json.dumps({
                    "source": FIXTURE_SOURCE_TAG,
                    "verified": True,
                    "client_version": 6861,
                    "items": {
                        "9101": {
                            "item_id": 9101,
                            "name": "Item A",
                            "cost": 800,
                            "tier": 1,
                            "is_shop_item": True,
                        }
                    },
                }),
                encoding="utf-8",
            )
            draft_manifest_path = root / "audit" / "semantics_status_draft.json"
            draft_manifest_path.write_text(
                json.dumps({
                    "schema_version": "live-v2-semantics-1",
                    "status": "draft_pending_gold_and_pilot_review",
                    "synthetic_fixture": True,
                    "ready_for_training": False,
                    "patch_contract": {"source_patch_version": 6861},
                    "groups": {
                        "time": {"verified": True},
                        "economy_kda_core": {"verified": True},
                        "death_respawn": {
                            "verified": True,
                            "clock_basis": "paused_adjusted_server_time",
                            "active_pause_dead_fail_closed": True,
                        },
                        "inventory_unspent": {
                            "verified": False,
                            "connected_inventory_verified": True,
                            "gold_is_verified_unspent": False,
                        },
                    },
                }),
                encoding="utf-8",
            )
            c0, p0 = make_12_player_tick_rows(
                tick=320,
                include_pawns=True,
                pawn_life_state=0,
                souls_base=3000,
                overrides_by_slot={s: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 0}} for s in range(12)},
            )
            c1, p1 = make_12_player_tick_rows(
                tick=640,
                include_pawns=True,
                pawn_life_state=0,
                souls_base=3600,
                overrides_by_slot={
                    0: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 8}},
                    **{s: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 0}} for s in range(1, 12)},
                },
            )
            c2, p2 = make_12_player_tick_rows(
                tick=960,
                include_pawns=True,
                pawn_life_state=0,
                souls_base=4200,
                overrides_by_slot={s: {"controller": {"controller_upgrades_raw": [hex_a], "connected_state": 0}} for s in range(12)},
            )
            rows = (
                [{"_src": "clock", "tick": 320, "game_start_time": 10.0, "total_paused_ticks": 0, "paused": False, "game_state": 7},
                 {"_src": "clock", "tick": 640, "game_start_time": 10.0, "total_paused_ticks": 0, "paused": False, "game_state": 7},
                 {"_src": "clock", "tick": 960, "game_start_time": 10.0, "total_paused_ticks": 0, "paused": False, "game_state": 7}]
                + [{"_src": "controller", **r} for r in (c0 + c1 + c2)]
                + [{"_src": "pawn", **r} for r in (p0 + p1 + p2)]
            )
            ndjson_bytes = ("\n".join(json.dumps(r) for r in rows)).encode("utf-8")
            zst_bytes = _stdlib_zstd.compress(ndjson_bytes)
            cache.put(
                "hist_sql_legacyhash_88001",
                zst_bytes,
                {"match_id": 88001, "role": "unified", "content_type": "application/zstd"},
            )
            matches_dir = root / "pilot-20" / "matches"
            matches_dir.mkdir(parents=True)
            # No cache_refs field saved on legacy pilot match JSON: CacheOnlyReconstructor locates by match_id + role.
            (matches_dir / "88001.json").write_text(
                json.dumps({
                    "match_id": 88001,
                    "query_mode": "unified",
                    "metadata": {"match_id": 88001, "duration_s": 1000, "team_a_win": 1, "start_time_utc": "2026-11-18T10:00:00+00:00"},
                    "samples": [],
                }),
                encoding="utf-8",
            )
            recon = CacheOnlyReconstructor(root, semantics_manifest_path=draft_manifest_path)
            # Must refuse overwriting raw pilot dir in place.
            with self.assertRaises(ValueError):
                recon.reconstruct_directory(matches_dir, output_matches_dir=matches_dir)

            reviewed_dir = root / "pilot-20" / "reviewed_matches"
            report = recon.reconstruct_directory(
                matches_dir,
                output_matches_dir=reviewed_dir,
                report_path=root / "audit" / "cache_recon.json",
            )
            self.assertTrue(report["offline_cache_only"])
            self.assertEqual(report["bytes_charged"], 0)
            self.assertEqual(report["matches_reconstructed"], 1)
            self.assertTrue(report["semantics_contract"]["connected_inventory_verified"])
            self.assertFalse(report["semantics_contract"]["gold_is_verified_unspent"])
            self.assertFalse(report["semantics_contract"]["verified_for_training"])
            self.assertEqual(report["total_raw_samples"], 3)
            self.assertEqual(report["total_samples"], 2)
            self.assertEqual(report["total_excluded_samples"], 1)
            self.assertEqual(report["excluded_frames_by_reason"]["mandatory_core_stale"]["excluded_frame_count"], 1)
            self.assertEqual(report["player_coverage"]["disconnected_inventory_unavailable_rows"], 1)
            self.assertEqual(report["player_coverage"]["disconnected_inventory_other_rows"], 0)
            self.assertEqual(report["player_coverage"]["connected_inventory_verified_rows"], 35)
            reviewed_payload = json.loads((reviewed_dir / "88001.json").read_text(encoding="utf-8"))
            self.assertEqual([s["observed_seconds"] for s in reviewed_payload["samples"]], [5.0, 15.0])
            self.assertEqual(reviewed_payload["raw_proof_trace"]["raw_sample_count"], 3)
            self.assertEqual(reviewed_payload["raw_proof_trace"]["excluded_counts_by_reason"], {"mandatory_core_stale": 1})
            self.assertTrue(report["invariants"]["all_samples_have_12_players"])
            self.assertTrue(report["invariants"]["strictly_increasing_timestamps"])
            self.assertTrue(report["invariants"]["duration_window_satisfied"])
            self.assertEqual(report["feature_variation_and_null_rates"]["team_a_unspent_souls"]["non_null_count"], 0)
            self.assertEqual(report["feature_variation_and_null_rates"]["team_a_souls"]["distinct_values"], 2)

    def test_cohort_collector_gate_resumption_and_hourly_scheduler(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. HourlySubmissionScheduler enforces <= 2 submissions per window and sleeps until oldest expires.
            clock_now = [1000.0]
            slept: list[float] = []

            def fake_sleep(dt: float) -> None:
                slept.append(dt)
                clock_now[0] += dt

            sched = HourlySubmissionScheduler(
                root / "cohort-500" / "submission_window.json",
                max_submissions_per_hour=2,
                window_seconds=3600.0,
                clock_fn=lambda: clock_now[0],
                sleep_fn=fake_sleep,
            )
            sched.acquire_slot()
            sched.acquire_slot()
            waited_events: list[float] = []
            sched.acquire_slot(on_wait=waited_events.append)
            self.assertEqual(len(waited_events), 1)
            self.assertGreaterEqual(sum(slept), 3600.0)

            # 2. HistoricalQueryClient resumes saved pending job WITHOUT re-POSTing /v1/matches/demo/query.
            openapi = OpenApiWireAdapter(make_synthetic_openapi_fixture())
            http_calls: list[str] = []

            def resume_handler(call, n):
                http_calls.append(f"{call['method']} {call['url']}")
                if call["method"] == "GET" and call["url"].endswith("/v1/matches/demo/query/job-saved-99"):
                    return FakeStreamResponse(200, body=json.dumps({
                        "status": "completed",
                        "rows": [{"tick": 64, "game_start_time": 0.0, "total_paused_ticks": 0, "paused": False, "game_state": 7}],
                    }).encode("utf-8"))
                raise AssertionError(f"Must not POST /demo/query when pending job exists: {call}")

            http = BoundedHttpClient(live_v2_root=root, session=ScriptedSession(resume_handler))
            qclient = HistoricalQueryClient(http, openapi)
            sql = "SELECT 1"
            sql_hash = hashlib.sha256(sql.encode("utf-8")).hexdigest()[:24]
            pending_dir = root / "cohort-500" / "pending-jobs"
            pending_dir.mkdir(parents=True, exist_ok=True)
            (pending_dir / f"9901_clock_{sql_hash}.json").write_text(
                json.dumps({"match_id": 9901, "role": "clock", "job_id": "job-saved-99"}),
                encoding="utf-8",
            )
            res = qclient.submit_and_fetch(9901, "clock", sql, pending_job_dir=pending_dir)
            self.assertEqual(res.job_id, "job-saved-99")
            self.assertEqual(len(http_calls), 1)
            self.assertTrue(http_calls[0].startswith("GET "))

            # 3. CohortCollector fails closed without approved >=20 pilot receipt.
            cohort = CohortCollector(http, cohort_dir=root / "cohort-500")
            bad_receipt = root / "bad_pilot_receipt.json"
            bad_receipt.write_text(json.dumps({"approved_for_cohort_expansion": False, "pilot_matches_evaluated": 10}), encoding="utf-8")
            with self.assertRaises(ValueError):
                cohort.collect(pilot_review_receipt_path=bad_receipt, target_matches=5, dry_run=True)

            good_receipt = root / "good_pilot_receipt.json"
            good_receipt.write_text(json.dumps({"approved_for_cohort_expansion": True, "pilot_matches_evaluated": 20}), encoding="utf-8")
            meta_file = root / "meta.json"
            meta_file.write_text(json.dumps([
                {
                    "match_id": 9902,
                    "start_time_utc": "2026-11-18T10:00:00+00:00",
                    "duration_s": 1400,
                    "game_mode": "Normal",
                    "match_mode": "Ranked",
                    "match_outcome": "TeamWin",
                    "winning_team": "Team0",
                    "team_a_win": 1,
                    "not_scored": False,
                    "distinct_accounts": True,
                    "retrieved_at_utc": "2026-11-18T12:00:00+00:00",
                    "players": [{"team": "Team0" if i < 6 else "Team1", "player_slot": i, "hero_id": i + 1} for i in range(12)],
                },
                {
                    "match_id": 9903,
                    "start_time_utc": "2026-11-18T10:00:00+00:00",
                    "duration_s": 400,
                    "game_mode": "Normal",
                    "match_mode": "Unranked",
                    "match_outcome": "TeamWin",
                    "winning_team": "Team1",
                    "team_a_win": 0,
                    "not_scored": False,
                    "distinct_accounts": True,
                    "retrieved_at_utc": "2026-11-18T12:00:00+00:00",
                    "players": [{"team": "Team0" if i < 6 else "Team1", "player_slot": i, "hero_id": i + 1} for i in range(12)],
                },
            ]), encoding="utf-8")
            dry = cohort.collect(pilot_review_receipt_path=good_receipt, metadata_file=meta_file, target_matches=500, dry_run=True)
            self.assertEqual(dry["eligible_candidates"], 1)
            self.assertEqual(dry["excluded_reasons"]["Non-ranked match_mode: 'Unranked'"], 1)

    def test_live_probe_concurrent_overlapping_ticks_and_missing_clock_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            openapi_spec = make_synthetic_openapi_fixture()
            schema_payload = make_synthetic_demo_schema_fixture()
            c0, p0 = make_12_player_tick_rows(tick=19200, include_pawns=True, pawn_life_state=0, souls_base=5000)
            c1, p1 = make_12_player_tick_rows(tick=19264, include_pawns=True, pawn_life_state=2, souls_base=5100)

            def live_handler(call, n):
                u = call["url"]
                if "/openapi.json" in u:
                    return FakeStreamResponse(200, body=json.dumps(openapi_spec).encode("utf-8"))
                if "/demo/schema" in u:
                    return FakeStreamResponse(200, body=json.dumps(schema_payload).encode("utf-8"))
                if u.endswith("/sync"):
                    return FakeStreamResponse(200, body=b'{"tps": 64}')
                if "/demo/live/query" in u:
                    q = call["params"]["query"]
                    if "CCitadelGameRulesProxy" in q:
                        ev = (
                            b'event: message\ndata: {"tick":19200,"game_start_time":200.0,"total_paused_ticks":0,"paused":false,"game_state":7}\n\n'
                            b'event: message\ndata: {"tick":19264,"game_start_time":200.0,"total_paused_ticks":0,"paused":false,"game_state":7}\n\n'
                        )
                        return FakeStreamResponse(200, chunks=[ev])
                    if "CCitadelPlayerController" in q:
                        payload = "".join(
                            f"event: message\ndata: {json.dumps(r)}\n\n"
                            for r in (c0 + c1)
                        ).encode("utf-8")
                        return FakeStreamResponse(200, chunks=[payload])
                    if "CCitadelPlayerPawn" in q:
                        payload = "".join(
                            f"event: message\ndata: {json.dumps(r)}\n\n"
                            for r in (p0 + p1)
                        ).encode("utf-8")
                        return FakeStreamResponse(200, chunks=[payload])
                return FakeStreamResponse(404, body=b"{}")

            http = BoundedHttpClient(live_v2_root=root, session=ScriptedSession(live_handler), max_concurrent=4)
            prober = LiveBroadcastProber(http)
            receipt = prober.probe_broadcast(
                broadcast_url="https://dist1-ord1.steamcontent.com/tv/139699999_1",
                concurrent=True,
                max_seconds_per_stream=95.0,
                max_events_per_stream=None,
            )
            self.assertTrue(receipt["live_feature_proof"])
            parity = receipt["streams"]["live_causal_parity"]
            self.assertGreaterEqual(parity["sample_count"], 1)
            self.assertGreater(parity["stream_tick_overlap"]["clock_controller_span_overlap_ticks"], 0)
            self.assertIsNotNone(receipt["retained_lifecycle_rows_sanitized"]["clock_rows"])

            # Missing clock fails closed (live_feature_proof=False).
            def no_clock_handler(call, n):
                u = call["url"]
                if "/demo/live/query" in u and "CCitadelGameRulesProxy" in call["params"]["query"]:
                    return FakeStreamResponse(500, body=b"clock err")
                return live_handler(call, n)

            http2 = BoundedHttpClient(live_v2_root=root, session=ScriptedSession(no_clock_handler), max_concurrent=4)
            prober2 = LiveBroadcastProber(http2)
            receipt2 = prober2.probe_broadcast(
                broadcast_url="https://dist1-ord1.steamcontent.com/tv/139699998_1",
                concurrent=True,
            )
            self.assertFalse(receipt2["live_feature_proof"])


if __name__ == "__main__":
    unittest.main()
