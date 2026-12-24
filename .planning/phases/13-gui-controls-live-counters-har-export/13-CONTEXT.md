# Phase 13: GUI Controls, Live Counters & HAR Export - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Bring desktop operator parity to `gui.py`: v2.0 capture controls (`GUI-01`), non-blocking live v2.0 stream counters (`GUI-02`), and background **Export HAR…** (`GUI-03`).

</domain>

<decisions>
## Implementation Decisions

### Capture Settings Layout (`GUI-01`)
- **D-01:** Add a compact row below `dir_frame` containing:
  - `Screenshots:` combobox (`off | navigation | interaction | interval`, bound to `self.screenshot_mode_var`)
  - `Format:` combobox (`jpeg | png`, bound to `self.screenshot_format_var`)
  - `Dialogs:` combobox (`auto | observe_cdp | auto_safe | accept | dismiss`, bound to `self.dialog_policy_var`)
  - `Options…` button opening a modal `tk.Toplevel` with checkboxes for all v2.0 stream toggles (`enable_console_capture`, `enable_dialog_capture`, `enable_web_storage_capture`, `enable_indexeddb_capture`, `enable_cache_storage_capture`, `enable_live_cookies`, `enable_sse_capture`, `enable_worker_capture`, `enable_messaging_capture`, `enable_webrtc_capture`, `enable_timing_capture`, `enable_env_metadata`) and `max_indexeddb_size` MB / `max_screenshots` spin/entry fields.
- **D-02:** Apply selected settings onto `self.cfg` (via `dataclasses.replace(self.cfg, ...)`, never mutating global `config`) before launching/starting, and disable the controls while recording/stopping/launching.

### Live v2.0 Stream Counters (`GUI-02`)
- **D-03:** Add `BrowserManager.get_stream_counters(self) -> Dict[str, int]` returning a plain integer snapshot dict (`console`, `dialogs`, `web_storage`, `indexeddb`, `cache_storage`, `cookies`, `sse`, `workers`, `messaging`, `webrtc`, `screenshots`, `timing`) without acquiring `NetworkRecorder.lock`.
- **D-04:** Display a second compact monospace line inside `stats_frame` (`self.lbl_stream_stats`) updated on the existing Tk poll loop (`update_stats()`), zero background `root.after` calls.

### Export HAR… (`GUI-03`)
- **D-05:** Add **Export HAR…** button in `top_frame`:
  - Uses `self._last_capture_dir` (recorded on `RECORDING_STOPPED` / finalize) if set and exists; otherwise prompts `filedialog.askdirectory(...)` to choose a capture dir.
  - Prompts `filedialog.asksaveasfilename(defaultextension=".har", ...)` for output path.
  - Runs `har_exporter.export_capture_to_har()` in a daemon `threading.Thread`, emitting `{"type": "STATE", "state": "HAR_EXPORT_DONE", ...}` or `{"type": "STATE", "state": "HAR_EXPORT_ERROR", ...}` onto `self.gui_msg_queue` via `_put_control()`.
  - Main thread handles the message inside `poll_queues()` showing `messagebox.showinfo` / `messagebox.showerror` and re-enabling the button.

### Agent's Discretion
- Exact layout widths/padding keeping `1100x700` clean without clipping.
- Keeping `test_gui_async_ux.py`'s invariant (`test_gui_source_has_no_background_root_after_or_on_eviction`) strictly honored!

</decisions>

<canonical_refs>
- `.planning/REQUIREMENTS.md` — `GUI-01`..`GUI-03`
- `gui.py` — `AppGUI`, `setup_ui()`, `update_stats()`, `poll_queues()`, `_put_control()`
- `browser_manager.py` — stream counters
- `har_exporter.py` — `export_capture_to_har()`
- `recorder_tests/test_gui_async_ux.py` — strict async UX invariants

</canonical_refs>

<code_context>
- `BrowserManager` already tracks integer counters (`_console_counter`, `_dialog_counter`, `_storage_event_counter`, `_idb_counter`, `_cookie_event_counter`, `_sse_counter`, `_worker_counter`, `_messaging_counter`, `_webrtc_counter`, `_ss_counter`, `_timing_counter`) — exposing a read-only `get_stream_counters()` snapshot is trivial and lock-free!
- `gui.py` already polls `self.gui_msg_queue` cleanly on the Tk main thread — adding `HAR_EXPORT_DONE` / `HAR_EXPORT_ERROR` reuses the exact established pattern.

</code_context>

<specifics>
- Separate `_web_storage_counter` and `_cache_storage_counter` cleanly (or track `_cache_storage_counter` alongside `_storage_event_counter`) so `web_storage` and `cache_storage` display distinct counts!
- Never call `tk.*` or `root.after` from the HAR export background thread.

</specifics>

<deferred>
None.
</deferred>

---

*Phase: 13-GUI Controls, Live Counters & HAR Export*
*Context gathered: 2026-12-24*
