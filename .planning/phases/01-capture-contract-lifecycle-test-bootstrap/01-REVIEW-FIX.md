---
phase: 01
source: 01-REVIEW.md
review_commit: 9f985e5
review_path: C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md
fixed_at: 2026-12-23T08:27:07Z
fix_scope: all
iteration: 2
findings_in_scope: 13
fixed: 13
skipped: 0
status: all_fixed
---

# Phase 01: Code Review Fix Report

**Fixed at:** 2026-12-23T08:27:07Z
**Source review:** C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md (`9f985e5`)
**Iteration:** 2
**Fix scope:** `all` (`WR-01..WR-04` from iteration 1 preserved; `IN-01..IN-09` addressed in iteration 2)

**Summary:**
- Findings in scope: 13
- Fixed: 13
- Skipped: 0

**Verification environment:**
- **Iteration 1 (`WR-01..WR-04`, commits `55bb9ad..4c445d6`):** Verified per-finding inside isolated worktree (`gsd-reviewfix/01-5760-r2`), fast-forwarded to `main` at `4c445d6`, then re-verified in main checkout (`159 passed in 2.55s`; `test_recorder_unit.py`: `6 tests — OK`).
- **Iteration 2 (`IN-01..IN-09`, commits `38d12dd..75d231e`):** Per-finding syntax checks (`ast.parse`), targeted pytest/unittest runs, and headless mocked-widget smoke check (`IN-05`) executed inside an isolated git worktree (`gsd-reviewfix/01-9568-1798014156`, fast-forwarded to `main` at `75d231e` and removed cleanly with sentinel deleted). For `test_recorder_unit.py` and the `gui.py` smoke check inside the worktree, the main checkout's pre-existing uncommitted `config.py` was preloaded in memory without copying or modifying `config.py`.
- **Full post-merge verification in main checkout** (`C:/Users/Naveen Jajra/browser_recorder`, commit `75d231e`):
  - `python -m py_compile storage.py network_recorder.py gui.py browser_manager.py recorder_tests/test_capture_lifecycle.py recorder_tests/test_correlation_integrity.py recorder_tests/test_storage_contract.py`: **exit 0**
  - `python -m pytest -c pytest-recorder.ini -q`: **169 passed in 2.66s** (0 failed, 0 errors)
  - `python -m unittest test_recorder_unit.py`: **6 tests ran in 0.346s — OK**

## Fixed Issues

### WR-01: `gui.on_closing()` still tears down in reversed order (clears `recorded_hosts` and finalizes storage before stopping `BrowserManager`)

**Files modified:** `gui.py`
**Commit:** `55bb9ad` *(iteration 1)*
**Applied fix:** Updated `on_closing()` to call `finalize_capture_session(self.recorder, self.browser_manager, self.storage, stop_browser=True, join_timeout=1.0)` when `self.recorder is not None` and log any `not res.ok` storage errors via `logger.error()`, falling back to `stop()` + `join(timeout=1.0)` when `self.recorder is None` and `self.browser_manager` is alive. Verified with a headless mocked-widget smoke check (`WR01_GUI_SMOKE_OK`).

### WR-02: `record_cli.py` shares `gui_msg_queue` with `NetworkRecorder` and never drains trailing `STATE=ERROR` after `--duration` or `bm.join()` (false-success exit `0`)

**Files modified:** `record_cli.py`, `recorder_tests/test_record_cli_contract.py`
**Commit:** `0d45078` *(iteration 1)*
**Applied fix:** Separated `state_queue` (passed to `BrowserManager`) from `recorder_event_queue` (passed to `NetworkRecorder`), added `_drain_state_errors(state_queue)`, and ran `begin_drain()` -> `wait_for_inflight()` -> `bm.stop()` / `bm.join(timeout=10.0)` -> `_drain_state_errors(state_queue)` before calling `finalize_capture_session(..., stop_browser=False, drain_timeout=0.0, session_status_override=...)`. Trailing or queued `STATE=ERROR` events now force `session_status: "FAILED_RUNTIME"`, empty stdout, and exit `1`. Added `test_trailing_state_error_behind_gui_events_exits_1_failed_runtime`.

