"""Durable cross-process atomic budget ledger, disk cache, and bounded HTTP client for Live v2.

Accounting basis:
    ``decoded_payload_bytes_conservative`` — every decoded HTTP response payload byte
    consumed via bounded streaming reads (``response.raw.read1(amt, decode_content=True)``
    with fallback to ``raw.read`` / ``iter_content``) is counted against the hard
    20,000,000,000-byte download cap. For compressed transfers, decoded payload bytes are
    >= compressed wire bytes (conservative). Both ``content_length_header`` and
    ``on_disk_bytes`` are recorded alongside decoded bytes. Cache hits charge 0 bytes.
    Transport-layer socket/TLS/BufferedReader/decompressor prefetch below the bounded
    read API is not directly observable as exact wire packet bytes.

Cross-process durability & crash safety:
    - Every ledger read/write runs under a cross-process file lock (``ledger.lock``).
    - Before starting any HTTP transfer or SSE stream, ``BoundedHttpClient`` durably
      reserves up to ``min(max_response_bytes, remaining_available)`` bytes in
      ``ledger-events.jsonl`` + ``ledger.json`` (both fsynced).
    - Reads dynamically cap each read call to remaining reserved bytes and stop at the
      limit without probing an extra byte; unknown-length responses that reach the limit
      without observed EOF fail closed and are never cached as complete.
    - Unused reserved bytes are refunded ONLY inside ``settle()`` after the actual
      transfer charge has been fsynced. If a process is hard-killed mid-transfer, its
      reservation stays conservatively retained in ``active_reserved_bytes`` so crashed
      partial transfers can never silently vanish or exceed the hard cap.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterator, Mapping, Sequence
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import uuid

import requests

try:
    from urllib3 import exceptions as _urllib3_exceptions
except ImportError:  # pragma: no cover
    _urllib3_exceptions = None

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover - POSIX fallback
    import fcntl

PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_LIVE_V2_ROOT = PROJECT / "live-v2"
HARD_CAP_BYTES = 20_000_000_000
ACCOUNTING_BASIS = "decoded_payload_bytes_conservative"
DEFAULT_CHUNK_SIZE = 65_536
DEFAULT_SSE_CHUNK_SIZE = 4_096
DEFAULT_ERROR_BODY_LIMIT = 65_536
DEFAULT_MAX_RESPONSE_BYTES = 25_000_000
DEFAULT_TIMEOUT = (12.0, 35.0)
DEFAULT_MAX_RETRY_SLEEP_SECONDS = 60.0
SENSITIVE_QUERY_TOKENS = ("key", "token", "secret", "auth", "password")
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})

_THREAD_LOCKS_GUARD = threading.Lock()


class _PathLockState:
    def __init__(self) -> None:
        self.tlock = threading.RLock()
        self.depth: int = 0
        self.fd: int | None = None


_THREAD_LOCK_STATES: dict[str, _PathLockState] = {}
_OWNER_LOCKS: dict[str, threading.Lock] = {}


def _canonical_lock_key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


def _path_lock_state_for(path: Path) -> _PathLockState:
    key = _canonical_lock_key(path)
    with _THREAD_LOCKS_GUARD:
        state = _THREAD_LOCK_STATES.get(key)
        if state is None:
            state = _PathLockState()
            _THREAD_LOCK_STATES[key] = state
        return state


def _thread_lock_for(path: Path) -> threading.RLock:
    return _path_lock_state_for(path).tlock


def _owner_lock_for(path: Path) -> threading.Lock:
    key = _canonical_lock_key(path)
    with _THREAD_LOCKS_GUARD:
        lock = _OWNER_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _OWNER_LOCKS[key] = lock
        return lock


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


def utc_stamp() -> str:
    return utc_now().replace(":", "").replace(".", "")


def sanitize_url(url: str) -> str:
    """Remove credentials and secret-like query parameters from a URL before logging."""
    parsed = urlparse(str(url))
    netloc = parsed.hostname or ""
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    sanitized_query = []
    for key, value in parse_qsl(parsed.query, keep_blank_values=True):
        lower = key.lower()
        if any(token in lower for token in SENSITIVE_QUERY_TOKENS):
            sanitized_query.append((key, "<redacted>"))
        else:
            sanitized_query.append((key, value))
    return urlunparse((
        parsed.scheme,
        netloc,
        parsed.path,
        parsed.params,
        urlencode(sanitized_query, doseq=True),
        "",
    ))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with tmp_path.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 4:
                    raise
                time.sleep(0.01 * (attempt + 1))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, payload: Any) -> None:
    encoded = (json.dumps(payload, indent=2, sort_keys=False, allow_nan=False) + "\n").encode("utf-8")
    atomic_write_bytes(path, encoded)


def parse_retry_after(
    header_value: str | None,
    body_wait: float | int | None = None,
    *,
    now: float | None = None,
    default_seconds: float = 15.0,
    max_wait_seconds: float | None = None,
) -> float:
    """Return the true Retry-After delay in seconds without clamping long provider deadlines.

    Callers should preserve the full ``now + delay`` as ``retry_at`` and only cap
    individual sleep steps (or fail fast with ``RateLimitError`` when delay is long).
    """
    current = time.time() if now is None else float(now)
    candidates: list[float] = []
    if isinstance(body_wait, (int, float)) and not isinstance(body_wait, bool) and math.isfinite(float(body_wait)) and body_wait >= 0:
        candidates.append(float(body_wait))
    if header_value:
        text = str(header_value).strip()
        try:
            numeric = float(text)
            if math.isfinite(numeric) and numeric >= 0:
                candidates.append(numeric)
        except ValueError:
            try:
                dt = parsedate_to_datetime(text)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=UTC)
                delta = dt.timestamp() - current
                if math.isfinite(delta):
                    candidates.append(max(0.0, delta))
            except (TypeError, ValueError, OverflowError):
                pass
    delay = max(candidates) if candidates else float(default_seconds)
    delay = max(0.0, delay)
    if max_wait_seconds is not None:
        delay = min(delay, float(max_wait_seconds))
    return delay


class BudgetError(RuntimeError):
    """Base error for download budget, reservation, and response-size enforcement."""


class BudgetExceededError(BudgetError):
    def __init__(
        self,
        message: str,
        *,
        used_bytes: int,
        cap_bytes: int,
        attempted_bytes: int = 0,
        reserved_bytes: int = 0,
    ):
        super().__init__(message)
        self.used_bytes = int(used_bytes)
        self.cap_bytes = int(cap_bytes)
        self.attempted_bytes = int(attempted_bytes)
        self.reserved_bytes = int(reserved_bytes)


class ResponseTooLargeError(BudgetError):
    def __init__(self, message: str, *, bytes_read: int, max_response_bytes: int):
        super().__init__(message)
        self.bytes_read = int(bytes_read)
        self.max_response_bytes = int(max_response_bytes)


class OwnerLeaseError(BudgetError):
    """Raised when another process or owner already holds the exclusive live-v2 lease."""


class HttpClientError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        retry_at: float | None = None,
        bytes_charged: int = 0,
        body_preview: str = "",
    ):
        super().__init__(message)
        self.status = status
        self.retry_at = retry_at
        self.bytes_charged = int(bytes_charged)
        self.body_preview = body_preview


class RateLimitError(HttpClientError):
    """Raised when HTTP 429 cooldown is active, delay exceeds sleep ceiling, or retries exhaust."""


class CrossProcessFileLock:
    """Reentrant-per-thread, exclusive cross-process file lock using OS byte-range/flock locks."""

    def __init__(self, lock_path: Path | str, *, timeout_seconds: float = 30.0, poll_seconds: float = 0.02):
        self.lock_path = Path(lock_path)
        self.timeout_seconds = max(0.0, float(timeout_seconds))
        self.poll_seconds = max(0.001, float(poll_seconds))
        self._state = _path_lock_state_for(self.lock_path)
        self._tlock = self._state.tlock
        self._local = threading.local()

    def _depth(self) -> int:
        return int(getattr(self._local, "depth", 0))

    def acquire(self) -> None:
        deadline = time.monotonic() + self.timeout_seconds
        acquired_tlock = (
            self._tlock.acquire(blocking=True, timeout=self.timeout_seconds)
            if self.timeout_seconds > 0
            else self._tlock.acquire(blocking=False)
        )
        if not acquired_tlock:
            raise OwnerLeaseError(
                f"Timed out after {self.timeout_seconds}s waiting for thread lock {self.lock_path}"
            )

        if self._state.depth > 0:
            self._state.depth += 1
            self._local.depth = self._depth() + 1
            return

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd: int | None = None
        os_locked = False
        try:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
            fd = os.open(str(self.lock_path), flags, 0o600)
            while True:
                try:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:  # pragma: no cover - POSIX
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    os_locked = True
                    break
                except OSError as error:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise OwnerLeaseError(
                            f"Timed out after {self.timeout_seconds}s waiting for cross-process lock {self.lock_path}"
                        ) from error
                    time.sleep(min(self.poll_seconds, remaining))
            self._state.fd = fd
            self._state.depth = 1
            self._local.depth = self._depth() + 1
        except Exception:
            if fd is not None:
                if os_locked:
                    try:
                        if os.name == "nt":
                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        else:  # pragma: no cover - POSIX
                            fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                try:
                    os.close(fd)
                except OSError:
                    pass
            self._tlock.release()
            raise

    def release(self) -> None:
        local_depth = self._depth()
        if local_depth <= 0:
            return
        self._local.depth = local_depth - 1
        self._state.depth -= 1
        if self._state.depth > 0:
            self._tlock.release()
            return

        fd = self._state.fd
        self._state.fd = None
        try:
            if fd is not None:
                try:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:  # pragma: no cover - POSIX
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
        finally:
            self._tlock.release()

    def __enter__(self) -> "CrossProcessFileLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class OwnerLease:
    """Exclusive single-owner process lease for serialized historical/pilot execution."""

    def __init__(
        self,
        lease_dir: Path | str,
        *,
        owner_label: str = "live-v2-worker",
        timeout_seconds: float = 0.0,
    ):
        self.lease_dir = Path(lease_dir)
        self.lease_path = self.lease_dir / "owner.lease"
        self.meta_path = self.lease_dir / "owner-lease.json"
        self.owner_label = str(owner_label)
        self.timeout_seconds = max(0.0, float(timeout_seconds))
        self.lease_id = uuid.uuid4().hex
        self._fd: int | None = None
        self._tlock = _owner_lock_for(self.lease_path)
        self._held = False

    def acquire(self) -> None:
        deadline = time.monotonic() + self.timeout_seconds
        acquired_tlock = (
            self._tlock.acquire(blocking=True, timeout=self.timeout_seconds)
            if self.timeout_seconds > 0
            else self._tlock.acquire(blocking=False)
        )
        if not acquired_tlock:
            raise OwnerLeaseError(f"Another worker in this process already holds {self.lease_path}")
        if self._held:
            self._tlock.release()
            raise OwnerLeaseError(f"Owner lease {self.lease_path} is already held")
        self.lease_dir.mkdir(parents=True, exist_ok=True)
        fd: int | None = None
        os_locked = False
        try:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
            fd = os.open(str(self.lease_path), flags, 0o600)
            while True:
                try:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:  # pragma: no cover - POSIX
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    os_locked = True
                    break
                except OSError as error:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise OwnerLeaseError(
                            f"Another process already owns the live-v2 budget lease ({self.lease_path})"
                        ) from error
                    time.sleep(min(0.05, remaining))
            atomic_write_json(
                self.meta_path,
                {
                    "lease_id": self.lease_id,
                    "owner_label": self.owner_label,
                    "pid": os.getpid(),
                    "acquired_at_utc": utc_now(),
                },
            )
            self._fd = fd
            self._held = True
        except Exception:
            if fd is not None:
                if os_locked:
                    try:
                        if os.name == "nt":
                            os.lseek(fd, 0, os.SEEK_SET)
                            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                        else:  # pragma: no cover - POSIX
                            fcntl.flock(fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                try:
                    os.close(fd)
                except OSError:
                    pass
            self._tlock.release()
            raise

    def release(self) -> None:
        if not self._held:
            return
        fd = self._fd
        self._fd = None
        self._held = False
        try:
            if self.meta_path.exists():
                try:
                    self.meta_path.unlink()
                except OSError:
                    pass
            if fd is not None:
                try:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:  # pragma: no cover - POSIX
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)
        finally:
            self._tlock.release()

    def __enter__(self) -> "OwnerLease":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


@dataclass(frozen=True)
class BudgetReservation:
    reservation_id: str
    category: str
    url: str
    reserved_bytes: int
    pid: int
    created_at_utc: str


@dataclass(frozen=True)
class CachedEntry:
    key: str
    payload: bytes
    meta: dict[str, Any]
    data_path: Path
    meta_path: Path
    on_disk_bytes: int


@dataclass(frozen=True)
class FetchResult:
    url: str
    status_code: int
    payload: bytes
    headers: dict[str, str]
    from_cache: bool
    bytes_charged: int
    content_length_header: int | None
    on_disk_bytes: int
    attempts: int
    cache_key: str | None = None

    def json(self) -> Any:
        return json.loads(self.payload.decode("utf-8"))


class BudgetLedger:
    """Durable, cross-process-locked, crash-safe byte-budget ledger capped at 20,000,000,000 bytes.

    Backward-compatible with existing ``schema_version: 1`` ledgers; preserves all prior
    byte charges and journals without ever resetting.
    """

    def __init__(
        self,
        ledger_dir: Path | str | None = None,
        *,
        cap_bytes: int = HARD_CAP_BYTES,
        lock_timeout_seconds: float = 30.0,
    ):
        if isinstance(cap_bytes, bool) or not isinstance(cap_bytes, int) or cap_bytes <= 0:
            raise ValueError("cap_bytes must be a positive integer")
        if cap_bytes > HARD_CAP_BYTES:
            raise ValueError(f"cap_bytes ({cap_bytes}) cannot exceed HARD_CAP_BYTES ({HARD_CAP_BYTES})")
        self.ledger_dir = Path(ledger_dir) if ledger_dir is not None else (DEFAULT_LIVE_V2_ROOT / "budget")
        self.ledger_path = self.ledger_dir / "ledger.json"
        self.events_path = self.ledger_dir / "ledger-events.jsonl"
        self.lock_path = self.ledger_dir / "ledger.lock"
        self._requested_cap = int(cap_bytes)
        self.cap_bytes = int(cap_bytes)
        self._file_lock = CrossProcessFileLock(self.lock_path, timeout_seconds=lock_timeout_seconds)
        with self._file_lock:
            self._state = self._load_or_init_locked()

    def _empty_state(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "accounting_basis": ACCOUNTING_BASIS,
            "accounting_notes": (
                "Counts decoded HTTP response payload bytes yielded by streaming reads. "
                "Conservative vs compressed wire bytes. Cache hits count as 0 bytes. "
                "Pre-request reservations are fsynced before transfer and refunded only "
                "after settlement fsync; crashed/unsettled reservations stay conservatively deducted."
            ),
            "hard_cap_bytes": HARD_CAP_BYTES,
            "configured_cap_bytes": self._requested_cap,
            "total_downloaded_bytes": 0,
            "active_reserved_bytes": 0,
            "active_reservations": {},
            "total_on_disk_bytes": 0,
            "failed_or_partial_bytes": 0,
            "cache_hits": 0,
            "requests_succeeded": 0,
            "requests_failed": 0,
            "requests_blocked_budget": 0,
            "requests_blocked_oversize": 0,
            "events_count": 0,
            "by_category": {},
            "created_at_utc": utc_now(),
            "updated_at_utc": utc_now(),
        }

    @staticmethod
    def _recompute_reserved_bytes(state: dict[str, Any]) -> None:
        active = state.setdefault("active_reservations", {})
        if not isinstance(active, dict):
            active = {}
            state["active_reservations"] = active
        state["active_reserved_bytes"] = sum(
            max(0, int(entry.get("reserved_bytes") or 0))
            for entry in active.values()
            if isinstance(entry, Mapping)
        )

    def _apply_event_to_state(self, state: dict[str, Any], event: Mapping[str, Any]) -> None:
        event_type = str(event.get("event_type") or "transfer")
        active = state.setdefault("active_reservations", {})

        if event_type == "reserve":
            res_id = str(event.get("reservation_id") or "")
            if res_id:
                active[res_id] = {
                    "reservation_id": res_id,
                    "pid": event.get("pid"),
                    "category": str(event.get("category") or "uncategorized"),
                    "url": str(event.get("url") or ""),
                    "reserved_bytes": max(0, int(event.get("reserved_bytes") or 0)),
                    "created_at_utc": str(event.get("recorded_at_utc") or utc_now()),
                }
            self._recompute_reserved_bytes(state)
            state["events_count"] += 1
            state["updated_at_utc"] = str(event.get("recorded_at_utc") or utc_now())
            return

        if event_type == "settle":
            res_id = str(event.get("reservation_id") or "")
            if res_id:
                active.pop(res_id, None)
            self._recompute_reserved_bytes(state)

        category = str(event.get("category") or "uncategorized")
        status = str(event.get("status") or "unknown")
        decoded_bytes = max(0, int(event.get("decoded_bytes") or 0))
        on_disk_bytes = max(0, int(event.get("on_disk_bytes") or 0))
        cache_hit = bool(event.get("cache_hit", False))

        cat = state["by_category"].setdefault(
            category,
            {
                "downloaded_bytes": 0,
                "on_disk_bytes": 0,
                "cache_hits": 0,
                "events": 0,
                "failed_or_partial_bytes": 0,
            },
        )
        cat["events"] += 1
        if cache_hit:
            state["cache_hits"] += 1
            cat["cache_hits"] += 1
        else:
            state["total_downloaded_bytes"] += decoded_bytes
            cat["downloaded_bytes"] += decoded_bytes
            if on_disk_bytes > 0:
                state["total_on_disk_bytes"] += on_disk_bytes
                cat["on_disk_bytes"] += on_disk_bytes
            if status in ("ok", "stream_complete"):
                state["requests_succeeded"] += 1
            elif status == "blocked_budget_cap":
                state["requests_blocked_budget"] += 1
            elif status == "blocked_oversized_response":
                state["requests_blocked_oversize"] += 1
            elif status == "released_unused":
                pass
            else:
                state["requests_failed"] += 1
                state["failed_or_partial_bytes"] += decoded_bytes
                cat["failed_or_partial_bytes"] += decoded_bytes
                if status == "aborted_budget_cap":
                    state["requests_blocked_budget"] += 1
                elif status == "aborted_oversized_response":
                    state["requests_blocked_oversize"] += 1
        state["events_count"] += 1
        state["updated_at_utc"] = str(event.get("recorded_at_utc") or utc_now())

    def _load_or_init_locked(self) -> dict[str, Any]:
        state = self._empty_state()
        loaded_from_summary = False
        if self.ledger_path.exists():
            try:
                saved = json.loads(self.ledger_path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    state.update(saved)
                    state.setdefault("active_reservations", {})
                    self._recompute_reserved_bytes(state)
                    loaded_from_summary = True
            except (OSError, ValueError):
                loaded_from_summary = False

        if self.events_path.exists():
            parsed_events: list[dict[str, Any]] = []
            for raw_line in self.events_path.read_text(encoding="utf-8", errors="replace").splitlines():
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    event = json.loads(stripped)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    parsed_events.append(event)
            if not loaded_from_summary:
                rebuilt = self._empty_state()
                for event in parsed_events:
                    self._apply_event_to_state(rebuilt, event)
                state = rebuilt
            elif len(parsed_events) > int(state.get("events_count", 0)):
                # Crash recovery: replay any valid events appended after the last ledger.json atomic replace.
                for event in parsed_events[int(state.get("events_count", 0)):]:
                    self._apply_event_to_state(state, event)

        existing_cap = int(state.get("configured_cap_bytes", self._requested_cap))
        effective_cap = min(self._requested_cap, existing_cap, HARD_CAP_BYTES)
        self.cap_bytes = effective_cap
        state["schema_version"] = max(2, int(state.get("schema_version") or 1))
        state["hard_cap_bytes"] = HARD_CAP_BYTES
        state["configured_cap_bytes"] = effective_cap
        state["accounting_basis"] = ACCOUNTING_BASIS
        self._recompute_reserved_bytes(state)
        return state

    def _persist_locked(self, event: Mapping[str, Any] | None = None) -> None:
        self.ledger_dir.mkdir(parents=True, exist_ok=True)
        if event is not None:
            line = (json.dumps(event, sort_keys=False, allow_nan=False) + "\n").encode("utf-8")
            with self.events_path.open("a+b") as handle:
                handle.seek(0, os.SEEK_END)
                if handle.tell() > 0:
                    handle.seek(-1, os.SEEK_END)
                    if handle.read(1) != b"\n":
                        handle.seek(0, os.SEEK_END)
                        handle.write(b"\n")
                handle.seek(0, os.SEEK_END)
                handle.write(line)
                handle.flush()
                os.fsync(handle.fileno())
        atomic_write_json(self.ledger_path, self._state)

    @property
    def total_downloaded_bytes(self) -> int:
        with self._file_lock:
            self._state = self._load_or_init_locked()
            return int(self._state["total_downloaded_bytes"])

    @property
    def active_reserved_bytes(self) -> int:
        with self._file_lock:
            self._state = self._load_or_init_locked()
            return int(self._state["active_reserved_bytes"])

    def remaining_bytes(self) -> int:
        with self._file_lock:
            self._state = self._load_or_init_locked()
            committed = int(self._state["total_downloaded_bytes"]) + int(self._state["active_reserved_bytes"])
            return max(0, self.cap_bytes - committed)

    def assert_can_spend(self, estimated_bytes: int = 1) -> None:
        with self._file_lock:
            self._state = self._load_or_init_locked()
            used = int(self._state["total_downloaded_bytes"])
            reserved = int(self._state["active_reserved_bytes"])
            committed = used + reserved
            need = max(0, int(estimated_bytes))
            if committed >= self.cap_bytes or (need > 0 and committed + need > self.cap_bytes):
                raise BudgetExceededError(
                    f"Download budget exhausted or reserved: used={used:,}, reserved={reserved:,}, "
                    f"need={need:,}, cap={self.cap_bytes:,}",
                    used_bytes=used,
                    reserved_bytes=reserved,
                    cap_bytes=self.cap_bytes,
                    attempted_bytes=need,
                )

    def reserve(
        self,
        *,
        category: str,
        url: str,
        requested_bytes: int,
        min_bytes: int = 1,
    ) -> BudgetReservation:
        """Durably reserve up to ``requested_bytes`` BEFORE sending an HTTP request.

        If a process crashes before calling ``settle()``, the reserved bytes remain
        conservatively counted against the hard cap.
        """
        if isinstance(requested_bytes, bool) or not isinstance(requested_bytes, int) or requested_bytes <= 0:
            raise ValueError("requested_bytes must be a positive integer")
        if isinstance(min_bytes, bool) or not isinstance(min_bytes, int) or min_bytes < 1:
            raise ValueError("min_bytes must be >= 1")
        with self._file_lock:
            self._state = self._load_or_init_locked()
            used = int(self._state["total_downloaded_bytes"])
            reserved = int(self._state["active_reserved_bytes"])
            available = max(0, self.cap_bytes - used - reserved)
            if available < min_bytes:
                raise BudgetExceededError(
                    f"Cannot reserve budget: used={used:,}, active_reserved={reserved:,}, "
                    f"available={available:,}, need_min={min_bytes:,}, cap={self.cap_bytes:,}",
                    used_bytes=used,
                    reserved_bytes=reserved,
                    cap_bytes=self.cap_bytes,
                    attempted_bytes=requested_bytes,
                )
            granted = min(int(requested_bytes), available)
            res_id = uuid.uuid4().hex
            now_iso = utc_now()
            sanitized = sanitize_url(url)
            event = {
                "event_type": "reserve",
                "reservation_id": res_id,
                "pid": os.getpid(),
                "recorded_at_utc": now_iso,
                "category": str(category),
                "url": sanitized,
                "reserved_bytes": granted,
                "accounting_basis": ACCOUNTING_BASIS,
            }
            self._apply_event_to_state(self._state, event)
            self._persist_locked(event)
            return BudgetReservation(
                reservation_id=res_id,
                category=str(category),
                url=sanitized,
                reserved_bytes=granted,
                pid=os.getpid(),
                created_at_utc=now_iso,
            )

    def settle(
        self,
        reservation: BudgetReservation | str,
        *,
        status: str,
        decoded_bytes: int,
        http_status: int | None = None,
        content_length_header: int | None = None,
        on_disk_bytes: int = 0,
        attempt: int = 1,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Settle a prior reservation after transfer, refunding unused bytes only after fsync."""
        if isinstance(decoded_bytes, bool) or not isinstance(decoded_bytes, int) or decoded_bytes < 0:
            raise ValueError("decoded_bytes must be a non-negative integer")
        res_id = reservation.reservation_id if isinstance(reservation, BudgetReservation) else str(reservation)
        with self._file_lock:
            self._state = self._load_or_init_locked()
            existing = (self._state.get("active_reservations") or {}).get(res_id)
            category = (
                reservation.category if isinstance(reservation, BudgetReservation)
                else str((existing or {}).get("category") or "uncategorized")
            )
            url = (
                reservation.url if isinstance(reservation, BudgetReservation)
                else str((existing or {}).get("url") or "")
            )
            reserved_bytes = (
                reservation.reserved_bytes if isinstance(reservation, BudgetReservation)
                else int((existing or {}).get("reserved_bytes") or 0)
            )
            event: dict[str, Any] = {
                "event_type": "settle",
                "reservation_id": res_id,
                "reserved_bytes": reserved_bytes,
                "recorded_at_utc": utc_now(),
                "category": category,
                "url": sanitize_url(url),
                "status": str(status),
                "http_status": http_status,
                "decoded_bytes": int(decoded_bytes),
                "content_length_header": content_length_header,
                "on_disk_bytes": int(max(0, on_disk_bytes)),
                "cache_hit": False,
                "attempt": int(attempt),
                "accounting_basis": ACCOUNTING_BASIS,
            }
            if note:
                event["note"] = str(note)
            self._apply_event_to_state(self._state, event)
            self._persist_locked(event)
            return dict(event)

    def record_transfer(
        self,
        *,
        category: str,
        url: str,
        status: str,
        decoded_bytes: int,
        http_status: int | None = None,
        content_length_header: int | None = None,
        on_disk_bytes: int = 0,
        cache_hit: bool = False,
        attempt: int = 1,
        note: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(decoded_bytes, bool) or not isinstance(decoded_bytes, int) or decoded_bytes < 0:
            raise ValueError("decoded_bytes must be a non-negative integer")
        if cache_hit and decoded_bytes != 0:
            raise ValueError("Cache hits must record decoded_bytes=0")
        with self._file_lock:
            self._state = self._load_or_init_locked()
            event: dict[str, Any] = {
                "event_type": "transfer",
                "recorded_at_utc": utc_now(),
                "category": str(category),
                "url": sanitize_url(url),
                "status": str(status),
                "http_status": http_status,
                "decoded_bytes": int(decoded_bytes),
                "content_length_header": content_length_header,
                "on_disk_bytes": int(max(0, on_disk_bytes)),
                "cache_hit": bool(cache_hit),
                "attempt": int(attempt),
                "accounting_basis": ACCOUNTING_BASIS,
            }
            if note:
                event["note"] = str(note)
            self._apply_event_to_state(self._state, event)
            self._persist_locked(event)
            return dict(event)

    def summary(self) -> dict[str, Any]:
        with self._file_lock:
            self._state = self._load_or_init_locked()
            used = int(self._state["total_downloaded_bytes"])
            reserved = int(self._state["active_reserved_bytes"])
            committed = used + reserved
            return {
                **json.loads(json.dumps(self._state)),
                "effective_committed_bytes": committed,
                "remaining_bytes": max(0, self.cap_bytes - committed),
                "active_reservation_count": len(self._state.get("active_reservations") or {}),
                "cap_exhausted": committed >= self.cap_bytes,
                "ledger_path": str(self.ledger_path),
                "events_path": str(self.events_path),
            }


class DiskCache:
    """Atomic, integrity-verified content cache under live-v2/cache."""

    def __init__(self, cache_dir: Path | str | None = None):
        self.cache_dir = Path(cache_dir) if cache_dir is not None else (DEFAULT_LIVE_V2_ROOT / "cache")

    @staticmethod
    def make_key(namespace: str, identifier: str) -> str:
        safe_ns = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in namespace)[:32]
        digest = hashlib.sha256(f"{namespace}:{identifier}".encode("utf-8")).hexdigest()
        return f"{safe_ns}_{digest[:32]}"

    def _paths(self, key: str) -> tuple[Path, Path]:
        safe_key = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in key)
        if not safe_key:
            raise ValueError("Invalid cache key")
        return self.cache_dir / f"{safe_key}.bin", self.cache_dir / f"{safe_key}.meta.json"

    def get(self, key: str, *, max_age_seconds: float | None = None, now: float | None = None) -> CachedEntry | None:
        data_path, meta_path = self._paths(key)
        if not (data_path.exists() and meta_path.exists()):
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            payload = data_path.read_bytes()
        except (OSError, ValueError):
            return None
        if not isinstance(meta, dict):
            return None
        expected_sha = meta.get("sha256")
        expected_size = meta.get("decoded_bytes")
        if expected_sha != hashlib.sha256(payload).hexdigest() or expected_size != len(payload):
            return None
        if max_age_seconds is not None:
            saved_ts = meta.get("saved_at_unix")
            current = time.time() if now is None else float(now)
            if not isinstance(saved_ts, (int, float)) or (current - float(saved_ts)) > float(max_age_seconds):
                return None
        on_disk = data_path.stat().st_size + meta_path.stat().st_size
        return CachedEntry(
            key=key,
            payload=payload,
            meta=meta,
            data_path=data_path,
            meta_path=meta_path,
            on_disk_bytes=on_disk,
        )

    def put(self, key: str, payload: bytes, meta: Mapping[str, Any]) -> CachedEntry:
        data_path, meta_path = self._paths(key)
        full_meta = {
            **dict(meta),
            "key": key,
            "decoded_bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "saved_at_utc": utc_now(),
            "saved_at_unix": time.time(),
        }
        atomic_write_bytes(data_path, payload)
        atomic_write_json(meta_path, full_meta)
        on_disk = data_path.stat().st_size + meta_path.stat().st_size
        return CachedEntry(
            key=key,
            payload=payload,
            meta=full_meta,
            data_path=data_path,
            meta_path=meta_path,
            on_disk_bytes=on_disk,
        )

    def total_on_disk_bytes(self) -> int:
        if not self.cache_dir.exists():
            return 0
        total = 0
        for path in self.cache_dir.rglob("*"):
            if path.is_file():
                try:
                    total += path.stat().st_size
                except OSError:
                    continue
        return total


