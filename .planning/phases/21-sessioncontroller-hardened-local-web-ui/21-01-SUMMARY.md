---
phase: 21-sessioncontroller-hardened-local-web-ui
plan: 01
subsystem: session-controller
tags: [session-controller, ring-buffer, persistence-worker, lock-free, wui-01]
status: complete

requires: []
provides:
  - "PersistenceWorker optional keyword-only on_txn_finalized metadata callback invoked outside _cond"
  - "Tkinter-free InspectorRingBuffer (maxlen=2000) stripping raw post_data on ingress"
  - "UI-agnostic SessionController with lifecycle workers, lock-free counter polling, and SSE event contract"
affects:
  - 21-02
  - 21-03

tech-stack:
  added: []
  patterns:
    - "Metadata-only finalization callback invoked strictly outside PersistenceWorker._cond"
    - "OrderedDict bounded ring buffer (maxlen=2000) with O(1) eviction and monotonic evicted_count"
    - "Isolated dataclasses.replace(base_cfg, headless=False) copy preventing global config mutation"

key-files:
  created:
    - session_controller.py
    - recorder_tests/test_session_controller.py
  modified:
    - persistence_worker.py

key-decisions:
  - "Mirrored _put_control and TERMINAL_CONTROL_STATES inside session_controller.py to maintain zero tkinter import dependency."
  - "Attached PersistenceWorker.on_txn_finalized via _attach_finalized_hook() after both initial NetworkRecorder creation and every prepare_next_session() call."
  - "Read dedup_hits/dedup_bytes_saved directly from StorageManager attributes with cached session.json['runtime_metrics'] fallback when sealed or storage is None."

patterns-established:
  - "Lock-free 12-key stream counter polling via BrowserManager.get_stream_counters() with separate screencast_count read."
  - "on_event(event_name, payload) contract: state, txn, txn_finalized, stats, counters, har_done, har_error."

requirements-completed:
  - WUI-01

duration: 8min
completed: 2026-12-25
plan_head_before: 6d8985fe54c34ea5ffb35160da48a2312e30cf72
plan_head_after: 734c41ade9c15e84e18bb98e22c43ece081ebce5
commits: 2
actuals:
  tokens: 27684
  tasks: 2
  commits: 2
---

# Phase 21 Plan 01: SessionController & InspectorRingBuffer Summary

**Extracted UI-agnostic `SessionController` and bounded metadata-only `InspectorRingBuffer` (`maxlen=2000`) backed by a lock-safe `PersistenceWorker.on_txn_finalized` hook so live transactions reconcile finalized `resource` and deduplicated `post_data_file` without caching raw body bytes or importing Tkinter.**

## Performance

- **Duration:** ~8 min
- **Tasks:** 2 / 2
- **Files modified:** 3 (2 created, 1 modified)
- **Commits:** 2 (`5871773`, `734c41a`)

## Accomplishments

- Added optional keyword-only `on_txn_finalized: Optional[Callable[[dict], None]] = None` to `PersistenceWorker.__init__`, invoking it strictly outside `self._cond` after `self.storage.finalize_transaction(txn)` with metadata-only keys (`sequence`, `resource`, `body_status`, `post_data_file`, `request_body_status`). Exceptions are caught and logged at `DEBUG` so the persistence worker never dies.
- Created Tkinter-free `session_controller.py` (LF) exporting `TERMINAL_CONTROL_STATES`, `SessionBusyError`, `InspectorRingBuffer`, and `SessionController`:
  - `InspectorRingBuffer(maxlen=2000)` strips raw `post_data` on ingress, preserves all Phase 18 additive metadata, computes `is_error = (event_type == "FAILED") or bool(error) or (status >= 400)`, computes `duration_ms` (preferring CDP `response_provenance.timing`), evicts oldest entries in O(1), never resurrects evicted entries on late finalization metadata, and supports `all`/`fetch`/`doc`/`ws`/`errors` filtering and substring search.
  - `SessionController` initializes `self.cfg = replace(base_cfg, headless=False)` without mutating global `config.config`, owns `gui_queue` (`4096`) and `gui_msg_queue` (`256`), re-attaches `on_txn_finalized` after both initial `launch_browser()` and `prepare_next_session()`, polls `BrowserManager.get_stream_counters()` lock-free (exact 12 keys plus separate `screencast_count`), uses `storage.capture_dir` and `storage.dedup_hits`/`dedup_bytes_saved` (with `session.json["runtime_metrics"]` fallback), enforces `SessionBusyError` in `update_settings()`, ignores stale `RECORDING_STOPPED` messages by `session_gen`/`storage`, tracks `WAITING_FOR_CHROME_DEBUG` onboarding metadata, and emits `state`, `txn`, `txn_finalized`, `stats`, `counters`, `har_done`, and `har_error`.
