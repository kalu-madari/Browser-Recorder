---
phase: 04-capture-completeness-cleanup-honest-config
plan: 02
subsystem: recorder
tags: [downloads, save-as, sha256, main-chrome, cdp-only, reconciliation, rec-08, rec-11]
requires:
  - phase: 04-capture-completeness-cleanup-honest-config
    provides: Shared DOM_SERIALIZER_JS, leak-free FrameRegistry/nav cleanup, and strict DevToolsActivePort validation
provides:
  - Real isolated-mode download persistence via download.save_as() into synthetic downloads/<safe_dl_id><safe_ext> paths with PersistenceWorker chunked SHA-256 hashing and atomic os.replace()
  - Honest download failure/cancel/oversize reporting (FAILED, CANCELLED, SKIPPED_TOO_LARGE) with lazy downloads.jsonl creation and zero UNSAVED_METADATA_ONLY fabrication
  - Honest main_chrome no_defaults=True capability reporting (capabilities.downloads='unsupported_main_chrome_no_defaults', WARNING log, and UNSUPPORTED_CDP_MODE fallback)
  - Bounded grace-window reconciliation (reconcile_cdp_only) for completed CDP-only pending records emitting CDP_ONLY_UNCORRELATED with preserved status/headers/mimeType and error=None
affects: [04-03]
tech-stack:
  added: []
  patterns: [synthetic-download-path, chunked-file-sha256, worker-download-finalize, bounded-cdp-grace-reconciliation, playwright-hosted-cdp-test-fixture]
key-files:
  created:
    - recorder_tests/test_downloads_and_cdp_reconcile.py
  modified:
    - models.py
    - storage.py
    - persistence_worker.py
    - network_recorder.py
    - browser_manager.py
key-decisions:
  - "Keep SCHEMA_VERSION = 2 unchanged; all DownloadRecord additions carry safe defaults and CDP_ONLY_UNCORRELATED is absent from replay.matcher._FAILURE_STATES."
  - "Keep downloads/ directory created eagerly in StorageManager.__init__ while keeping downloads.jsonl lazily created on first download write (preserving test_record_cli_contract.py:529)."
  - "Keep connect_over_cdp(..., no_defaults=True) unchanged in main_chrome mode and report capabilities.downloads='unsupported_main_chrome_no_defaults' instead of hijacking Chrome's global download directory."
  - "Pass finalized=False from reconcile_cdp_only() into _finalize_txn() so transactions are not dropped as duplicate_finalizations; pass finalized=True from handle_page_close() and seal_and_flush()."
  - "Host CDP integration test Chromium via Playwright launch_persistent_context() in a daemon thread rather than raw subprocess.Popen so Windows paths with spaces under pytest tmp_path never trigger the 'Failed To Create Data Directory' GUI dialog."
status: complete
commits: 3
plan_head_before: f6cc0acb4f5367f4d14c68744352622fe01719d8
plan_head_after: 18d5c382c08ab3a0d7c80d514383c29013a670c4
actuals:
  tokens: 17198
  tasks: 3
  commits: 3
metrics:
  duration: "~6 min"
  completed: "2026-12-23"
---

# Phase 04 Plan 02: Honest Download Persistence & CDP-Only Reconciliation Summary

Replaced fabricated `UNSAVED_METADATA_ONLY` / `success=True` download handling with real, path-safe `isolated` download persistence through `download.save_as()` and `PersistenceWorker` chunked SHA-256 atomic finalization, added honest `main_chrome` `no_defaults=True` capability reporting, and implemented bounded grace-window reconciliation for completed CDP-only pending records (`CDP_ONLY_UNCORRELATED`).

## Tasks Completed

| Task | Name | Commit | Key Changes |
|------|------|--------|-------------|
| 1 | End-to-end isolated download persistence via `download.save_as()` + `PersistenceWorker` (`REC-08`) | `9b4904a` | Extended `DownloadRecord` additively (`size`, `sha256`, `status`, `capture_mode`, `truncated`); added `downloads/` dir (lazy `downloads.jsonl`), `_hash_file_chunked()`, `predict_download_path()`, `finalize_download_file()`, `set_capabilities()`, and `capabilities` in `session.json`; added `download_finalize` handler in `persistence_worker.py`; replaced `UNSAVED_METADATA_ONLY` in `BrowserManager._handle_download()` with `save_as()` + temp cleanup on rejected `submit_storage_task()`. Added live slow-download + concurrent `/ping` integration test. |
| 2 | Download failure/cancel/oversize/path-safety & `main_chrome` honesty (`REC-08`) | `89dda91` | Added `WARNING` log + `capabilities.downloads="unsupported_main_chrome_no_defaults"` in `_connect_to_main_chrome()` (keeping `no_defaults=True`); added `UNSUPPORTED_CDP_MODE` early return when `_cdp_attached`; added PW-thread oversize skip check before `download_finalize`; added active download cancellation on `_on_page_close()` (PW thread only) with non-cross-thread comment on `stop()`; added unit + live fail/cancel and `main_chrome` CDP integration tests. |
| 3 | Bounded grace-window reconciliation for completed CDP-only pending records (`REC-11`) | `18d5c38` | Updated `correlation_state` comment in `models.py`; enriched `PendingCDPRecord` and added `cdp_only_grace_sec=5.0`, response metadata storage without timing in `attach_cdp_response()`, unconditional `loading_finished` tracking in `attach_cdp_loading_finished()`, `_remove_cdp_fp_locked()`, `_build_cdp_only_txn()`, and bounded `reconcile_cdp_only()` (`finalized=False` to `_finalize_txn()`); wired into `handle_page_close()`, `seal_and_flush()` (preserving `INCOMPLETE` error for unfinished orphans), and periodic 0.5s tick in `BrowserManager.run()`. Added 6 unit tests. |

