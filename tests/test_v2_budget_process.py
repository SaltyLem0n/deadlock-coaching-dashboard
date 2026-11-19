"""Process-level contention/crash tests and local chunked/gzip/SSE HTTP boundary tests for Live v2 budget.

Uses only ephemeral localhost HTTP servers (127.0.0.1:0) and temporary directories.
Never issues real provider network traffic.
"""

from __future__ import annotations

import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import requests

from deadlock_live.v2.budget import (
    BoundedHttpClient,
    BudgetExceededError,
    BudgetLedger,
    OwnerLease,
    OwnerLeaseError,
    RateLimitError,
    ResponseTooLargeError,
)


PROJECT_ROOT = str(Path(__file__).resolve().parents[1])


def _new_local_session() -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    return session


def _write_http_chunk(wfile, data: bytes) -> None:
    if not data:
        return
    wfile.write(f"{len(data):x}\r\n".encode("ascii"))
    wfile.write(data)
    wfile.write(b"\r\n")
    wfile.flush()


def _finish_http_chunks(wfile) -> None:
    wfile.write(b"0\r\n\r\n")
    wfile.flush()


class _LocalTestHttpServer:
    """Context manager for an ephemeral 127.0.0.1 HTTP/1.1 test server."""

    def __init__(self, handler_cls: type[BaseHTTPRequestHandler]):
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "_LocalTestHttpServer":
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)


