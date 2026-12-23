---
phase: 03-async-persistence-resource-bounds-non-blocking-ux
reviewed: 2026-12-23T09:42:00Z
depth: deep
diff_range: 4f5d2fc..9199544
requested_range: 4dbc633..9199544
files_reviewed: 16
files_reviewed_list:
  - config.py
  - models.py
  - storage.py
  - persistence_worker.py
  - network_recorder.py
  - browser_manager.py
  - record_cli.py
  - gui.py
  - recorder_tests/test_persistence_worker.py
  - recorder_tests/test_resource_bounds.py
  - recorder_tests/test_gui_async_ux.py
  - recorder_tests/test_storage_contract.py
  - recorder_tests/test_correlation_integrity.py
  - recorder_tests/test_capture_lifecycle.py
  - recorder_tests/test_record_cli_contract.py
  - test_recorder_unit.py
findings:
  critical: 0
  high: 4
  medium: 7
  low: 5
  info: 6
  total: 22
status: issues_found
---

# Phase 03: Code Review Report

**Reviewed:** 2026-12-23T09:42:00Z
**Depth:** deep (cross-file concurrency, lock ordering, accounting, and lifecycle trace)
**Commit Range:** `4f5d2fc..9199544` (includes `4dbc633`, which introduced the Phase 3 `config.py`, `models.py`, and `storage.py` changes; unstaged `config.py` WIP hunks excluded)
**Files Reviewed:** 16
**Status:** issues_found

## Summary

Phase 03 cleanly establishes the core concurrency invariants: `PersistenceWorker._cond` is never held across any `StorageManager` call, `NetworkRecorder.lock` is never held across disk I/O or `drain_and_stop()`, `StorageManager.lock` never acquires `NetworkRecorder.lock` or `PersistenceWorker._cond`, `BrowserManager` never executes a blocking `command_queue.put()` on the Playwright thread and drains `_priority_commands` ahead of every command item, `snapshot_cookies()` runs before `seal_and_flush()` clears `recorded_hosts`, and `gui.py` worker threads never touch Tk widgets or call `root.after()`.

However, adversarial tracing uncovered **4 high-severity**, **7 medium-severity**, **5 low-severity**, and **6 info** defects — primarily around:
- Response body staging vs. `seal_and_flush()`/`handle_page_close()` overwriting `PENDING` to `UNAVAILABLE` (orphaning saved files on disk and writing false manifest rows).
- Terminal control-state eviction dropping messages under contention in `_put_control()` (plus unread `BrowserManager._pending_terminal_state` and missing latch in `gui.py`).
- `gui.py` `new_session()` silently swallowing exceptions from `finalize_capture_session()`.
- `wait_for_inflight()` returning `True` after `handle_request_finished()`/`handle_request_failed()` pop a transaction and before `_finalize_txn()` submits it.
- Cross-session races/collisions in `gui.py` (`RECORDING_STOPPED` lacking a session token, `start_recording()` not clearing the Treeview after `prepare_next_session()` resets `seq_counter = 0`), missing `Size` column population under async persistence, WS/request-body drop metric inconsistencies, and minor leaks/timeout mismatches.

## Verified Invariants

- **Lock ordering:** Verified via call-site audit (`git grep` + full-file read) that every `storage.*` and `worker.*` call in `network_recorder.py` and every `self.storage.*` call in `persistence_worker.py` runs strictly outside `NetworkRecorder.lock` and `PersistenceWorker._cond`. `storage.py` never imports or acquires either lock. `FrameRegistry.lock` is always a leaf lock (`NetworkRecorder.lock -> FrameRegistry.lock`).
- **Playwright-thread safety (`browser_manager.py`):** All enqueues inside `browser_manager.py` go through `_enqueue_command()`, which always uses `put_nowait()` when `threading.current_thread() is self` or `timeout <= 0`. `_drain_commands()` drains `_priority_commands` at entry and before every `command_queue.get_nowait()`.
- **`snapshot_cookies()` scoping:** `_collect_cookies_now()` reads `self.recorder.recorded_hosts` under `self.recorder.lock`, releases the lock before calling `self.context.cookies()`, and only stores cookies matching `recorded_hosts` when `self._cdp_attached` is `True`.
- **GUI thread safety:** `_stop_worker`, `_new_session_worker`, and `_close_worker` contain zero Tk widget accesses and zero `root.after()` calls.
- **`post_data_sha256` contract:** Preserving `post_data_sha256` when full bytes were read and hashed before queue `TOO_LARGE` / `QUEUE_OVERFLOW` / `FAILED_WRITE`, while setting `post_data_sha256 = None` when exceeding `max_request_body_size`, matches the explicit tests in `recorder_tests/test_persistence_worker.py:203-211` and `recorder_tests/test_resource_bounds.py:456-581`.

