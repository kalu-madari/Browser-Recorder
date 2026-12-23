---
phase: 01-capture-contract-lifecycle-test-bootstrap
reviewed: 2026-12-23T06:46:53Z
depth: standard
files_reviewed: 11
files_reviewed_list:
  - browser_manager.py
  - gui.py
  - network_recorder.py
  - record_cli.py
  - recorder_tests/test_capture_lifecycle.py
  - recorder_tests/test_correlation_integrity.py
  - recorder_tests/test_record_cli_contract.py
  - recorder_tests/test_resource_classifier.py
  - recorder_tests/test_storage_contract.py
  - resource_classifier.py
  - storage.py
findings:
  critical: 0
  warning: 4
  info: 9
  total: 13
status: issues_found
---

# Phase 01: Code Review Report

**Reviewed:** 2026-12-23T06:46:53Z
**Depth:** standard
**Files Reviewed:** 11
**Status:** issues_found

## Summary

Adversarial post-fix review of the 11 files in scope, focusing on the 19 fixes committed in `f59f9f9..0b9124c` (covering `CR-01`, `WR-01..WR-09`, `IN-01..IN-05`, and `IN-07..IN-10`) and their surrounding lifecycle, concurrency, correlation, persistence, and CLI invariants.

**Verification & baseline checks:**
- Unit suite: `python -m pytest -c pytest-recorder.ini -q` passed (`156 passed in 2.08s`). (Note: bare `python -m pytest recorder_tests/` picks up `pyproject.toml` instead of `pytest-recorder.ini` and fails the two harness smoke assertions by design.)
- Lock ordering: Verified strictly acyclic across `NetworkRecorder.lock -> StorageManager.lock` and `NetworkRecorder.lock -> FrameRegistry.lock`. Neither `StorageManager` nor `FrameRegistry` references `NetworkRecorder` or each other.
- Off-lock Playwright IPC: Confirmed `request.timing`, `request.headers`, `request.response()`, `response.headers`, `response.status`, `response.status_text`, and `request.failure` are read outside `NetworkRecorder.lock` in `handle_request`, `handle_response`, `handle_request_finished`, and `handle_request_failed`.
- Necessity review: `~/.gemini/antigravity/gsd-core/references/necessity-review.md` is not present on this host, so `necessity:` is omitted from the frontmatter and no `necessity` category labels are emitted.

**Deferred items confirmed accurate (not flagged as new findings):**
- `IN-06`: Remaining global `config` singleton reads in `browser_manager.py` (lines 126, 192, 199, 206, 207, 214, 220, 223, 642, 688) remain explicitly deferred to Phase 4 (`REC-13`).
- `IN-10` (second sub-item): Off-UI-thread `stop_recording()` drain in `gui.py:227-241` remains intentionally deferred (`gui.update_stats()` stats snapshotting under `storage.lock` was implemented in `0b9124c`).

**Key remaining concerns:**
- No Critical regressions were found in the 19 committed fixes, and all core fixes resolved their stated root causes.
- **4 Warnings** remain in surrounding/adjacent paths: `gui.on_closing()` still uses the reversed teardown order that `WR-05` fixed in `gui.new_session()`; `record_cli.py` shares one queue for both browser state and recorder events with no post-loop/post-join `STATE=ERROR` drain (allowing false-success exit `0`); `gui.new_session()` lacks a re-entrancy guard and `CLOSED` re-enables `btn_launch` while teardown is still running; and Path 2/Path 3 fallback body handling in `network_recorder.py` drops `fallback_post_data*` on Path 2 (orphaning saved files in `handle_request_failed`) and never saves binary `post_data_buffer` on `handle_request_finished` Path 3.

## Narrative Findings (AI reviewer)

## Warnings

### WR-01: `gui.on_closing()` still tears down in reversed order (clears `recorded_hosts` and finalizes storage before stopping `BrowserManager`)

**File:** `gui.py:400-405`
**Issue:** `WR-05` (`b62a038`) updated `gui.new_session()` to use `finalize_capture_session()`, which stops and joins `BrowserManager` *before* calling `seal_and_flush()` and `storage.finalize()`. However, `on_closing()` still executes `self.stop_recording()` first and only then calls `self.browser_manager.stop()` and `join(timeout=1.0)`. When a user closes the GUI window during an active recording:
1. `self.stop_recording()` calls `seal_and_flush()` (clearing `recorder.recorded_hosts`) and `storage.finalize()` (writing `session.json` with `context_cookies: []`).
2. `BrowserManager`'s `finally` block (`browser_manager.py:517-532`) then runs against an empty `recorded_hosts` set in `main_chrome` mode (silently dropping all cookies), and in `isolated` mode assigns `self.recorder.storage.final_cookies` *after* `session.json` has already been written and finalized.
3. Any storage finalization error returned by `stop_recording()` is discarded without logging.

