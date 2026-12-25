# Requirements: Browser Recorder v4.0 — Modern GUI & Full-Fidelity Capture

**Defined:** 2026-12-25
**Core Value:** Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## v4.0 Requirements

All 25 requirements across 6 categories (`DED`, `NET`, `WRK`, `CAP`, `WUI`, `CLI`/`DOC`) are committed in v4.0 scope. Full unredacted capture/display, zero new Python runtime dependencies, `SCHEMA_VERSION = 3` compatibility, and `gcode` / `gemini_code/` isolation remain mandatory.

**Approved visual design references:**
- Light Mode (Light Hybrid): `.planning/design/v4-light-hybrid.jpg` *(note: real app must show unredacted header values — no dot-masking)*
- Dark Mode (VS Code Dark Modern): `.planning/design/v4-vscode-dark.jpg`

### Extended Deduplication (`DED`)

- [x] **DED-04**: `StorageManager` deduplicates `indexeddb/` (and new `cache_storage_bodies/`) artifacts by SHA-256 within each isolated subdir when `enable_dedup=True`, updating `dedup_hits` / `dedup_bytes_saved` in `session.json["runtime_metrics"]`.
- [x] **DED-05**: `StorageManager.save_websocket_frame()` deduplicates identical WebSocket payloads by SHA-256 keyed with payload kind (`txt`/`bin`) inside `websocket/`, preserving `frame.payload_file`, `size`, and replay compatibility.
- [x] **DED-06**: `StorageManager.save_request_body()` deduplicates identical request bodies by SHA-256, and `PersistenceWorker` maintains a `_req_body_resolved_paths` reconciliation map so `txn.post_data_file` is rewritten before `finalize_transaction` (zero dangling manifest paths).

### Network Provenance, ExtraInfo & TLS Fix (`NET`)

- [x] **NET-01**: Fix `network_recorder.py:_snapshot_txn()` so `tls_security_details` is preserved in `manifest.jsonl` for every HTTPS transaction.
- [x] **NET-02**: Persist additive optional CDP provenance fields (`remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `fromPrefetchCache`, `connectionReused`, `connectionId`, plus compact timing phase breakdown) on `TransactionState` / `manifest.jsonl` while keeping `SCHEMA_VERSION = 3`.
- [x] **NET-03**: Capture `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` (wire headers, multi-value `Set-Cookie`, `headersText`, blocked/SameSite metadata) using hop-aware `(requestId, hop_index)` correlation and bounded out-of-order orphan buffers.

### Worker & Service Worker CDP Capture (`WRK`)

- [x] **WRK-01**: Add `worker_cdp.py` using page-level `Target.setAutoAttach(flatten=False)` (dedicated Workers) and a dedicated browser-level CDP session using `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)` (Service/Shared Workers), routing child commands via `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` without touching `BrowserManager._browser_cdp_session` or leaking into `NetworkRecorder.pending_cdp`.
- [x] **WRK-02**: Enable `Network.enable` and `Runtime.enable` on attached worker sessions (strictly gated off `main_chrome_cdp` pure-CDP mode) to record worker `fetch`/XHR requests, responses, console logs, and exceptions into bounded `workers.jsonl` records with explicit `worker_id`/`target_type`/`session_id` provenance and graceful `lifecycle_only` fallback if CDP rejects non-flat attach.
- [x] **WRK-03**: Verify dedicated Worker + Service Worker capture, Stop/teardown cleanup, and zero `pending_cdp` leakage against real isolated headless Chromium.

### Browser-Layer Capture Upgrades (`CAP`)

- [x] **CAP-01**: Upgrade `CACHE_STORAGE_SNAPSHOT_JS` to capture bounded non-opaque response bodies into `cache_storage_bodies/` via `PersistenceWorker` `"stream_artifact"` (skipping opaque `no-cors` responses and enforcing configurable per-entry/total caps with `truncated` flags).
- [x] **CAP-02**: Upgrade `IndexedDB` capture to export bounded binary record values (`ArrayBuffer`, TypedArray, `Blob`, `File`) via a second post-cursor read pass (avoiding `TransactionInactiveError`) and chunked Base64 encoding to `PersistenceWorker` `"stream_artifact"`.
- [x] **CAP-03**: Add bounded `INDEXEDDB_HOOK_JS` mutation tracking (`add`, `put`, `delete`, `clear`, `objectStore` ops) flushed to `indexeddb.jsonl` with safe `onversionchange`/transaction handling and configurable caps.
- [x] **CAP-04**: Extend `DOM_SERIALIZER_JS` to serialize `document.adoptedStyleSheets` and runtime CSSOM rules read-only (guarding cross-origin `sheet.cssRules` `SecurityError` cleanly) without mutating the live page.
- [x] **CAP-05**: Expand `timing_probes.py` with buffered `PerformanceObserver` capture for `paint` (FP/FCP), `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, and `measure`, flushed before Stop/unload into `timing.jsonl`.

