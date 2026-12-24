# Phase 17: `main_chrome` Download Capture via CDP - Context

**Gathered:** 2026-12-25
**Status:** Ready for planning

<domain>
## Phase Boundary

In `main_chrome` mode (`_cdp_attached=True`), attempt browser-level CDP `Browser.setDownloadBehavior(behavior="allowAndName", downloadPath=..., eventsEnabled=True)` + `Browser.downloadWillBegin` / `Browser.downloadProgress` to capture real downloaded files into `downloads/` bounded by `max_resource_size` (`DWN-01`), with honest dynamic capability reporting (`"supported_cdp_behavior"` vs `"unsupported_main_chrome_no_defaults"`) verified against an isolated temp Chromium CDP instance (`DWN-02`).

</domain>

<decisions>
## Implementation Decisions

### Browser-Level CDP Session & Staging Lifecycle (`DWN-01`)
- **D-01:** When `self._cdp_attached` is `True` and recording starts (and `self.browser` supports `new_browser_cdp_session()`), create a browser-level CDP session and call `Browser.setDownloadBehavior(behavior="allowAndName", downloadPath=<capture_dir>/downloads/.cdp_staging, eventsEnabled=True)`.
- **D-02:** Route `Browser.downloadWillBegin` and `Browser.downloadProgress` strictly against the originating session's `StorageManager` / `PersistenceWorker` (same Stop→Start isolation contract as `_handle_download`). Finalize completed GUID files through `StorageManager.finalize_download_file()` into synthetic Windows-safe `downloads/dl-NNNNNN.ext` (never using `suggestedFilename` stem).
- **D-03:** On recording Stop / shutdown, call `Browser.setDownloadBehavior(behavior="default")` (swallowing closed-browser errors), detach listeners cleanly, and remove `<capture_dir>/downloads/.cdp_staging` (if empty or after removing leftover partial GUID files).

### In-Flight Cancellation, Size Caps & GUID Safety (`DWN-01`)
- **D-04:** Validate every CDP `guid` before constructing any staging path (reject empty values, path separators, `..`, null bytes, and verify canonical containment inside `.cdp_staging` via `realpath`/`commonpath` + `not os.path.islink`).
- **D-05:** During `Browser.downloadProgress`, if `totalBytes` or `receivedBytes` exceeds `self.cfg.max_resource_size`, call `Browser.cancelDownload(guid)`, remove the staging file if present, and emit a `DownloadRecord` with `status="SKIPPED_TOO_LARGE"`, `truncated=True`, `success=False`, `path=None`, `sha256=None` (deduplicated so a subsequent `canceled` progress event never emits a second row).
- **D-06:** On recording Stop, cancel any unfinished in-flight GUIDs via `Browser.cancelDownload(guid)`, delete partial staging files, and emit `status="CANCELLED"`, `success=False` rows for each cancelled download.

### Capability Truth & Event Deduplication (`DWN-02`)
- **D-07:** Only when `Browser.setDownloadBehavior` succeeds, mark `self._cdp_download_capture_active = True`, set `capabilities["downloads"] = "supported_cdp_behavior"` in `apply_capabilities()`, and skip Playwright's `UNSUPPORTED_CDP_MODE` row inside `_handle_download()` so CDP events are the single source of truth (no duplicate `downloads.jsonl` rows).
- **D-08:** When `Browser.setDownloadBehavior` is rejected, unavailable, or raises, keep `self._cdp_download_capture_active = False`, keep `capabilities["downloads"] = "unsupported_main_chrome_no_defaults"`, and preserve the existing `UNSUPPORTED_CDP_MODE` fallback in `_handle_download()` (zero regression to `recorder_tests/test_downloads_and_cdp_reconcile.py`).

### Safe Verification Strategy (`DWN-02`)
- **D-09:** Cover both unit tests (mocked browser CDP session: `setDownloadBehavior` accepted, rejected/fallback, `totalBytes`/`receivedBytes` in-flight cancel, Stop cleanup, duplicate `canceled` suppression, GUID traversal rejection, `StorageManager` session isolation) AND a real-Chromium integration test launching an isolated temp Chromium (`--user-data-dir=<tmp>`, `--remote-debugging-port=0`) attached via `connect_over_cdp()` downloading from a localhost `HTTPServer` (zero real user profile access, never overwriting `captures/` or `user_data/`).

### Agent's Discretion
- Exact helper decomposition inside `browser_manager.py` (keeping CRLF strictly preserved and `main_chrome_cdp` untouched).
- Exact test file name (e.g., `recorder_tests/test_main_chrome_cdp_downloads.py`).
- Exact handling of `Browser.setDownloadBehavior` `browserContextId` (omit when targeting default context unless needed).

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & Roadmap
- `.planning/REQUIREMENTS.md` — `DWN-01`, `DWN-02`
- `.planning/ROADMAP.md` — Phase 17 goal and success criteria

### Core Implementation & Tests
- `browser_manager.py` — `apply_capabilities()` (~line 966), `_handle_download()` (~line 3371), `_connect_to_main_chrome()`, Stop/start session hooks
- `storage.py` — `predict_download_path()`, `finalize_download_file()`, `save_download_record()`
- `models.py` — `DownloadRecord`
- `recorder_tests/test_downloads_and_cdp_reconcile.py` — lines 686, 958 (`unsupported_main_chrome_no_defaults` fallback expectations)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `StorageManager.predict_download_path(dl_id, suggested_filename, url)` produces Windows-safe synthetic `downloads/dl-NNNNNN.ext` paths without using `suggested_filename` stem.
- `StorageManager.finalize_download_file(record, temp_path, rel_path)` already enforces `max_resource_size`, chunk-hashes SHA-256, atomically `os.replace()`s into `downloads/`, and appends `downloads.jsonl`.
- `BrowserManager` already uses `origin_storage` / `origin_worker` capturing in `_handle_download()` to isolate Stop→Start session transitions.

### Integration Points
- `browser_manager.py`: `_enable_cdp_downloads()`, `_disable_cdp_downloads()`, `_on_cdp_download_will_begin()`, `_on_cdp_download_progress()`, `apply_capabilities()`, `_handle_download()`.
- Note: `browser_manager.py` is 100% CRLF — preserve CRLF strictly (zero bare `\n`).
- Note: In `main_chrome` mode, `_connect_to_main_chrome()` attaches via `connect_over_cdp()`, sets `self._cdp_attached = True`, and stores `self.browser`. `browser.new_browser_cdp_session()` returns the browser-level CDP session.

</code_context>

<specifics>
## Specific Ideas

- Never modify `gcode` / `gemini_code/` / `pyproject.toml`, `gui.py`, `record_cli.py`, `README.md`, `SKILL.md`, or `main_chrome_cdp` (pure-CDP mode).
- Never touch real Chrome user profiles or existing `captures/` / `user_data/`.
- Preserve full unredacted URLs, `suggested_filename`, and downloaded file bytes.
- Guard all `Browser.setDownloadBehavior` / `Browser.cancelDownload` calls with defensive error handling so a disconnected browser never breaks Stop/finalize.

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed strictly within `DWN-01` and `DWN-02`.

</deferred>

---

*Phase: 17-`main_chrome` Download Capture via CDP*
*Context gathered: 2026-12-25*