**Fix:** Use `finalize_capture_session()` in `on_closing()` (mirroring `new_session()`):
```python
    def on_closing(self):
        if self.recorder is not None:
            res = finalize_capture_session(
                self.recorder,
                self.browser_manager,
                self.storage,
                stop_browser=True,
                join_timeout=1.0,
            )
            if not res.ok:
                logger.error("Storage finalization failed on close: %s", "; ".join(res.storage_errors))
        elif self.browser_manager and self.browser_manager.is_alive():
            self.browser_manager.stop()
            self.browser_manager.join(timeout=1.0)
        self.root.destroy()
```

### WR-02: `record_cli.py` shares `gui_msg_queue` with `NetworkRecorder` and never drains trailing `STATE=ERROR` after `--duration` or `bm.join()` (false-success exit `0`)

**File:** `record_cli.py:92-101`, `record_cli.py:155-185`
**Issue:** `record_cli.py` passes the exact same `gui_msg_queue` to both `NetworkRecorder` (line 100) and `BrowserManager` (line 101). During the `--duration` loop (lines 155-170), only one queue item is popped per iteration. Once `time.monotonic() >= end_at`, the loop exits immediately into `finally:` -> `finalize_capture_session(...)` without draining any remaining `STATE` messages (either buffered behind a burst of `GUIEvent` objects or emitted by `BrowserManager` during teardown before `bm.join()` completes). If a mid-recording or teardown `{"type": "STATE", "state": "ERROR", ...}` message lands after the loop exits (or sits behind queued `GUIEvent` items when `end_at` elapses), `runtime_browser_error` stays `False`, `session.json` is written as `session_status: "OK"`, stdout prints the capture directory, and `record_cli.py` exits `0`.

**Fix:** Separate the browser state queue from the recorder event queue and drain `state_queue` after stopping/joining `BrowserManager` (before finalizing storage):
```python
    state_queue: queue.Queue = queue.Queue()
    recorder_event_queue: queue.Queue = queue.Queue()
    ...
    recorder = NetworkRecorder(storage, recorder_event_queue, cfg=cfg)
    bm = BrowserManager(recorder, state_queue, args.url, browser_mode=cfg.browser_mode, cfg=cfg)
    ...
    # After bm.stop() / bm.join() and before storage.finalize():
    while True:
        try:
            msg = state_queue.get_nowait()
        except queue.Empty:
            break
        if isinstance(msg, dict) and msg.get("type") == "STATE" and msg.get("state") == "ERROR":
            runtime_browser_error = True
            print(f"ERROR: {msg.get('error') or 'Browser error during recording'}", file=sys.stderr)
```
Note: either run `bm.stop()` + `bm.join()` before calling `finalize_capture_session(..., stop_browser=False)` (after `recorder.begin_drain()` + `wait_for_inflight()`), or pass an optional callback/status resolver into teardown so `session_status_override="FAILED_RUNTIME"` is preserved in `session.json`.

### WR-03: `gui.new_session()` lacks a re-entrancy guard and `poll_queues()` re-enables `btn_launch` while teardown is still in flight

**File:** `gui.py:65`, `gui.py:243-279`, `gui.py:318-323`
**Issue:** Multiple concurrency/state-machine races exist around `new_session()`:
1. The "New Session" button (line 65) is never stored on `self` or disabled during teardown, so double-clicking spawns multiple concurrent `wait_and_restart` daemon threads both invoking `_reset_ui_for_new_session`.
2. While `wait_and_restart` is running `finalize_capture_session(..., stop_browser=True, join_timeout=3.0)`, `BrowserManager` emits `STATE=CLOSED` before `seal_and_flush()` and `storage.finalize()` finish. `poll_queues()` (line 318) handles `CLOSED` by re-enabling `btn_launch` and `cmb_mode`. Clicking "Launch Browser" in that window starts a new session, and then the queued `self.root.after(0, ...)` callback from the old teardown wipes `self.tree` and calls `launch_browser()` again (popping `"Browser is already running."`).
3. If the old `BrowserManager` fails to exit within `join_timeout=3.0`, `_reset_ui_for_new_session()` (line 276) clears `self.tree` and calls `launch_browser()`, which aborts with `"Browser is already running."` while leaving `btn_launch` enabled and `cmb_mode` disabled.
4. If the window is destroyed before `wait_and_restart` finishes, `self.root.after(0, ...)` (line 263) raises `RuntimeError` / `tk.TclError` from the background thread.