def iter_sse_events(
    lines: Iterator[bytes | str],
    *,
    stop_event: threading.Event | None = None,
) -> Iterator[tuple[str, str]]:
    """Parse an SSE line stream into (event_name, data_text) tuples."""
    event = "message"
    data: list[str] = []
    for raw in lines:
        if stop_event and stop_event.is_set():
            return
        line = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
        line = line.rstrip("\r\n")
        if not line:
            if data:
                yield event, "\n".join(data)
            event = "message"
            data = []
        elif line.startswith(":"):
            continue
        elif line.startswith("event:"):
            event = line[6:].strip() or "message"
        elif line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
    if data and not (stop_event and stop_event.is_set()):
        yield event, "\n".join(data)


class _IncrementalSseParser:
    """Byte-incremental SSE parser preserving exact byte accounting and split CRLF/UTF-8 safety."""

    def __init__(self) -> None:
        self._pending = bytearray()
        self._saw_cr = False
        self._first_line = True
        self._event = "message"
        self._data: list[str] = []

    def _process_line(self, raw_line: bytes) -> tuple[str, str] | None:
        line = raw_line.decode("utf-8", errors="replace")
        if self._first_line:
            self._first_line = False
            if line.startswith("\ufeff"):
                line = line[1:]
        if not line:
            if self._data:
                ev = (self._event, "\n".join(self._data))
                self._event = "message"
                self._data = []
                return ev
            self._event = "message"
            self._data = []
            return None
        if line.startswith(":"):
            return None
        if line.startswith("event:"):
            self._event = line[6:].strip() or "message"
        elif line.startswith("data:"):
            self._data.append(line[5:].removeprefix(" "))
        return None

    def feed(self, chunk: bytes) -> list[tuple[str, str]]:
        emitted: list[tuple[str, str]] = []
        if not chunk:
            return emitted
        pos = 0
        n = len(chunk)
        if self._saw_cr:
            self._saw_cr = False
            if chunk[0:1] == b"\n":
                pos = 1
        while pos < n:
            idx_n = chunk.find(b"\n", pos)
            idx_r = chunk.find(b"\r", pos)
            if idx_n == -1 and idx_r == -1:
                self._pending.extend(chunk[pos:])
                break
            if idx_n == -1:
                idx = idx_r
            elif idx_r == -1:
                idx = idx_n
            else:
                idx = min(idx_n, idx_r)
            self._pending.extend(chunk[pos:idx])
            ev = self._process_line(bytes(self._pending))
            self._pending.clear()
            if ev is not None:
                emitted.append(ev)
            if chunk[idx : idx + 1] == b"\r":
                if idx + 1 < n:
                    pos = idx + 2 if chunk[idx + 1 : idx + 2] == b"\n" else idx + 1
                else:
                    self._saw_cr = True
                    pos = idx + 1
            else:
                pos = idx + 1
        return emitted

    def flush_eof(self) -> list[tuple[str, str]]:
        emitted: list[tuple[str, str]] = []
        self._saw_cr = False
        if self._pending:
            ev = self._process_line(bytes(self._pending))
            self._pending.clear()
            if ev is not None:
                emitted.append(ev)
        if self._data:
            emitted.append((self._event, "\n".join(self._data)))
            self._event = "message"
            self._data = []
        return emitted