---

## Narrative Findings (AI reviewer)

### High Issues

#### H-01: `seal_and_flush()` and `handle_page_close()` overwrite `PENDING` to `UNAVAILABLE` for already-staged response bodies, orphaning saved files

**Severity:** `high`
**File:** `network_recorder.py:651-659`, `network_recorder.py:873-880` (interacts with `persistence_worker.py:422-427`)
**Issue:** When `handle_response()` accepts a `stage_resource` task, `txn.body_status` remains `BodyStatus.PENDING.value` and `txn.sequence` is added to `self._staged_body_seqs` (`network_recorder.py:1235`). If `seal_and_flush()` or `handle_page_close()` subsequently flushes that in-flight transaction before `requestfinished` arrives, both unconditionally overwrite `txn.body_status` to `BodyStatus.UNAVAILABLE.value` and discard `txn.sequence` from `self._staged_body_seqs`. When `PersistenceWorker._execute_task("finalize_transaction")` runs (`persistence_worker.py:422-427`), `BodyStatus.UNAVAILABLE.value` is in `_EXPLICIT_TERMINAL_BODY_STATUSES`, so the already-saved `ResourceRecord` popped from `self._staged_resources` is discarded. The file remains orphaned in `resources/` while `manifest.jsonl` falsely reports `"body_status": "UNAVAILABLE", "resource": null`.
**Fix:**
```python
# In seal_and_flush() (network_recorder.py:653) and handle_page_close() (network_recorder.py:874):
if txn.body_status == BodyStatus.PENDING.value and txn.sequence not in self._staged_body_seqs:
    txn.body_status = BodyStatus.UNAVAILABLE.value
```
Apply the same guard to `self._staged_body_seqs.discard(txn.sequence)` only after snapshotting (already safe under `self.lock` once `txn.body_status` stays `PENDING`).

---

#### H-02: `_put_control()` can silently drop evicted terminal states under contention; `gui.py` has no latch and `BrowserManager._pending_terminal_state` is never read

**Severity:** `high`
**File:** `browser_manager.py:124-168`, `gui.py:27-62`
**Issue:** When `control_queue` is full and a terminal state is emitted, both `_put_control()` implementations pop items into `evicted` until encountering a single non-terminal item, drop it, and `break`. During the unlocked window between `get_nowait()` and re-enqueueing `evicted`, another producer thread (`_stop_worker`, `_new_session_worker`, `_close_worker`, or `BrowserManager`) can fill the freed slot(s). The re-enqueue loop then hits `except queue.Full: break` and silently discards all remaining evicted terminal states (`ERROR`, `CLOSED`, `RECORDING_STOPPED`, `NEW_SESSION_READY`, `READY_TO_DESTROY`). In addition:
1. `gui.py`'s `_put_control()` has no fallback latch when the final `control_q.put_nowait(msg)` fails — dropping `RECORDING_STOPPED` or `NEW_SESSION_READY` leaves `_stopping=True` or `_resetting_session=True` permanently with all buttons disabled until window close.
2. `BrowserManager._pending_terminal_state` (`browser_manager.py:114,163`) is written when `control_queue` is full of terminal items, but is never read or drained anywhere in the repository.
3. Breaking after the first non-terminal item and re-appending `evicted` at the tail reorders earlier terminal items behind remaining unread non-terminal items.
**Fix:** Wrap terminal-state fallback storage in a lock-protected `deque` (never relying on `queue.Queue` drain/re-insert without a lock):
```python
# In AppGUI:
self._terminal_control_lock = threading.Lock()
self._pending_terminal_msgs = deque()

# In _put_control / poll_queues():
# On queue.Full for terminal states, append to _pending_terminal_msgs under lock,
# and drain _pending_terminal_msgs at the start of poll_queues().
```
Similarly, have `BrowserManager.drain_pending_terminal_state()` return and clear `self._pending_terminal_state` and poll it in `gui.py:poll_queues()` and `record_cli.py`.