**Fix:** Store `self.btn_new_session`, track `self._resetting_session = True` (disabling `btn_launch`, `btn_new_session`, `cmb_mode` for the duration of teardown), guard `CLOSED` handling in `poll_queues()` while `self._resetting_session` is `True`, check `browser_manager.is_alive()` in `_reset_ui_for_new_session()` before clearing the tree, and catch `(RuntimeError, tk.TclError)` around `self.root.after(0, ...)`.

### WR-04: Fallback POST body handling drops `fallback_post_data*` on Path 2 (orphaning files in `handle_request_failed`) and never saves binary `post_data_buffer` in `handle_request_finished` Path 3

**File:** `network_recorder.py:1072-1085`, `network_recorder.py:1142-1145`, `network_recorder.py:1184-1208`, `network_recorder.py:1301-1313`, `network_recorder.py:1371-1374`
**Issue:** There are two related inconsistencies in the fallback request-body paths (including `IN-04`):
1. In `handle_request_failed` (`network_recorder.py:1301-1313`), `self.storage.save_request_body(pw_id, raw_post)` is executed eagerly off-lock whenever `need_pw_fallback` is `True` — *before* knowing whether Path 2 correlation will succeed or whether the second lock re-check will drop the event due to `DRAINING`/`SEALED`. When Path 2 matches a CDP record while `pw_rec is None` (lines 1372-1374), `txn` sets `post_data=None, post_data_file=None, post_data_sha256=None`, silently discarding the just-extracted data and **orphaning the written file** in `request_bodies/`.
2. The same Path 2 drop happens in `handle_request_finished` (lines 1143-1145) when `pw_rec is None`: `fallback_post_data` and `fallback_post_data_sha256` are discarded.
3. In `handle_request_finished` Path 3 (`network_recorder.py:1184-1208`), `post_data_sha256` is populated from `raw_post` (line 1186), but `post_data_file` is hardcoded to `None` (line 1185) — unlike `handle_request` and `handle_request_failed` (`IN-04`), binary `post_data_buffer` payloads are never written to disk, leaving a hash in `manifest.jsonl` with no corresponding file.

**Fix:**
- In both `handle_request_finished` and `handle_request_failed` Path 2, fall back to `fallback_post_data` / `fallback_post_data_file` / `fallback_post_data_sha256` when `pw_rec is None`.
- Extract `raw_post` off-lock, decide whether the transaction is actually admitted (after the correlation lock in Path 2/Path 3), and only then persist `raw_post` via `storage.save_request_body(pw_id, raw_post)` off-lock before calling `_finalize_txn(txn)` (covering both `handle_request_finished` and `handle_request_failed` identically and eliminating eager orphan writes).

## Info

### IN-01: `save_dom_snapshot()` `int(snapshot_id)` guard accepts negative, zero, and whitespace-padded strings

**File:** `storage.py:222-232`
**Issue:** `IN-09` (`6631533`) wraps `int(record.snapshot_id)` in `try/except (TypeError, ValueError)`, which rejects `"not-a-number"`, but still accepts values like `"-1"` (producing `"-00001.html"`), `"0"`, `"000001\n"`, and `True` (`int(True) == 1`).
**Fix:** Require `isinstance(record.snapshot_id, str)` and `re.fullmatch(r"\d+", record.snapshot_id)` and `seq >= 1`.

### IN-02: `attach_cdp_response()` does not deduplicate identical `request_id` or skip unknown `request_id`

**File:** `network_recorder.py:816-820`
**Issue:** If CDP emits two `Network.responseReceived` events with the same timing fingerprint for the same `requestId`, `attach_cdp_response()` appends `request_id` to `self.cdp_timing_fps[fp]` a second time and increments `fp_duplicate_registrations`. `_match_cdp_by_fingerprint()` then finds two identical `cid`s, increments `fingerprint_collisions`, and produces a false `AMBIGUOUS_COLLISION` with duplicate sequence numbers `[seq, seq]`.
**Fix:** Guard `if request_id not in self.pending_cdp: return` (or check `if request_id in bucket: return` before incrementing `fp_duplicate_registrations` and appending).

### IN-03: `IN-08` duplicate-response guard does not cover `pw_id`s already popped by `handle_request_finished()`

**File:** `network_recorder.py:956`
**Issue:** Checking `if pw_id in self.pw_to_active: return` blocks duplicate `handle_response()` calls while the transaction is active, which covers the standard case. If a duplicate `handle_response()` were ever delivered *after* `handle_request_finished()` popped `pw_id` from `pw_to_active` while still `RECORDING`, it could match a *second* identical CDP request in `cdp_timing_fps` and create an orphaned `active_transactions` entry.
**Fix:** Optional defense-in-depth: track recently finalized `pw_id`s (e.g., a bounded `deque`/set cleared in `prepare_next_session`) or ignore `response` events for any `pw_id` absent from `pending_pw` when `pw_id` was previously correlated.

