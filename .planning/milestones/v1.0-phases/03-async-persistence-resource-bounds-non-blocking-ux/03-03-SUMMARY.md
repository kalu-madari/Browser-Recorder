---
phase: 03-async-persistence-resource-bounds-non-blocking-ux
plan: 03
subsystem: gui-async-ux
tags: [tkinter, bounded-queues, deque-eviction, async-stop, async-close, new-session-gating, snapshot-cookies]
status: complete
requires:
  - phase: 03-async-persistence-resource-bounds-non-blocking-ux
    plan: 02
    provides: BrowserManager.snapshot_cookies(), _priority_commands(32), control_queue(256), ui_event_queue(4096), dropped_ui_events, and finalize_capture_session(stop_browser=False)
provides:
  - Bounded AppGUI queues (gui_queue maxsize=4096, gui_msg_queue maxsize=256) with terminal-state-preserving _put_control() helper
  - O(1) collections.deque Treeview eviction (_tree_order paired with tree_item_map, capped at 2,000 rows, cleared on New Session) and dropped_ui_events display in update_stats()
  - Non-blocking Stop, browser ERROR/CLOSED transition, New Session, and Window Close daemon coordinator workers delivering completions exclusively over gui_msg_queue (zero root.after() or Tk widget calls from background threads)
  - Precedence guards using `continue` on late RECORDING_STOPPED messages and immediate return on NEW_SESSION_READY when closing, plus full _stop_thread / prev_worker / prev_bm exit gating and 15.0s close deadline with poll timer cancellation
  - Headless-safe AST/cookie-thread checks and Tk GUI async UX test suite recorder_tests/test_gui_async_ux.py (9 tests)
affects:
  - Phase 3 completion (SAF-04 and SAF-08 satisfied; manual Windows desktop visual responsiveness sign-off remains per 03-VALIDATION.md)
tech-stack:
  added: []
  patterns:
    - Terminal-state-preserving bounded control queue helper (_put_control)
    - Daemon coordinator threads delivering RECORDING_STOPPED / NEW_SESSION_READY / READY_TO_DESTROY solely via gui_msg_queue
    - Loop `continue` precedence guard in poll_queues() so trailing terminal states process in the same tick
    - O(1) FIFO deque eviction (_tree_order) paired with tree_item_map
    - Defense-in-depth close deadline + root.after_cancel() timer teardown
key-files:
  created:
    - recorder_tests/test_gui_async_ux.py
  modified:
    - gui.py
key-decisions:
  - "Used `continue` (not `return`) inside poll_queues() when suppressing late RECORDING_STOPPED during _closing or _resetting_session so NEW_SESSION_READY or READY_TO_DESTROY queued behind it executes in the same tick."
  - "Guarded start_recording() and launch_browser() against _stopping/_resetting_session/_closing, and guarded WAITING_FOR_CHROME_DEBUG/CONNECTING_CHROME/READY against late arrival during reset/close."
  - "Included _format_saved_summary() on clean RECORDING_STOPPED to surface capture_dir plus non-zero dropped_ui_events and dropped_bodies."
metrics:
  tasks: 2
  commits: 2
  completed: "2026-12-23"
actuals:
  tokens: 13569
  tasks: 2
  commits: 2
  plan_head_before: 6bfe00261eaae1f4ad39193f3af62e1a28b69ef7
  plan_head_after: 9199544ef051f2e2a8d7f931ede8d1b87b17f31d
---

# Phase 03 Plan 03: Bounded GUI Queues, O(1) Deque Eviction & Non-Blocking Async UX Summary

**Hardened `gui.py` with bounded `gui_queue(4096)` / `gui_msg_queue(256)`, `O(1)` `collections.deque` Treeview eviction with `dropped_ui_events` reporting, and fully non-blocking async Stop / `ERROR` / `CLOSED` / New Session / Close state transitions delivering all worker completions strictly via `gui_msg_queue`.**

## Performance

- **Tasks:** 2/2 complete
- **Files created:** 1 (`recorder_tests/test_gui_async_ux.py`)
- **Files modified:** 1 (`gui.py`)
- **Tests passing:**
  - `pytest -c pytest-recorder.ini -x`: **287 passed in 21.48s** (includes 9 tests in `recorder_tests/test_gui_async_ux.py`)
  - `python -m unittest test_recorder_unit.py -v`: **6 passed in 0.362s**

## Task Commits