### WR-03: `gui.new_session()` lacks a re-entrancy guard and `poll_queues()` re-enables `btn_launch` while teardown is still in flight

**Files modified:** `gui.py`
**Commit:** `3cf42c4` *(iteration 1)*
**Applied fix:** Stored `self.btn_new_session` and added `self._resetting_session` in `AppGUI.__init__()`. Guarded `new_session()` against re-entry while disabling `btn_launch`, `btn_start`, `btn_stop`, `btn_new_session`, and `cmb_mode` for teardown duration. Guarded `CLOSED` (and button re-enable in `ERROR`) handling in `poll_queues()` while `self._resetting_session` is `True`. Checked `prev_browser_manager.is_alive()` in `_reset_ui_for_new_session()` before clearing the Treeview or launching a new browser, restored controls cleanly on exit timeout, and caught `(RuntimeError, tk.TclError)` around `self.root.after(0, ...)`. Verified with a headless mocked-widget smoke check covering all four race scenarios (`WR03_GUI_SMOKE_OK`).

### WR-04: Fallback POST body handling drops `fallback_post_data*` on Path 2 (orphaning files in `handle_request_failed`) and never saves binary `post_data_buffer` in `handle_request_finished` Path 3

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `4c445d6` *(iteration 1)*
**Applied fix:** Added `_persist_fallback_request_body(txn, pw_id, raw_post)` to persist raw binary POST payloads off-lock strictly after transaction admission under `self.lock`. Removed the eager `storage.save_request_body()` call before Lock #2 in `handle_request_failed()`. In both `handle_request_finished()` and `handle_request_failed()` Path 2, fell back to `fallback_headers`, `fallback_frame_url`, `fallback_post_data`, and `fallback_post_data_sha256` when `pw_rec is None`, and persisted `raw_post` off-lock for admitted Path 2/Path 3 fallback transactions before `_finalize_txn(txn)`. Added `test_handle_request_finished_path3_saves_binary_post_data_buffer` and `test_path2_fallback_preserves_body_without_orphans` (covering finished Path 2, failed Path 2, and a `seal_and_flush()` race verifying zero orphan body files).

### IN-01: `save_dom_snapshot()` `int(snapshot_id)` guard accepts negative, zero, and whitespace-padded strings

**Files modified:** `storage.py`, `recorder_tests/test_storage_contract.py`
**Commit:** `38d12dd` *(iteration 2)*
**Applied fix:** Imported `re` in `storage.py`, changed the auto-generation check to `record.snapshot_id is None or record.snapshot_id == ""` (so `False` and `0` are rejected rather than overwritten), and required `isinstance(record.snapshot_id, str)`, `re.fullmatch(r"[0-9]+", record.snapshot_id) is not None`, and `int(record.snapshot_id) >= 1` (rejecting non-ASCII digits, whitespace padding, negatives, zero, and booleans). Parametrized `test_save_dom_snapshot_rejects_non_numeric_snapshot_id_as_write_failure` across `["not-a-number", "-1", "0", "000000", "000001\n", " 1 ", True, False, 0]`.

### IN-02: `attach_cdp_response()` does not deduplicate identical `request_id` or skip unknown `request_id`

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `8239eeb` *(iteration 2)*
**Applied fix:** Updated `attach_cdp_response()` to return immediately outside `(RECORDING, DRAINING)`, skip any `request_id` not present in `self.pending_cdp`, and return without appending or incrementing `fp_duplicate_registrations` when `request_id` is already registered in `self.cdp_timing_fps[fp]`. Added `test_attach_cdp_response_skips_unknown_and_deduplicates_request_id`.

