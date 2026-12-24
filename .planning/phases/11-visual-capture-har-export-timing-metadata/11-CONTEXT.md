# Phase 11: Visual Capture, HAR Export & Timing Metadata - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Deliver the final milestone v2.0 capabilities in default Playwright + CDP modes (`isolated` and `main_chrome`): configurable bounded screenshots (`VIS-01`), standalone HAR 1.2 exporter CLI (`VIS-02`), Navigation/Resource Timing waterfalls (`VIS-03`), and session environment metadata + CDP TLS `securityDetails` (`VIS-04`).

</domain>

<decisions>
## Implementation Decisions

### Screenshots (`VIS-01`)
- **D-01:** Add explicit `AppConfig` screenshot settings (do **not** reuse dead flag name `enable_screenshots` which is forbidden by `test_config_honesty.py`):
  - `screenshot_mode: str = "off"` (`"off" | "navigation" | "interaction" | "interval"`)
  - `screenshot_format: str = "jpeg"` (`"jpeg" | "png"`, JPEG quality `80`)
  - `screenshot_interval_ms: int = 2000`
  - `max_screenshots: int = 100`
  - `max_screenshot_bytes: int = 50 * 1024 * 1024` (50 MB total session cap)
- **D-02:** Capture viewport-only screenshots (`full_page=False`, fast & low-memory) strictly inside `RECORDING` (`self.running and self.recorder.can_admit_new()`), persisting image bytes via causal `PersistenceWorker` `"stream_artifact"` to `screenshots/<id>.<ext>` (`screenshots.jsonl`, `path_field="file_path"`, `required=False`).
- **D-03:** Enforce both `max_screenshots` count cap and cumulative `max_screenshot_bytes` cap — when capped, stop writing new image bytes and record at most one `truncated: true` summary marker (or log once). Keep `screenshots.jsonl` observational (`ReplayWarning`).

### HAR 1.2 Exporter CLI (`VIS-02`)
- **D-04:** Create reusable `har_exporter.py` + standalone CLI `export_har_cli.py`:
  - Usage: `python export_har_cli.py <capture_dir> -o <output.har> [--no-bodies] [--max-body-bytes N]` (default `5 * 1024 * 1024` = 5 MB per body).
  - Exit codes: `0` success, `1` write/export error, `2` invalid/missing capture directory.
  - Reuse `replay/loader.py`'s `RecordingLoader` so v1/v2/v3 captures load identically with Windows-safe path validation and **zero mutation** of the source capture directory.
- **D-05:** Emit valid HAR 1.2 JSON (`log.version == "1.2"`, `log.creator`, `log.pages`, `log.entries`):
  - Inline response bodies by default up to `--max-body-bytes` (`text` UTF-8 for text/JSON/XML/JS/CSS MIME types, `base64` with `encoding: "base64"` for binary; omitted with `--no-bodies` or when exceeding cap).
  - Include WebSocket messages as `_webSocketMessages` extension entries when `websocket.jsonl` exists.
  - Map `request_headers` / `response_headers`, `post_data`, `request_cookies`, `status`, `statusText`, `content`, `timings`, and `serverIPAddress`/TLS metadata cleanly.

### Navigation & Resource Timing (`VIS-03`)
- **D-06:** Capture `performance.getEntriesByType('navigation')` and `performance.getEntriesByType('resource')` on `load` (and best-effort Stop/shutdown) into `timing.jsonl` (`required=False`) via `AppConfig.enable_timing_capture: bool = True`.
- **D-07:** Compute derived waterfall metrics (`dns_ms`, `tcp_ms`, `tls_ms`, `ttfb_ms`, `download_ms`, `total_ms`, and for navigation `dom_content_loaded_ms`, `load_ms`), dedupe per page by `(entryType, name, startTime)`, and cap at **500 entries per snapshot** (`truncated: true` when clipped).

### Environment Metadata & TLS `securityDetails` (`VIS-04`)
- **D-08:** Add `AppConfig.enable_env_metadata: bool = True` and capture `environment` dict into `session.json` once on the first capturable page load:
  - `viewport` (`width`, `height`), `devicePixelRatio`, `userAgent`, `locale` (`navigator.language`), `timezone` (`Intl.DateTimeFormat().resolvedOptions().timeZone`).
- **D-09:** Add optional backward-compatible `tls_security_details: Optional[Dict[str, Any]] = None` on `TransactionState` (`models.py`), populated directly from CDP `Network.responseReceived` `response.securityDetails` (`protocol`, `cipher`, `keyExchange`, `issuer`, `subjectName`, `validFrom`, `validTo`, `signedCertificateTimestampList` omitted/kept compact) with zero extra CDP calls (`None` for plain HTTP).

