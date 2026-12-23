---
phase: 01
source: 01-REVIEW.md
review_commit: 9f985e5
review_path: C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md
fixed_at: 2026-12-23T06:52:52Z
fix_scope: critical_warning
iteration: 1
findings_in_scope: 4
fixed: 4
skipped: 0
status: all_fixed
---

# Phase 01: Code Review Fix Report

**Fixed at:** 2026-12-23T06:52:52Z
**Source review:** C:/Users/Naveen Jajra/browser_recorder/.planning/phases/01-capture-contract-lifecycle-test-bootstrap/01-REVIEW.md (`9f985e5`)
**Iteration:** 1
**Fix scope:** `critical_warning` (Info findings `IN-01..IN-09` intentionally left out of scope)

**Summary:**
- Findings in scope: 4
- Fixed: 4
- Skipped: 0

**Verification environment:**
- Per-finding syntax checks (`ast.parse`), targeted pytest runs, and headless mocked-widget smoke checks (`WR-01`, `WR-03`) executed inside an isolated git worktree (`gsd-reviewfix/01-5760-r2`, fast-forwarded to `main` at `4c445d6` and removed cleanly). Note that `test_record_cli_contract.py` and the `gui.py` smoke checks in the worktree preloaded the main checkout's pre-existing uncommitted `config.py` without copying or modifying `config.py`.
- Full post-merge verification ran in the **main checkout** (`C:/Users/Naveen Jajra/browser_recorder`, commit `4c445d6`):
  - `pytest -c pytest-recorder.ini`: **159 passed in 2.55s** (0 failed, 0 errors)
  - `python -m unittest test_recorder_unit.py`: **6 tests ran in 0.361s — OK**

## Fixed Issues

### WR-01: `gui.on_closing()` still tears down in reversed order (clears `recorded_hosts` and finalizes storage before stopping `BrowserManager`)

**Files modified:** `gui.py`
**Commit:** `55bb9ad`
**Applied fix:** Updated `on_closing()` to call `finalize_capture_session(self.recorder, self.browser_manager, self.storage, stop_browser=True, join_timeout=1.0)` when `self.recorder is not None` and log any `not res.ok` storage errors via `logger.error()`, falling back to `stop()` + `join(timeout=1.0)` when `self.recorder is None` and `self.browser_manager` is alive. Verified with a headless mocked-widget smoke check (`WR01_GUI_SMOKE_OK`).

### WR-02: `record_cli.py` shares `gui_msg_queue` with `NetworkRecorder` and never drains trailing `STATE=ERROR` after `--duration` or `bm.join()` (false-success exit `0`)

**Files modified:** `record_cli.py`, `recorder_tests/test_record_cli_contract.py`
**Commit:** `0d45078`
**Applied fix:** Separated `state_queue` (passed to `BrowserManager`) from `recorder_event_queue` (passed to `NetworkRecorder`), added `_drain_state_errors(state_queue)`, and ran `begin_drain()` -> `wait_for_inflight()` -> `bm.stop()` / `bm.join(timeout=10.0)` -> `_drain_state_errors(state_queue)` before calling `finalize_capture_session(..., stop_browser=False, drain_timeout=0.0, session_status_override=...)`. Trailing or queued `STATE=ERROR` events now force `session_status: "FAILED_RUNTIME"`, empty stdout, and exit `1`. Added `test_trailing_state_error_behind_gui_events_exits_1_failed_runtime`.

### WR-03: `gui.new_session()` lacks a re-entrancy guard and `poll_queues()` re-enables `btn_launch` while teardown is still in flight

**Files modified:** `gui.py`
**Commit:** `3cf42c4`
**Applied fix:** Stored `self.btn_new_session` and added `self._resetting_session` in `AppGUI.__init__()`. Guarded `new_session()` against re-entry while disabling `btn_launch`, `btn_start`, `btn_stop`, `btn_new_session`, and `cmb_mode` for teardown duration. Guarded `CLOSED` (and button re-enable in `ERROR`) handling in `poll_queues()` while `self._resetting_session` is `True`. Checked `prev_browser_manager.is_alive()` in `_reset_ui_for_new_session()` before clearing the Treeview or launching a new browser, restored controls cleanly on exit timeout, and caught `(RuntimeError, tk.TclError)` around `self.root.after(0, ...)`. Verified with a headless mocked-widget smoke check covering all four race scenarios (`WR03_GUI_SMOKE_OK`).

### WR-04: Fallback POST body handling drops `fallback_post_data*` on Path 2 (orphaning files in `handle_request_failed`) and never saves binary `post_data_buffer` in `handle_request_finished` Path 3

**Files modified:** `network_recorder.py`, `recorder_tests/test_correlation_integrity.py`
**Commit:** `4c445d6`
**Applied fix:** Added `_persist_fallback_request_body(txn, pw_id, raw_post)` to persist raw binary POST payloads off-lock strictly after transaction admission under `self.lock`. Removed the eager `storage.save_request_body()` call before Lock #2 in `handle_request_failed()`. In both `handle_request_finished()` and `handle_request_failed()` Path 2, fell back to `fallback_headers`, `fallback_frame_url`, `fallback_post_data`, and `fallback_post_data_sha256` when `pw_rec is None`, and persisted `raw_post` off-lock for admitted Path 2/Path 3 fallback transactions before `_finalize_txn(txn)`. Added `test_handle_request_finished_path3_saves_binary_post_data_buffer` and `test_path2_fallback_preserves_body_without_orphans` (covering finished Path 2, failed Path 2, and a `seal_and_flush()` race verifying zero orphan body files).

---

_Fixed: 2026-12-23T06:52:52Z_
_Fixer: the agent (gsd-code-fixer)_
_Iteration: 1_
