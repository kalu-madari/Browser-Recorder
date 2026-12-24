---
phase: "03"
slug: "async-persistence-resource-bounds-non-blocking-ux"
status: verified
# threats_open = count of OPEN threats at or above workflow.security_block_on severity (the blocking gate)
threats_open: 0
asvs_level: 1
created: "2026-12-23"
---

# Phase 03 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| Producer -> `PersistenceWorker` | Unbounded network/DOM/WS payloads and concurrent producers cross into queued memory buffers and single-consumer disk persistence. | Request/response bodies, WebSocket frames, transaction metadata, DOM snapshots |
| `StorageManager` -> Local Filesystem | Request IDs, WebSocket IDs, extensions, and payload bytes cross onto Windows NTFS paths and temporary atomic-replace files. | Filenames, extensions, binary payloads, JSONL manifests, `session.json` |
| Remote HTTP / WS Server -> `NetworkRecorder` | Untrusted `Content-Length`, `encodedDataLength`, compressed HTTP bodies, POST payloads, and WebSocket base64 frames enter Python RAM. | HTTP headers, response/request bodies, base64/UTF-8 WebSocket payloads |
| Browser CDP/PW Callbacks -> `BrowserManager` Queues | High-volume page mutations, interactions, and navigations enter bounded queues shared with the Playwright thread. | DOM/interaction/navigation commands, control state transitions |
| `record_cli.py` -> Operator / Automation Exit Codes | Storage or worker failure status crosses out through `SessionFinalizeResult` and process exit codes. | Finalization status, exit code (`0`/`1`/`2`/`3`) |
| Background Coordinator Threads -> Tkinter Main Thread | Stop, New Session, and Close daemon threads deliver finalization results back to the single-threaded Tk event loop via `gui_msg_queue`. | Control state messages (`RECORDING_STOPPED`, `NEW_SESSION_READY`, `READY_TO_DESTROY`) |
| High-Volume Network UI Events -> `AppGUI` Treeview | Burst transaction events cross from `ui_event_queue` into bounded in-memory GUI widget trees. | `GUIEvent` summaries, row counts, drop counters |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-03-01 | Denial of Service | `config.py` / `persistence_worker.py` queue & payload bounds | high | mitigate | `config.py:114-117` enforces `max_request_body_size` (25 MiB), `max_ws_frame_size` (10 MiB), `max_persist_queue_items` (10,000), `max_persist_queue_bytes` (256 MiB). `persistence_worker.py:29-36,84-85` rejects oversized payloads immediately (`TOO_LARGE`) and enforces bounded wait + `QUEUE_OVERFLOW` drops without OOM. | closed |
| T-03-02 | Tampering | `storage.py` `predict_request_body_path()`, `save_request_body()`, `save_websocket_frame()`, `save_resource()` | high | mitigate | `storage.py:19,24-43,289,312` reuses `sanitize_filename_component()` and `_sanitize_extension()`, enforces safe paths, and streams all bytes through `_write_bytes_atomic_chunked()` with incremental SHA-256 and atomic `os.replace()`. | closed |
| T-03-03 | Repudiation / Integrity | `persistence_worker.py` crash/error latch & `storage.py` handle close | high | mitigate | `persistence_worker.py:262,319,368,385,400,441` catches task exceptions and outer `BaseException`, latches sticky `storage.record_write_failure()`, clears dangling `post_data_file` on overflow/write failure, and flushes/closes all handles before writing `session.json`. | closed |
| T-03-04 | Denial of Service | `network_recorder.py` response/request/WS body handlers | high | mitigate | `network_recorder.py:120,145,1217,1414,1659,2292-2319` and `browser_manager.py:889` enforce preflight `_parse_content_length()` and CDP `encodedDataLength` cutoffs, post-read `max_resource_size` cap, bounded `_read_bounded_request_body()` (zero truncated SHA-256), pre-`base64.b64decode()` `max_ws_frame_size` cap, and `O(1)` WS memory (`ws_state.frames.append` count = `0`). | closed |
| T-03-05 | Denial of Service | `browser_manager.py` & `network_recorder.py` queues | high | mitigate | `browser_manager.py:110-111,146,266` enforces `command_queue(maxsize=8192)`, `_priority_commands(maxsize=32)` for `snapshot_cookies()`, lock-protected FIFO terminal eviction in `_put_control()` with fallback latches (fix `4e033fe`), `control_queue(maxsize=256)`, and bounded `ui_event_queue(maxsize=4096)` (CLI passes `None`). | closed |
| T-03-06 | Integrity / Tampering | `network_recorder.py` snapshots & `record_cli.py` exit codes | medium | mitigate | `network_recorder.py:208,264,804,835,874` submits immutable `_snapshot_txn()` / `_snapshot_ws_state()` copies, drains worker off-lock before `storage.finalize()`, and `record_cli.py:109,116` bounds `state_queue(maxsize=256)` and exits `3` on worker/storage failure. | closed |
| T-03-07 | Denial of Service | `gui.py` `gui_queue`, `gui_msg_queue`, Treeview eviction | medium | mitigate | `gui.py:140-141,264,482-502,736-741` bounds `gui_queue(4096)` and `gui_msg_queue(256)`, drains at most `100` events per poll tick, evicts Treeview rows past 2,000 in `O(1)` via `collections.deque` (`_tree_order`), and displays `dropped_ui_events` when `> 0`. | closed |
| T-03-08 | Integrity / Availability | `gui.py` `stop_recording()`, `new_session()`, `on_closing()` | high | mitigate | `gui.py:23,41,300,361-362,562,634,822,835,871` delivers all completions strictly via `_put_control()` on `gui_msg_queue` (zero background `root.after()` calls), gates `new_session()` relaunch on `_stop_thread` / `prev_bm` / `prev_worker` exit and `finalize_result.ok`, cancels `_poll_after_id` via `root.after_cancel()`, and enforces a `15.0s` close deadline. | closed |
| T-03-SC | Tampering | Supply chain (npm/pip/cargo installs) | high | mitigate | Verified `git diff 4f5d2fc..HEAD -- requirements.txt pyproject.toml requirements-gcode.txt` is empty; zero new third-party dependencies added in Phase 3 (stdlib-only additions). | closed |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above workflow.security_block_on count toward threats_open*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Accepted Risks Log

No accepted risks.

*Note on Phase 3 code-review non-blocking follow-ups:* 9 low/info items (`L-01`..`L-04`, `I-02`..`I-06`) remain tracked as open non-blocking items in `03-REVIEW-DISPOSITION.md` (all 4 high and 7 medium findings plus `L-05` and `I-01` were resolved in commit `4e033fe`).

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-23 | 9 | 9 | 0 | /gsd-secure-phase 03 (L1 artifact + grep verification) |

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-23
