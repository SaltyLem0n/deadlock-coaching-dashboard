# Live v2 Budget Review & Bounded-Read Patch Receipt

## Scope & Ownership
- **Edited**: `deadlock_live/v2/budget.py`
- **Created**: `tests/test_v2_budget_process.py`, `live-v2/BUDGET_REVIEW.md`
- **Preserved untouched**: `live-v2/budget/ledger.json` (`154,435,589` downloaded bytes across `404` events currently recorded on disk from active pilot/audit work, up from `44,063,226` across `98` events at initial review start; zero ledger reset or synthetic entries), `tests/test_v2_data.py`, and all other `deadlock_live/v2/*` modules.

## Defects Found & Fixed in `deadlock_live/v2/budget.py`

1. **Pre-cap overshoot in `request_bytes()`**:
   - *Before*: `response.iter_content(chunk_size=chunk_size)` used a static `chunk_size`, incremented `bytes_read` after reading a full chunk, and raised `BudgetExceededError` / `ResponseTooLargeError` only *after* consuming an overflow chunk near the remaining cap.
   - *After*: Replaced with `_ResponseStreamReader.read_next(min(DEFAULT_CHUNK_SIZE, remaining))` preferring `response.raw.read1(limit, decode_content=True)` (with fallback to `raw.read` or `iter_content` for test doubles lacking `.raw`). Each read dynamically requests at most `stream_limit - bytes_read` bytes and stops at `bytes_read == stream_limit` without probing an extra byte or EOF.
   - *Unknown-length fail-closed*: `_ResponseStreamReader.eof_confirmed()` returns `True` only when EOF (`b""`) was observed or when an uncompressed, non-chunked response has an exact `Content-Length == bytes_read` (with `raw.length_remaining == 0`, empty `_decoded_buffer`, and no decoder `has_unconsumed_tail`). Unknown-length (chunked / close-delimited) or compressed responses stopping at `stream_limit` without observed EOF fail closed (`ResponseTooLargeError` / `BudgetExceededError`), settle exact consumed bytes, and are never cached as complete.

2. **Silent discard in `_read_bounded_error_body()`**:
   - *Before*: Sliced any oversized chunk to `remaining` (`chunk[:remaining]`) and dropped the remainder from `len(err_bytes)` charged to the ledger.
   - *After*: Added `_read_error_body_with_count()` using `_ResponseStreamReader` with dynamic `cap - consumed` reads (`cap = min(DEFAULT_ERROR_BODY_LIMIT, max_bytes)`). On real `urllib3` responses, reads stop at `cap`; if a mock/fallback yields extra bytes, `consumed` counts all consumed bytes while `raw` preview stays capped at `cap`. Both `request_bytes()` and `stream_sse()` settle `err_consumed` (no failure zeros when bytes were consumed).

3. **Unaccounted batch bytes & overshoot in `stream_sse()`**:
   - *Before*: `response.iter_lines(chunk_size=None)` could buffer an entire HTTP batch while `stream_sse()` only counted `len(line_bytes) + 1` for yielded lines until `max_events`/`stop_event`/`deadline`, silently losing unparsed trailing bytes and `\r`/newline framing overhead.
   - *After*: Replaced with `_ResponseStreamReader` + `_IncrementalSseParser`, reading up to `min(DEFAULT_SSE_CHUNK_SIZE, hard_stream_limit - bytes_read)` bytes per step, accounting `bytes_read += len(chunk)` immediately upon receipt before parsing, handling split `\r\n` and multi-byte UTF-8/BOM across chunk boundaries, returning promptly on `max_events` / `sse_end` / `sse_error` / `stop_event` / `deadline` / `hard_stream_limit`, and settling before raising `BudgetExceededError` when the global budget cap is tighter than `max_bytes`.

4. **OS lock, atomic replace, Retry-After, and journal crash recovery**:
   - `CrossProcessFileLock`: Shares a canonicalized per-path `_PathLockState` (`RLock`, `depth`, `fd`) across instances in the same process and uses unbuffered `os.open` + `msvcrt.locking` (Windows) / `fcntl.flock` (POSIX) so multi-thread + multi-process locking cannot close or unlock another thread's descriptor.
   - `OwnerLease`: Uses `os.open` + OS byte-range/`flock` lock + per-path `threading.Lock` and writes `owner-lease.json` under the lock.
   - `atomic_write_bytes`: Retries transient Windows `PermissionError` on `os.replace`.
   - `parse_retry_after`: Rejects non-finite (`NaN`/`inf`) values via `math.isfinite` while preserving full `now + delay` deadlines without clamping.
   - `BudgetLedger._persist_locked` & `_load_or_init_locked`: Ensures a trailing `\n` before appending to `ledger-events.jsonl`, fsyncs each `reserve` and `settle` event before `atomic_write_json(ledger.json)`, skips corrupt partial JSON lines on recovery, and clamps `decoded_bytes >= 0` on replay.

## Accounting Basis & Transport Limitations
- **Accounting basis**: `decoded_payload_bytes_conservative` — counts decoded HTTP response payload bytes returned by `response.raw.read1(..., decode_content=True)` (or fallback `raw.read` / `iter_content`). Compressed transfers (`gzip`, `deflate`, `zstd`, etc.) are conservative (`decoded_bytes >= compressed_wire_bytes`). Cache hits charge `0` bytes.
- **Precise transport/prefetch limitation**: Bytes prefetched below `urllib3.response.HTTPResponse.read1` inside OS TCP/socket buffers, TLS records, Python `BufferedReader`, or decompressor framing (including `urllib3`'s internal `_raw_read(8192, read1=True)` when reading initial compressed header/block bytes to emit up to `amt` decoded bytes, or `urllib3` `GzipDecoder`/`ZstdDecoder` trailing buffered bytes) are not directly observable as exact wire packet bytes. All decoded bytes returned to the client—including error, retry, aborted, and SSE batch bytes—are accounted.

## Hard Cap Proof (`used + reserved <= cap`)
1. Every `BudgetLedger` state transition (`reserve`, `settle`, `record_transfer`, `remaining_bytes`, `assert_can_spend`, `summary`) acquires `CrossProcessFileLock(ledger.lock)` and reloads from `ledger.json` + any trailing `ledger-events.jsonl` entries.
2. `reserve()` checks `available = max(0, cap_bytes - total_downloaded_bytes - active_reserved_bytes)`, rejects if `available < min_bytes`, grants `granted = min(requested_bytes, available)` (so `used + active_reserved + granted <= cap_bytes`), and fsyncs `ledger-events.jsonl` + `ledger.json` **before** releasing the lock and **before** `session.request()` is called.
3. For real `requests.Response` objects, `read_next(remaining)` passes `remaining = min(max_response_bytes, reservation.reserved_bytes) - bytes_read` to `raw.read1(..., decode_content=True)`, guaranteeing `bytes_read <= reservation.reserved_bytes`.
4. `settle()` atomically removes `reservation_id` from `active_reservations`, adds `decoded_bytes <= reservation.reserved_bytes` to `total_downloaded_bytes`, and fsyncs before releasing the lock. If a worker crashes mid-transfer (`os._exit` / `SIGKILL`), its `reserve` entry remains in `active_reservations` and `active_reserved_bytes`, conservatively reducing `available` for all other workers.

## Verification Status (Pending Codex Execution)
Python execution is denied in the Agy sandbox; Codex must run the exact `.venv` commands below after these edits:
```powershell
& ".\.venv\Scripts\python.exe" -m unittest tests.test_v2_budget_process -v
& ".\.venv\Scripts\python.exe" -m unittest tests.test_v2_data -v
```
