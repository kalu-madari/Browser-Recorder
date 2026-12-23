---
phase: 01
source: 01-REVIEW.md
review_path: C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md
fixed_at: 2026-12-23T06:17:02Z
fix_scope: critical_warning
iteration: 1
findings_in_scope: 10
fixed: 10
skipped: 0
status: all_fixed
---

# Phase 01: Code Review Fix Report

**Fixed at:** 2026-12-23T06:17:02Z
**Source review:** C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md
**Iteration:** 1
**Fix scope:** `critical_warning` (Info findings `IN-01..IN-10` intentionally left out of scope)

**Summary:**
- Findings in scope: 10
- Fixed: 10
- Skipped: 0

**Verification environment:**
- Per-finding syntax checks (`ast.parse`) and targeted pytest runs executed inside an isolated git worktree (`gsd-reviewfix/01-12432`, fast-forwarded to `main` at `dd077b9` and removed cleanly). Note that `test_record_cli_contract.py` and the `gui.py` smoke check in the worktree preloaded the main checkout's pre-existing uncommitted `config.py` (which provides `chrome_user_data_dir` and `find_chrome_executable`) without copying or modifying `config.py`.
- Full post-merge verification ran in the **main checkout** (`C:/Users/Naveen Jajra/browser_recorder`, commit `dd077b9`):
  - `pytest -c pytest-recorder.ini`: **152 passed in 4.27s** (0 failed, 0 errors)
  - `python -m unittest test_recorder_unit.py`: **6 tests ran in 0.440s — OK**

## Fixed Issues

### CR-01: Mid-recording browser `ERROR` exits `0` with `session_status: "OK"`

**Files modified:** `network_recorder.py`, `record_cli.py`, `recorder_tests/test_record_cli_contract.py`
**Commit:** `f59f9f9`
**Applied fix:** Added optional keyword-only `session_status_override` to `finalize_capture_session()` (preserving `FAILED_STARTUP` precedence when `startup_failed=True` and `FAILED_STORAGE` precedence inside `StorageManager.finalize()`). In `record_cli.py`, tracked `runtime_browser_error` when `STATE == "ERROR"` fires during the `--duration` loop, passed `session_status_override="FAILED_RUNTIME"`, updated the exit-code docstring, and returned `1`. Added `test_runtime_browser_error_exits_1_with_failed_runtime_summary`.

### WR-01: TOCTOU race between `can_admit_new()` and `with self.lock:` in admission handlers

**Files modified:** `network_recorder.py`, `recorder_tests/test_capture_lifecycle.py`
**Commit:** `d488a7e`
**Applied fix:** Re-checked `self._state != CaptureState.RECORDING` inside `with self.lock:` in `attach_cdp_request()`, `handle_request()` (both on `pw_id` allocation and before inserting `self.pending_pw[pw_id]`), `attach_cdp_websocket()`, `attach_cdp_websocket_handshake()`, and `attach_cdp_websocket_frame()` (both lock blocks). Guarded `save_request_body()` and `save_websocket_frame()` disk writes with `self.can_admit_new()`, and extracted Playwright request metadata off-lock in `handle_request()`. Added `test_handle_request_and_ws_frame_recheck_state_under_lock`.

### WR-02: Playwright IPC calls executed while holding `NetworkRecorder.lock` (and split lock window in `handle_response`)

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `6a751c1`
**Applied fix:** Moved Playwright property/method reads (`req.timing`, `response.headers`, `response.status`, `response.status_text`, `request.url`, `request.method`, `request.headers`, `request.resource_type`, `request.frame`, `request.post_data`, `request.post_data_buffer`, `request.failure`, and `request.response()`) off `self.lock` in `handle_response()`, `handle_request_finished()`, and `handle_request_failed()`. Unified `handle_response()`'s correlation and unmatched metadata / `ambiguous_collision` stash into a single `with self.lock:` block with state re-checking in Lock #2. Removed `request.response()` calls from inside `self.lock` in `handle_request_finished()` and populated status/headers off-lock before `_finalize_response_body()`. Added `test_playwright_ipc_reads_occur_off_lock` verifying `recorder.lock` is acquirable from another thread during those reads.

