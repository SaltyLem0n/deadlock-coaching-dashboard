# Cohort Worker Pool Implementation Receipt

**Status:** IMPLEMENTATION WRITTEN — **PYTHON TESTS PENDING (CODEX MUST RUN PYTHON)**  
Do not resume or claim completion until Codex runs the test suite and verifies all checks pass.

**Codex verification supersedes the pending status above:** All176 tests pass in70.672 seconds (`runtime/v2-full-regression-pool.log`). Codex replaced the concurrently advanced virtual-clock POST-window fixture with a short real-time window, disabled hidden automatic retries on historical POSTs (`retries=1`), and added an HTTP500 regression proving one paced POST and exact failed-body charging. The focused pool/data/budget group passes53 tests. The saved serial collection was stopped between polls at zero reservations and resumed with4 workers, retaining cache, pending IDs and the same durable scheduler/ledger. No trained or activated model is claimed.

## Owned Files Changed / Added
- [historical.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/historical.py)
  - Added optional `stop_event` support to `HourlySubmissionScheduler.acquire_slot`, `HistoricalQueryClient.submit_and_fetch`, and `_execute_match_query_and_reconstruct` so fatal stop signals cancel pending submission waits and polling loops cleanly without clearing `pending-jobs/*.json` or abandoning active HTTP response bodies.
  - Added `concurrent_jobs: int = 1` (validated `1..4`, serial default preserved) and `worker_session_factory` on `CohortCollector`, plus bounded pool helpers (`_build_collected_entry`, `_load_existing_collected_entry`, `_make_worker_http_client`, `_execute_worker_match`, `_collect_concurrent`).
  - Enforces single global `OwnerLease`, isolated per-worker `BoundedHttpClient` + `requests.Session` instances sharing canonical `root`, `BudgetLedger`, `DiskCache`, `ReplayAvailabilityStore`, and `cooldowns.json`, shared `HourlySubmissionScheduler`, main-thread-only aggregate writes (`cohort_progress.json`, `cohort_manifest.json`, `collected`, `failures`), candidate-index deterministic ordering regardless of worker completion order, `len(collected) + len(in_flight) <= target_matches` (no over-submission), and subcap/global-cap throttling (prevents reserving `4 * 40MB` near subcap).
- [cli.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/deadlock_live/v2/cli.py)
  - Added `collect-cohort --concurrent-jobs` (`choices=(1, 2, 3, 4)`, `default=1`), forwarded to `CohortCollector.collect(...)` and surfaced in CLI JSON output. Production `--target-matches` default remains `500`.
- [test_v2_cohort_pool.py](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/tests/test_v2_cohort_pool.py)
  - Added self-contained synthetic unit tests covering `--concurrent-jobs` bounds & target `>=500`, `peak_inflight == 4` with per-worker session isolation and out-of-order completion preserving candidate order, fatal 429 stop + pending-job preservation + resume without duplicate POST or extra scheduler slot, shared `<= N/hr` submission window enforcement across 4 workers, fatal `SchemaContractError` stop, and near-subcap reservation throttling (`<= 90MB` and `<= 25MB`).
- [COHORT_POOL_RECEIPT.md](file:///D:/SCHOOL%20DOCs/ICT%20336/Final%20Projects/Deadlock%20Coaching%20Dashboard/live-v2/COHORT_POOL_RECEIPT.md)

## Protected Files & Runtime State
- No edits to `budget.py`, `semantics.py`, `decoding.py`, `schema.py`, `model.py`, training/runtime/server/web, or existing test files.
- No Python executed in sandbox; no network calls made; no ledgers, caches, pending jobs, or the 7 collected production match histories were touched or interrupted.

## Verification Pending (For Codex)
- Run existing 170 tests + new cohort pool tests (`tests/test_v2_cohort_pool.py`) via Codex Python environment.