### IN-04: `handle_request_failed()` re-reads `request.failure` during navigation-failure bookkeeping

**File:** `network_recorder.py:1488`
**Issue:** Navigation failure bookkeeping reads `error=request.failure` directly instead of reusing the already-captured off-lock `failure_reason` local (line 1285).
**Fix:** Pass `error=failure_reason`.

### IN-05: `gui.launch_browser()` drains `gui_msg_queue` but not `gui_queue`

**File:** `gui.py:186-190`
**Issue:** When launching a new session, `gui_msg_queue` is drained, but `gui_queue` is not. Stale `GUIEvent` objects left over from a previous session can be consumed on the next `poll_queues()` tick and insert phantom rows into the cleared Treeview.
**Fix:** Drain `self.gui_queue` alongside `self.gui_msg_queue` in `launch_browser()`.

### IN-06: TOCTOU window between state/finalized checks and off-lock binary file writes

**File:** `network_recorder.py:735`, `network_recorder.py:856-858`, `network_recorder.py:1306-1311`, `network_recorder.py:1625-1628`
**Issue:** `handle_request()`, `handle_request_failed()`, `attach_cdp_websocket_frame()`, and `_finalize_response_body()` check `self.can_admit_new()` / `txn.finalized` before calling `storage.save_*()` off-lock. If `seal_and_flush()` runs concurrently in that narrow window, the binary file is written to disk (and recorded in `storage.last_write_result` / `storage_errors` if writing fails) even though the second lock check drops the manifest record or leaves `body_status: "UNAVAILABLE"`.
**Fix:** Inherent to keeping disk I/O off `NetworkRecorder.lock`; document the trade-off explicitly or serialize teardown against in-flight off-lock writers with a lightweight active-writer counter if strict post-seal disk silence is required.

### IN-07: Minor regression-test setup and coverage gaps

**File:** `recorder_tests/test_capture_lifecycle.py:337`, `recorder_tests/test_correlation_integrity.py:482-492`, `recorder_tests/test_record_cli_contract.py:211`
**Issue:**
- `test_handle_request_and_ws_frame_recheck_state_under_lock` calls `recorder2.begin_drain()` *before* `attach_cdp_websocket_frame()`, so it tests only the first lock check rather than a mid-handler transition between locks (unlike the `_RacingRequest` half above it).
- `test_duplicate_handle_response_for_correlated_pw_id_is_ignored` registers `cdp-r1` and `cdp-r2` on lines 482-485 only to clear `cdp_timing_fps` on line 492 and re-register `cdp-r1` (dead setup).
- `test_runtime_browser_error_exits_1_with_failed_runtime_summary` enqueues both `READY` and `ERROR` immediately on `start()`, so it does not exercise `ERROR` arriving behind `GUIEvent` bursts or near `--duration` expiry (`WR-02`).

**Fix:** Trigger `begin_drain()` from inside a fake `save_websocket_frame` / payload hook, drop the redundant setup lines in `test_duplicate_handle_response_for_correlated_pw_id_is_ignored`, and add a CLI test covering a delayed/trailing `STATE=ERROR` behind queued `GUIEvent`s.

### IN-08: Unsynchronized `storage.final_cookies` write and `interaction_counter` increment in `browser_manager.py`

**File:** `browser_manager.py:521`, `browser_manager.py:532`, `browser_manager.py:1003`
**Issue:** `self.recorder.storage.final_cookies` is assigned without holding `storage.lock` (safe only when `BrowserManager` is joined before `storage.finalize()`, which `gui.on_closing()` currently violates — see `WR-01`). Separately, `_handle_interaction()` increments `self.interaction_counter` outside `self.recorder.lock` (line 1003), whereas `_handle_download()` (line 878) and `_handle_mutation()` (line 935) increment it inside the lock.
**Fix:** Wrap `self.recorder.storage.final_cookies = ...` in `with self.recorder.storage.lock:` (respecting `NetworkRecorder.lock -> StorageManager.lock` ordering by keeping it outside `self.recorder.lock`) and move `self.interaction_counter += 1` inside `with self.recorder.lock:` in `_handle_interaction()`.

### IN-09: `_write_session_summary()` omits `Media:` line despite counting `media` in `total_saved`

**File:** `storage.py:814-825`
**Issue:** Pre-existing omission: `total_saved` sums `self.stats['media']`, while the formatted text prints `HTML`, `JavaScript`, `CSS`, `JSON/API`, `Images`, `Fonts`, and `Other` without a `Media:` row.
**Fix:** Add `f.write(f"Media:\n{self.stats['media']}\n\n")` after `Fonts:`.

---

_Reviewed: 2026-12-23T06:46:53Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: standard_