---

#### H-03: `gui.py` `new_session()` silently swallows `finalize_capture_session()` exceptions

**Severity:** `high`
**File:** `gui.py:454-478`, `gui.py:484-503`
**Issue:** Inside `_new_session_worker()`, if `finalize_capture_session()` raises an exception, it is only logged via `logger.exception(...)`; `finalize_res` stays `None` and no `"error"` key is placed in the `NEW_SESSION_READY` message. `_reset_ui_for_new_session()` only checks `if finalize_res is not None and not finalize_res.ok:`, so it proceeds as if finalization succeeded — clearing the Treeview and launching a new session while hiding unfinalized/corrupted session storage. By contrast, `_stop_worker()` (`gui.py:330-341`) captures `error_text = str(exc)` and reports `Storage ERROR`.
**Fix:**
```python
# In _new_session_worker():
error_text = None
if recorder is not None:
    try:
        finalize_res = finalize_capture_session(...)
    except Exception as exc:
        error_text = str(exc)
        logger.exception("New session finalization failed: %s", exc)
# Include "error": error_text in NEW_SESSION_READY, and in _reset_ui_for_new_session():
if (finalize_res is not None and not finalize_res.ok) or msg_error:
    err_msg = ("; ".join(finalize_res.storage_errors) if finalize_res and finalize_res.storage_errors else msg_error) or "Storage finalization failed"
    self._last_error = err_msg
    self.lbl_browser_status.config(text="Browser: Storage ERROR", fg="#f44336")
    self.lbl_stats.config(text=f"Storage error: {self._last_error}")
    self.btn_launch.config(state=tk.NORMAL)
    self.cmb_mode.config(state="readonly")
    return
```

---

#### H-04: `wait_for_inflight()` returns `True` while `handle_request_finished()` / `handle_request_failed()` are still finalizing popped transactions

**Severity:** `high`
**File:** `network_recorder.py:628-638`, `network_recorder.py:1628-1807`, `network_recorder.py:1875-2017`, `network_recorder.py:780-782`
**Issue:** `wait_for_inflight()` only checks `not self.active_transactions and not self.pending_cdp and not self.pending_pw`. Both `handle_request_finished()` (lines 1628–1630) and `handle_request_failed()` (lines 1875–1877) pop `txn` out of `active_transactions` and `pw_to_active` *before* running `request.response()`, `_finalize_response_body()`, and `_finalize_txn()` (which submits `finalize_transaction` off-lock). If `seal_and_flush()` runs during that window (for example: direct `NetworkRecorder.stop_recording()`, `finalize_capture_session(stop_browser=False)` when `snapshot_cookies()` times out, or `handle_page_close()` racing `seal_and_flush()`), `worker.drain_and_stop()` closes the worker and the in-flight handler's subsequent `submit()` fails with `CLOSED` — dropping the transaction and latching a sticky `FAILED_STORAGE` error.
**Fix:** Add an `_inflight_submissions` integer counter guarded by `self.lock`. Increment it in the same lock acquisition that pops `txn` from `active_transactions`/`pending_pw` (and in `handle_page_close()` before releasing `self.lock`), decrement it in a `finally:` block after `_finalize_txn()` / `submit_storage_task()` returns, and include `self._inflight_submissions == 0` in `wait_for_inflight()`.

---

### Medium Issues

#### M-01: Late `RECORDING_STOPPED` carries no session token and can clobber Session 2 UI state

**Severity:** `medium`
**File:** `gui.py:333-342`, `gui.py:348-388`, `gui.py:536-541`
**Issue:** If `_stop_worker()` calls `_put_control(..., {"state": "RECORDING_STOPPED", ...})` just after `_new_session_worker()`'s `stop_thread.join(timeout=35.0)` times out (or after `launch_browser()` drains `gui_msg_queue` for Session 2), the stale `RECORDING_STOPPED` has no `session_id`/`storage` guard. `poll_queues()` and `_handle_recording_stopped()` apply it to Session 2 — overwriting stats with Session 1's summary, disabling `btn_stop`, and re-enabling `btn_start` while Session 2 is recording.
**Fix:** Include `"storage": storage` (or a monotonic `session_gen` integer) in `RECORDING_STOPPED` and ignore it in `_handle_recording_stopped()` when `msg.get("storage") is not self.storage` (or `session_gen != self._session_gen`).

