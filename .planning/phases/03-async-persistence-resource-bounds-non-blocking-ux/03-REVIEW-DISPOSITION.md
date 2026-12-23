---
phase: 03-async-persistence-resource-bounds-non-blocking-ux
source: 03-REVIEW.md
updated: 2026-12-23T09:45:00Z
summary:
  total: 22
  open: 22
  fixed: 0
  deferred: 0
  wontfix: 0
---

# Phase 03: Code Review Disposition

All findings from `03-REVIEW.md` default to `open` pending user triage (fix now vs. defer to follow-up / Phase 4).

| ID | Severity | Location | Summary | Status |
|----|----------|----------|---------|--------|
| H-01 | high | `network_recorder.py:651-659, 873-880` | `seal_and_flush()` / `handle_page_close()` overwrite `PENDING` to `UNAVAILABLE` for already-staged response bodies | open |
| H-02 | high | `browser_manager.py:124-168`, `gui.py:27-62` | `_put_control()` can drop evicted terminal states under contention; `gui.py` lacks latch; `_pending_terminal_state` unused | open |
| H-03 | high | `gui.py:454-478, 484-503` | `_new_session_worker()` swallows `finalize_capture_session()` exceptions instead of passing `"error"` | open |
| H-04 | high | `network_recorder.py:628-638, 1628-1807, 1875-2017, 780-782` | `wait_for_inflight()` can return `True` while popped transactions are still finalizing off-lock | open |
| M-01 | medium | `gui.py:333-342, 348-388, 536-541` | Late `RECORDING_STOPPED` lacks session token and can clobber Session 2 UI | open |
| M-02 | medium | `gui.py:274-292, 644-691`, `network_recorder.py:827` | `start_recording()` does not clear Treeview on Stop -> Start same browser | open |
| M-03 | medium | `network_recorder.py:2075-2108`, `gui.py:672-676`, `persistence_worker.py:422-427` | `GUIEvent(COMPLETED)` emitted before `txn.resource` is attached; `Size` column stays blank | open |
| M-04 | medium | `network_recorder.py:2319-2340, 785-792, 1110-1121`, `persistence_worker.py:139-145` | `ws_frame` overflow retry double-counts drops; `dropped_request_bodies` omits queue overflows | open |
| M-05 | medium | `network_recorder.py:1243-1266, 1268-1311` | `_cdp_encoded_lengths` grows unbounded for untracked requests | open |
| M-06 | medium | `network_recorder.py:815-824` | `prepare_next_session()` leaks started `PersistenceWorker` if re-check raises | open |
| M-07 | medium | `browser_manager.py:680-689`, `network_recorder.py:784-794` | `dropped_commands`/`dropped_critical_commands` omitted on GUI Stop and carry across sessions | open |
| L-01 | low | `network_recorder.py:1170-1183` | `encodedDataLength` (headers + wire) compared directly to `max_resource_size` | open |
| L-02 | low | `network_recorder.py:157-170, 1360-1370` | `_read_bounded_request_body()` reads/hashes even when `save_request_bodies=False` | open |
| L-03 | low | `gui.py:722, 739-757`, `network_recorder.py:782` | `_close_deadline` (15s) shorter than worst-case `_close_worker()` teardown (~57s) | open |
| L-04 | low | `persistence_worker.py:234-247, 414-423` | `_staged_resources` retains entries until `drain_and_stop()` when `finalize_transaction` overflows | open |
| L-05 | low | `browser_manager.py:230-257, 648-689` | `snapshot_cookies()` can wait full 3.0s timeout during thread exit | open |
| I-01 | info | `network_recorder.py:511-526` | `_emit_ui_event()` increments `dropped_ui_events` even on `queue.Empty` | open |
| I-02 | info | `storage.py:967-969, 225` | Redundant `flush_handles()` call inside `StorageManager.finalize()` | open |
| I-03 | info | `gui.py:217-223` | `_copy_debug_url()` `root.after` lacks `_destroyed` / `TclError` guard | open |
| I-04 | info | `persistence_worker.py:490-510` | `ws_frame` writes `payload_file=None, truncated=False` on required payload write failure | open |
| I-05 | info | `network_recorder.py:1218-1236` | `_staged_body_seqs.add()` runs after releasing `self.lock` | open |
| I-06 | info | `storage.py:152-158`, `browser_manager.py` | `StorageManager` lacks context manager; remaining global `config` reads tracked for Phase 4 (`REC-13`) | open |