1. **Task 1 — `d76309d`**: `feat(03-03): bound GUI queues, O(1) deque eviction, and async Stop/New Session/Close`
   - Bounded `self.gui_queue = queue.Queue(maxsize=4096)` and `self.gui_msg_queue = queue.Queue(maxsize=256)` with terminal-state-preserving `_put_control()` helper (`ERROR`, `CLOSED`, `RECORDING_STOPPED`, `NEW_SESSION_READY`, `READY_TO_DESTROY`).
   - Added `_stopping`, `_stop_thread`, `_resetting_session`, `_closing`, `_destroyed`, `_poll_after_id`, `_close_deadline`, `_max_tree_rows = 2000`, and `_tree_order = deque()`.
   - Replaced synchronous Stop, `ERROR`/`CLOSED`, New Session, and Close with daemon coordinator workers (`_stop_worker`, `_new_session_worker`, `_close_worker`) communicating exclusively via `gui_msg_queue` (zero `root.after()` or Tk widget accesses off the main thread).
   - Added `continue` precedence guard on `RECORDING_STOPPED` when `_closing` or `_resetting_session` is True, immediate return guard in `_reset_ui_for_new_session()` when `_closing` is True, full `_stop_thread` / `prev_bm` / `prev_worker` / `finalize_res.ok` gating before auto-launch, and `15.0s` close deadline with `_finish_destroy()` canceling `_poll_after_id`.
   - Replaced `O(N)` `min(self.tree_item_map.keys())` eviction with `O(1)` `deque.popleft()` eviction; surfaced `UI Dropped: {dropped}` in `update_stats()` and saved drop metrics in `_format_saved_summary()`.
2. **Task 2 — `9199544`**: `test(03-03): add GUI async UX, bounded queue, and deque eviction test suite`
   - Added `recorder_tests/test_gui_async_ux.py` (9 tests: headless static AST/eviction check, `_put_control` terminal preservation, Playwright-thread `snapshot_cookies()` under saturated `command_queue`, bounded queues + 2,500-row `deque` eviction + `UI Dropped: 5`, non-blocking Stop + `continue` precedence guards for `_resetting_session` and `_closing`, parametrized `ERROR`/`CLOSED` async stop, `new_session()` full exit/ok/`_closing` gating, and non-blocking re-entrancy-guarded `on_closing()` with timer cancellation).

## Verification Results

- Task 1:
  - `python -m unittest test_recorder_unit.py -v` -> **6 passed in 0.683s** (pre-existing minor `ResourceWarning`s from unclosed lazy handles in tests that skip `seal_and_flush()`/`finalize()`)
  - Static check: zero `min(self.tree_item_map.keys())`, zero `root.after` inside `_stop_worker` / `_new_session_worker` / `_close_worker` -> `STATIC_CHECKS_OK`
- Task 2 (full Phase 3 verification gate):
  - `pytest -c pytest-recorder.ini -x` -> **287 passed in 21.48s**
  - `python -m unittest test_recorder_unit.py -v` -> **6 passed in 0.362s**
- Line endings verified:
  - `gui.py`: **CRLF** (`crlf=760, lf_only=0`)
  - `recorder_tests/test_gui_async_ux.py`: **LF** (`crlf=0, lf_only=522`)
- Repo boundary check: zero edits to `config.py`, `README.md`, `.planning/REQUIREMENTS.md`, `.planning/STATE.md`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `replay/`, `captures/`, or `user_data/`.

## Deviations from Plan

None - plan executed as specified (incorporating the `continue` precedence guard in `poll_queues()` so trailing terminal messages queued behind `RECORDING_STOPPED` process in the same tick, plus defensive `_stop_thread`/`_closing` guards on `launch_browser()`, `start_recording()`, and late startup state messages).

## Manual Verification Note

Per `03-VALIDATION.md`, desktop visual sign-off remains a manual step: run `python main.py`, start recording on a busy page, click **Stop Recording** and **New Session**, and confirm the Tk window remains draggable and control states transition smoothly without freezing.

## Known Stubs

None.

## Self-Check: PASSED

- Verified created file exists: `recorder_tests/test_gui_async_ux.py`.
- Verified modified file exists: `gui.py`.
- Verified commits exist in HEAD history: `d76309d`, `9199544`.
- Verified `pytest -c pytest-recorder.ini -x` (287 passed) and `python -m unittest test_recorder_unit.py -v` (6 passed).
- Verified exact CRLF/LF line endings and repo-boundary compliance.