## Verification

- **Line endings verified (byte scan):**
  - `models.py`: `crlf=260 lf_only=0` (CRLF preserved)
  - `storage.py`: `crlf=1143 lf_only=0` (CRLF preserved)
  - `persistence_worker.py`: `crlf=0 lf_only=544` (LF preserved)
  - `network_recorder.py`: `crlf=2619 lf_only=0` (CRLF preserved)
  - `browser_manager.py`: `crlf=1645 lf_only=0` (CRLF preserved)
  - `recorder_tests/test_downloads_and_cdp_reconcile.py`: `crlf=0 lf_only=904` (LF preserved)
- **Invariants verified:**
  - `SCHEMA_VERSION == 2` unchanged.
  - Zero `UNSAVED_METADATA_ONLY` occurrences remain in `browser_manager.py`.
  - `downloads.jsonl` remains lazily created (`test_download_lazy_manifest_not_created` and `test_record_cli_contract.py` both pass).
  - `"CDP_ONLY_UNCORRELATED" not in replay.matcher._FAILURE_STATES`.
- **Test runs:**
  - `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k "slow_download" -x` -> `1 passed in 5.41s`
  - `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k download -x` -> `17 passed in 15.77s`
  - `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k cdp_only -x` -> `6 passed in 0.42s`
  - `pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py recorder_tests/test_replay_matcher_network.py -x` -> `45 passed in 1.05s`
  - `pytest -c pytest-recorder.ini -x` -> **`352 passed, 0 failed, 0 skipped` in 46.08s**
- **Repo / WIP boundaries:** `config.py`, `README.md`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `replay/`, `captures/`, and `user_data/` were not modified.

## Deviations from Plan

1. **[Test Fixture Fix — Windows GUI Dialog Root Cause] `test_download_main_chrome_cdp_honesty` CDP host launch**
   - **Found during:** Task 2 first test run.
   - **Issue:** Launching raw `chrome.exe` via `subprocess.Popen` with `--user-data-dir=<pytest tmp_path>` failed with a native Windows GUI dialog (`Failed To Create Data Directory: Chromium cannot read and write to its data directory: C:\Users\Naveen Jajra\AppData\Local\Temp\pytest-of-Naveen Jajra\pytest-111\test_download_main_chrome_cdp_0\chrome_cdp_profile`) and `DevToolsActivePort` never appeared. Even with `GetLongPathNameW`, `pytest`'s `tmp_path` contained spaces under `Naveen Jajra` / `pytest-of-Naveen Jajra` (by contrast, a raw `Popen` probe under `C:\Users\NAVEEN~1\AppData\Local\Temp\cdp_probe_04_02` with no spaces succeeded immediately and wrote `DevToolsActivePort`).
   - **Fix:** Checked via `Get-CimInstance Win32_Process` that zero `chrome_cdp_profile` processes lingered, then replaced raw `subprocess.Popen` in `test_download_main_chrome_cdp_honesty` with a Playwright-hosted `launch_persistent_context(chrome_ud, headless=True, args=[f"--remote-debugging-port={cdp_port}", "--disable-gpu"])` in a daemon thread. Playwright handles quoting/sandbox/flags cleanly on paths with spaces, creates a real `DevToolsActivePort`, cleanly terminates on `ctx.close()`, and produces zero Windows GUI popups.
   - **Commit:** `89dda91`

## Known Stubs

None.

## Self-Check: PASSED

- Created/modified files exist on disk (`models.py`, `storage.py`, `persistence_worker.py`, `network_recorder.py`, `browser_manager.py`, `recorder_tests/test_downloads_and_cdp_reconcile.py`).
- All 3 commits (`9b4904a`, `89dda91`, `18d5c38`) are ancestors of `HEAD` (`18d5c382c08ab3a0d7c80d514383c29013a670c4`).
- Full recorder test suite passed (`352 passed, 0 failed, 0 skipped`).