def _header_get(headers: Mapping[str, Any], name: str) -> str | None:
    """Case-insensitive header lookup for plain dict or CaseInsensitiveDict mappings."""
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return str(value)
    return None


def _translate_urllib3_error(error: Exception) -> Exception:
    """Translate urllib3 streaming exceptions into requests.RequestException subclasses."""
    if _urllib3_exceptions is None:
        return error
    if isinstance(error, _urllib3_exceptions.ReadTimeoutError):
        return requests.ReadTimeout(error)
    if isinstance(error, _urllib3_exceptions.ConnectTimeoutError):
        return requests.ConnectTimeout(error)
    if isinstance(error, _urllib3_exceptions.ProtocolError):
        return requests.exceptions.ChunkedEncodingError(error)
    if isinstance(error, _urllib3_exceptions.DecodeError):
        return requests.exceptions.ContentDecodingError(error)
    if isinstance(error, _urllib3_exceptions.SSLError):
        return requests.exceptions.SSLError(error)
    if isinstance(error, _urllib3_exceptions.HTTPError):
        return requests.RequestException(error)
    return error


class _ResponseStreamReader:
    """Bounded reader preferring raw.read1(remaining, decode_content=True) over static iter_content."""

    def __init__(self, response: Any, *, fallback_chunk_cap: int = DEFAULT_CHUNK_SIZE):
        self.response = response
        self.eof_observed = False
        self._fallback_chunk_cap = max(1, int(fallback_chunk_cap))
        self._raw = getattr(response, "raw", None)
        self._read_fn: Callable[..., bytes] | None = None
        self._accepts_decode_content = False
        self._iter: Iterator[bytes] | None = None

        if self._raw is not None:
            candidate = getattr(self._raw, "read1", None)
            if not callable(candidate):
                candidate = getattr(self._raw, "read", None)
            if callable(candidate):
                self._read_fn = candidate
                try:
                    sig = inspect.signature(candidate)
                    self._accepts_decode_content = "decode_content" in sig.parameters
                except (TypeError, ValueError):
                    self._accepts_decode_content = False

    def read_next(self, max_bytes: int) -> bytes:
        limit = int(max_bytes)
        if limit <= 0:
            return b""
        if self._read_fn is not None:
            try:
                if self._accepts_decode_content:
                    chunk = self._read_fn(limit, decode_content=True)
                else:
                    chunk = self._read_fn(limit)
            except Exception as error:
                translated = _translate_urllib3_error(error)
                if translated is not error:
                    raise translated from error
                raise
            if not chunk:
                self.eof_observed = True
                return b""
            return bytes(chunk)

        if self._iter is None:
            chunk_sz = max(1, min(self._fallback_chunk_cap, limit))
            self._iter = iter(self.response.iter_content(chunk_size=chunk_sz))
        while True:
            try:
                chunk = next(self._iter)
            except StopIteration:
                self.eof_observed = True
                return b""
            if chunk:
                return bytes(chunk)

    def eof_confirmed(
        self,
        resp_headers: Mapping[str, str],
        content_length: int | None,
        bytes_read: int,
    ) -> bool:
        if self.eof_observed:
            return True
        content_encoding = (_header_get(resp_headers, "Content-Encoding") or "").strip().lower()
        is_compressed = bool(content_encoding and content_encoding != "identity")
        transfer_encoding = (_header_get(resp_headers, "Transfer-Encoding") or "").lower()
        is_chunked = ("chunked" in transfer_encoding) or bool(getattr(self._raw, "chunked", False))
        if is_compressed or is_chunked or content_length is None or bytes_read != content_length:
            return False
        if self._raw is not None:
            length_remaining = getattr(self._raw, "length_remaining", None)
            if length_remaining is not None and int(length_remaining) != 0:
                return False
            decoded_buf = getattr(self._raw, "_decoded_buffer", None)
            if decoded_buf is not None and len(decoded_buf) > 0:
                return False
            decoder = getattr(self._raw, "_decoder", None)
            if decoder is not None and getattr(decoder, "has_unconsumed_tail", False):
                return False
        return True


