---
phase: "03"
slug: "async-persistence-resource-bounds-non-blocking-ux"
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-12-23"
---

# Phase 3 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest 9.2.0` + `pytest-timeout 2.4.0` (`websockets 15.0.1` available) |
| **Config file** | `pytest-recorder.ini` (`testpaths = recorder_tests`, `pythonpath = .`, `timeout = 60`, `timeout_method = thread`, `addopts = -ra --strict-markers`) |
| **Quick run command** | `pytest -c pytest-recorder.ini -m unit -x` |
| **Full suite command** | `pytest -c pytest-recorder.ini -x` |
| **Legacy unit check** | `python -m unittest test_recorder_unit.py -v` |
| **Estimated runtime** | ~25 seconds |

---

## Sampling Rate

- **After every task commit:** Run `pytest -c pytest-recorder.ini -m unit -x`
- **After every plan wave:** Run `pytest -c pytest-recorder.ini -x` and `python -m unittest test_recorder_unit.py -v`
- **Before `/gsd-verify-work`:** Full suite must be green
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 03-01-01 | 01 | 1 | REC-06, SAF-02, SAF-03 | T-03-01 | Config bounds (`max_request_body_size`, `max_ws_frame_size`, `max_persist_queue_items`, `max_persist_queue_bytes`), `BodyStatus.SKIPPED_QUEUE_OVERFLOW`, `O(1)` WS counters, 64 KiB `memoryview` chunked atomic write + SHA-256, `predict_request_body_path()`, lazy buffered append handles + `flush_handles()`/`close_handles()`, size guards & `runtime_metrics` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_storage_contract.py -x` | ✅ | ⬜ pending |
| 03-01-02 | 01 | 1 | REC-06, SAF-02 | T-03-02 | Single-consumer `PersistenceWorker` tracer slice with pinned `WriteTask.payload` schemas and causal FIFO `stage_resource` -> `finalize_transaction`, `request_body` -> manifest, and atomic `ws_frame` ordering | unit | `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py -k test_causal_resource_before_manifest -x` | ❌ W1 | ⬜ pending |
| 03-01-03 | 01 | 1 | REC-06 | T-03-03 | Item/byte backpressure budgets, `SKIPPED_QUEUE_OVERFLOW`, crash/error latch outside `_cond` into sticky `StorageManager` failure, `flush()`/`drain_and_stop()` safety | unit | `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py -x` | ❌ W1 | ⬜ pending |
| 03-02-01 | 02 | 2 | REC-06, SAF-02, SAF-03 | T-03-04 | `NetworkRecorder` wires `PersistenceWorker` (all disk I/O off `self.lock`), preflight `Content-Length` + CDP `encodedDataLength` (`PendingCDPRecord` + `_cdp_encoded_lengths`), post-read & request-body caps (`post_data_sha256=None` on size truncation), pre-decode WS cap, `ws_state.frames == []`, immutable snapshots, bounded `ui_event_queue` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py -x; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; python -c "import network_recorder; print('OK')"` | ✅ | ⬜ pending |
| 03-02-02 | 02 | 2 | SAF-04, REC-06 | T-03-05 | `browser_manager.py` & `record_cli.py`: bounded `control_queue(256)`, CLI `ui_event_queue=None`, non-blocking `command_queue(8192)` on PW thread, `_priority_commands(32)` + `snapshot_cookies()`, CDP `encodedDataLength` forwarding, worker routing for DOM/nav/download/mutation/interaction | unit | `python -c "import browser_manager, record_cli, network_recorder; print('OK')"` | ✅ | ⬜ pending |
| 03-02-03 | 02 | 2 | REC-06, SAF-02, SAF-03, SAF-04 | T-03-06 | Updated Phase 1 test assertions (`flush_persistence()` incl. `test_draining_rejects_new_and_accepts_tracked_inflight`, `gui_queue is None`) + `recorder_tests/test_resource_bounds.py` unit/live-Playwright burst capture & CLI exit code `3` on worker failure | integration | `pytest -c pytest-recorder.ini -x; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; python -m unittest test_recorder_unit.py -v` | ❌ W2 | ⬜ pending |
| 03-03-01 | 03 | 3 | SAF-04, SAF-08 | T-03-07 | `gui.py`: bounded `gui_queue(4096)`/`gui_msg_queue(256)`, `O(1)` `deque` Treeview eviction past 2,000 rows, non-blocking Stop / `ERROR` / `CLOSED` / New Session / Close with `_resetting_session` & `_closing` precedence guards, `control_queue`-only signaling | unit | `python -m unittest test_recorder_unit.py -v` | ✅ | ⬜ pending |
| 03-03-02 | 03 | 3 | SAF-04, SAF-08 | T-03-08 | `recorder_tests/test_gui_async_ux.py`: non-blocking Stop, `new_session()` exit gating, `deque` eviction, late-message precedence guards, `snapshot_cookies()` routing via `_priority_commands`, safe `on_closing()` + full Phase 3 verification gate | unit | `pytest -c pytest-recorder.ini -x; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }; python -m unittest test_recorder_unit.py -v` | ❌ W3 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

Existing test infrastructure (`pytest-recorder.ini`, `pytest 9.2.0`, `pytest-timeout 2.4.0`, `websockets 15.0.1`, `playwright 1.65.2`) covers all phase requirements. New test files created alongside their owning plans:

- [ ] `recorder_tests/test_persistence_worker.py` — covers `REC-06` & `SAF-02` chunking/lazy handles (created in Plan `03-01`)
- [ ] `recorder_tests/test_resource_bounds.py` — covers `SAF-02`, `SAF-03`, `SAF-04`, and `REC-06` integration/exit code `3` (created in Plan `03-02`)
- [ ] `recorder_tests/test_gui_async_ux.py` — covers `SAF-04` `deque` eviction & `SAF-08` non-blocking Stop/New Session/Close + `snapshot_cookies()` (created in Plan `03-03`)

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Visual Tk window responsiveness during live heavy capture Stop / New Session on Windows desktop | SAF-08 | Automated tests verify non-blocking return (`<100 ms`), queue signaling, and thread gating with Tk root/stub, which may skip on headless displays | Launch `python main.py`, start recording on a busy page, click **Stop Recording** and **New Session**, confirm window stays draggable and button states transition smoothly without freezing. |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
