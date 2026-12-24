---
phase: 03-async-persistence-resource-bounds-non-blocking-ux
plan: 02
subsystem: runtime-bounds
tags: [async-persistence, resource-bounds, websocket-o1, bounded-queues, snapshot-cookies, playwright]
status: complete
requires:
  - phase: 03-async-persistence-resource-bounds-non-blocking-ux
    plan: 01
    provides: PersistenceWorker, WriteTask 11-kind contract, SubmitResult, AppConfig bounds, StorageManager chunked write/lazy handles, O(1) WebSocketState counters
provides:
  - NetworkRecorder wired onto single-consumer PersistenceWorker by default with immutable snapshots, zero disk I/O under lock, flush_persistence(), and prepare_next_session() worker rotation
  - Response preflight Content-Length + CDP encodedDataLength cutoffs (PendingCDPRecord + _cdp_encoded_lengths), post-read max_resource_size cap, _read_bounded_request_body() across all 3 paths (zero truncated SHA-256), and pre-decode/pre-encode WS frame size cap
  - O(1) WebSocket retention (ws_state.frames == []) with frame_count/total_bytes/dropped_frames counters, atomic ws_frame tasks, overflow metadata-only retry, and verbatim replay/loader.py compatibility
  - Bounded 3-queue topology: control_queue(256) with terminal-state preservation, ui_event_queue(4096 evict-oldest / CLI None zero-alloc null sink), command_queue(8192) non-blocking on Playwright thread, and _priority_commands(32) + snapshot_cookies()
  - Updated Phase 1 tests plus unit + live local Playwright burst integration suite recorder_tests/test_resource_bounds.py (25 tests)
affects:
  - 03-03 (uses BrowserManager.snapshot_cookies(), _priority_commands, control_queue, ui_event_queue, and dropped_ui_events for non-blocking Tkinter UX)
tech-stack:
  added: []
  patterns:
    - Collect-under-lock / submit-off-lock immutable snapshot dispatch to PersistenceWorker
    - Preflight Content-Length / CDP encodedDataLength + post-read body size enforcement
    - _staged_body_seqs tracking preventing duplicate response.body() reads across handle_response and handle_request_finished
    - Deadlock-free _enqueue_command() (put_nowait on Playwright thread) + _priority_commands drained ahead of command_queue
    - Zero-allocation CLI null sink (gui_queue=None) via lazy event_factory lambda in _emit_ui_event()
key-files:
  created:
    - recorder_tests/test_resource_bounds.py
  modified:
    - network_recorder.py
    - browser_manager.py
    - record_cli.py
    - test_recorder_unit.py
    - recorder_tests/test_correlation_integrity.py
    - recorder_tests/test_capture_lifecycle.py
    - recorder_tests/test_record_cli_contract.py
key-decisions:
  - "Tracked _staged_body_seqs (discarded on finalize and cleared on seal/reset) so handle_request_finished does not re-read response.body() or submit a duplicate stage_resource when handle_response already staged it."
  - "Tracked oversize drops separately (_oversize_ws_frames, _oversize_response_bodies) from worker rejections so runtime_metrics merges exact non-double-counted dropped_ws_frames and dropped_bodies totals."
  - "Allocated DOM snapshot IDs in memory via storage.get_next_dom_snapshot_id() inside capture_frame_dom() when nav_frame_id does not match so latest_dom_id remains accurate after moving save_dom_snapshot() off-thread."
  - "CDP streaming spike S2 was NOT needed: preflight Content-Length + CDP encodedDataLength + post-read cap + 64 KiB chunked worker writes passed all unit and live 40-request burst integration checks cleanly."
metrics:
  tasks: 3
  commits: 3
  completed: "2026-12-23"
actuals:
  tokens: 36579
  tasks: 3
  commits: 3
  plan_head_before: a2e0561789fa1d78e9a7bdaf0313a0d32f334b5a
  plan_head_after: 6bfe00261eaae1f4ad39193f3af62e1a28b69ef7
---

# Phase 03 Plan 02: Async Persistence Wiring, Resource Bounds & Queue Separation Summary

**Wired `PersistenceWorker` into `NetworkRecorder`, `BrowserManager`, and `record_cli.py` with immutable off-lock snapshots, 3-tier body/WS size bounds, `O(1)` WebSocket retention, bounded 3-queue topology with CLI `None` sink, and `BrowserManager.snapshot_cookies()` via `_priority_commands`.**

