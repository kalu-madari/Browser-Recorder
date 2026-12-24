---
phase: 17-main-chrome-download-capture-via-cdp
verified: 2026-12-24T18:56:00Z
status: passed
score: 9/9 must-haves verified
covered_files:
  - ".planning/phases/17-main-chrome-download-capture-via-cdp/17-01-PLAN.md"
  - ".planning/phases/17-main-chrome-download-capture-via-cdp/17-01-SUMMARY.md"
  - "browser_manager.py"
  - "recorder_tests/test_downloads_and_cdp_reconcile.py"
  - "recorder_tests/test_main_chrome_cdp_downloads.py"
covered_digest: "v4:sha256:82dc050dfecf28962be8785ed0d8a67cf6e843133d05177ad2e37ac9a2edc630"
behavior_unverified: 0
overrides_applied: 0
---

# Phase 17: `main_chrome` Download Capture via CDP Verification Report

**Phase Goal:** Capture real downloaded files in `main_chrome` mode via CDP `Browser.setDownloadBehavior` where Chromium permits it, falling back honestly otherwise.
**Verified:** 2026-12-24T18:56:00Z
**Status:** passed
**Re-verification:** No — initial verification

## Goal Achievement

### Observable Truths

| #   | Truth (Plan must_haves / Context D-01..D-09) | Status | Evidence |
| --- | -------------------------------------------- | ------ | -------- |
| 1   | **D-01**: When `_cdp_attached=True` and `browser_mode != 'main_chrome_cdp'`, `_enable_cdp_downloads()` creates a browser-level CDP session and calls `Browser.setDownloadBehavior(behavior='allowAndName', downloadPath=<capture_dir>/downloads/.cdp_staging, eventsEnabled=True)` on the Playwright thread; `_connect_to_main_chrome()` guards auto-enable on `storage is not None and self.recorder.can_admit_new()` (`IDLE` deferral), and off-thread GUI Start / Stop→Start marshals via `command_queue` action `'enable_cdp_downloads'`. | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L970-L988), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L1050-L1060), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L2088-L2089), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3479-L3580). Exercised by `test_cdp_download_enable_accept_and_complete_no_duplicate`, `test_cdp_download_deferred_while_idle_before_start`, `test_cdp_download_enable_rejects_mismatched_storage`, and `test_apply_capabilities_off_thread_enqueues_enable_command` (all passed). |
| 2   | **D-02**: `Browser.downloadWillBegin` and `Browser.downloadProgress` route strictly against originating `origin_storage`/`origin_worker`, atomically renaming completed staging files to `downloads/dl-NNNNNN.ext.tmp` (`os.replace`) before submitting `WriteTask(kind='download_finalize')` into synthetic Windows-safe `downloads/dl-NNNNNN.ext` without using `suggestedFilename` stem. | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3436-L3450), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3582-L3640), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3756-L3815). Verified `predict_download_path()` in [storage.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/storage.py#L340-L348) and `download_finalize` dispatch in [persistence_worker.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/persistence_worker.py#L494-L504). Exercised by `test_cdp_download_session_isolation_across_stop_start` and `test_cdp_download_enable_accept_and_complete_no_duplicate` (all passed). |
| 3   | **D-03**: On Stop (`_collect_final_state_now()` before `begin_drain()`) and shutdown (`run()` `finally:` beside `_stop_all_screencasts()`), `_disable_cdp_downloads()` sends `Browser.setDownloadBehavior(behavior='default')` (swallowing closed-browser errors), detaches/resets the browser CDP session cleanly, and removes `.cdp_staging` after deleting leftover partial GUID files. | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L797), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L1918), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3842-L3905). Exercised by `test_cdp_download_stop_cancels_inflight_and_swallows_closed_browser` and both real-Chromium integration tests confirming `.cdp_staging` removed (all passed). |
| 4   | **D-04**: `_resolve_cdp_staging_path()` validates every CDP `guid` before constructing any staging path — rejecting non-strings, empty values, `.`, `..`, `/`, `\`, `\x00`, `:`, and symlinks, and verifying canonical containment inside `.cdp_staging` via `os.path.realpath()`, `os.path.commonpath()`, and parent directory equality (ignoring raw CDP `filePath`). | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3401-L3434), re-validated in `_on_cdp_download_progress()` at [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3651-L3658). Exercised by `test_cdp_download_guid_traversal_and_symlink_rejection` and `test_cdp_download_guid_symlink_rejection` (both passed, 0 skipped). |
| 5   | **D-05**: During `Browser.downloadProgress`, exceeding `self.cfg.max_resource_size` via `totalBytes` or `receivedBytes` calls `Browser.cancelDownload(guid)`, removes the staging file if present, marks entry finalized and pops `guid`, and emits exactly one `DownloadRecord` with `status='SKIPPED_TOO_LARGE'`, `truncated=True`, `success=False`, `path=None`, `sha256=None`, preventing duplicate `canceled` rows. | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3665-L3696) (plus post-completion size check at [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3736-L3754)). Exercised by `test_cdp_download_oversize_in_flight_cancels_and_dedups_canceled` parametrized over `totalBytes` and `receivedBytes` (both passed). |
| 6   | **D-06**: On recording Stop/shutdown, `_disable_cdp_downloads()` snapshots and clears `self._browser_cdp_session`, passes snapshotted `session=session` to `_cancel_cdp_download(guid, session=session)` for every unfinished in-flight GUID, deletes partial staging files, and emits `status='CANCELLED'`, `success=False` rows into the originating session before `begin_drain()`. | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3452-L3459), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3842-L3875). Exercised by `test_cdp_download_stop_cancels_inflight_and_swallows_closed_browser` (passed). |
| 7   | **D-07**: Only when `Browser.setDownloadBehavior` succeeds does `BrowserManager` set `_cdp_download_capture_active = True`, report `capabilities['downloads'] = 'supported_cdp_behavior'`, and skip Playwright's `UNSUPPORTED_CDP_MODE` fallback at the top of `_handle_download()` before allocating sequence/download IDs (`e54bb15`). | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L1041-L1047), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3573-L3580), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3953-L3957). Commit `e54bb15` verified directly via `git show`. Exercised by `test_cdp_download_enable_accept_and_complete_no_duplicate` asserting exact `downloads/dl-000001.txt` with zero duplicate rows (passed). |
| 8   | **D-08**: When `Browser.setDownloadBehavior` is rejected, unavailable, or raises, `_cdp_download_capture_active` remains `False`, `capabilities['downloads'] = 'unsupported_main_chrome_no_defaults'`, a warning containing `'no_defaults'` is logged, and `_handle_download()` preserves its `UNSUPPORTED_CDP_MODE` fallback (lines 367 and 949 of `test_downloads_and_cdp_reconcile.py` untouched and green). | ✓ VERIFIED | [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3505-L3515), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3554-L3572), [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L4013-L4030). `git diff` confirms lines 367 and 949 of `test_downloads_and_cdp_reconcile.py` untouched. Exercised by `test_cdp_download_enable_rejected_fallback_and_unavailable`, `test_handle_download_main_chrome_honest_status`, and `test_h02_apply_capabilities_persists_across_sessions` (all passed). |
| 9   | **D-09**: Unit tests in `test_main_chrome_cdp_downloads.py` cover all required mocked scenarios; integration tests in both `test_main_chrome_cdp_downloads.py` and updated `test_download_main_chrome_cdp_honesty` (Option A) verify real downloads against isolated temp Chromium (`--user-data-dir=<tmp>`, `--remote-debugging-port=0`, `connect_over_cdp()`, localhost `ThreadingHTTPServer`, zero real profile access, zero global `config_mod.config` mutation). | ✓ VERIFIED | [test_main_chrome_cdp_downloads.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_main_chrome_cdp_downloads.py) (9 unit test functions + 1 real-Chromium integration test) and [test_downloads_and_cdp_reconcile.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_downloads_and_cdp_reconcile.py#L664-L700). Targeted pytest run: **56 passed in 25.17s**. |

**Score:** 9/9 truths verified (0 present, behavior-unverified)

### Required Artifacts

| Artifact | Expected | Status | Details |
| -------- | -------- | ------ | ------- |
| [browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py) | Browser-level CDP download capture lifecycle, GUID safety, in-flight cap cancel, Stop/shutdown cleanup, capability reporting, `_handle_download()` early skip | ✓ VERIFIED | Exists, substantive (+591/-8 in `b8568d7`, +2/-2 in `e54bb15`), wired into `_connect_to_main_chrome`, `apply_capabilities`, `_drain_commands`, `_collect_final_state_now`, `run()` `finally:`, and `_handle_download`. CRLF strictly preserved (`4361` CRLF, `0` bare LF). `main_chrome_cdp` (`_run_pure_cdp`, early return) untouched. |
| [recorder_tests/test_downloads_and_cdp_reconcile.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_downloads_and_cdp_reconcile.py) | Updated `test_download_main_chrome_cdp_honesty` (Option A); lines 367 and 949 untouched | ✓ VERIFIED | `git diff` confirms ONLY lines 664–700 inside `test_download_main_chrome_cdp_honesty` modified. LF strictly preserved (`0` CRLF, `1091` LF). |
| [recorder_tests/test_main_chrome_cdp_downloads.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_main_chrome_cdp_downloads.py) | Unit tests + isolated temp Chromium integration test for `DWN-01`/`DWN-02` | ✓ VERIFIED | 739 lines, LF strictly preserved (`0` CRLF, `739` LF). Zero global `config_mod.config` mutation; zero real Chrome profile / `captures/` / `user_data/` access. |

### Key Link Verification

| From | To | Via | Status | Details |
| ---- | -- | --- | ------ | ------- |
| `browser_manager.py` | `storage.py` | `predict_download_path()` & `finalize_download_file()` via `PersistenceWorker` `download_finalize`/`download` tasks | ✓ WIRED | Verified at `browser_manager.py:3756-3785`, `persistence_worker.py:494-504`, `storage.py:340-395`. |
| `browser_manager.py` | `models.py` | `DownloadRecord` with `capture_mode="main_chrome"` and `COMPLETED`/`SKIPPED_TOO_LARGE`/`CANCELLED`/`FAILED`/`UNSUPPORTED_CDP_MODE` | ✓ WIRED | Verified all fields match dataclass at `models.py:249-267`. |
| `browser_manager.py` | `network_recorder.py` | `finalize_capture_session()` → `snapshot_final_state()` → `_collect_final_state_now()` → `_disable_cdp_downloads()` before `begin_drain()` | ✓ WIRED | Verified at `network_recorder.py:2653-2660`, `record_cli.py:295-298`, and `browser_manager.py:785-797`. |
| `recorder_tests/test_main_chrome_cdp_downloads.py` | `browser_manager.py` | Directly exercises all new CDP download methods, capability switching, deferral, isolation, and real Chromium attach | ✓ WIRED | All unit and integration tests passed live. |

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
| -------- | ------------- | ------ | ------------------ | ------ |
| `browser_manager.py` | Captured download bytes & SHA-256 | Chromium `Browser.setDownloadBehavior(allowAndName)` → `.cdp_staging/<guid>` → `os.replace()` to `.tmp` → `StorageManager.finalize_download_file()` | Yes (exact byte + SHA-256 match verified in both real-Chromium integration tests) | ✓ FLOWING |
| `browser_manager.py` | `session.json["capabilities"]["downloads"]` | Live `_cdp_download_capture_active` flag set strictly after `Browser.setDownloadBehavior` succeeds | Yes (`"supported_cdp_behavior"` on accept, `"unsupported_main_chrome_no_defaults"` on reject/unavailable) | ✓ FLOWING |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
| -------- | ------- | ------ | ------ |
| Targeted Phase 17 unit + integration + config AST tests | `pytest -c pytest-recorder.ini recorder_tests/test_main_chrome_cdp_downloads.py recorder_tests/test_downloads_and_cdp_reconcile.py recorder_tests/test_config_honesty.py -q` | `56 passed in 25.17s` (0 failed, 0 skipped) | ✓ PASS |
| Line-ending preservation | Python byte count check on all 3 files | `browser_manager.py`: 4361 CRLF / 0 bare LF; both test files: 0 CRLF / LF only | ✓ PASS |
| Full suite (previously executed by executor, not re-run here) | `pytest -c pytest-recorder.ini -q` | `558 passed in 157.69s` (recorded in `17-01-SUMMARY.md`) | ✓ INFO |

### Explicit Checklist Verification

- `_connect_to_main_chrome()` guards auto-enable on `storage is not None and self.recorder.can_admit_new()` (`IDLE` deferral): **VERIFIED** ([browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L971))
- `_enable_cdp_downloads()` rejects mismatched `storage` under `self.recorder.lock`: **VERIFIED** ([browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3487-L3493))
- `_disable_cdp_downloads()` passes snapshotted `session=session` to `_cancel_cdp_download()`: **VERIFIED** ([browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3846-L3860))
- `_handle_download()` skips before allocating sequence/download IDs when `_cdp_download_capture_active` is `True` (`e54bb15`): **VERIFIED** ([browser_manager.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/browser_manager.py#L3956-L3957))
- GUID canonical containment (`realpath`/`commonpath`/`not islink`), in-flight `max_resource_size` cancel, atomic staging rename before `download_finalize`, `origin_storage`/`origin_worker` isolation, dynamic `capabilities["downloads"]`: **VERIFIED**
- `test_downloads_and_cdp_reconcile.py` lines 367 and 949 untouched; only `test_download_main_chrome_cdp_honesty` updated per Option A: **VERIFIED**
- Zero global `config_mod.config` mutation and zero real Chrome user profile access in `test_main_chrome_cdp_downloads.py`: **VERIFIED** (static scan + `test_config_honesty.py` passed)
- CRLF strictly preserved in `browser_manager.py`; LF in both test files: **VERIFIED**
- Untouched boundaries (`gcode.py`, `gcode.cmd`, `gemini_code/`, `pyproject.toml`, `gui.py`, `record_cli.py`, `config.py`, `storage.py`, `README.md`, `SKILL.md`, `main_chrome_cdp`): **VERIFIED** (empty diff vs `332088b58d072022076fa5417ed92dbd5c306ea2`)

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
| ----------- | ----------- | ----------- | ------ | -------- |
| `DWN-01` | 17-01-PLAN | In `main_chrome` mode (`_cdp_attached=True`), attempt CDP `Browser.setDownloadBehavior(behavior="allowAndName", ...)` + `Browser.downloadWillBegin`/`downloadProgress` to capture real downloaded files into `downloads/` bounded by `max_resource_size`, Windows-safe finalized names | ✓ SATISFIED | Truths 1–6 verified in `browser_manager.py` and exercised by live unit + isolated Chromium integration tests. |
| `DWN-02` | 17-01-PLAN | Report capability honestly (`"supported_cdp_behavior"` vs `"unsupported_main_chrome_no_defaults"`), verified safely against an isolated temp Chromium CDP instance | ✓ SATISFIED | Truths 7–9 verified in `browser_manager.py`, `test_downloads_and_cdp_reconcile.py`, and `test_main_chrome_cdp_downloads.py` (`56 passed in 25.17s`). |

### Anti-Patterns Found

None. Zero `TBD`/`FIXME`/`XXX`/`TODO`/`HACK`/`PLACEHOLDER` debt markers in added `browser_manager.py` range (lines 3401–3960). Zero global `config_mod.config` references or real user-profile paths in `test_main_chrome_cdp_downloads.py`.

### Human Verification Required

None — all observable truths, security/safety checks, and real-Chromium CDP integration behaviors are covered by automated tests passing live.

### Gaps Summary

No gaps found. All Phase 17 must-haves, `DWN-01`, `DWN-02`, and `D-01`..`D-09` are verified against live code and tests.

---

_Verified: 2026-12-24T18:56:00Z_
_Verifier: the agent (gsd-verifier)_
