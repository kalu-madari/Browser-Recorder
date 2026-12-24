---
phase: 17-main-chrome-download-capture-via-cdp
plan: "01"
subsystem: browser-recorder-cdp-downloads
tags: [cdp, downloads, main_chrome, windows-safe, capability-honesty, pytest]
dependency_graph:
  requires: []
  provides:
    - main_chrome browser-level CDP download capture via Browser.setDownloadBehavior
    - GUID traversal/symlink validation and in-flight max_resource_size cancellation
    - Honest supported_cdp_behavior vs unsupported_main_chrome_no_defaults capability reporting
  affects:
    - browser_manager.py
    - recorder_tests/test_downloads_and_cdp_reconcile.py
    - recorder_tests/test_main_chrome_cdp_downloads.py
tech_stack:
  added: []
  patterns:
    - Browser-level CDP session (browser.new_browser_cdp_session()) with allowAndName staging
    - Atomic os.replace() move from .cdp_staging to downloads/dl-NNNNNN.ext.tmp before PersistenceWorker finalize
    - Off-thread capability re-enable marshaled via command_queue action 'enable_cdp_downloads'
    - Origin storage/worker binding across Stop->Start session transitions
key_files:
  created:
    - recorder_tests/test_main_chrome_cdp_downloads.py
  modified:
    - browser_manager.py
    - recorder_tests/test_downloads_and_cdp_reconcile.py
decisions:
  - Defer CDP download capture in _connect_to_main_chrome() while IDLE (storage is None or not recorder.can_admit_new()) so pre-Start user downloads are never redirected or deleted
  - Guard _enable_cdp_downloads() against mismatched storage/worker pairing under recorder.lock before mutating CDP state
  - Pass snapshotted session handle into _cancel_cdp_download(guid, session=session) inside _disable_cdp_downloads() after clearing self._browser_cdp_session
  - Move completed staging files atomically to downloads/dl-NNNNNN.ext.tmp before submitting WriteTask(kind="download_finalize") to eliminate Stop-time .cdp_staging removal races
  - Update only test_download_main_chrome_cdp_honesty (lines 660-690) per approved Option A while leaving unit fallback tests at lines 367 and 949 untouched
  - Return early at top of _handle_download() when CDP download capture is active so skipped Playwright fallbacks do not allocate sequence or download IDs
status: complete
metrics:
  duration: "~10m"
  completed_date: "2026-12-24"
  tasks_completed: 2
  tasks_total: 2
actuals:
  tokens: 14774
  tasks: 2
  commits: 3
  plan_head_before: 332088b58d072022076fa5417ed92dbd5c306ea2
  plan_head_after: a4fde81e3045b498f20bc9e863639f7c82b8b967
---

# Phase 17 Plan 01: `main_chrome` Download Capture via CDP Summary

Implemented truthful, bounded, Windows-safe browser-level CDP download capture in `main_chrome` mode (`DWN-01`, `DWN-02`) using `Browser.setDownloadBehavior(behavior="allowAndName", downloadPath=<capture_dir>/downloads/.cdp_staging, eventsEnabled=True)` with honest fallback to `"unsupported_main_chrome_no_defaults"`, Stop/shutdown cleanup, GUID safety, in-flight `max_resource_size` cancellation, and isolated temp Chromium integration verification.

## Tasks Completed

| Task | Description | Commits | Files |
|------|-------------|---------|-------|
| 1 | Browser-level CDP download capture lifecycle, GUID validation, in-flight caps, Stop/shutdown cleanup, honest capabilities, and `_handle_download()` deduplication | `b8568d7`, `e54bb15` | `browser_manager.py` |
| 2 | Update `test_download_main_chrome_cdp_honesty` (Option A) and add comprehensive unit + isolated temp Chromium integration tests | `a4fde81` | `recorder_tests/test_downloads_and_cdp_reconcile.py`, `recorder_tests/test_main_chrome_cdp_downloads.py` |

## Key Implementation Details

- **`browser_manager.py` (CRLF strictly preserved: 4,361 CRLF, 0 bare LF):**
  - Added state fields in `BrowserManager.__init__()`: `_browser_cdp_session`, `_cdp_download_capture_active`, `_cdp_download_staging_dir`, `_cdp_download_storage_ref`, `_cdp_download_worker_ref`, `_cdp_downloads_inflight`, `_cdp_downloads_lock`, `_cdp_download_listeners_attached`.
  - Added helpers `_resolve_cdp_staging_path()`, `_submit_cdp_download_task()`, `_cancel_cdp_download()`, `_remove_staging_file_safe()`, `_parse_cdp_byte_count()`, `_enable_cdp_downloads()`, `_on_cdp_download_will_begin()`, `_on_cdp_download_progress()`, and `_disable_cdp_downloads()`.
  - Enforced all key invariants:
    1. `_connect_to_main_chrome()` enables CDP downloads only when `storage is not None and self.recorder.can_admit_new()`, otherwise logs deferral and leaves user downloads untouched while `IDLE`.
    2. `_enable_cdp_downloads()` returns `False` under `self.recorder.lock` without mutating CDP state if `storage is not None and self.recorder.storage is not None and storage is not self.recorder.storage`.
    3. `_disable_cdp_downloads()` snapshots and clears `self._browser_cdp_session`, then passes `session=session` to `_cancel_cdp_download(guid, session=session)` for every unfinished in-flight GUID before restoring `behavior="default"`, detaching listeners/session, and deleting `.cdp_staging` safely.
    4. `apply_capabilities()` reports `"supported_cdp_behavior"` only when active, otherwise `"unsupported_main_chrome_no_defaults"`, and marshals off-thread re-enable requests onto the Playwright thread via `command_queue` action `"enable_cdp_downloads"`.
    5. `_handle_download()` returns early before allocating sequence/download IDs when `self._cdp_attached and self._cdp_download_capture_active`.
    6. `_collect_final_state_now()` calls `_disable_cdp_downloads()` before `begin_drain()` on Stop, and `run()`'s `finally:` block calls `_disable_cdp_downloads()` right beside `_stop_all_screencasts()` on shutdown.
    7. Configuration read strictly through `self.cfg` (`test_config_honesty.py` AST check green). `main_chrome_cdp` left untouched.
