# Phase 12: Stop-Time Snapshots, CLI & Docs - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Fix Stop-time final snapshot ordering (`CLI-01`), expose all v2.0 options and `--export-har` in `record_cli.py` (`CLI-02`, `CLI-03`), and update `README.md` / `SKILL.md` for `schema_version: 3` (`DOC-05`).

</domain>

<decisions>
## Implementation Decisions

### Stop-Time Final Snapshots (`CLI-01`)
- **D-01:** Add `BrowserManager.snapshot_final_state(timeout: float = 3.0) -> bool` executed strictly on the Playwright thread via `_priority_commands` (mirroring `snapshot_cookies()`):
  - Captures final `web_storage`, `indexeddb`, `cache_storage`, `timing` (deduped), and live `cookies` diff for all open capturable pages while `self.recorder.state == CaptureState.RECORDING`.
  - Bounded by `timeout = 3.0 s` (and safe skip if not `RECORDING`, browser thread not alive, or pure-CDP mode) so an unresponsive tab can never hang Stop.
- **D-02:** Call `browser_manager.snapshot_final_state(timeout=snapshot_timeout)` as Step 0 in `finalize_capture_session()` (strictly **before** `recorder.begin_drain()` when `not startup_failed and recorder.state == CaptureState.RECORDING`), and likewise in `record_cli.py` right before `recorder.begin_drain()` (when `not browser_failed`).

### `record_cli.py` v2.0 Flags & `--export-har` (`CLI-02`, `CLI-03`)
- **D-03:** Expose all v2.0 `AppConfig` fields in `record_cli.py`:
  - `--screenshot-mode` (`off | navigation | interaction | interval`, default `off`)
  - `--screenshot-format` (`jpeg | png`, default `jpeg`)
  - `--screenshot-interval-ms` (`int`, default `2000`)
  - `--max-screenshots` (`int`, default `100`)
  - `--max-screenshot-bytes` (`int`, default `52428800`)
  - `--dialog-policy` (`auto | observe_cdp | auto_safe | accept | dismiss`, default `auto`)
  - `--max-indexeddb-size` (`int`, default `26214400`)
  - `--no-console`, `--no-dialogs`, `--no-web-storage`, `--no-indexeddb`, `--no-cache-storage`, `--no-live-cookies`, `--no-sse`, `--no-workers`, `--no-messaging`, `--no-webrtc`, `--no-timing`, `--no-env-metadata`
  - Validate invalid enum/negative numeric args with exit code `2`.
  - In `--pure-cdp` mode, keep JS/Playwright v2.0 toggles disabled honestly.
- **D-04:** Add `--export-har <path>` to `record_cli.py`:
  - Runs `har_exporter.export_capture_to_har(storage.capture_dir, args.export_har)` only after `finalize_result.ok` is True (without mutating the capture dir).
  - Logs export summary to **stderr** so stdout continues to print **only** `storage.capture_dir` on exit `0`.
  - Exits `3` if HAR export fails.

### Documentation Sync (`DOC-05`)
- **D-05:** Full v3 sync across `README.md` and `SKILL.md`:
  - Update `schema_version: 2` -> `schema_version: 3` (noting `v1`/`v2` replay compatibility).
  - Document all v2.0 JSONL manifests and subdirs (`console.jsonl`, `dialogs.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl`/`indexeddb/`, `cache_storage.jsonl`, `cookies.jsonl`, `sse.jsonl`, `workers.jsonl`, `messaging.jsonl`, `webrtc.jsonl`, `screenshots.jsonl`/`screenshots/`, `timing.jsonl`), `session.json["environment"]`, `session.json["pages"]`, and `TransactionState.tls_security_details`.
  - Document `export_har_cli.py`, all new `record_cli.py` flags, and preserve existing unredacted data policy, `main_chrome_cdp` notes, and Cookie-Editor attribution.

### Agent's Discretion
- Exact validation helper for CLI integer bounds in `record_cli.py`.
- Note: update `test_record_cli_contract.py` only if needed — keep stdout-only capture dir contract untouched.

</decisions>

<canonical_refs>
- `.planning/REQUIREMENTS.md` — `CLI-01`..`CLI-03`, `DOC-05`
- `.planning/ROADMAP.md` — Phase 12 scope
- `network_recorder.py` — `finalize_capture_session()`
- `browser_manager.py` — `snapshot_cookies()`, `_drain_priority_commands()`, `_collect_page_storage_now()`, `_capture_timing_snapshot()`, `_poll_live_cookies()`
- `record_cli.py`, `har_exporter.py`, `export_har_cli.py`
- `README.md`, `SKILL.md`

</canonical_refs>

<code_context>
- `BrowserManager._priority_commands` already runs `snapshot_cookies` cleanly via `threading.Event` with bounded timeout — `snapshot_final_state` reuses the exact same safe pattern.
- `record_cli.py` constructs explicit `AppConfig` and passes it directly into `StorageManager`/`NetworkRecorder`/`BrowserManager` (never mutating global `config`).
- `har_exporter.export_capture_to_har()` reads via `RecordingLoader` with zero mutation of `storage.capture_dir`.

</code_context>

<specifics>
- `snapshot_final_state()` must never raise or hang when `self.context` is missing or a page closed mid-snapshot.
- In `record_cli.py`, if `--export-har` is requested alongside a failed browser startup/runtime, skip HAR export and return exit `1` as before.

</specifics>

<deferred>
None.
</deferred>

---

*Phase: 12-Stop-Time Snapshots, CLI & Docs*
*Context gathered: 2026-12-24*