class BoundedHttpClient:
    """Budgeted, pre-reserved, cached, concurrency-bounded HTTP client with true Retry-After handling."""

    def __init__(
        self,
        *,
        live_v2_root: Path | str | None = None,
        ledger: BudgetLedger | None = None,
        cache: DiskCache | None = None,
        session: requests.Session | None = None,
        api_key: str | None = None,
        max_concurrent: int = 1,
        default_timeout: tuple[float, float] = DEFAULT_TIMEOUT,
        default_max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES,
        max_retries: int = 3,
        max_retry_sleep_seconds: float = DEFAULT_MAX_RETRY_SLEEP_SECONDS,
        max_single_sleep_seconds: float = 30.0,
        max_identical_requests: int = 8,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.time,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ):
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        self.root = Path(live_v2_root) if live_v2_root is not None else DEFAULT_LIVE_V2_ROOT
        self.ledger = ledger or BudgetLedger(self.root / "budget")
        self.cache = cache or DiskCache(self.root / "cache")
        self.session = session or requests.Session()
        self._api_key = api_key if api_key is not None else os.environ.get("DEADLOCK_API_KEY", "")
        self.default_timeout = default_timeout
        self.default_max_response_bytes = int(default_max_response_bytes)
        self.max_retries = max(1, int(max_retries))
        self.max_retry_sleep_seconds = max(0.0, float(max_retry_sleep_seconds))
        self.max_single_sleep_seconds = max(0.1, float(max_single_sleep_seconds))
        self.max_identical_requests = max(1, int(max_identical_requests))
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._monotonic = monotonic_fn
        self._semaphore = threading.Semaphore(int(max_concurrent))
        self._guard_lock = threading.Lock()
        self._request_counts: dict[str, int] = {}
        self.cooldown_path = self.ledger.ledger_dir / "cooldowns.json"
        self._cooldown_lock = CrossProcessFileLock(self.ledger.ledger_dir / "cooldowns.lock")

    @property
    def has_api_key(self) -> bool:
        return bool(self._api_key)

    def _sleep_full_delay(self, total_seconds: float) -> None:
        """Sleep the entire requested delay in bounded chunks (never waking early to retry)."""
        remaining = max(0.0, float(total_seconds))
        while remaining > 0.0:
            step = min(remaining, self.max_single_sleep_seconds)
            self._sleep(step)
            remaining = round(remaining - step, 6)

    def _build_headers(self, extra_headers: Mapping[str, str] | None = None, *, include_api_key: bool = True) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "ICT336-Deadlock-Live-V2/1.0",
        }
        if include_api_key and self._api_key:
            headers["X-API-KEY"] = self._api_key
        if extra_headers:
            for key, value in extra_headers.items():
                headers[str(key)] = str(value)
        return headers

    @staticmethod
    def _parse_content_length(headers: Mapping[str, Any]) -> int | None:
        raw = _header_get(headers, "Content-Length")
        if raw is None:
            return None
        try:
            parsed = int(str(raw).strip())
            return parsed if parsed >= 0 else None
        except ValueError:
            return None

    def _load_cooldowns_locked(self) -> dict[str, Any]:
        if not self.cooldown_path.exists():
            return {}
        try:
            data = json.loads(self.cooldown_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def active_cooldown(self, scope: str) -> dict[str, Any] | None:
        with self._cooldown_lock:
            data = self._load_cooldowns_locked()
            entry = data.get(scope)
            if not isinstance(entry, dict):
                return None
            if bool(entry.get("keyed", False)) != self.has_api_key:
                return None
            retry_at = entry.get("retry_at")
            if isinstance(retry_at, (int, float)) and float(retry_at) > self._clock():
                return entry
            return None

    def _save_cooldown(self, scope: str, retry_at: float, reason: str) -> None:
        with self._cooldown_lock:
            data = self._load_cooldowns_locked()
            data[scope] = {
                "retry_at": float(retry_at),
                "retry_at_utc": datetime.fromtimestamp(float(retry_at), UTC).isoformat(),
                "keyed": self.has_api_key,
                "reason": str(reason),
            }
            atomic_write_json(self.cooldown_path, data)

    def _check_repeat_guard(self, fingerprint: str) -> None:
        with self._guard_lock:
            count = self._request_counts.get(fingerprint, 0) + 1
            if count > self.max_identical_requests:
                raise HttpClientError(
                    f"Aborted repeated identical request after {self.max_identical_requests} executions",
                    status=None,
                )
            self._request_counts[fingerprint] = count

    def _read_error_body_with_count(self, response: Any, max_bytes: int) -> tuple[bytes, str, int]:
        cap = min(DEFAULT_ERROR_BODY_LIMIT, max(0, int(max_bytes)))
        if cap == 0:
            return b"", "", 0
        reader = _ResponseStreamReader(response, fallback_chunk_cap=min(DEFAULT_CHUNK_SIZE, cap))
        preview_chunks: list[bytes] = []
        preview_len = 0
        consumed = 0
        try:
            while consumed < cap:
                chunk = reader.read_next(min(DEFAULT_CHUNK_SIZE, cap - consumed))
                if not chunk:
                    break
                consumed += len(chunk)
                if preview_len < cap:
                    take = chunk[: cap - preview_len]
                    preview_chunks.append(take)
                    preview_len += len(take)
        except Exception:
            pass
        raw = b"".join(preview_chunks)
        preview = raw.decode("utf-8", errors="replace")[:500]
        return raw, preview, consumed

    def _read_bounded_error_body(self, response: Any, max_bytes: int) -> tuple[bytes, str]:
        raw, preview, _ = self._read_error_body_with_count(response, max_bytes)
        return raw, preview

    @staticmethod
    def _extract_error_wait(body_bytes: bytes) -> tuple[float | None, str | None]:
        if not body_bytes:
            return None, None
        try:
            parsed = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None, None
        if not isinstance(parsed, dict):
            return None, None
        wait = parsed.get("next_request_in")
        error = parsed.get("error")
        message = parsed.get("message")
        if isinstance(error, dict):
            wait = error.get("next_request_in", wait)
            message = error.get("message", message)
        elif isinstance(error, str):
            message = error
        wait_float = float(wait) if isinstance(wait, (int, float)) and not isinstance(wait, bool) else None
        return wait_float, str(message) if message else None

    def request_bytes(
        self,
        method: str,
        url: str,
        *,
        category: str,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        include_api_key: bool = True,
        cache_key: str | None = None,
        cache_ttl: float | None = None,
        max_response_bytes: int | None = None,
        timeout: tuple[float, float] | float | None = None,
        retries: int | None = None,
        cooldown_scope: str | None = None,
        allow_status_codes: Sequence[int] = (200,),
        bypass_repeat_guard: bool = False,
    ) -> FetchResult:
        """Execute a pre-reserved, budgeted, bounded, optionally cached HTTP request."""
        sanitized = sanitize_url(url)
        if cache_key:
            cached = self.cache.get(cache_key, max_age_seconds=cache_ttl, now=self._clock())
            if cached is not None:
                self.ledger.record_transfer(
                    category=category,
                    url=sanitized,
                    status="cache_hit",
                    decoded_bytes=0,
                    http_status=int(cached.meta.get("status_code", 200)),
                    on_disk_bytes=0,
                    cache_hit=True,
                    attempt=0,
                )
                return FetchResult(
                    url=sanitized,
                    status_code=int(cached.meta.get("status_code", 200)),
                    payload=cached.payload,
                    headers=dict(cached.meta.get("headers") or {}),
                    from_cache=True,
                    bytes_charged=0,
                    content_length_header=cached.meta.get("content_length_header"),
                    on_disk_bytes=cached.on_disk_bytes,
                    attempts=0,
                    cache_key=cache_key,
                )

        if cooldown_scope:
            active = self.active_cooldown(cooldown_scope)
            if active is not None:
                raise RateLimitError(
                    f"Cooldown active for {cooldown_scope} until {active.get('retry_at_utc')}",
                    status=429,
                    retry_at=float(active["retry_at"]),
                )

        if not bypass_repeat_guard:
            fp_raw = json.dumps(
                {
                    "method": method.upper(),
                    "url": sanitized,
                    "params": dict(params) if params else None,
                    "json": json_body,
                },
                sort_keys=True,
                default=str,
            )
            self._check_repeat_guard(hashlib.sha256(fp_raw.encode("utf-8")).hexdigest())

        effective_max_bytes = int(
            self.default_max_response_bytes if max_response_bytes is None else max_response_bytes
        )
        if effective_max_bytes <= 0:
            raise ValueError("max_response_bytes must be positive")
        max_attempts = max(1, int(self.max_retries if retries is None else retries))
        effective_timeout = self.default_timeout if timeout is None else timeout
        req_headers = self._build_headers(headers, include_api_key=include_api_key)
        allowed = set(allow_status_codes)

        self.ledger.assert_can_spend(1)
        last_error: Exception | None = None

        with self._semaphore:
            for attempt in range(1, max_attempts + 1):
                reservation = self.ledger.reserve(
                    category=category,
                    url=sanitized,
                    requested_bytes=effective_max_bytes,
                    min_bytes=1,
                )
                settled = False
                response = None
                bytes_read = 0
                try:
                    response = self.session.request(
                        method=method.upper(),
                        url=url,
                        params=params,
                        json=json_body,
                        headers=req_headers,
                        stream=True,
                        timeout=effective_timeout,
                    )
                    status_code = int(response.status_code)
                    resp_headers = {str(k): str(v) for k, v in (response.headers or {}).items()}
                    content_length = self._parse_content_length(resp_headers)

                    if status_code not in allowed:
                        err_bytes, preview, err_consumed = self._read_error_body_with_count(
                            response, reservation.reserved_bytes
                        )
                        bytes_read = err_consumed
                        response.close()
                        response = None
                        self.ledger.settle(
                            reservation,
                            status="http_error",
                            decoded_bytes=err_consumed,
                            http_status=status_code,
                            content_length_header=content_length,
                            attempt=attempt,
                            note=f"HTTP {status_code}",
                        )
                        settled = True
                        body_wait, err_msg = self._extract_error_wait(err_bytes)
                        retry_delay = parse_retry_after(
                            _header_get(resp_headers, "Retry-After"),
                            body_wait,
                            now=self._clock(),
                            default_seconds=float(3 * attempt),
                        )
                        retry_at = (self._clock() + retry_delay) if status_code == 429 else None
                        if status_code == 429 and cooldown_scope and retry_at is not None:
                            self._save_cooldown(cooldown_scope, retry_at, "HTTP 429 from provider")

                        detail = err_msg or f"HTTP {status_code} from {sanitized}"
                        if status_code == 429 and retry_delay > self.max_retry_sleep_seconds:
                            # Never clamp long Retry-After and retry early; fail fast with true deadline.
                            raise RateLimitError(
                                f"{detail} (Retry-After {retry_delay:.1f}s exceeds sleep ceiling {self.max_retry_sleep_seconds:.1f}s)",
                                status=429,
                                retry_at=retry_at,
                                bytes_charged=err_consumed,
                                body_preview=preview,
                            )
                        if status_code in RETRYABLE_STATUS_CODES and attempt < max_attempts:
                            self._sleep_full_delay(retry_delay)
                            continue
                        if status_code == 429:
                            raise RateLimitError(
                                detail,
                                status=429,
                                retry_at=retry_at,
                                bytes_charged=err_consumed,
                                body_preview=preview,
                            )
                        raise HttpClientError(
                            detail,
                            status=status_code,
                            retry_at=retry_at,
                            bytes_charged=err_consumed,
                            body_preview=preview,
                        )

                    # Header-level pre-read guards.
                    if content_length is not None and content_length > effective_max_bytes:
                        response.close()
                        response = None
                        self.ledger.settle(
                            reservation,
                            status="blocked_oversized_response",
                            decoded_bytes=0,
                            http_status=status_code,
                            content_length_header=content_length,
                            attempt=attempt,
                            note=f"Content-Length {content_length} > max {effective_max_bytes}",
                        )
                        settled = True
                        raise ResponseTooLargeError(
                            f"Response Content-Length ({content_length:,} bytes) exceeds limit ({effective_max_bytes:,})",
                            bytes_read=0,
                            max_response_bytes=effective_max_bytes,
                        )

                    if content_length is not None and content_length > reservation.reserved_bytes:
                        response.close()
                        response = None
                        self.ledger.settle(
                            reservation,
                            status="blocked_budget_cap",
                            decoded_bytes=0,
                            http_status=status_code,
                            content_length_header=content_length,
                            attempt=attempt,
                            note=f"Content-Length {content_length} > reserved {reservation.reserved_bytes}",
                        )
                        settled = True
                        raise BudgetExceededError(
                            f"Response Content-Length ({content_length:,} bytes) exceeds reserved budget ({reservation.reserved_bytes:,})",
                            used_bytes=self.ledger.total_downloaded_bytes,
                            reserved_bytes=self.ledger.active_reserved_bytes,
                            cap_bytes=self.ledger.cap_bytes,
                            attempted_bytes=content_length,
                        )

                    stream_limit = min(effective_max_bytes, reservation.reserved_bytes)
                    reader = _ResponseStreamReader(response, fallback_chunk_cap=min(DEFAULT_CHUNK_SIZE, stream_limit))
                    chunks: list[bytes] = []
                    while bytes_read < stream_limit:
                        remaining = stream_limit - bytes_read
                        chunk = reader.read_next(min(DEFAULT_CHUNK_SIZE, remaining))
                        if not chunk:
                            break
                        bytes_read += len(chunk)
                        if bytes_read > effective_max_bytes:
                            response.close()
                            response = None
                            self.ledger.settle(
                                reservation,
                                status="aborted_oversized_response",
                                decoded_bytes=bytes_read,
                                http_status=status_code,
                                content_length_header=content_length,
                                attempt=attempt,
                                note=f"Aborted mid-stream > max_response_bytes ({effective_max_bytes})",
                            )
                            settled = True
                            raise ResponseTooLargeError(
                                f"Aborted oversized response after {bytes_read:,} bytes (limit {effective_max_bytes:,})",
                                bytes_read=bytes_read,
                                max_response_bytes=effective_max_bytes,
                            )
                        if bytes_read > reservation.reserved_bytes:
                            response.close()
                            response = None
                            self.ledger.settle(
                                reservation,
                                status="aborted_budget_cap",
                                decoded_bytes=bytes_read,
                                http_status=status_code,
                                content_length_header=content_length,
                                attempt=attempt,
                                note="Aborted mid-stream at reserved budget ceiling",
                            )
                            settled = True
                            raise BudgetExceededError(
                                f"Aborted download mid-stream: {bytes_read:,} bytes exceeded reserved ceiling ({reservation.reserved_bytes:,})",
                                used_bytes=self.ledger.total_downloaded_bytes,
                                reserved_bytes=self.ledger.active_reserved_bytes,
                                cap_bytes=self.ledger.cap_bytes,
                                attempted_bytes=bytes_read,
                            )
                        chunks.append(chunk)

                    if not reader.eof_confirmed(resp_headers, content_length, bytes_read):
                        response.close()
                        response = None
                        if effective_max_bytes <= reservation.reserved_bytes:
                            self.ledger.settle(
                                reservation,
                                status="aborted_oversized_response",
                                decoded_bytes=bytes_read,
                                http_status=status_code,
                                content_length_header=content_length,
                                attempt=attempt,
                                note=f"Stopped at max_response_bytes ({effective_max_bytes}) without confirmed EOF",
                            )
                            settled = True
                            raise ResponseTooLargeError(
                                f"Response reached limit ({effective_max_bytes:,} bytes) without EOF confirmation",
                                bytes_read=bytes_read,
                                max_response_bytes=effective_max_bytes,
                            )
                        self.ledger.settle(
                            reservation,
                            status="aborted_budget_cap",
                            decoded_bytes=bytes_read,
                            http_status=status_code,
                            content_length_header=content_length,
                            attempt=attempt,
                            note=f"Stopped at reserved budget ceiling ({reservation.reserved_bytes}) without confirmed EOF",
                        )
                        settled = True
                        raise BudgetExceededError(
                            f"Response reached reserved budget ceiling ({reservation.reserved_bytes:,} bytes) without EOF confirmation",
                            used_bytes=self.ledger.total_downloaded_bytes,
                            reserved_bytes=self.ledger.active_reserved_bytes,
                            cap_bytes=self.ledger.cap_bytes,
                            attempted_bytes=bytes_read,
                        )

                    response.close()
                    response = None
                    payload = b"".join(chunks)
                    on_disk_bytes = 0
                    if cache_key and status_code == 200:
                        safe_headers = {
                            k: v for k, v in resp_headers.items()
                            if k.lower() in ("content-type", "content-encoding", "etag", "last-modified", "date")
                        }
                        entry = self.cache.put(
                            cache_key,
                            payload,
                            {
                                "url": sanitized,
                                "status_code": status_code,
                                "content_length_header": content_length,
                                "headers": safe_headers,
                            },
                        )
                        on_disk_bytes = entry.on_disk_bytes

                    self.ledger.settle(
                        reservation,
                        status="ok",
                        decoded_bytes=len(payload),
                        http_status=status_code,
                        content_length_header=content_length,
                        on_disk_bytes=on_disk_bytes,
                        attempt=attempt,
                    )
                    settled = True
                    return FetchResult(
                        url=sanitized,
                        status_code=status_code,
                        payload=payload,
                        headers=resp_headers,
                        from_cache=False,
                        bytes_charged=len(payload),
                        content_length_header=content_length,
                        on_disk_bytes=on_disk_bytes,
                        attempts=attempt,
                        cache_key=cache_key,
                    )

                except (BudgetExceededError, ResponseTooLargeError, RateLimitError):
                    if response is not None:
                        response.close()
                    if not settled:
                        self.ledger.settle(
                            reservation,
                            status="aborted_budget_cap",
                            decoded_bytes=bytes_read,
                            attempt=attempt,
                        )
                    raise
                except (requests.RequestException, OSError, TimeoutError) as error:
                    if response is not None:
                        response.close()
                    if not settled:
                        self.ledger.settle(
                            reservation,
                            status="partial_stream_error" if bytes_read > 0 else "transport_error",
                            decoded_bytes=bytes_read,
                            attempt=attempt,
                            note=type(error).__name__,
                        )
                        settled = True
                    last_error = error
                    if attempt < max_attempts:
                        self._sleep_full_delay(float(2 * attempt))
                        continue
                    raise HttpClientError(
                        f"Transport error talking to {sanitized}: {type(error).__name__}: {error}",
                        status=None,
                        bytes_charged=bytes_read,
                    ) from error

        raise HttpClientError(f"Request failed after {max_attempts} attempts: {last_error}")

    def stream_sse(
        self,
        url: str,
        *,
        category: str,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        include_api_key: bool = True,
        max_bytes: int = 2_000_000,
        max_seconds: float = 20.0,
        max_events: int = 200,
        timeout: tuple[float, float] = (12.0, 25.0),
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Consume a strictly bounded, pre-reserved SSE stream and settle exact bytes in the ledger."""
        if max_bytes <= 0 or max_seconds <= 0 or max_events <= 0:
            raise ValueError("max_bytes, max_seconds, and max_events must be positive")
        sanitized = sanitize_url(url)
        req_headers = self._build_headers(
            {"Accept": "text/event-stream", **(dict(headers) if headers else {})},
            include_api_key=include_api_key,
        )

        started = self._monotonic()
        deadline = started + float(max_seconds)
        bytes_read = 0
        events: list[dict[str, Any]] = []
        stop_reason = "eof"
        http_status: int | None = None
        response = None
        ledger_status = "stream_complete"

        with self._semaphore:
            reservation = self.ledger.reserve(
                category=category,
                url=sanitized,
                requested_bytes=int(max_bytes),
                min_bytes=1,
            )
            hard_stream_limit = min(int(max_bytes), reservation.reserved_bytes)
            settled = False
            try:
                response = self.session.request(
                    method="GET",
                    url=url,
                    params=params,
                    headers=req_headers,
                    stream=True,
                    timeout=timeout,
                )
                http_status = int(response.status_code)
                if http_status >= 400:
                    err_bytes, preview, err_consumed = self._read_error_body_with_count(
                        response, reservation.reserved_bytes
                    )
                    bytes_read = err_consumed
                    ledger_status = "http_error"
                    resp_headers = {str(k): str(v) for k, v in (response.headers or {}).items()}
                    body_wait, err_msg = self._extract_error_wait(err_bytes)
                    retry_at = None
                    if http_status == 429:
                        delay = parse_retry_after(
                            _header_get(resp_headers, "Retry-After"),
                            body_wait,
                            now=self._clock(),
                        )
                        retry_at = self._clock() + delay
                    detail = err_msg or f"SSE endpoint returned HTTP {http_status}"
                    if http_status == 429:
                        raise RateLimitError(detail, status=429, retry_at=retry_at, bytes_charged=bytes_read, body_preview=preview)
                    raise HttpClientError(detail, status=http_status, bytes_charged=bytes_read, body_preview=preview)

                reader = _ResponseStreamReader(response, fallback_chunk_cap=DEFAULT_SSE_CHUNK_SIZE)
                parser = _IncrementalSseParser()

                def _consume_events(emitted: list[tuple[str, str]]) -> bool:
                    nonlocal stop_reason
                    for event_name, data_text in emitted:
                        events.append({"event": event_name, "data": data_text})
                        if event_name in ("end", "error"):
                            stop_reason = f"sse_{event_name}"
                            return True
                        if len(events) >= int(max_events):
                            stop_reason = "max_events_reached"
                            return True
                        if self._monotonic() >= deadline:
                            stop_reason = "max_seconds_reached"
                            return True
                    return False

                while True:
                    if stop_event and stop_event.is_set():
                        stop_reason = "stop_requested"
                        break
                    if self._monotonic() >= deadline:
                        stop_reason = "max_seconds_reached"
                        break
                    if bytes_read >= hard_stream_limit:
                        if bytes_read > reservation.reserved_bytes or hard_stream_limit < int(max_bytes):
                            stop_reason = "budget_cap_reached"
                            ledger_status = "aborted_budget_cap"
                        else:
                            stop_reason = "max_bytes_reached"
                        break

                    to_read = min(DEFAULT_SSE_CHUNK_SIZE, hard_stream_limit - bytes_read)
                    chunk = reader.read_next(to_read)
                    if not chunk:
                        stop_reason = "eof"
                        if not (stop_event and stop_event.is_set()):
                            _consume_events(parser.flush_eof())
                        break

                    bytes_read += len(chunk)
                    if bytes_read > reservation.reserved_bytes:
                        stop_reason = "budget_cap_reached"
                        ledger_status = "aborted_budget_cap"
                        break
                    if stop_event and stop_event.is_set():
                        stop_reason = "stop_requested"
                        break
                    if self._monotonic() >= deadline:
                        stop_reason = "max_seconds_reached"
                        break
                    if _consume_events(parser.feed(chunk)):
                        break
                    if bytes_read >= hard_stream_limit:
                        if hard_stream_limit < int(max_bytes):
                            stop_reason = "budget_cap_reached"
                            ledger_status = "aborted_budget_cap"
                        else:
                            stop_reason = "max_bytes_reached"
                        break

                if stop_reason == "budget_cap_reached":
                    if response is not None:
                        response.close()
                        response = None
                    self.ledger.settle(
                        reservation,
                        status=ledger_status,
                        decoded_bytes=bytes_read,
                        http_status=http_status,
                        attempt=1,
                        note=stop_reason,
                    )
                    settled = True
                    raise BudgetExceededError(
                        f"SSE stream aborted at reserved budget ceiling after {bytes_read:,} bytes",
                        used_bytes=self.ledger.total_downloaded_bytes,
                        reserved_bytes=self.ledger.active_reserved_bytes,
                        cap_bytes=self.ledger.cap_bytes,
                        attempted_bytes=bytes_read,
                    )
            except (BudgetExceededError, RateLimitError, HttpClientError):
                raise
            except (requests.RequestException, OSError, TimeoutError) as error:
                ledger_status = "partial_stream_error" if bytes_read > 0 else "transport_error"
                stop_reason = f"transport_error:{type(error).__name__}"
                raise HttpClientError(
                    f"SSE stream error after {bytes_read:,} bytes: {error}",
                    status=http_status,
                    bytes_charged=bytes_read,
                ) from error
            finally:
                if response is not None:
                    response.close()
                if not settled:
                    self.ledger.settle(
                        reservation,
                        status=ledger_status,
                        decoded_bytes=bytes_read,
                        http_status=http_status,
                        attempt=1,
                        note=stop_reason,
                    )

        return {
            "url": sanitized,
            "http_status": http_status,
            "events": events,
            "event_count": len(events),
            "bytes_read": bytes_read,
            "stop_reason": stop_reason,
            "elapsed_seconds": round(max(0.0, self._monotonic() - started), 3),
        }