### WR-03: Finalized failed and incomplete transactions leave `body_status` as `"PENDING"`

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `0a4481e`
**Applied fix:** Set `body_status = BodyStatus.UNAVAILABLE.value` (when still `PENDING`) for active transactions, CDP-only orphans, and PW-only orphans flushed in `seal_and_flush()` and active transactions finalized in `handle_page_close()`. Set `body_status = BodyStatus.NOT_APPLICABLE.value` (when still `PENDING`) for failed transactions in `attach_cdp_loading_finished()` and `handle_request_failed()`. Added `test_failed_and_incomplete_finalizations_never_leave_body_status_pending`.

### WR-04: `gui.py` storage error message is overwritten within 50ms by `poll_queues()`

**Files modified:** `gui.py`
**Commit:** `fa9977e`
**Applied fix:** Tracked `txn_updates` (non-dict `GUIEvent` items only) in `poll_queues()`, called `self.update_stats()` only when `txn_updates > 0 and self.storage and not self._last_error`, updated `self.lbl_browser_status` to `"Browser: Storage ERROR"` on storage finalization failure in `stop_recording()`, and cleared `self._last_error = None` on `start_recording()`. Verified with a headless mocked-widget smoke check.

### WR-05: `gui.py` `new_session()` uses wrong teardown order and drops `SessionFinalizeResult`

**Files modified:** `gui.py`
**Commit:** `b62a038`
**Applied fix:** Imported `finalize_capture_session` in `gui.py`, captured local references `(recorder, browser_manager, storage)` on the GUI thread, executed `finalize_capture_session(recorder, browser_manager, storage, stop_browser=True, join_timeout=3.0)` inside `wait_and_restart()` (or stopped/joined `browser_manager` if `recorder is None`), and marshaled the `SessionFinalizeResult` back via `self.root.after(0, ...)`. On `not finalize_res.ok`, `_reset_ui_for_new_session()` displays the storage error and re-enables controls without calling `launch_browser()` (which would clear `_last_error`).

### WR-06: `BrowserManager._handle_navigation_event()` can corrupt `primary_page.main_frame` mapping

**Files modified:** `browser_manager.py`, `recorder_tests/test_record_cli_contract.py`
**Commit:** `122ac05`
**Applied fix:** Removed the `or self.primary_page` fallback in `_handle_navigation_event()` so stale queued navigation events for closed/removed pages cannot overwrite `primary_page.main_frame`'s CDP `frame_id`. Added `test_navigation_for_closed_unknown_page_does_not_corrupt_primary_frame`.

### WR-07: `StorageManager.save_dom_snapshot()` can overwrite files when sanitized IDs collide

**Files modified:** `storage.py`, `recorder_tests/test_storage_contract.py`
**Commit:** `efa54ec`
**Applied fix:** Added `_dom_sequence_key(page_id, frame_id)` returning `(safe_page_id, safe_frame_id)` via `sanitize_filename_component()` and keyed `self.dom_sequence` on that sanitized tuple in `get_next_dom_snapshot_id()`. Added `test_dom_snapshot_colliding_sanitized_ids_do_not_overwrite`.

### WR-08: `sanitize_filename_component()` can return a trailing dot after `[:max_len]` truncation

**Files modified:** `resource_classifier.py`, `recorder_tests/test_resource_classifier.py`
**Commit:** `f84a9af`
**Applied fix:** Applied `.strip(" .")` after `[:max_len]` truncation and re-checked `not cleaned or cleaned in (".", "..")` returning `fallback`. Added truncation boundary assertions in `test_custom_fallback_and_max_len`.

### WR-09: `gui.py` does not catch `OSError` from `StorageManager(...)` and can overwrite browser errors during `STATE == "ERROR"`

**Files modified:** `gui.py`
**Commit:** `dd077b9`
**Applied fix:** Wrapped both `StorageManager(...)` calls in `launch_browser()` and `start_recording()` with `try ... except OSError as exc:`, updating `_last_error`, `lbl_browser_status`, and `lbl_stats` and restoring `btn_launch`/`cmb_mode` in `launch_browser()`. Updated `stop_recording()` to append storage errors to an existing `self._last_error` (`| Storage error: ...`) and preserve the browser `ERROR` status label rather than clobbering it. Verified with a headless mocked-widget smoke check.

---

_Fixed: 2026-12-23T06:17:02Z_
_Fixer: the agent (gsd-code-fixer)_
_Iteration: 1_