## Performance

- **Tasks:** 3/3 complete
- **Files created:** 1 (`recorder_tests/test_resource_bounds.py`)
- **Files modified:** 7 (`network_recorder.py`, `browser_manager.py`, `record_cli.py`, `test_recorder_unit.py`, `recorder_tests/test_correlation_integrity.py`, `recorder_tests/test_capture_lifecycle.py`, `recorder_tests/test_record_cli_contract.py`)
- **Tests passing:**
  - `pytest -c pytest-recorder.ini -x`: **278 passed in 25.04s** (includes 25 tests in `test_resource_bounds.py`, with live local Playwright 40-request burst integration test)
  - `python -m unittest test_recorder_unit.py -v`: **6 passed in 0.615s**

## Task Commits

1. **Task 1 — `f84c8b6`**: `feat(03-02): wire PersistenceWorker, size bounds, O(1) WS, and ui_event_queue into NetworkRecorder`
   - Default `PersistenceWorker(storage, cfg=self.cfg)` creation & startup in `__init__()` and rotation in `prepare_next_session()`; `submit_storage_task()` and `flush_persistence()`; `drain_and_stop()` strictly outside `self.lock` in `seal_and_flush()`.
   - Zero disk I/O under `self.lock` or synchronously in capture handlers; immutable `_snapshot_txn()` and `_snapshot_ws_state()` helpers; removed `gui_queue.put({"type": "COMPLETED"})` from `seal_and_flush()`.
   - `_parse_content_length()` (`0` -> `EMPTY`), `PendingCDPRecord.encoded_data_length` + `NetworkRecorder._cdp_encoded_lengths` (keeping `TransactionState` untouched), post-read `max_resource_size` cap, `_staged_body_seqs` duplicate-stage guard, `_read_bounded_request_body()` at all 3 sites (setting `post_data_sha256 = None` and `post_data_truncated = True` on size truncation; clearing `post_data_file = None` with `request_body_status` distinction on post-hash overflow/write drop).
   - Pre-`b64decode` and pre-encode `max_ws_frame_size` cap (including `save_response_bodies=False`), `ws_state.frames` always `[]`, `frame_count`/`total_bytes`/`dropped_frames` counters, atomic `ws_frame` task with metadata-only overflow retry incrementing `ws_state.dropped_frames`.
   - Bounded `ui_event_queue` evict-oldest with `dropped_ui_events` counter and zero-allocation `gui_queue=None` null sink; `finalize_capture_session()` invokes `snapshot_cookies(timeout=cookie_timeout)` after `wait_for_inflight()` and before `seal_and_flush()` clears `recorded_hosts` when `stop_browser=False`.
2. **Task 2 — `8ef53da`**: `feat(03-02): bound BrowserManager/CLI queues, forward encodedDataLength, add snapshot_cookies`
   - `BrowserManager`: `control_queue` alias with `_put_control()` preserving terminal states (`ERROR`, `CLOSED`, `RECORDING_STOPPED`, `NEW_SESSION_READY`), bounded `command_queue(maxsize=8192)` with deadlock-free non-blocking `_enqueue_command()` and `dropped_commands`/`dropped_critical_commands` counters, `_priority_commands(maxsize=32)` drained ahead of (and interleaved during) `command_queue`, `_collect_cookies_now()`, and `snapshot_cookies(timeout=3.0)`.
   - Forwarded CDP `Network.loadingFinished.encodedDataLength` into `attach_cdp_loading_finished()`.
   - Routed all 5 direct storage writes (`navigation`, `dom_snapshot`, `download`, `mutation`, `interaction`) through `recorder.submit_storage_task(WriteTask(...))`; pre-allocated `dom_snapshot_id` in memory via `get_next_dom_snapshot_id()`.
   - Merged `dropped_commands` and `dropped_critical_commands` into `storage.update_runtime_metrics()` in `run()`'s `finally:` block.
   - `record_cli.py`: `state_queue = queue.Queue(maxsize=256)`, `recorder_event_queue = None`, and `NetworkRecorder(storage, None, cfg=cfg)` with unchanged `0`/`1`/`2`/`3` exit codes.
