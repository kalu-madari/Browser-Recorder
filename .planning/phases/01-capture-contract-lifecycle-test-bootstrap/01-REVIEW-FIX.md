---
phase: 01
source: 01-REVIEW.md
review_path: C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md
fixed_at: 2026-12-23T06:22:48Z
fix_scope: all
iteration: 2
findings_in_scope: 20
fixed: 19
skipped: 1
status: partial
---

# Phase 01: Code Review Fix Report

**Fixed at:** 2026-12-23T06:22:48Z
**Source review:** C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md
**Iteration:** 2
**Fix scope:** `all` (CR-01, WR-01..WR-09 fixed in iteration 1; IN-01..IN-05 and IN-07..IN-10 fixed in iteration 2; IN-06 skipped/deferred to Phase 4 / REC-13)

**Summary:**
- Findings in scope: 20
- Fixed: 19
- Skipped: 1

**Verification environment:**
- Iteration 1 (`f59f9f9..dd077b9`): per-finding syntax checks (`ast.parse`) and targeted pytest runs executed inside an isolated git worktree (`gsd-reviewfix/01-12432`, fast-forwarded to `main` and removed cleanly); full main-checkout run achieved 152 passed (`pytest -c pytest-recorder.ini`) and 6 passed (`test_recorder_unit.py`).
- Iteration 2 (`e6c353b..0b9124c`): per-finding syntax checks (`ast.parse`) and targeted pytest runs executed inside an isolated git worktree (`gsd-reviewfix/01-5228-i2`, fast-forwarded to `main` at `0b9124c` and removed cleanly). Note that `test_record_cli_contract.py` and the `gui.py` smoke check in the worktree preloaded the main checkout's pre-existing uncommitted `config.py` without copying or modifying `config.py`.
- Full post-merge verification ran in the **main checkout** (`C:/Users/Naveen Jajra/browser_recorder`, commit `0b9124c`):
  - `pytest -c pytest-recorder.ini`: **156 passed in 5.15s** (0 failed, 0 errors)
  - `python -m unittest test_recorder_unit.py`: **6 tests ran in 0.920s — OK**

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

### IN-01: `record_cli.py` sets `extension_path=None` against `str` annotation

**Files modified:** `record_cli.py`
**Commit:** `e6c353b`
**Applied fix:** Changed `extension_path=None` to `extension_path=""` to match `AppConfig.extension_path: str`.

### IN-02: `record_cli.py` omits `storage_errors` on stderr when `browser_failed` is `True`

**Files modified:** `record_cli.py`, `recorder_tests/test_record_cli_contract.py`
**Commit:** `7f73a55`
**Applied fix:** Printed any `finalize_result.storage_errors` to stderr before returning `1` on `browser_failed or runtime_browser_error`. Added `test_browser_failure_also_prints_storage_errors_to_stderr`.

### IN-03: Double-counting of `fingerprint_collisions`

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `9c50c05`
**Applied fix:** Added `"fp_duplicate_registrations": 0` to `self.counters` and incremented it in `attach_cdp_response()` when registering a duplicate fingerprint, reserving `fingerprint_collisions` for actual ambiguous matches in `_match_cdp_by_fingerprint()`. Tightened assertion in `test_correlation_integrity.py` to check `fingerprint_collisions == 1` and `fp_duplicate_registrations == 1`.

### IN-04: `handle_request_failed()` Path 3 skips saving binary `post_data_buffer`

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `dbc6fad`
**Applied fix:** In `handle_request_failed()` off-lock fallback (`need_pw_fallback`), saved raw binary `post_data_buffer` via `self.storage.save_request_body(pw_id, raw_post)` when `self.cfg.save_request_bodies and not fallback_post_data and raw_post and self.storage and self.can_admit_new()`, and passed `post_data_file=fallback_post_data_file` into `TransactionState(...)`. Added `test_handle_request_failed_path3_saves_binary_post_data_buffer`.

### IN-05: Unsynchronized snapshot of `self.recorder.recorded_hosts` in `BrowserManager.run()`

**Files modified:** `browser_manager.py`
**Commit:** `9a36e5f`
**Applied fix:** Wrapped `recorded_hosts = set(getattr(self.recorder, "recorded_hosts", set()))` in `with self.recorder.lock:`.

### IN-07: Summary write error omitted from `session.json`

**Files modified:** `storage.py`, `recorder_tests/test_storage_contract.py`
**Commit:** `e2725f8`
**Applied fix:** Reordered `StorageManager.finalize()` to call `self._write_session_summary()` before `self.write_session_info(session_status_override=session_status_override)` so summary write errors appear in `session.json["storage_errors"]` as well as `SessionFinalizeResult.storage_errors`. Added assertion in `test_non_required_log_write_failure_does_not_fail_finalize`.

### IN-08: Duplicate `handle_response()` calls for an already-correlated `pw_id`

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `9d8be7a`
**Applied fix:** Added `if pw_id in self.pw_to_active: return` inside Lock #2 of `handle_response()` so duplicate calls cannot overwrite `pw_to_active[pw_id]` or orphan an active transaction. Added `test_duplicate_handle_response_for_correlated_pw_id_is_ignored`.

### IN-09: Unguarded `int(record.snapshot_id)` in `save_dom_snapshot()`

**Files modified:** `storage.py`, `recorder_tests/test_storage_contract.py`
**Commit:** `6631533`
**Applied fix:** Wrapped `seq = int(record.snapshot_id)` in `try ... except (TypeError, ValueError)` and returned `self._record_write_result(StorageWriteResult(ok=False, path="dom.jsonl", error=..., required=True))` instead of raising an unhandled exception. Added `test_save_dom_snapshot_rejects_non_numeric_snapshot_id_as_write_failure`.

### IN-10: `gui.py` reads `storage.stats` unlocked and runs `stop_recording()` drain on UI thread

**Files modified:** `gui.py`
**Commit:** `0b9124c`
**Applied fix:** Snapshotted `self.storage.stats` via `with self.storage.lock: s = dict(self.storage.stats)` in `update_stats()` (verified with a mocked-lock smoke check). Note: the second sub-item (moving `stop_recording()` drain off the Tkinter UI thread) was intentionally deferred to avoid unverified cross-thread state races across `start_recording()`, `new_session()`, and `on_closing()` until a GUI harness is introduced.

## Skipped Issues

### IN-06: Remaining global `config` singleton reads in `browser_manager.py`

**File:** `browser_manager.py:124, 193, 199-215, 219, 223, 621, 641, 687`
**Reason:** Deferred to Phase 4 (`REC-13`) as explicitly noted in `01-REVIEW.md`. Remaining reads are currently mitigated by unconditional mirroring onto `config.config` in `record_cli.py`, and replacing them cleanly belongs to Phase 4's config-isolation scope.
**Original issue:** Several launch and CDP-attach checks still read global `config` instead of `self.cfg` (explicitly deferred to Phase 4 / REC-13 and mitigated by mirroring in `record_cli.py`).

---

_Fixed: 2026-12-23T06:22:48Z_
_Fixer: the agent (gsd-code-fixer)_
_Iteration: 2_
