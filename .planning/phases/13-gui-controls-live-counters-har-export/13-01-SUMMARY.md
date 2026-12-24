---
phase: 13-gui-controls-live-counters-har-export
plan: 01
subsystem: gui
tags: [gui, tkinter, har-export, counters, async]
requires:
  - phase: 12-stop-time-snapshots-cli-docs
    provides: Pre-drain stop snapshots and HAR export CLI parity
provides:
  - Separate _cache_storage_counter and lock-free BrowserManager.get_stream_counters()
  - Compact v2.0 settings row + Options... modal dialog in gui.py (non-mutating dataclasses.replace)
  - Live v2.0 stream counter line (lbl_stream_stats) updated on existing Tk poll tick
  - Background Export HAR... button emitting HAR_EXPORT_DONE / HAR_EXPORT_ERROR via gui_msg_queue
  - Unit and Tk-safe test coverage in recorder_tests/test_gui_v3_controls.py
affects: [phase-14, phase-15, phase-16, phase-17]
tech-stack:
  added: []
  patterns:
    - Lock-free integer counter snapshot read by Tk poll tick
    - Daemon worker thread communicating completion/error exclusively through _put_control()
key-files:
  created:
    - recorder_tests/test_gui_v3_controls.py
  modified:
    - browser_manager.py
    - gui.py
key-decisions:
  - "Separated _cache_storage_counter from _storage_event_counter so web_storage and cache_storage display distinct counts"
  - "Applied all GUI capture settings via dataclasses.replace(self.cfg, ...) without mutating global config singleton"
  - "Added HAR_EXPORT_DONE and HAR_EXPORT_ERROR to _TERMINAL_CONTROL_STATES so completion messages are never dropped when control_queue is full"
  - "Updated lbl_stream_stats on the existing 50 ms poll_queues() tick (comparing snapshot tuples to skip redundant Tk redraws)"
requirements-completed: [GUI-01, GUI-02, GUI-03]
duration: 12min
completed: 2026-12-24
---

# Phase 13 Plan 01: GUI Controls, Live Counters & HAR Export Summary

**Added compact v2.0 capture controls + `Options…` modal (`GUI-01`), lock-free live v2.0 stream counters (`GUI-02`), and background **Export HAR…** (`GUI-03`) to `gui.py` while keeping all async UX invariants intact.**

## Accomplishments
- **`browser_manager.py`**:
  - Added distinct `self._cache_storage_counter` (incremented inside `_capture_cache_storage()` instead of sharing `_storage_event_counter`).
  - Added lock-free `BrowserManager.get_stream_counters() -> Dict[str, int]` returning integer snapshots for all 12 streams (`console`, `dialogs`, `web_storage`, `indexeddb`, `cache_storage`, `cookies`, `sse`, `workers`, `messaging`, `webrtc`, `screenshots`, `timing`) without acquiring `NetworkRecorder.lock`.
- **`gui.py`**:
  - Added compact `v2_frame` row below `dir_frame` with `Screenshots`, `Format`, and `Dialogs` comboboxes plus `Options…` modal (`tk.Toplevel`) containing checkboxes for all 12 v2.0 stream toggles and `max_screenshots` / `max_indexeddb_size` (MB) limits.
  - Added `_sync_cfg_from_controls()` (via `dataclasses.replace(self.cfg, ...)`, never mutating global `config`) called before `launch_browser()` and `start_recording()`, plus `_set_settings_enabled(bool)` disabling controls while launching/recording/stopping/resetting/closing.
  - Added `self.lbl_stream_stats` compact monospace line inside `stats_frame`, updated on the existing `poll_queues()` tick (and inside `update_stats()`) using snapshot-equality skipping.
  - Added **Export HAR…** button (`self.btn_export_har`) in `top_frame` using `self._last_capture_dir` (captured on `RECORDING_STOPPED`) or `filedialog.askdirectory`, running `export_capture_to_har()` in a daemon thread (`_har_export_worker`) emitting `HAR_EXPORT_DONE` / `HAR_EXPORT_ERROR` onto `gui_msg_queue` (zero `root.after` or Tk access from workers).
- **`recorder_tests/test_gui_v3_controls.py`**:
  - Added 6 tests verifying AST worker safety, lock-free `get_stream_counters()` and distinct `cache_storage` vs `web_storage`, counter formatting, non-mutating `_sync_cfg_from_controls()`, widget enable/disable + `_last_capture_dir` capture, and background HAR export `DONE`/`ERROR` signaling.

## Verification
- Full suite (`pytest -c pytest-recorder.ini -q`): 495 passed, 1 failure (missing `session_status` argument in new test fixture in `test_gui_v3_controls.py`).
- Fixed `test_gui_v3_controls.py` to pass `session_status="stopped"` and re-ran `recorder_tests/test_gui_v3_controls.py` + `recorder_tests/test_gui_async_ux.py`: **19 passed, 1 skipped** (transient local Windows `init.tcl` skip on a single `tk.Tk()` fixture; all 14 `test_gui_async_ux.py` tests passed in the full run).

## Deviations from Plan
None — all tasks executed as specified in `13-01-PLAN.md` and `13-CONTEXT.md`.

## Next Phase Readiness
Phase 13 is complete. Ready for Phase 14 (Content-Addressed Deduplication: `DED-01`..`DED-03`).