---

#### M-02: `gui.py` `start_recording()` does not clear the Treeview on Stop → Start with the same browser — sequence collisions hide Session 2 rows

**Severity:** `medium`
**File:** `gui.py:274-292`, `gui.py:644-691`, `network_recorder.py:827`
**Issue:** When starting a second recording session on the same running browser, `prepare_next_session()` resets `self.seq_counter = 0`. `gui.py:start_recording()` does not clear `self.tree`, `self.tree_item_map`, or `self._tree_order`, so Session 2's `STARTED` events hit `if txn.sequence not in self.tree_item_map:` (`gui.py:653`) and are silently skipped while `UPDATED`/`COMPLETED` overwrite Session 1's old rows. Additionally, `prepare_next_session()` runs directly on the Tk main thread and can block for up to 30s if a prior worker failed to exit.
**Fix:** Clear `self._tree_order`, `self.tree_item_map`, and all `self.tree.get_children()` inside `start_recording()` immediately after `prepare_next_session(new_storage)`. Consider guarding `prev_worker.is_alive()` before blocking the Tk thread.

---

#### M-03: `GUIEvent(type="COMPLETED")` is emitted before `PersistenceWorker` attaches `txn.resource`, leaving the Treeview `Size` column always blank

**Severity:** `medium`
**File:** `network_recorder.py:2075-2108`, `gui.py:672-676`, `persistence_worker.py:422-427`
**Issue:** Phase 3 moved `ResourceRecord` creation into `PersistenceWorker._execute_task("finalize_transaction")`. Because `_finalize_txn()` emits `GUIEvent(type="COMPLETED", transaction=_snapshot_txn(txn_snap))` before the worker runs, `txn.resource` is always `None` in the UI event and `gui.py:674-675` always leaves the `Size` column empty.
**Fix:** Either carry a lightweight response body byte count on the UI event / `TransactionState` when `_finalize_response_body()` reads the body (before queuing), or notify the UI with the saved `ResourceRecord.size` after `stage_resource` succeeds.

---

#### M-04: Double-counting on `ws_frame` overflow retry and split `dropped_request_bodies` vs. `dropped_bodies` accounting

**Severity:** `medium`
**File:** `network_recorder.py:2319-2340`, `network_recorder.py:785-792`, `network_recorder.py:1110-1121`, `persistence_worker.py:139-145`
**Issue:**
1. When a `ws_frame` with `raw_bytes_for_disk is not None` fails `worker.submit()`, `worker.dropped_ws_frames` is incremented by 1. The retry submits a metadata-only `ws_frame` with `required=True`. If that retry also fails (queue still full or `CLOSED`), `worker.dropped_ws_frames` is incremented a **second time** for the same frame — so `storage.runtime_metrics["dropped_ws_frames"]` (`worker_metrics["dropped_ws_frames"] + _oversize_ws_frames`) reports 2 drops for 1 frame. Furthermore, if the first rejection reason was `CLOSED`, retrying with `required=True` latches a sticky `FAILED_STORAGE` even though the original payload task had `required=False`.
2. Oversize request bodies increment `counters["dropped_request_bodies"]` (`network_recorder.py:1368,1610,1859`) without incrementing `dropped_bodies`, whereas queue-overflowed request bodies increment `worker.dropped_bodies` and `counters["dropped_bodies"]` (`network_recorder.py:1117`) without incrementing `dropped_request_bodies`. Consequently, `runtime_metrics["dropped_request_bodies"]` omits queue-overflowed request bodies.
**Fix:** Skip the `ws_frame` overflow retry when `res.reason == "CLOSED"`, avoid double-incrementing `worker.dropped_ws_frames` for retry rejections of the same frame, and either increment `dropped_request_bodies` in `_submit_request_body()` on failure or clarify the metric name to `oversize_request_bodies`.