### Capabilities & Replay Compatibility
- **D-10:** Update `BrowserManager.apply_capabilities()` honestly (leaving `main_chrome_cdp` untouched):
  - `"screenshots"`: `f"mode_{mode}"` (or `"disabled"` when `"off"` — wait: `"supported"` when mode != `"off"`, `"disabled"` when `"off"` matches our Phase 6–10 convention cleanly!)
  - `"timing"`: `"supported"` if `enable_timing_capture` else `"disabled"`
  - `"env_metadata"`: `"supported"` if `enable_env_metadata` else `"disabled"`
  - `"tls_security"`: `"supported"` if `enable_cdp` else `"disabled"`
- **D-11:** Keep `screenshots.jsonl` and `timing.jsonl` observational (`ReplayWarning`, strict HTTP replay still `PASS`).

### Agent's Discretion
- Exact throttling/debounce on `screenshot_mode="interaction"` (e.g., 500 ms debounce after interactions to avoid capturing 100 identical frames during a rapid click/scroll burst).
- Exact HAR 1.2 helper decomposition inside `har_exporter.py`.
- Whether `timing_probes.py` holds the timing & environment JS helpers cleanly (matching Phases 9 & 10).

</decisions>

<canonical_refs>
## Canonical References

- `.planning/PROJECT.md` — v2.0 goals, unredacted data policy, repo boundaries
- `.planning/REQUIREMENTS.md` — `VIS-01`..`VIS-04`
- `.planning/ROADMAP.md` — Phase 11 scope and success criteria
- `.planning/phases/06-schema-v3-foundation-replay-compatibility/06-CONTEXT.md` — `SCHEMA_VERSION = 3`, lazy `"stream_jsonl"` / `"stream_artifact"`, observational replay verdict policy
- `models.py` — `TransactionState`
- `storage.py` — `write_session_info()`, `self.capabilities`
- `network_recorder.py` — `attach_cdp_response()`
- `browser_manager.py` — `run()`, `on_page()`, `apply_capabilities()`, `_handle_interaction()`, `_drain_commands()`
- `replay/loader.py` — `RecordingLoader` (reused by `har_exporter.py`)
- `config.py` — `AppConfig`
- `recorder_tests/test_config_honesty.py` — `_DEAD_FLAGS` (forbids `enable_screenshots`!), `_EXPECTED_COMMITTED_FIELDS`

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `PersistenceWorker` `"stream_artifact"` already handles atomic, Windows-safe, causal artifact-before-manifest writes (`screenshots/` + `screenshots.jsonl`).
- `RecordingLoader` (`replay/loader.py`) already validates `schema_version` (`1..3`), safely resolves Windows paths, and streams `manifest.jsonl`, `navigation.jsonl`, `websocket.jsonl`, and `resources/` with zero mutation.
- `NetworkRecorder.attach_cdp_response()` already receives CDP `Network.responseReceived`, where `event["response"].get("securityDetails")` is delivered directly by Chromium for HTTPS responses!

### Integration Points
- `config.py`: add `screenshot_mode`, `screenshot_format`, `screenshot_interval_ms`, `max_screenshots`, `max_screenshot_bytes`, `enable_timing_capture`, `enable_env_metadata`.
- `models.py`: add optional `tls_security_details: Optional[Dict[str, Any]] = None` to `TransactionState`.
- `network_recorder.py`: populate `tls_security_details` inside `attach_cdp_response()` when present.
- `storage.py`: add `environment: Optional[Dict[str, Any]] = None` + `set_environment()` persisted as `"environment"` in `session.json` when set.
- `browser_manager.py`: screenshots (`navigation` / `interaction` / `interval`), timing/env evaluation, and `apply_capabilities()` for the final 4 v2.0 capability flags.
- `har_exporter.py` + `export_har_cli.py`: standalone HAR 1.2 exporter & CLI.
- `recorder_tests/test_config_honesty.py`: update `_EXPECTED_COMMITTED_FIELDS` and field count for the 7 new `AppConfig` fields (`in (36, 38)`).

</code_context>

<specifics>
## Specific Ideas

- Never let `page.screenshot()` block shutdown or raise on closed pages — guard strictly with `self.running`, `self.recorder.can_admit_new()`, `not page.is_closed()`, and short `timeout=5000`.
- For `export_har_cli.py`, support both UTF-8 text and binary base64 body decoding cleanly without mutating the source capture directory.
- Notice `TransactionState.tls_security_details` defaults to `None` so existing v1/v2/v3 replay captures load with 100% backward compatibility.

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within Phase 11 scope. Continuous video/screencast (`FUT-02`) remains deferred.

</deferred>

---

*Phase: 11-Visual Capture, HAR Export & Timing Metadata*
*Context gathered: 2026-12-24*