- **`recorder_tests/test_downloads_and_cdp_reconcile.py` (LF strictly preserved):**
  - Updated only `test_download_main_chrome_cdp_honesty` (Option A) with a bounded 6.0s manifest poll loop and assertions for `supported_cdp_behavior`, single `COMPLETED` row, `main_chrome` capture mode, synthetic `downloads/dl-*.txt` path, exact SHA-256 and payload bytes, and `.cdp_staging` removal.
  - Lines 367 (`test_handle_download_main_chrome_honest_status`) and 949 (`test_h02_apply_capabilities_persists_across_sessions`) left untouched and green.
- **`recorder_tests/test_main_chrome_cdp_downloads.py` (LF strictly preserved, zero global `config_mod.config` mutation):**
  - Added unit tests covering: accept & complete without duplicate, rejected/unavailable fallback, oversize in-flight cancel & `canceled` dedup (`totalBytes` and `receivedBytes`), Stop cleanup & closed-browser error swallowing, GUID traversal rejection + symlink rejection, Stop→Start `origin_storage`/`origin_worker` isolation, off-thread `apply_capabilities` command enqueueing, `IDLE` pre-Start deferral, and mismatched-storage rejection.
  - Added isolated temp Chromium integration test (`--user-data-dir=<tmp>`, `--remote-debugging-port=0`, `connect_over_cdp()`, localhost `ThreadingHTTPServer`, `Content-Disposition: attachment; filename="../WindowsName.txt"`, zero real profile / `captures/` / `user_data/` access).

## Verification Results

- Line endings:
  - `browser_manager.py`: CRLF OK (0 bare LF)
  - `recorder_tests/test_downloads_and_cdp_reconcile.py`: LF OK (0 CRLF)
  - `recorder_tests/test_main_chrome_cdp_downloads.py`: LF OK (0 CRLF)
- Full test suite: `pytest -c pytest-recorder.ini -q` -> **558 passed in 157.69s (0:02:37)**

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Moved CDP active skip to the top of `_handle_download()`**
- **Found during:** Task 2 unit test run (`test_cdp_download_enable_accept_and_complete_no_duplicate`)
- **Issue:** Skipping `_handle_download()` after incrementing `seq_counter` and `interaction_counter` caused a skipped Playwright fallback event to consume `dl-000001`, shifting the subsequent real CDP download to `dl-000002.txt`.
- **Fix:** Moved `if self._cdp_attached and self._cdp_download_capture_active: return` to the top of `_handle_download()` (immediately after `if not self.recorder.can_admit_new(): return`) so skipped duplicate fallbacks never consume sequence or download IDs.
- **Files modified:** `browser_manager.py`
- **Commit:** `e54bb15`

**2. [Rule 1 - Bug] Adjusted test fixture flushing & active-worker isolation check in `test_main_chrome_cdp_downloads.py`**
- **Found during:** Task 2 unit test run
- **Issue:** Unit tests read `downloads.jsonl` before `storage.finalize()` flushed the buffered handle, passed `persistence_worker=None` in the fallback test (bypassing `submit_storage_task`), and called `recorder.seal()` / `worker_a.shutdown()` instead of real `PersistenceWorker.drain_and_stop()` and active-worker Session A->B transition.
- **Fix:** Called `storage.finalize()` before reading `downloads.jsonl`, passed `PersistenceWorker(storage)` in the fallback test, transitioned `recorder.storage`/`recorder.persistence_worker` to Session B while `worker_a` was still accepting tasks to prove `COMPLETED` routing into Session A, and called `drain_and_stop(timeout=5.0)`.
- **Files modified:** `recorder_tests/test_main_chrome_cdp_downloads.py`
- **Commit:** `a4fde81`

## Deferred Issues / Known Stubs

None.

## Untouched Boundaries Confirmed

- Left untouched: `gcode`, `gemini_code/`, `pyproject.toml`, `gui.py`, `record_cli.py`, `config.py`, `storage.py`, `README.md`, `SKILL.md`, `main_chrome_cdp`, `ROADMAP.md`, `REQUIREMENTS.md`, `STATE.md`, and `state.json`.
- Zero real Chrome user profiles, `captures/`, or `user_data/` touched.

## Self-Check: PASSED

- Created/modified files verified on disk: `browser_manager.py`, `recorder_tests/test_downloads_and_cdp_reconcile.py`, `recorder_tests/test_main_chrome_cdp_downloads.py`.
- Commits verified in history: `b8568d7`, `e54bb15`, `a4fde81`.
- Full test suite verified: `558 passed in 157.69s (0:02:37)`.