---

#### M-05: Unbounded growth of `NetworkRecorder._cdp_encoded_lengths` for untracked requests

**Severity:** `medium`
**File:** `network_recorder.py:1243-1266`, `network_recorder.py:1268-1311`
**Issue:** `attach_cdp_loading_finished()` unconditionally inserts `self._cdp_encoded_lengths[request_id] = length` whenever `self._state in (RECORDING, DRAINING)`, even if `request_id` is absent from both `self.pending_cdp` and `self.active_transactions` (e.g., requests started before `start_recording()` that finish after it, or already-cleaned-up CDP requests). Those entries stay in memory until `seal_and_flush()`. On the error branch (lines 1268–1311), `request_id` is also not popped when `cdp_rec is None`.
**Fix:** Only store `self._cdp_encoded_lengths[request_id] = length` when `request_id in self.pending_cdp or request_id in self.active_transactions`, and call `self._cdp_encoded_lengths.pop(request_id, None)` on the error branch when `cdp_rec is None`.

---

#### M-06: `NetworkRecorder.prepare_next_session()` leaks a started `PersistenceWorker` thread if the second state check raises

**Severity:** `medium`
**File:** `network_recorder.py:815-824`
**Issue:** `new_worker` is instantiated and `.start()`ed outside `self.lock` (lines 816–818). If `self._state` changed while stopping `prev_worker` and the re-check under `self.lock` (line 821) raises `RuntimeError`, `new_worker` is never stopped or drained.
**Fix:** Capture the bad state under `self.lock`, release the lock, call `new_worker.drain_and_stop(timeout=5.0)` (if `new_worker is not None`), and then raise `RuntimeError`.

---

#### M-07: `BrowserManager.dropped_commands` / `dropped_critical_commands` are omitted on GUI Stop (`stop_browser=False`) and carry across sessions

**Severity:** `medium`
**File:** `browser_manager.py:680-689`, `network_recorder.py:784-794`
**Issue:** `BrowserManager` only records `dropped_commands` and `dropped_critical_commands` in its `finally:` block when the browser thread exits. When the GUI clicks Stop Recording (`stop_browser=False`), the browser thread remains alive so those counters never appear in `session.json`. When a second session starts on the same browser, the counters are never reset.
**Fix:** Add a thread-safe `take_command_metrics()` helper on `BrowserManager` that snapshots and resets both counters under `self._cmd_stats_lock`, and invoke it in `finalize_capture_session()` before `target_storage.finalize()`.

---

### Low Issues

#### L-01: `encodedDataLength` (headers + wire bytes) is compared directly against `max_resource_size` (body cap)

**Severity:** `low`
**File:** `network_recorder.py:1170-1183`
**Issue:** Because CDP `Network.loadingFinished.encodedDataLength` includes HTTP headers, a response whose body is slightly under `max_resource_size` can be falsely skipped as `SKIPPED_TOO_LARGE` (most noticeable with small configured limits).
**Fix:** Either document `encodedDataLength` as a conservative wire-size preflight ceiling, or rely on `Content-Length` for exact body preflight and reserve `encodedDataLength` for an explicit header-allowance check.

---

#### L-02: `_read_bounded_request_body()` reads/hashes `request.post_data_buffer` and counts `SKIPPED_TOO_LARGE` even when `cfg.save_request_bodies` is `False`

**Severity:** `low`
**File:** `network_recorder.py:157-170`, `network_recorder.py:1360-1370`
**Issue:** Only `request.post_data` is gated on `if cfg.save_request_bodies:`; `request.post_data_buffer` is always read, bounded, and hashed. Disabling `save_request_bodies` still triggers `SKIPPED_TOO_LARGE` and increments `dropped_request_bodies` on oversized POST payloads.
**Fix:** Gate `post_data_buffer` capture and drop accounting behind `cfg.save_request_bodies` (or document explicitly if replay matching requires hashing even when `save_request_bodies=False`).

---

#### L-03: `gui.py` `_close_deadline` (15s) is shorter than worst-case `_close_worker()` teardown (up to ~57s)