- Created `recorder_tests/test_session_controller.py` (LF) with 16 unit tests including real `StorageManager(tmp_path)` verification, deduplicated `request_body` path reconciliation via `PersistenceWorker`, `_LockSpy` lock-free counter verification, hook re-attachment across `prepare_next_session()`, busy guards, onboarding lifecycle, and isolated clean-process check confirming `tkinter` is never imported.

## Task Commits

1. **Task 1: Wire `PersistenceWorker.on_txn_finalized` hook through `InspectorRingBuffer` end-to-end** — `5871773` (`feat(21-01)`)
2. **Task 2: Complete UI-agnostic `SessionController` lifecycle, event pump, and hook re-attachment** — `734c41a` (`feat(21-01)`)

## Files Created/Modified

- `persistence_worker.py` — Optional keyword-only `on_txn_finalized` parameter and post-finalization metadata callback outside `_cond` (LF preserved).
- `session_controller.py` — `TERMINAL_CONTROL_STATES`, `_put_control`, `InspectorRingBuffer`, `SessionBusyError`, and `SessionController` (LF).
- `recorder_tests/test_session_controller.py` — 16 unit tests for `WUI-01` (LF).

## Verification Results

- `python -m pytest -c pytest-recorder.ini recorder_tests/test_session_controller.py -q` → `16 passed in 0.70s`
- `python -c "import sys, session_controller; assert 'tkinter' not in sys.modules; print('TKINTER-FREE OK')"` → `TKINTER-FREE OK`
- `python -m pytest -c pytest-recorder.ini recorder_tests/test_gui_v3_controls.py recorder_tests/test_gui_async_ux.py recorder_tests/test_config_honesty.py -q` → `26 passed in 3.13s`
- LF EOL check passed on `persistence_worker.py`, `session_controller.py`, and `recorder_tests/test_session_controller.py`.
- `git diff --name-only browser_manager.py network_recorder.py gui.py config.py requirements.txt requirements.lock requirements-dev.txt` → empty (all preserved untouched).

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Updated Task 1/2 test calls to match actual `PersistenceWorker.submit(WriteTask(...))` and `SessionFinalizeResult` signatures**
- **Found during:** Task 1 and Task 2 test execution
- **Issue:** Initial draft tests referenced nonexistent convenience methods (`submit_request_body`, `submit_finalize_transaction`) and omitted required `session_status` positional arg on `SessionFinalizeResult`.
- **Fix:** Switched test submissions to `worker.submit(WriteTask(...))` using `storage.predict_request_body_path(...)` and added `session_status="OK"` to `SessionFinalizeResult(...)`.
- **Files modified:** `recorder_tests/test_session_controller.py`
- **Commit:** `5871773`, `734c41a`

## Known Stubs

None.

## Threat Surface & Mitigations

- **T-21-01 (DoS — ring buffer memory):** Mitigated via `maxlen=2000` `OrderedDict` eviction and stripping raw `post_data` on ingress.
- **T-21-02 (DoS — worker callback deadlock/crash):** Mitigated by invoking `on_txn_finalized` outside `PersistenceWorker._cond` with metadata-only dict inside `try/except Exception`.
- **T-21-03 (Tampering — config mutation):** Mitigated by `SessionBusyError` during active/stopping/resetting states and `dataclasses.replace(self.cfg, ...)`.
- **T-21-SC (Supply chain):** Zero packages added; `requirements*.txt` / `requirements.lock` untouched.

## Self-Check: PASSED

- `persistence_worker.py`: FOUND (LF)
- `session_controller.py`: FOUND (LF)
- `recorder_tests/test_session_controller.py`: FOUND (LF)
- `.planning/phases/21-sessioncontroller-hardened-local-web-ui/21-01-SUMMARY.md`: FOUND (LF)
- Commits `5871773` and `734c41a`: PRESENT on `main`
