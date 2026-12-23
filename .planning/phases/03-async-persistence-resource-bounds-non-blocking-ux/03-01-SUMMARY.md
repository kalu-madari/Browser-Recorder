---
phase: 03-async-persistence-resource-bounds-non-blocking-ux
plan: 01
subsystem: persistence
tags: [async-persistence, backpressure, chunked-sha256, lazy-handles, websocket-counters, stdlib]
status: complete
requires:
  - phase: 01-capture-contract-lifecycle-test-bootstrap
    provides: StorageManager v2 schema, sticky write errors, sanitize_filename_component, pytest-recorder.ini harness
  - phase: 02-replay-truthfulness-strict-isolation-path-safety
    provides: Replay compatibility contract against SCHEMA_VERSION = 2
provides:
  - AppConfig bounds (max_request_body_size, max_ws_frame_size, max_persist_queue_items, max_persist_queue_bytes)
  - BodyStatus.SKIPPED_QUEUE_OVERFLOW, TransactionState truncation/status fields, WebSocketFrame.truncated, WebSocketState O(1) counters
  - StorageManager chunked 64 KiB atomic write/hash helper, predict_request_body_path, lazy buffered append handles, flush_handles/close_handles, record_write_failure, runtime_metrics
  - Stdlib-only single-consumer PersistenceWorker, WriteTask (pinned 11-kind contract), SubmitResult
  - Unit suite recorder_tests/test_persistence_worker.py (14 tests)
affects:
  - 03-02 (wires NetworkRecorder, BrowserManager, and record_cli.py onto PersistenceWorker)
  - 03-03 (surfaces runtime metrics and worker errors cleanly in GUI)
tech-stack:
  added: []
  patterns:
    - Single-consumer FIFO worker with item/byte Condition backpressure
    - Worker-local causal staging (_staged_resources) + predicted rel_path status reconciliation (_req_body_path_status)
    - Lazy 64 KiB buffered append handles with poisoned-handle discard on write/flush error
    - Zero-copy memoryview 64 KiB chunked atomic write + incremental SHA-256
key-files:
  created:
    - persistence_worker.py
    - recorder_tests/test_persistence_worker.py
  modified:
    - config.py
    - models.py
    - storage.py
    - recorder_tests/test_storage_contract.py
key-decisions:
  - "Staged only the 4-line Phase 3 hunk of config.py via git apply --cached so pre-existing uncommitted main_chrome WIP edits remain intact and unstaged on disk."
  - "Added mgr.flush_handles() before mid-session manifest read in test_storage_contract.py::test_session_json_and_manifest_emit_schema_version_2 to keep buffering=65536 batching intact rather than flushing per line."
  - "Refused to livelock non-binary metadata tasks when queue is empty under very small max_persist_queue_bytes while still rejecting oversized binary tasks immediately with TOO_LARGE."
  - "Verified flush() checks _worker_error is None after barrier wakeup so a fatal worker crash never falsely reports flush success."
metrics:
  tasks: 3
  commits: 3
  completed: "2026-12-23"
actuals:
  tokens: 22256
  tasks: 3
  commits: 3
  plan_head_before: 4f5d2fcd7ddcc56ff29f605d08a96d0ac204fe92
  plan_head_after: a2e0561789fa1d78e9a7bdaf0313a0d32f334b5a
---

# Phase 03 Plan 01: Async Persistence Foundation Summary

**Bounded stdlib-only single-consumer `PersistenceWorker` with 11-kind causal `WriteTask` contract, 64 KiB `memoryview` chunked atomic write/SHA-256, lazy buffered append handles, and `O(1)` WebSocket counters.**

## Performance

- **Tasks:** 3/3 complete
- **Files created:** 2 (`persistence_worker.py`, `recorder_tests/test_persistence_worker.py`)
- **Files modified:** 4 (`config.py`, `models.py`, `storage.py`, `recorder_tests/test_storage_contract.py`)
- **Tests passing:** 36/36 (`recorder_tests/test_persistence_worker.py`: 14, `recorder_tests/test_storage_contract.py`: 22) in `1.34s`

## Task Commits

1. **Task 1 — `4dbc633`**: `feat(03-01): add size/queue bounds, O(1) WS counters, chunked writes, and lazy handles`
   - `config.py` (4-line Phase 3 hunk only; pre-existing `main_chrome` WIP preserved unstaged on disk)
   - `models.py` (`BodyStatus.SKIPPED_QUEUE_OVERFLOW`, `TransactionState.post_data_truncated`, `TransactionState.request_body_status`, `WebSocketFrame.truncated`, `WebSocketState.frame_count`/`total_bytes`/`dropped_frames`; `SCHEMA_VERSION = 2` unchanged)
   - `storage.py` (`_write_bytes_atomic_chunked`, `predict_request_body_path`, positive non-bool int `seq`/`sequence` validation, `max_request_body_size`/`max_ws_frame_size` policy skips, lazy `buffering=65536` `_open_handles`, `_discard_handle`, `flush_handles`, `close_handles`, `record_write_failure`, `update_runtime_metrics`, `FRAMES:` WS close summary, non-zero `dropped_*` session summary)
   - `recorder_tests/test_storage_contract.py` (mid-session `mgr.flush_handles()` call before reading buffered `manifest.jsonl`)