class SubprocessBudgetContentionAndCrashTests(unittest.TestCase):
    def test_real_subprocess_contention_never_exceeds_cap(self):
        worker_code = """
import json, sys, time
from deadlock_live.v2.budget import BudgetExceededError, BudgetLedger

budget_dir, cap_s, wid = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
ledger = BudgetLedger(budget_dir, cap_bytes=cap_s)
settled_total = 0
for idx in range(25):
    try:
        res = ledger.reserve(category="worker", url=f"http://127.0.0.1/w{wid}/{idx}", requested_bytes=70, min_bytes=1)
    except BudgetExceededError:
        break
    time.sleep(0.005)
    used = min(res.reserved_bytes, 30)
    ledger.settle(res, status="ok", decoded_bytes=used, http_status=200)
    settled_total += used
    summary = ledger.summary()
    assert summary["effective_committed_bytes"] <= cap_s, summary
print(json.dumps({"worker": wid, "settled": settled_total}))
"""
        with tempfile.TemporaryDirectory() as tmp:
            budget_dir = Path(tmp) / "budget"
            cap_bytes = 500
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", worker_code, str(budget_dir), str(cap_bytes), str(wid)],
                    cwd=PROJECT_ROOT,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                for wid in range(6)
            ]
            worker_sum = 0
            for proc in procs:
                stdout, stderr = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 0, f"worker failed: {stderr}")
                payload = json.loads(stdout.strip().splitlines()[-1])
                worker_sum += int(payload["settled"])

            ledger = BudgetLedger(budget_dir, cap_bytes=cap_bytes)
            summary = ledger.summary()
            self.assertEqual(summary["total_downloaded_bytes"], worker_sum)
            self.assertEqual(summary["active_reserved_bytes"], 0)
            self.assertLessEqual(summary["effective_committed_bytes"], cap_bytes)
            self.assertGreater(worker_sum, 0)

    def test_subprocess_hard_crash_retains_reservation_and_survives_journal_recovery(self):
        crash_reserve_code = """
import os, sys
from deadlock_live.v2.budget import BudgetLedger

budget_dir, cap_s, req_s = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
ledger = BudgetLedger(budget_dir, cap_bytes=cap_s)
ledger.reserve(category="crash_test", url="http://127.0.0.1/crash", requested_bytes=req_s, min_bytes=1)
os._exit(1)
"""
        spend_code = """
import json, sys
from deadlock_live.v2.budget import BudgetExceededError, BudgetLedger

budget_dir, cap_s = sys.argv[1], int(sys.argv[2])
ledger = BudgetLedger(budget_dir, cap_bytes=cap_s)
blocked = False
try:
    ledger.reserve(category="post_crash", url="http://127.0.0.1/too_much", requested_bytes=100, min_bytes=81)
except BudgetExceededError:
    blocked = True
res = ledger.reserve(category="post_crash", url="http://127.0.0.1/ok", requested_bytes=100, min_bytes=1)
ledger.settle(res, status="ok", decoded_bytes=min(50, res.reserved_bytes), http_status=200)
print(json.dumps({"blocked": blocked, "reserved_granted": res.reserved_bytes}))
"""
        with tempfile.TemporaryDirectory() as tmp:
            budget_dir = Path(tmp) / "budget"
            cap_bytes = 200

            proc1 = subprocess.run(
                [sys.executable, "-c", crash_reserve_code, str(budget_dir), str(cap_bytes), "120"],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc1.returncode, 1)

            # Corrupt ledger.json (simulating crash before atomic summary replace) + append corrupt tail line.
            (budget_dir / "ledger.json").write_text("{corrupted", encoding="utf-8")
            with (budget_dir / "ledger-events.jsonl").open("ab") as handle:
                handle.write(b'{"event_type": "partial_corrupt')

            proc2 = subprocess.run(
                [sys.executable, "-c", spend_code, str(budget_dir), str(cap_bytes)],
                cwd=PROJECT_ROOT,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)
            info = json.loads(proc2.stdout.strip().splitlines()[-1])
            self.assertTrue(info["blocked"])
            self.assertEqual(info["reserved_granted"], 80)

            recovered = BudgetLedger(budget_dir, cap_bytes=cap_bytes)
            summary = recovered.summary()
            self.assertEqual(summary["active_reserved_bytes"], 120)
            self.assertEqual(summary["total_downloaded_bytes"], 50)
            self.assertEqual(summary["effective_committed_bytes"], 170)
            self.assertLessEqual(summary["effective_committed_bytes"], cap_bytes)
            self.assertEqual(summary["remaining_bytes"], 30)

    def test_owner_lease_cross_process_exclusivity(self):
        holder_code = """
import sys, time
from pathlib import Path
from deadlock_live.v2.budget import OwnerLease

lease_dir, ready_file, stop_file = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
with OwnerLease(lease_dir, owner_label="proc-holder", timeout_seconds=0.0):
    ready_file.write_text("ready", encoding="utf-8")
    while not stop_file.exists():
        time.sleep(0.02)
"""
        contender_code = """
import sys
from deadlock_live.v2.budget import OwnerLease, OwnerLeaseError

lease_dir = sys.argv[1]
try:
    with OwnerLease(lease_dir, owner_label="proc-contender", timeout_seconds=0.0):
        sys.exit(2)
except OwnerLeaseError:
    sys.exit(0)
"""
        with tempfile.TemporaryDirectory() as tmp:
            lease_dir = Path(tmp) / "budget"
            ready_file = Path(tmp) / "ready.flag"
            stop_file = Path(tmp) / "stop.flag"
            holder = subprocess.Popen(
                [sys.executable, "-c", holder_code, str(lease_dir), str(ready_file), str(stop_file)],
                cwd=PROJECT_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.monotonic() + 10.0
                while not ready_file.exists():
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Holder process did not signal readiness")
                    time.sleep(0.02)

                contender = subprocess.run(
                    [sys.executable, "-c", contender_code, str(lease_dir)],
                    cwd=PROJECT_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                self.assertEqual(contender.returncode, 0, contender.stderr)
            finally:
                stop_file.write_text("stop", encoding="utf-8")
                holder.communicate(timeout=15)

            with OwnerLease(lease_dir, owner_label="parent-after-release", timeout_seconds=0.0):
                pass


class LocalChunkedGzipAndSseHttpTests(unittest.TestCase):
    def test_chunked_boundary_stops_at_cap_without_overshoot_and_fails_closed_on_unknown_length(self):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                try:
                    if self.path == "/chunked-250":
                        self.send_response(200)
                        self.send_header("Transfer-Encoding", "chunked")
                        self.send_header("Content-Type", "application/octet-stream")
                        self.end_headers()
                        for _ in range(5):
                            _write_http_chunk(self.wfile, b"A" * 50)
                        _finish_http_chunks(self.wfile)
                    elif self.path == "/chunked-exact-100":
                        self.send_response(200)
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        _write_http_chunk(self.wfile, b"B" * 100)
                        _finish_http_chunks(self.wfile)
                    elif self.path == "/fixed-100":
                        body = b"C" * 100
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        self.wfile.flush()
                    else:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

        with _LocalTestHttpServer(Handler) as srv:
            # 1. Chunked 250B against tighter global cap=100 -> stops at exactly 100, never overshoots.
            with tempfile.TemporaryDirectory() as tmp1:
                ledger1 = BudgetLedger(Path(tmp1) / "budget", cap_bytes=100)
                client1 = BoundedHttpClient(live_v2_root=tmp1, ledger=ledger1, session=_new_local_session())
                with self.assertRaises(BudgetExceededError):
                    client1.request_bytes(
                        "GET",
                        f"{srv.base_url}/chunked-250",
                        category="chunked_cap",
                        cache_key="chunked_cap_key",
                        max_response_bytes=500,
                    )
                self.assertEqual(ledger1.total_downloaded_bytes, 100)
                self.assertEqual(ledger1.active_reserved_bytes, 0)
                self.assertEqual(ledger1.remaining_bytes(), 0)
                self.assertIsNone(client1.cache.get("chunked_cap_key"))

            # 2. Unknown-length chunked 100B at exact max_response_bytes=100 -> fails closed without extra probe.
            with tempfile.TemporaryDirectory() as tmp2:
                ledger2 = BudgetLedger(Path(tmp2) / "budget", cap_bytes=500)
                client2 = BoundedHttpClient(live_v2_root=tmp2, ledger=ledger2, session=_new_local_session())
                with self.assertRaises(ResponseTooLargeError):
                    client2.request_bytes(
                        "GET",
                        f"{srv.base_url}/chunked-exact-100",
                        category="chunked_exact",
                        cache_key="chunked_exact_key",
                        max_response_bytes=100,
                    )
                self.assertEqual(ledger2.total_downloaded_bytes, 100)
                self.assertIsNone(client2.cache.get("chunked_exact_key"))

                # 3. Known Content-Length: 100 at exact max_response_bytes=100 -> succeeds and caches without extra probe.
                res = client2.request_bytes(
                    "GET",
                    f"{srv.base_url}/fixed-100",
                    category="fixed_exact",
                    cache_key="fixed_exact_key",
                    max_response_bytes=100,
                )
                self.assertEqual(len(res.payload), 100)
                self.assertEqual(res.bytes_charged, 100)
                self.assertEqual(ledger2.total_downloaded_bytes, 200)
                self.assertIsNotNone(client2.cache.get("fixed_exact_key"))

    def test_gzip_chunked_and_content_length_bounded_read_never_exceeds_cap(self):
        big_plain = b"deadlock_payload_line_\n" * 60  # >1300 bytes
        big_gz = gzip.compress(big_plain)
        small_plain = b'{"ok":true,"count":42}'
        small_gz = gzip.compress(small_plain)

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                try:
                    if self.path == "/big-gz-cl":
                        self.send_response(200)
                        self.send_header("Content-Encoding", "gzip")
                        self.send_header("Content-Length", str(len(big_gz)))
                        self.end_headers()
                        self.wfile.write(big_gz)
                        self.wfile.flush()
                    elif self.path == "/small-gz-chunked":
                        self.send_response(200)
                        self.send_header("Content-Encoding", "gzip")
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        mid = len(small_gz) // 2
                        _write_http_chunk(self.wfile, small_gz[:mid])
                        _write_http_chunk(self.wfile, small_gz[mid:])
                        _finish_http_chunks(self.wfile)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

        with _LocalTestHttpServer(Handler) as srv:
            with tempfile.TemporaryDirectory() as tmp:
                # Compressed Content-Length < cap, but decoded payload > cap -> bounded at exact cap 120.
                ledger = BudgetLedger(Path(tmp) / "budget", cap_bytes=120)
                client = BoundedHttpClient(live_v2_root=tmp, ledger=ledger, session=_new_local_session())
                with self.assertRaises(BudgetExceededError):
                    client.request_bytes(
                        "GET",
                        f"{srv.base_url}/big-gz-cl",
                        category="gzip_cap",
                        cache_key="gzip_big",
                        max_response_bytes=500,
                    )
                self.assertEqual(ledger.total_downloaded_bytes, 120)
                self.assertEqual(ledger.remaining_bytes(), 0)
                self.assertIsNone(client.cache.get("gzip_big"))

            with tempfile.TemporaryDirectory() as tmp_ok:
                ledger_ok = BudgetLedger(Path(tmp_ok) / "budget", cap_bytes=500)
                client_ok = BoundedHttpClient(live_v2_root=tmp_ok, ledger=ledger_ok, session=_new_local_session())
                res = client_ok.request_bytes(
                    "GET",
                    f"{srv.base_url}/small-gz-chunked",
                    category="gzip_ok",
                    cache_key="gzip_small",
                    max_response_bytes=500,
                )
                self.assertEqual(res.payload, small_plain)
                self.assertEqual(res.bytes_charged, len(small_plain))
                self.assertEqual(ledger_ok.total_downloaded_bytes, len(small_plain))

    def test_oversized_error_body_and_dropped_streams_count_all_consumed_bytes(self):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                try:
                    if self.path == "/err-429-big":
                        self.send_response(429)
                        self.send_header("Retry-After", "120")
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        for _ in range(10):
                            _write_http_chunk(self.wfile, b"E" * 200)
                        _finish_http_chunks(self.wfile)
                    elif self.path == "/err-500-drop":
                        self.send_response(500)
                        self.send_header("Content-Length", "500")
                        self.end_headers()
                        self.wfile.write(b"X" * 137)
                        self.wfile.flush()
                        self.close_connection = True
                    elif self.path == "/ok-200-drop":
                        self.send_response(200)
                        self.send_header("Content-Length", "200")
                        self.end_headers()
                        self.wfile.write(b"Y" * 73)
                        self.wfile.flush()
                        self.close_connection = True
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

        with _LocalTestHttpServer(Handler) as srv:
            # 1. Oversized 429 error body bounded by cap=500 and preserves true Retry-After deadline.
            with tempfile.TemporaryDirectory() as tmp1:
                ledger1 = BudgetLedger(Path(tmp1) / "budget", cap_bytes=500)
                client1 = BoundedHttpClient(
                    live_v2_root=tmp1,
                    ledger=ledger1,
                    session=_new_local_session(),
                    max_retry_sleep_seconds=60.0,
                    clock_fn=lambda: 1000.0,
                )
                with self.assertRaises(RateLimitError) as ctx:
                    client1.request_bytes(
                        "GET",
                        f"{srv.base_url}/err-429-big",
                        category="err_429",
                        cooldown_scope="local_429",
                    )
                self.assertEqual(ctx.exception.retry_at, 1120.0)
                self.assertEqual(ctx.exception.bytes_charged, 500)
                self.assertEqual(ledger1.total_downloaded_bytes, 500)
                self.assertEqual(ledger1.remaining_bytes(), 0)

            # 2. Mid-error-body drop and mid-200 drop both charge exact partial bytes (no failure zeros).
            with tempfile.TemporaryDirectory() as tmp2:
                ledger2 = BudgetLedger(Path(tmp2) / "budget", cap_bytes=5000)
                client2 = BoundedHttpClient(
                    live_v2_root=tmp2,
                    ledger=ledger2,
                    session=_new_local_session(),
                    max_retries=1,
                    sleep_fn=lambda _: None,
                )
                with self.assertRaises(Exception) as err_500:
                    client2.request_bytes("GET", f"{srv.base_url}/err-500-drop", category="err_drop")
                self.assertEqual(getattr(err_500.exception, "bytes_charged", None), 137)
                self.assertEqual(ledger2.total_downloaded_bytes, 137)

                with self.assertRaises(Exception) as err_200:
                    client2.request_bytes("GET", f"{srv.base_url}/ok-200-drop", category="ok_drop")
                self.assertEqual(getattr(err_200.exception, "bytes_charged", None), 73)
                self.assertEqual(ledger2.total_downloaded_bytes, 137 + 73)
                self.assertEqual(ledger2.summary()["failed_or_partial_bytes"], 137 + 73)

            # 3. Fallback response double yielding an oversized error chunk still counts all consumed bytes.
            class _OversizedErrorDouble:
                status_code = 500
                headers = {"CONTENT-TYPE": "text/plain"}

                def iter_content(self, chunk_size=65536):
                    yield b"Z" * 150

                def close(self):
                    return

            with tempfile.TemporaryDirectory() as tmp3:
                ledger3 = BudgetLedger(Path(tmp3) / "budget", cap_bytes=500)
                client3 = BoundedHttpClient(live_v2_root=tmp3, ledger=ledger3, session=_new_local_session())
                raw_err, preview_err, consumed_err = client3._read_error_body_with_count(
                    _OversizedErrorDouble(), max_bytes=50
                )
                self.assertEqual(len(raw_err), 50)
                self.assertEqual(len(preview_err), 50)
                self.assertEqual(consumed_err, 150)

    def test_sse_chunked_batch_accounting_low_latency_and_cancel_timeout(self):
        sse_batch_5 = b"".join(
            f'event: message\ndata: {{"tick": {i}}}\n\n'.encode("utf-8")
            for i in range(1, 6)
        )
        sse_batch_done = threading.Event()
        sse_cancel_hold = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                return

            def do_GET(self):
                try:
                    if self.path == "/sse-batch":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        _write_http_chunk(self.wfile, sse_batch_5)
                        # Keep stream open briefly; client must return promptly on max_events without waiting.
                        sse_batch_done.wait(timeout=2.0)
                    elif self.path == "/sse-trickle":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        for i in range(1, 40):
                            if sse_cancel_hold.is_set():
                                break
                            _write_http_chunk(self.wfile, f'event: message\ndata: {{"n": {i}}}\n\n'.encode("utf-8"))
                            time.sleep(0.03)
                        _finish_http_chunks(self.wfile)
                    elif self.path == "/sse-split-utf8-crlf":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Transfer-Encoding", "chunked")
                        self.end_headers()
                        payload = (
                            b"\xef\xbb\xbf"
                            b"event: message\r\n"
                            + "data: สวัสดี\r\n\r\n".encode("utf-8")
                            + b"event: end\r\ndata: done\r\n\r\n"
                        )
                        # Split intentionally across UTF-8 multi-byte codepoint and CRLF boundary.
                        _write_http_chunk(self.wfile, payload[:24])
                        _write_http_chunk(self.wfile, payload[24:36])
                        _write_http_chunk(self.wfile, payload[36:])
                        _finish_http_chunks(self.wfile)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass

        with _LocalTestHttpServer(Handler) as srv:
            try:
                # 1. Batch of 5 SSE events in one HTTP chunk, max_events=2 -> counts ALL bytes of batch, low latency.
                with tempfile.TemporaryDirectory() as tmp1:
                    ledger1 = BudgetLedger(Path(tmp1) / "budget", cap_bytes=5000)
                    client1 = BoundedHttpClient(live_v2_root=tmp1, ledger=ledger1, session=_new_local_session())
                    t0 = time.monotonic()
                    try:
                        res = client1.stream_sse(
                            f"{srv.base_url}/sse-batch",
                            category="sse_batch",
                            max_events=2,
                            max_bytes=2000,
                            max_seconds=5.0,
                            timeout=(2.0, 2.0),
                        )
                    finally:
                        sse_batch_done.set()
                    elapsed = time.monotonic() - t0
                    self.assertEqual(res["event_count"], 2)
                    self.assertEqual(res["stop_reason"], "max_events_reached")
                    self.assertEqual(res["bytes_read"], len(sse_batch_5))
                    self.assertEqual(ledger1.total_downloaded_bytes, len(sse_batch_5))
                    self.assertLess(elapsed, 1.0)

                # 2. Global budget cap reached mid-SSE -> never exceeds cap=90.
                with tempfile.TemporaryDirectory() as tmp2:
                    ledger2 = BudgetLedger(Path(tmp2) / "budget", cap_bytes=90)
                    client2 = BoundedHttpClient(live_v2_root=tmp2, ledger=ledger2, session=_new_local_session())
                    with self.assertRaises(BudgetExceededError):
                        client2.stream_sse(
                            f"{srv.base_url}/sse-trickle",
                            category="sse_cap",
                            max_events=100,
                            max_bytes=500,
                            max_seconds=5.0,
                            timeout=(2.0, 2.0),
                        )
                    self.assertEqual(ledger2.total_downloaded_bytes, 90)
                    self.assertEqual(ledger2.remaining_bytes(), 0)

                # 3. stop_event cancellation and max_seconds stop promptly with exact byte accounting.
                with tempfile.TemporaryDirectory() as tmp3:
                    ledger3 = BudgetLedger(Path(tmp3) / "budget", cap_bytes=10_000)
                    client3 = BoundedHttpClient(live_v2_root=tmp3, ledger=ledger3, session=_new_local_session())
                    stop_ev = threading.Event()
                    timer = threading.Timer(0.08, stop_ev.set)
                    timer.start()
                    try:
                        res_stop = client3.stream_sse(
                            f"{srv.base_url}/sse-trickle",
                            category="sse_stop",
                            max_events=100,
                            max_bytes=5000,
                            max_seconds=5.0,
                            timeout=(2.0, 2.0),
                            stop_event=stop_ev,
                        )
                    finally:
                        timer.cancel()
                    self.assertEqual(res_stop["stop_reason"], "stop_requested")
                    self.assertGreater(res_stop["bytes_read"], 0)
                    self.assertEqual(ledger3.total_downloaded_bytes, res_stop["bytes_read"])

                    res_time = client3.stream_sse(
                        f"{srv.base_url}/sse-trickle",
                        category="sse_timeout",
                        max_events=100,
                        max_bytes=5000,
                        max_seconds=0.12,
                        timeout=(2.0, 2.0),
                    )
                    self.assertEqual(res_time["stop_reason"], "max_seconds_reached")
                    self.assertGreater(res_time["bytes_read"], 0)
                    self.assertEqual(
                        ledger3.total_downloaded_bytes,
                        res_stop["bytes_read"] + res_time["bytes_read"],
                    )

                    # 4. Split UTF-8 + CRLF + BOM + sse_end across chunks accounts exact bytes cleanly.
                    res_split = client3.stream_sse(
                        f"{srv.base_url}/sse-split-utf8-crlf",
                        category="sse_split",
                        max_events=10,
                        max_bytes=5000,
                        max_seconds=5.0,
                        timeout=(2.0, 2.0),
                    )
                    self.assertEqual(res_split["stop_reason"], "sse_end")
                    self.assertEqual(
                        res_split["events"],
                        [
                            {"event": "message", "data": "สวัสดี"},
                            {"event": "end", "data": "done"},
                        ],
                    )
                    self.assertEqual(
                        ledger3.total_downloaded_bytes,
                        res_stop["bytes_read"] + res_time["bytes_read"] + res_split["bytes_read"],
                    )
            finally:
                sse_batch_done.set()
                sse_cancel_hold.set()


if __name__ == "__main__":
    unittest.main()
