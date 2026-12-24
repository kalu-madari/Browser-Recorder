---
phase: 03-async-persistence-resource-bounds-non-blocking-ux
source: 03-REVIEW.md
updated: 2026-12-23T10:10:00Z
summary:
  total: 22
  open: 9
  fixed: 13
  deferred: 0
  wontfix: 0
---

# Phase 03: Code Review Disposition

High (`H-01`–`H-04`), medium (`M-01`–`M-07`), `L-05`, and `I-01` are fixed with regression tests in `recorder_tests/test_resource_bounds.py` and `recorder_tests/test_gui_async_ux.py` (`296 passed`, `6 unittest passed`).

| ID | Severity | Location | Summary | Status |
|----|----------|----------|---------|--------|
| H-01 | high | `network_recorder.py:651-659, 873-880` | `seal_and_flush()` / `handle_page_close()` preserve `PENDING` when `txn.sequence in self._staged_body_seqs` | fixed |
| H-02 | high | `browser_manager.py:124-168`, `gui.py:27-62`, `record_cli.py` | Lock-protected FIFO terminal eviction, fallback latches, `drain_pending_terminal_states()` wired into GUI & CLI | fixed |
| H-03 | high | `gui.py:454-478, 484-503` | `_new_session_worker()` forwards `"error"` in `NEW_SESSION_READY`; `_reset_ui_for_new_session()` reports Storage ERROR | fixed |
| H-04 | high | `network_recorder.py:628-638, 1628-1807, 1875-2017` | `_inflight_submissions` tracks popped transactions and page-close flushes inside `wait_for_inflight()` | fixed |
| M-01 | medium | `gui.py:333-342, 348-388, 536-541` | `RECORDING_STOPPED` carries `session_gen` and `storage`; stale messages ignored | fixed |
| M-02 | medium | `gui.py:274-292, 644-691` | `start_recording()` calls `_clear_tree()` on `SEALED -> RECORDING` and guards live `prev_worker` | fixed |
| M-03 | medium | `models.py`, `network_recorder.py`, `gui.py` | `GUIEvent.body_size` populated on `COMPLETED` so Treeview `Size` column renders before worker finishes | fixed |
| M-04 | medium | `network_recorder.py`, `persistence_worker.py` | Skip WS retry on `CLOSED`/`WORKER_CRASHED`; `record_drop=False` prevents double-count; `_submit_request_body()` increments `dropped_request_bodies` | fixed |
| M-05 | medium | `network_recorder.py:1243-1311` | `_cdp_encoded_lengths` stores only tracked requests and pops on error branch even when `cdp_rec is None` | fixed |
| M-06 | medium | `network_recorder.py:815-824` | `prepare_next_session()` drains/stops `new_worker` if second state check fails | fixed |
| M-07 | medium | `browser_manager.py`, `network_recorder.py` | `take_command_metrics()` snapshots & resets counters and `finalize_capture_session()` merges them into `session.json` | fixed |
| L-01 | low | `network_recorder.py:1170-1183` | `encodedDataLength` (headers + wire) compared directly to `max_resource_size` | open |
| L-02 | low | `network_recorder.py:157-170, 1360-1370` | `_read_bounded_request_body()` reads/hashes even when `save_request_bodies=False` | open |
| L-03 | low | `gui.py:722, 739-757`, `network_recorder.py:782` | `_close_deadline` (15s) shorter than worst-case `_close_worker()` teardown (~57s) | open |
| L-04 | low | `persistence_worker.py:234-247, 414-423` | `_staged_resources` retains entries until `drain_and_stop()` when `finalize_transaction` overflows | open |
| L-05 | low | `browser_manager.py:230-257, 648-689` | `_drain_priority_commands(exiting=True)` signals pending `snapshot_cookies` waiters during thread exit | fixed |
| I-01 | info | `network_recorder.py:511-526` | `_emit_ui_event()` increments `dropped_ui_events` only on actual eviction or final drop | fixed |
| I-02 | info | `storage.py:967-969, 225` | Redundant `flush_handles()` call inside `StorageManager.finalize()` | open |
| I-03 | info | `gui.py:217-223` | `_copy_debug_url()` `root.after` lacks `_destroyed` / `TclError` guard | open |
| I-04 | info | `persistence_worker.py:490-510` | `ws_frame` writes `payload_file=None, truncated=False` on required payload write failure | open |
| I-05 | info | `network_recorder.py:1218-1236` | `_staged_body_seqs.add()` runs after releasing `self.lock` | open |
| I-06 | info | `storage.py:152-158`, `browser_manager.py` | `StorageManager` lacks context manager; remaining global `config` reads tracked for Phase 4 (`REC-13`) | open |