### SessionController & Hardened Local Web UI (`WUI`)

- [x] **WUI-01**: Extract UI-agnostic `SessionController` + bounded metadata-only `InspectorRingBuffer` (`maxlen=2000`, no raw bodies cached in RAM) shared cleanly by the new Web UI and session lifecycle.
- [x] **WUI-02**: Serve zero-dependency stdlib `ThreadingHTTPServer` (`127.0.0.1:0`, `daemon_threads=True`, `allow_reuse_address=False`) with per-launch `secrets.token_urlsafe(32)` auth (`#token=` -> `POST /api/auth` -> `HttpOnly; SameSite=Strict` cookie), strict `Host`/`Origin`/`Sec-Fetch-Site` validation, CSP, and path-containment (`RecordingLoader.resolve_path()` / canonical checks) on `/api/body`, `/api/open-folder`, and `/api/export-har`.
- [x] **WUI-03**: Launch the Web UI in a Chrome/Edge `--app=` window (dedicated UI `--user-data-dir`, fixing `config.find_chrome_executable()` for macOS/Linux `msedge` + Windows Edge/Playwright Chromium fallback) with default-browser fallback and safe Windows lifecycle (never killing server solely on `--app=` handoff exit).
- [x] **WUI-04**: Implement pixel-faithful **Light Hybrid** (`.planning/design/v4-light-hybrid.jpg`) and **VS Code Dark Modern** (`.planning/design/v4-vscode-dark.jpg`) themes with persistent `☀ | ☾` toggle, header bar (`Main Chrome ▾` / mode selector, clickable `captures/<date>` open-folder button, `Launch`, `New`, live `■ Stop · MM:SS`, `Export HAR`), Chrome remote-debugging onboarding banner, and 6-chip KPI strip (`Requests`, `Failed`, `WS/SSE`, `Console`, `Storage`, `Dedup Saved`).
- [x] **WUI-05**: Implement filterable Network table (search + `All / Fetch / Doc / WS/SSE / Errors` chips, color-coded method/status badges, 2,000-row cap) + live **Request Inspector** (`Headers | Body | Timing | TLS`) using lazy bounded disk reads (max `1 MiB` preview + Download/Copy), XSS-safe rendering (`textContent` / sandboxed preview), **full unredacted** headers/tokens in both themes, syntax-highlighted JSON preview, and segmented waterfall timing bar.
- [x] **WUI-06**: Implement left-rail views for `Streams` (WS/SSE/Workers/Messaging/WebRTC), `Storage` (Cookies/Web Storage/IDB/Cache), `Console` (`console.*`/pageerror/crash/dialogs), `Media` (Screenshots/Screencast thumbnails), and `Settings` (output dir, all stream toggles, `enable_dedup`, screenshot/screencast/dialog policies, and limits — disabled while recording).
- [x] **WUI-07**: Stream live updates over bounded per-client SSE queues (`512` events drop-oldest) with clean reconnect/snapshot hydration so high-rate capture never blocks `NetworkRecorder.lock` or balloons server memory.
- [x] **WUI-08**: Default `main.py` to the new Web UI while preserving legacy Tkinter `gui.py` behind `--tk` (plus startup fallback) and keeping existing Tk contract tests green.