**Severity:** `low`
**File:** `gui.py:722`, `gui.py:739-757`, `network_recorder.py:782`
**Issue:** `_close_worker()` may spend up to 12s joining `stop_thread`, 5s draining in-flight requests, 10s joining `BrowserManager`, and 30s draining `PersistenceWorker`. At 15s, `poll_queues()` destroys the Tk root while the daemon `_close_worker()` may still be flushing handles to disk.
**Fix:** Log a warning when `_close_deadline` expires before `READY_TO_DESTROY`, and coordinate `join_timeout` / drain timeout budgets with `_close_deadline` (or extend the deadline while `stop_thread` is actively finishing).

---

#### L-04: `PersistenceWorker._staged_resources` retains entries until `drain_and_stop()` if `finalize_transaction` is dropped on overflow

**Severity:** `low`
**File:** `persistence_worker.py:234-247`, `persistence_worker.py:414-423`
**Issue:** If `stage_resource` succeeds and caches `(rec, SAVED)` in `_staged_resources[seq]`, and the matching `finalize_transaction` is later rejected due to `QUEUE_OVERFLOW`, the cache entry remains until `drain_and_stop()` clears `_staged_resources`. (The session is still honestly marked `FAILED_STORAGE` because `record_write_failure(..., required=True)` runs.)
**Fix:** Bound or periodically warn on `_staged_resources` length during overflow storms.

---

#### L-05: `BrowserManager.snapshot_cookies()` can wait the full 3.0s timeout during thread exit

**Severity:** `low`
**File:** `browser_manager.py:230-257`, `browser_manager.py:648-689`
**Issue:** If `snapshot_cookies()` checks `self.is_alive()` just after `BrowserManager.run()` completes its final `_drain_commands()` (line 652) and enters `finally:`, the queued `snapshot_cookies` event is never signaled in `finally:` and the caller waits the full 3.0s timeout before failing.
**Fix:** Drain `_priority_commands` in `finally:` (setting any pending `done` events with an exit error) after `_collect_cookies_now()` finishes.

---

### Info

#### I-01: `_emit_ui_event()` increments `dropped_ui_events` even if `q.get_nowait()` raised `queue.Empty`

**Severity:** `info`
**File:** `network_recorder.py:511-526`
**Fix:** Only increment `dropped_ui_events` when `q.get_nowait()` actually evicted an entry or when the final `put_nowait()` fails.

#### I-02: Redundant `flush_handles()` call in `StorageManager.finalize()`

**Severity:** `info`
**File:** `storage.py:967-969`, `storage.py:225`
**Fix:** `close_handles()` already calls `flush_handles()` internally; remove the duplicate call at `storage.py:967`.

#### I-03: `_copy_debug_url()` schedules `self.root.after(2000, ...)` without checking `self._destroyed`

**Severity:** `info`
**File:** `gui.py:217-223`
**Fix:** Guard the callback against `self._destroyed` and `tk.TclError`.

#### I-04: `PersistenceWorker._execute_task("ws_frame")` writes `payload_file=None, payload=None, truncated=False` on required payload write failure

**Severity:** `info`
**File:** `persistence_worker.py:490-510`
**Fix:** Acceptable since `save_websocket_frame` latches a sticky `FAILED_STORAGE` error, though logging/annotating write-failure frames in `websocket_log.txt` would aid post-mortem inspection.

#### I-05: `_finalize_response_body()` records `txn.sequence` in `_staged_body_seqs` after releasing `self.lock`

**Severity:** `info`
**File:** `network_recorder.py:1218-1236`
**Fix:** Safe on Playwright's single event thread; if concurrent callers can ever invoke body finalization for the same `txn`, guard staging with an in-flight flag set under `self.lock` before reading `response_obj.body()`.

#### I-06: `StorageManager` lacks context-manager cleanup and `browser_manager.py` still reads global `config`

**Severity:** `info`
**File:** `storage.py:152-158`, `browser_manager.py:350-374,795,815,867`, `record_cli.py:85`
**Fix:** Adding `__enter__`/`__exit__` on `StorageManager` prevents leaked lazy handles if an exception skips `finalize()`. Remaining `config` singleton reads in `browser_manager.py` are already tracked for Phase 4 (`REC-13`).

---

_Reviewed: 2026-12-23T09:42:00Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: deep_