2. **Task 2 — `aff7cf0`**: `feat(03-01): add single-consumer PersistenceWorker tracer and causal ordering test`
   - `persistence_worker.py` (`WriteTask`, `SubmitResult`, `PersistenceWorker`, strict `_cond` lock ordering, worker-local `_staged_resources`, `_req_body_path_status`, atomic `ws_frame` payload write before JSONL row)
   - `recorder_tests/test_persistence_worker.py` (`test_causal_resource_before_manifest` tracer)
3. **Task 3 — `a2e0561`**: `test(03-01): harden PersistenceWorker backpressure/crash handling and expand unit suite`
   - `persistence_worker.py` (removed unused `_BINARY_LARGE_KINDS`, avoided empty-queue metadata livelock under tiny `max_persist_queue_bytes`, checked `_worker_error is None` after `flush_barrier` wakeup, read `_thread` under `_cond`)
   - `recorder_tests/test_persistence_worker.py` (14 test cases covering all 9 required behaviors and parametrized explicit terminal body statuses)

## Verification Results

- Task 1: `pytest -c pytest-recorder.ini recorder_tests/test_storage_contract.py -x` -> **22 passed in 1.16s**
- Task 2: `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py -k test_causal_resource_before_manifest -x` -> **1 passed in 0.19s**
- Task 3: `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py -x` -> **36 passed in 1.34s**
- Line endings verified:
  - `config.py`: LF (`crlf=0, lf_only=139`)
  - `models.py`: CRLF (`crlf=254, lf_only=0`)
  - `storage.py`: CRLF (`crlf=1052, lf_only=0`)
  - `persistence_worker.py`: LF (`crlf=0, lf_only=518`)
  - `recorder_tests/test_persistence_worker.py`: LF (`crlf=0, lf_only=604`)
  - `recorder_tests/test_storage_contract.py`: CRLF (`crlf=438, lf_only=0`)
- Purity / AST check on `persistence_worker.py`: stdlib + `config`/`models`/`storage` only, zero `playwright`/`network_recorder` imports, zero `hasattr`/`getattr` shims.
- Repo boundary check: zero edits to `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `captures/`, `user_data/`, or `replay/`.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 3 - Blocking] Mid-session manifest read in `test_storage_contract.py` lacked `flush_handles()`**
- **Found during:** Task 1 verification
- **Issue:** `TestSchemaV2AndManifest.test_session_json_and_manifest_emit_schema_version_2` read `mgr.manifest_path` immediately after `mgr.finalize_transaction(txn)` without calling `flush_handles()` or `finalize()`. With the mandated `buffering=65536` lazy append handles, the single JSONL row remained buffered in userspace memory (`len(lines) == 0`).
- **Fix:** Added `assert mgr.flush_handles().ok is True` right before reading `mgr.manifest_path` in `recorder_tests/test_storage_contract.py`, preserving `buffering=65536` batching on `StorageManager`.
- **Files modified:** `recorder_tests/test_storage_contract.py`
- **Commit:** `4dbc633`

**2. [Rule 1 - Bug] Empty-queue metadata livelock & crash wakeup return value in `PersistenceWorker`**
- **Found during:** Task 3 review/hardening
- **Issue:** (a) Checking `task_bytes > self.max_bytes` unconditionally in the `submit()` wait loop could stall and drop a non-binary metadata task on an empty queue when `max_persist_queue_bytes` is configured smaller than the task's estimate. (b) When a fatal worker crash woke a waiting `flush_barrier`, `flush()` could return `True` after `event.wait()` even though `_worker_error` was set.
- **Fix:** Guarded the byte-ceiling wait clause with `len(self._queue) > 0` (oversized binary tasks are still rejected immediately with `TOO_LARGE`), and checked `self._worker_error is None` under `self._cond` after `event.wait()` returns. Also removed unused `_BINARY_LARGE_KINDS` and read `self._thread` under `self._cond`.
- **Files modified:** `persistence_worker.py`
- **Commit:** `a2e0561`

### Pre-existing WIP Note

- `config.py` had pre-existing uncommitted `main_chrome` WIP edits (`_default_browser_mode`, `_default_chrome_channel`, `chrome_user_data_dir`, `find_chrome_executable`, `browser_mode`, `chrome_channel`). All existing WIP lines remain preserved verbatim on disk and **unstaged** (`M config.py`); only the 4-line Phase 3 hunk was staged and committed in `4dbc633`.
- `README.md`, `.planning/REQUIREMENTS.md`, and `.planning/STATE.md` were not modified.

## Known Stubs

None.

## Self-Check: PASSED

- Verified created files exist: `persistence_worker.py`, `recorder_tests/test_persistence_worker.py`.
- Verified modified files exist: `config.py`, `models.py`, `storage.py`, `recorder_tests/test_storage_contract.py`.
- Verified commits exist in HEAD history: `4dbc633`, `aff7cf0`, `a2e0561`.
- Verified all 36 tests pass under `pytest -c pytest-recorder.ini`.
- Verified line endings and AST purity.