3. **Task 3 — `6bfe002`**: `test(03-02): update Phase 1 tests for async persistence and add resource bounds suite`
   - Updated `test_recorder_unit.py`, `recorder_tests/test_correlation_integrity.py`, `recorder_tests/test_capture_lifecycle.py`, and `recorder_tests/test_record_cli_contract.py`.
   - Added `recorder_tests/test_resource_bounds.py` (24 unit tests + 1 live local Playwright 40-request burst integration test covering `REC-06`, `SAF-02`, `SAF-03`, `SAF-04`, `snapshot_cookies()`, `replay/loader.py` compat, and CLI exit code `3`).

## Verification Results

- Task 1: `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py -x` -> **36 passed in 1.24s**; `import network_recorder` -> **OK**. Zero hits on `self.storage.save_*`, `self.storage.finalize_transaction`, `self.storage.write_websocket_*`, `ws_state.frames.append`, or `gui_queue.put(`.
- Task 2: `import browser_manager, record_cli, network_recorder` -> **OK**. Zero hits on `self.recorder.storage.save_*` or `self.gui_msg_queue.put(`. Only line 188 inside `_enqueue_command()` calls `self.command_queue.put(` (off Playwright thread with `timeout > 0`).
- Task 3:
  - `pytest -c pytest-recorder.ini -x` -> **278 passed in 25.04s**
  - `python -m unittest test_recorder_unit.py -v` -> **6 passed in 0.615s** (minor `ResourceWarning`s from unclosed lazy handles in tests that do not call `seal_and_flush()`/`finalize()`)
- Line endings verified (ALL OK):
  - `network_recorder.py`: CRLF (`crlf=2389, lf_only=0`)
  - `browser_manager.py`: CRLF (`crlf=1265, lf_only=0`)
  - `record_cli.py`: CRLF (`crlf=237, lf_only=0`)
  - `recorder_tests/test_correlation_integrity.py`: CRLF (`crlf=702, lf_only=0`)
  - `recorder_tests/test_capture_lifecycle.py`: CRLF (`crlf=364, lf_only=0`)
  - `recorder_tests/test_record_cli_contract.py`: CRLF (`crlf=538, lf_only=0`)
  - `test_recorder_unit.py`: LF (`crlf=0, lf_only=247`)
  - `recorder_tests/test_resource_bounds.py`: LF (`crlf=0, lf_only=995`)
- Repo boundary check: zero edits to `gui.py`, `replay/`, `config.py` (pre-existing WIP untouched), `README.md`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `captures/`, or `user_data/`.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Initial `test_post_hash_request_body_drop_distinguishes_overflow_and_write_failure` hit `TOO_LARGE` instead of `QUEUE_OVERFLOW`**
- **Found during:** Task 3 first pytest run (`task-60`)
- **Issue:** Test Case A used `max_persist_queue_bytes=32` with a 64-byte payload, which rightly triggered `TOO_LARGE` -> `SKIPPED_TOO_LARGE` rather than `QUEUE_OVERFLOW` -> `SKIPPED_QUEUE_OVERFLOW`.
- **Fix:** Expanded the test to cover all three distinct post-hash drop statuses explicitly: Case A (`TOO_LARGE` -> `SKIPPED_TOO_LARGE`), Case B (real blocked worker with `max_persist_queue_items=1` -> `QUEUE_OVERFLOW` -> `SKIPPED_QUEUE_OVERFLOW`), and Case C (disk write failure -> `FAILED_WRITE`).
- **Files modified:** `recorder_tests/test_resource_bounds.py`
- **Commit:** `6bfe002`

### Conditional Spike Status

- **CDP streaming spike (`S2`):** **Not needed / remained deferred.** Preflight `Content-Length` + CDP `encodedDataLength` + post-read `max_resource_size` cap + 64 KiB chunked worker writes passed all unit and live local Playwright integration checks without issue.

## Known Stubs

None.

## Self-Check: PASSED

- Verified created file exists: `recorder_tests/test_resource_bounds.py`.
- Verified modified files exist: `network_recorder.py`, `browser_manager.py`, `record_cli.py`, `test_recorder_unit.py`, `recorder_tests/test_correlation_integrity.py`, `recorder_tests/test_capture_lifecycle.py`, `recorder_tests/test_record_cli_contract.py`.
- Verified commits exist in HEAD history: `f84c8b6`, `8ef53da`, `6bfe002`.
- Verified all 278 pytest tests and 6 unittest tests pass.
- Verified exact CRLF/LF line endings and repo-boundary compliance.