### IN-03: `IN-08` duplicate-response guard does not cover `pw_id`s already popped by `handle_request_finished()`

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `7e643b2` *(iteration 2)*
**Applied fix:** Added a bounded FIFO dict (`self._finalized_pw_ids`, cap `self._max_finalized_pw_ids = 4096`) and `_mark_pw_finalized(pw_id)` helper, cleared in `seal_and_flush()` and `prepare_next_session()`. Recorded `pw_id` under `self.lock` whenever `handle_request_finished()` or `handle_request_failed()` produces a transaction, and checked `pw_id in self._finalized_pw_ids` alongside `pw_id in self.pw_to_active` in `handle_response()`. Added `test_late_duplicate_handle_response_after_finish_is_ignored` covering late duplicate response rejection, FIFO eviction, and session resets.

### IN-04: `handle_request_failed()` re-reads `request.failure` during navigation-failure bookkeeping

**Files modified:** `network_recorder.py`
**Commit:** `c1f5d1a` *(iteration 2)*
**Applied fix:** Replaced `error=request.failure` in the `NavigationRecord` construction inside `handle_request_failed()` with the already-captured off-lock `failure_reason` local.

### IN-05: `gui.launch_browser()` drains `gui_msg_queue` but not `gui_queue`

**Files modified:** `gui.py`
**Commit:** `6e5ae87` *(iteration 2)*
**Applied fix:** Updated `launch_browser()` to drain both `self.gui_msg_queue` and `self.gui_queue` before starting the new browser session. Verified with a headless mocked-widget smoke check (`IN05_GUI_SMOKE_OK`).

### IN-06: TOCTOU window between state/finalized checks and off-lock binary file writes

**Files modified:** `network_recorder.py`
**Commit:** `6a63650` *(iteration 2)*
**Applied fix:** Documented the intentional off-lock disk I/O TOCTOU trade-off in `_persist_fallback_request_body()` (noting `WR-04` removed pre-admission eager writes), `_finalize_response_body()`, `handle_request()`, and `attach_cdp_websocket_frame()`. Did not introduce serialization around teardown writers to avoid new lock contention or altering the strictly acyclic lock ordering (`NetworkRecorder.lock -> StorageManager.lock`, `NetworkRecorder.lock -> FrameRegistry.lock`).

### IN-07: Minor regression-test setup and coverage gaps

**Files modified:** `recorder_tests/test_capture_lifecycle.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `191f6cb` *(iteration 2)*
**Applied fix:** Updated `test_handle_request_and_ws_frame_recheck_state_under_lock` to trigger `recorder2.begin_drain()` inside a fake `storage2.save_websocket_frame()` hook (exercising the mid-handler state transition between locks and asserting `hook_called == [True]`, `DRAINING`, empty `frames`, and empty `websocket/` dir). Removed dead pre-clear `attach_cdp_response()` setup lines in `test_duplicate_handle_response_for_correlated_pw_id_is_ignored`. Confirmed `recorder_tests/test_record_cli_contract.py` already covers the trailing `STATE=ERROR` behind queued `GUIEvent`s gap via `test_trailing_state_error_behind_gui_events_exits_1_failed_runtime` (added in `WR-02` / `0d45078`), so no duplicate CLI test was added.

### IN-08: Unsynchronized `storage.final_cookies` write and `interaction_counter` increment in `browser_manager.py`

**Files modified:** `browser_manager.py`
**Commit:** `83c443c` *(iteration 2)*
**Applied fix:** Wrapped both `self.recorder.storage.final_cookies = ...` assignments in `with self.recorder.storage.lock:` (outside `self.recorder.lock` to preserve acyclic lock ordering `NetworkRecorder.lock -> StorageManager.lock`). Moved `self.interaction_counter += 1` and `interaction_id` formatting inside `with self.recorder.lock:` in `_handle_interaction()`, matching `_handle_mutation()` and `_handle_download()`.

### IN-09: `_write_session_summary()` omits `Media:` line despite counting `media` in `total_saved`

**Files modified:** `storage.py`
**Commit:** `75d231e` *(iteration 2)*
**Applied fix:** Added `f.write(f"Media:\n{self.stats['media']}\n\n")` immediately after `Fonts:` in `_write_session_summary()`. Verified with an explicit summary formatting check (`IN09_SUMMARY_OK`).

---

_Fixed: 2026-12-23T08:27:07Z_
_Fixer: the agent (gsd-code-fixer)_
_Iteration: 2_