### CLI Parity, HAR Polish & Docs Sync (`CLI`, `DOC`)

- [x] **CLI-04**: Expose new v4.0 config toggles/caps (worker CDP capture, Cache Storage bodies, IDB binary/mutations, Web Vitals) in `record_cli.py`, and update `config.py` docstring (removing stale claims like "HAR export and screenshot capture are not implemented").
- [x] **DOC-06**: Sync `README.md` and `SKILL.md` (preserving LF line endings & repo-gate tokens) for v3.0 + v4.0 flags, `export_screencast_cli.py`, new manifests/fields, and Web UI / `--tk` launch commands.
- [x] **DOC-07**: Optional additive `har_exporter.py` provenance mapping (`serverIPAddress`, `connection`, `cache`, `_protocol` / `_fromServiceWorker`) and full test-contract updates (`test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, `test_pure_cdp_mode.py`) green on Windows.

## Future Requirements

- Opt-in `waitForDebuggerOnStart: True` flag (with `try/finally Runtime.runIfWaitingForDebugger`) for guaranteed line-1 worker request capture.
- Chronological `cookies.jsonl` / `web_storage.jsonl` diff replay.
- Replay support for WebSockets, IndexedDB, Cache Storage, Workers, WebRTC, and cross-context messaging.

## Out of Scope

| Feature | Reason |
|---------|--------|
| Redacting or masking passwords, tokens, cookies, tabs, or input values (including in the Web UI Inspector) | Full unredacted capture/display is intentional product behavior. |
| Adding new required runtime Python dependencies (`PySide6`, `customtkinter`, `fastapi`, `flask`, `uvicorn`, `pywebview`, `websockets`) | Must remain zero new runtime deps (stdlib + Playwright `1.65.2`). |
| Expanding `main_chrome_cdp` (pure-CDP) mode with `Runtime.enable` or JS probes | Pure-CDP mode intentionally minimizes instrumentation surface. |
| Bumping `SCHEMA_VERSION` to `4` | Keeping `SCHEMA_VERSION = 3` with additive fields preserves `replay/` and existing test contracts. |
| Touching unrelated `gcode` / `gemini_code/` / `pyproject.toml` files | Separate tool sharing the workspace. |
| Testing against real Chrome user profiles or overwriting `captures/` / `user_data/` | Safety and isolation requirement. |

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| DED-04 | Phase 18 | Complete |
| DED-05 | Phase 18 | Complete |
| DED-06 | Phase 18 | Complete |
| NET-01 | Phase 18 | Complete |
| NET-02 | Phase 18 | Complete |
| NET-03 | Phase 18 | Complete |
| WRK-01 | Phase 19 | Complete |
| WRK-02 | Phase 19 | Complete |
| WRK-03 | Phase 19 | Complete |
| CAP-01 | Phase 20 | Complete |
| CAP-02 | Phase 20 | Complete |
| CAP-03 | Phase 20 | Complete |
| CAP-04 | Phase 20 | Complete |
| CAP-05 | Phase 20 | Complete |
| WUI-01 | Phase 21 | Complete |
| WUI-02 | Phase 21 | Complete |
| WUI-03 | Phase 21 | Complete |
| WUI-04 | Phase 21 | Complete |
| WUI-05 | Phase 21 | Complete |
| WUI-06 | Phase 21 | Complete |
| WUI-07 | Phase 21 | Complete |
| WUI-08 | Phase 21 | Complete |
| CLI-04 | Phase 22 | Complete |
| DOC-06 | Phase 22 | Complete |
| DOC-07 | Phase 22 | Complete |

**Coverage:**
- v4.0 requirements: 25 total
- Mapped to phases: 25
- Unmapped: 0

---
*Requirements defined: 2026-12-25*
*Traceability updated: 2026-12-25 after v4.0 roadmap creation*
