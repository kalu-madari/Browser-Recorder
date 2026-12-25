# Phase 21: `SessionController` & Hardened Local Web UI - Research

**Researched:** 2026-12-25
**Domain:** UI-agnostic session controller + zero-dependency hardened loopback HTTP/SSE desktop Web UI (Light Hybrid & VS Code Dark Modern) + Chrome/Edge `--app=` launcher
**Confidence:** HIGH

## Summary

Phase 21 extracts the session-lifecycle orchestration currently embedded inside Tkinter's `AppGUI` (`gui.py`) into a UI-agnostic `SessionController` with a bounded metadata-only `InspectorRingBuffer` (`maxlen=2000`, zero raw request/response body bytes cached in RAM), and wraps it in a zero-dependency, security-hardened local Web UI (`web_ui/` package) served over stdlib `http.server.ThreadingHTTPServer` + Server-Sent Events (`text/event-stream`) and vanilla HTML/CSS/ES6+ static assets. `main.py` switches to the Web UI by default while keeping legacy Tkinter `gui.py` intact behind `--tk` (and as an automatic startup fallback).

Phases 18–20 already landed **all** backend data producers Phase 21 needs: `SCHEMA_VERSION = 3` remains unchanged, `network_recorder.py:_snapshot_txn()` now preserves `tls_security_details`, `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `extra_response_headers_text`, `extra_request_metadata`, `extra_response_metadata`, and `response_provenance` (including compact CDP `timing` milestones), `worker_cdp.py` emits bounded worker `network`/`console`/`exception`/`lifecycle` rows to `workers.jsonl`, `storage_probes.py` emits `cache_storage_bodies/` and `indexeddb` binary/mutation records, `timing_probes.py` emits Web Vitals to `timing.jsonl`, and `storage.py` deduplicates `resources/`, `request_bodies/` (with `PersistenceWorker._req_body_resolved_paths` reconciliation), `websocket/`, `screenshots/`, `screencast/`, `indexeddb/`, and `cache_storage_bodies/`.

**Three critical live-code findings discovered during this research directly prevent subtle Phase 21 bugs:**
1. **`GUIEvent` never sets `resource` or reconciled `post_data_file`:** `network_recorder.py:2937` emits `GUIEvent(type="COMPLETED", ...)` *before* `PersistenceWorker._execute_task("finalize_transaction")` attaches `txn.resource` from `_staged_resources` and rewrites deduplicated `txn.post_data_file` from `_req_body_resolved_paths` (`persistence_worker.py:448-467`). If `/api/transactions/<seq>/body` only trusts the ring buffer, every live request click will look body-less until Stop. Fix with an authoritative lookup/callback (or optional `on_txn_finalized` hook from `PersistenceWorker` sending only metadata `(sequence, resource_dict, body_status, post_data_file, request_body_status)` to `SessionController` — zero body bytes in RAM).
2. **`GUIEvent(type="FAILED")` is never emitted by `network_recorder.py`:** Only `"STARTED"`, `"UPDATED"`, `"COMPLETED"`, and dict `{"type": "WS_UPDATED", "stats": active_ws_count}` are actually emitted (`network_recorder.py:1249, 1494, 2307, 2938, 3180`). Failed-request counters, error row styling, and the `Errors` filter chip **must** check `bool(txn.error) or (txn.status is not None and txn.status >= 400)` in addition to `event.type == "FAILED"`.
3. **Mockup policy conflict:** `v4-light-hybrid.jpg` draws `Authorization: Bearer ••••••••` (dot-masked), whereas `v4-vscode-dark.jpg` shows `Authorization: Bearer eyJhbGciOiJIUzI1Ni...`. Per mandatory project policy, **both** themes **must** display full **unredacted** header, cookie, token, and body values with NO dot-masking (long strings may wrap cleanly or scroll horizontally with Copy/Expand controls, never masked).

**Primary recommendation:** Build `session_controller.py` first (reusing `finalize_capture_session()` and preserving `gui.py` untouched for contract tests), then `web_ui/{security,sse,inspector,launcher,server}.py` + `web_ui/static/*` with strict loopback security enforced from the very first commit, and wire `main.py` last with `--tk` preserved.

## Project Constraints (from GEMINI.md)

- **Compatibility:** Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome/Edge detection working in `config.py`.
- **Data Policy:** Preserve **full unredacted capture and display** of every tab, password, token, cookie, header, and input value (no dot-masking in the Request Inspector).
- **Repo Boundary:** Do **not** edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies:** Keep runtime dependencies minimal and pinned — **zero new required runtime Python packages** (`requirements.lock` stays `playwright==1.65.2`, `greenlet==3.5.6`; `websockets==15.0.1` stays dev-only).
- **Safety:** Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.
- **Schema:** Keep `SCHEMA_VERSION = 3` unchanged (`models.py:6`).
- **Legacy GUI:** Preserve legacy Tkinter `gui.py` behind `main.py --tk` (plus startup fallback) and keep existing Tk contract tests (`recorder_tests/test_gui_v3_controls.py`, `recorder_tests/test_gui_async_ux.py`, `recorder_tests/test_pure_cdp_mode.py`) green.
- **Line endings & CI gates:** Preserve LF line endings on manifests/workflows/docs checked by `recorder_tests/test_phase5_repo_gates.py`.

## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| **WUI-01** | Extract UI-agnostic `SessionController` + bounded metadata-only `InspectorRingBuffer` (`maxlen=2000`, no raw bodies cached in RAM) shared cleanly by the new Web UI and session lifecycle. | Section: *Event Shapes & SessionController Architecture* — maps all `GUIEvent` / `gui_msg_queue` shapes, `post_data` stripping, and `on_txn_finalized` metadata reconciliation. |
| **WUI-02** | Serve zero-dependency stdlib `ThreadingHTTPServer` (`127.0.0.1:0`, `daemon_threads=True`, `allow_reuse_address=False`) with per-launch `secrets.token_urlsafe(32)` auth (`#token=` -> `POST /api/auth` -> `HttpOnly; SameSite=Strict` cookie), strict `Host`/`Origin`/`Sec-Fetch-Site` validation, CSP, and path-containment (`RecordingLoader.resolve_path()` / canonical checks) on `/api/body`, `/api/open-folder`, and `/api/export-har`. | Section: *Security Architecture* & *Security Domain* — full HTTP/SSE API surface, DNS-rebinding/CSRF/XSS/traversal defenses, and `allow_reuse_address=False` Windows rule. |
| **WUI-03** | Launch the Web UI in a Chrome/Edge `--app=` window (dedicated UI `--user-data-dir`, fixing `config.find_chrome_executable()` for macOS/Linux `msedge` + Windows Edge/Playwright Chromium fallback) with default-browser fallback and safe Windows lifecycle. | Section: *Browser Launcher & `config.py` Fixes* — exact gaps in `config.py:63-109` and Windows handoff exit mitigation. |
| **WUI-04** | Implement pixel-faithful Light Hybrid (`v4-light-hybrid.jpg`) and VS Code Dark Modern (`v4-vscode-dark.jpg`) themes with persistent `☀ | ☾` toggle, header bar, Chrome remote-debugging onboarding banner, and 6-chip KPI strip. | Section: *Visual & Layout Specification* — exact color tokens, typography, header layout, onboarding banner, and KPI chips from both approved mockups (with unredacted override). |
| **WUI-05** | Implement filterable Network table (search + `All / Fetch / Doc / WS/SSE / Errors` chips, color-coded method/status badges, 2,000-row cap) + live Request Inspector (`Headers | Body | Timing | TLS`) using lazy bounded disk reads (`1 MiB` preview + Download/Copy), XSS-safe rendering, full unredacted headers/tokens, syntax-highlighted JSON, segmented waterfall timing bar. | Section: *Manifest/Transaction Schemas*, *Visual & Layout Specification*, and *Security Architecture*. |
| **WUI-06** | Implement left-rail views for `Streams`, `Storage`, `Console`, `Media`, and `Settings` (output dir, all stream toggles, `enable_dedup`, screenshot/screencast/dialog policies, and limits — disabled while recording). | Section: *Exact Disk Schemas (JSONL)* & *Exact `AppConfig` Fields for Settings*. |
| **WUI-07** | Stream live updates over bounded per-client SSE queues (`512` events drop-oldest) with clean reconnect/snapshot hydration so high-rate capture never blocks `NetworkRecorder.lock` or balloons server memory. | Section: *Event Shapes & SSE Hub Design*. |
| **WUI-08** | Default `main.py` to the new Web UI while preserving legacy Tkinter `gui.py` behind `--tk` (plus startup fallback) and keeping existing Tk contract tests green. | Section: *Existing Contract Tests & `main.py` Integration*. |

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Session lifecycle (`Launch`, `Start`, `Stop`, `New`, `Export HAR`, `Open Folder`), `AppConfig` copy, `InspectorRingBuffer` (`maxlen=2000`) | `session_controller.py` (Backend Core) | `web_ui/server.py` (HTTP adapter) | Keeps stop/drain/new-session concurrency invariants (`_session_gen`, `_stopping`, `_resetting_session`) out of HTTP handlers and independent of Tkinter. |
| Loopback auth, Host/Origin/Sec-Fetch-Site validation, CSP, canonical path containment | `web_ui/security.py` (Backend Security) | `replay/loader.py` (`RecordingLoader.resolve_path`) | Single auditable security gate before any API action or file access; reuses proven SAF-06 containment. |
| Live event fan-out & reconnect hydration | `web_ui/sse.py` (Backend Streaming) | `web_ui/static/app.js` (`EventSource`) | Per-client bounded `Queue(maxsize=512)` isolates slow/suspended tabs from `SessionController` and `NetworkRecorder.lock`. |
| Lazy body / artifact / JSONL stream reads | `web_ui/inspector.py` (Backend Storage Reader) | `storage.py` / disk | Zero raw body bytes in Python RAM; enforces `1 MiB` preview cap and Windows-safe open/read/close per request. |
| Chrome/Edge `--app=` window launch & graceful fallback | `web_ui/launcher.py` (OS Process Integration) | `config.py` (`find_chrome_executable`) | Dedicated UI `--user-data-dir` avoids clobbering `user_data/` or real profiles; handles Windows handoff exit. |
| Dual-theme rendering, filtering, Request Inspector tabs, waterfall bar, Settings form | `web_ui/static/*` (Browser UI) | — | Pure vanilla ES modules + CSS custom properties; zero build step; `textContent`-only rendering for captured data. |
| Legacy Tkinter fallback (`--tk`) | `gui.py` (Preserved Legacy UI) | `main.py` (Entry selector) | Preserves 100% compatibility with existing Tk contract tests without feature drift. |

## Standard Stack

Zero new external packages are added in Phase 21. Everything uses Python stdlib (`>=3.10`, observed `3.12.10`), existing repo modules, and browser-native APIs `[VERIFIED: requirements.lock, recorder_tests/test_phase5_repo_gates.py:55-86]`.

### Core
| Library / Module | Version | Purpose | Why Standard |
|------------------|---------|---------|--------------|
| `http.server.ThreadingHTTPServer` + `BaseHTTPRequestHandler` | Python stdlib (`3.12.10`) | Loopback REST + static asset + SSE server (`127.0.0.1:0`) | Zero new deps; `daemon_threads=True` + `allow_reuse_address=False`. |
| `secrets` / `hmac` / `hashlib` | Python stdlib | `secrets.token_urlsafe(32)` auth token + `hmac.compare_digest` | Constant-time loopback auth; zero deps. |
| `queue` / `collections.deque` / `threading` | Python stdlib | `InspectorRingBuffer` (`maxlen=2000`), SSE client queues (`maxsize=512`), event pump thread | Exact same primitives used across `gui.py` and `network_recorder.py`. |
| `urllib.parse` / `mimetypes` / `json` / `os` / `subprocess` / `webbrowser` | Python stdlib | Query parsing, static MIME types, JSON/JSONL, safe `os.startfile`/`open`/`xdg-open`, browser fallback | Offline-ready, zero external deps. |
| Vanilla HTML5 / CSS3 Custom Properties / ES6+ Modules | Chromium-native | Light Hybrid & VS Code Dark Modern SPA (`web_ui/static/`) | Zero npm/Vite/bundler step; instant `data-theme="light|dark"` switching. |
| `playwright` (existing, locked) | `1.65.2` | Browser recording runtime + Chromium executable fallback path | Sole runtime dependency already verified in `requirements.lock`. |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Stdlib `ThreadingHTTPServer` + SSE | `fastapi` / `uvicorn` / `flask` / `websockets` | Violates zero-new-runtime-dep constraint and fails `test_phase5_repo_gates.py::test_manifests_pinned_and_minimal`. |
| Server-Sent Events (`EventSource`) | Hand-rolled RFC 6455 WebSocket | Error-prone over stdlib; UI commands are low-rate REST `POST`s, making SSE + `fetch()` strictly simpler. |
| Vanilla ES modules (`web_ui/static/`) | React / Vite / Tailwind | Adds Node.js build pipeline violating script-run-only architecture. |
| Chrome/Edge `--app=` window | `pywebview` / Electron / PySide6 | Adds large external runtime dependencies. |

**Installation:** No package changes required (`requirements.txt`, `requirements.lock`, and `requirements-dev.txt` remain untouched).

## Package Legitimacy Audit

> Zero new external packages are introduced in Phase 21. Existing locked runtime (`playwright==1.65.2`, `greenlet==3.5.6`) and dev (`pytest`, `pytest-timeout`, `websockets`, `PyYAML`) manifests remain untouched `[VERIFIED: recorder_tests/test_phase5_repo_gates.py:55-86]`.

| Package | Registry | Age | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|-----|-----------|-------------|---------|-------------|
| *(none added)* | — | — | — | — | N/A | Zero new dependencies |

**Packages removed due to [SLOP] verdict:** none
**Packages flagged as suspicious [SUS]:** none

## Architecture Patterns

### System Architecture Diagram

```text
main.py (default: Web UI  |  --tk / startup error fallback: gui.AppGUI)
   │
   ├──► web_ui/launcher.py ──► Chrome / Edge --app=http://127.0.0.1:<port>/#token=<tok>
   │                           (dedicated UI --user-data-dir; fallback: PW Chromium -> webbrowser)
   │
   └──► web_ui/server.py (ThreadingHTTPServer 127.0.0.1:0, allow_reuse_address=False, daemon_threads=True)
          ├── security.py  (Host/Origin/Sec-Fetch-Site, #token -> HttpOnly SameSite=Strict cookie, CSP)
          ├── static/*     (explicit allowlist SPA: Light Hybrid & VS Code Dark Modern)
          ├── sse.py       (SSEHub: bounded per-client Queue(512), drop-oldest + resync, 15s ping)
          ├── inspector.py (lazy disk reader: RecordingLoader.resolve_path(), 1 MiB cap, closed per req)
          │
          ▼
   session_controller.py (UI-agnostic SessionController + InspectorRingBuffer maxlen=2000)
          ├── Owns: gui_queue(4096), gui_msg_queue(256), _session_gen, _stopping, _resetting_session
          ├── Event pump thread drains gui_msg_queue + gui_queue + polls get_stream_counters() (250ms)
          ├── Broadcasts coalesced deltas to SSEHub (zero locks held across socket I/O)
          └── Delegates: StorageManager, NetworkRecorder, BrowserManager, finalize_capture_session, har_exporter
```

### Recommended Project Structure

```text
browser_recorder/
├── session_controller.py      # NEW: SessionController + InspectorRingBuffer (UI-agnostic)
├── web_ui/                    # NEW: Zero-dependency hardened local Web UI package
│   ├── __init__.py            # Docstring + lazy run_web_ui() entry (no barrel imports)
│   ├── server.py              # ThreadingHTTPServer subclass + explicit route table
│   ├── security.py            # Token auth, cookie exchange, Host/Origin/Sec-Fetch-Site, CSP, open-folder guard
│   ├── sse.py                 # Bounded per-client SSE fan-out hub + keepalive ping
│   ├── inspector.py           # Lazy disk reader backed by RecordingLoader.resolve_path()
│   ├── launcher.py            # Chrome/Edge --app= launcher + Playwright/webbrowser fallbacks
│   └── static/
│       ├── index.html         # SPA shell (zero external CDNs, inline-free CSP safe)
│       ├── theme.css          # Light Hybrid & VS Code Dark Modern CSS custom properties
│       ├── app.css            # Shell layout: header, banner, rail, KPI strip, table, inspector
│       ├── app.js             # Auth bootstrap (#token -> cookie), EventSource sync, theme toggle
│       ├── views.js           # Network, Streams, Storage, Console, Media, Settings views
│       └── inspector.js       # Headers | Body | Timing (waterfall) | TLS tabs (XSS-safe DOM)
├── config.py                  # Small fix: msedge on darwin/linux + winreg + find_app_window_executable()
├── persistence_worker.py      # Optional 5-line metadata callback hook for live resource/dedup sync
├── main.py                    # Default Web UI launcher + --tk / --no-open / --port + fallback
└── gui.py                     # PRESERVED untouched for --tk and existing contract tests
```

---

### 1. Exact Event Shapes & `SessionController` Architecture (WUI-01, WUI-07)

#### A. Live `gui_msg_queue` Control Messages (`maxsize=256`)

All verified verbatim from `browser_manager.py` and `gui.py`:

| Source | Exact Dict Shape | Citation |
|--------|-----------------|----------|
| `BrowserManager._run_isolated` / startup | `{"type": "STATE", "state": "STARTING"}` | `[VERIFIED: browser_manager.py:1416]` |
| `BrowserManager._wait_for_chrome_debug_endpoint` | `{"type": "STATE", "state": "WAITING_FOR_CHROME_DEBUG", "url": "chrome://inspect/#remote-debugging", "user_data_dir": chrome_ud}` | `[VERIFIED: browser_manager.py:1224-1229]` |
| `BrowserManager._wait_for_chrome_debug_endpoint` | `{"type": "STATE", "state": "CONNECTING_CHROME"}` | `[VERIFIED: browser_manager.py:1245]` |
| `BrowserManager` (pure CDP & normal attach) | `{"type": "STATE", "state": "READY"}` | `[VERIFIED: browser_manager.py:1268, 2183]` |
| `BrowserManager` (startup/runtime failure) | `{"type": "STATE", "state": "ERROR", "error": str(e)}` | `[VERIFIED: browser_manager.py:1277, 1424, 2260]` |
| `BrowserManager` (exit/disconnect) | `{"type": "STATE", "state": "CLOSED"}` | `[VERIFIED: browser_manager.py:1280, 1425, 2311]` |
| `AppGUI._begin_async_stop` worker | `{"type": "STATE", "state": "RECORDING_STOPPED", "finalize_result": res, "from_browser_exit": from_browser_exit, "error": error_text, "session_gen": session_gen, "storage": storage}` | `[VERIFIED: gui.py:752-763]` |
| `AppGUI.new_session` worker | `{"type": "STATE", "state": "NEW_SESSION_READY", "finalize_result": finalize_res, "error": error_text, "prev_bm": browser_manager, "prev_worker": prev_worker, "stop_thread": stop_thread}` | `[VERIFIED: gui.py:908-919]` |
| `AppGUI._start_har_export` worker | `{"type": "STATE", "state": "HAR_EXPORT_DONE", "summary": summary, "src_dir": src_dir, "output_path": out_path}` | `[VERIFIED: gui.py:617-626]` |
| `AppGUI._start_har_export` worker (err) | `{"type": "STATE", "state": "HAR_EXPORT_ERROR", "error": str(exc), "src_dir": src_dir, "output_path": out_path}` | `[VERIFIED: gui.py:604-614]` |
| Terminal preservation list | `("ERROR", "CLOSED", "RECORDING_STOPPED", "NEW_SESSION_READY", "READY_TO_DESTROY", "HAR_EXPORT_DONE", "HAR_EXPORT_ERROR")` | `[VERIFIED: gui.py:38-46]` |

#### B. Live `gui_queue` Network Events (`maxsize=4096`)

Exact emissions from `network_recorder.py` (drop-oldest on full, increments `counters["dropped_ui_events"]` `[VERIFIED: network_recorder.py:737-758]`):

- `GUIEvent(type="STARTED", transaction=TransactionState(..., correlation_state="PENDING_CDP"))` `[VERIFIED: network_recorder.py:1493-1510]`
- `GUIEvent(type="UPDATED", transaction=ui_snap)` `[VERIFIED: network_recorder.py:2307]`
- `GUIEvent(type="COMPLETED", transaction=txn_snap)` (on page close) `[VERIFIED: network_recorder.py:1248-1250]`
- `GUIEvent(type="COMPLETED", transaction=_snapshot_txn(txn_snap), body_size=body_size)` `[VERIFIED: network_recorder.py:2937-2942]`
- `{"type": "WS_UPDATED", "stats": active_ws_count}` `[VERIFIED: network_recorder.py:3179-3181]`

**Critical nuance 1 — No `"FAILED"` event type is emitted:** `GUIEvent.type` docstring lists `"FAILED"` `[VERIFIED: models.py:165]`, but `network_recorder.py` always emits `"COMPLETED"`. `InspectorRingBuffer` MUST compute `is_error = bool(txn.error) or (txn.status is not None and txn.status >= 400)`!

**Critical nuance 2 — Raw `post_data` inside `GUIEvent.transaction`:** `_snapshot_txn()` copies `txn.post_data` `[VERIFIED: network_recorder.py:404]`. `InspectorRingBuffer.upsert()` **must drop/null `post_data`** when storing the ring-buffer entry (keeping only metadata like `has_post_data: bool`, `post_data_file`, `post_data_sha256`, `post_data_truncated`, `request_body_status`), so raw request bodies never accumulate in RAM across 2,000 rows! When the user selects a row in the Inspector, `GET /api/transactions/<seq>/body?side=request` reads from disk (`post_data_file`) lazily.

**Critical nuance 3 — `txn.resource` & deduplicated `post_data_file` arrive AFTER `GUIEvent("COMPLETED")`:** In `persistence_worker.py:448-467`, `finalize_transaction` pops `self._staged_resources.pop(txn.sequence, None)` and `self._req_body_resolved_paths.pop(txn.post_data_file, None)`. Therefore, `GUIEvent("COMPLETED")` carries `txn.resource == None` and the pre-dedup `post_data_file`. Solution (pick the simplest clean path):
- Add an optional `on_txn_finalized: Optional[Callable[[dict], None]] = None` callback on `PersistenceWorker` (default `None` — zero impact on existing callers/tests) invoked **outside `self._cond`** right after `self.storage.finalize_transaction(txn)` returns, passing a tiny metadata-only dict (`sequence`, `resource`, `body_status`, `post_data_file`, `request_body_status`).
- **Fallback in `inspector.py`:** If a user clicks a row whose ring-buffer entry has `resource is None` and `body_status == "PENDING"`, return HTTP `202` with `{"status": "pending", "body_status": "PENDING"}` (never a false `404` and never blocking on `flush()`). If the session is already `SEALED`, look up the authoritative record lazily from `manifest.jsonl`.

#### C. Lock-Free Counters (`get_stream_counters()`)

`BrowserManager.get_stream_counters()` is guaranteed lock-free (never acquires `recorder.lock`) and returns **exactly 12 keys** `[VERIFIED: browser_manager.py:829-844]`:
```python
{
    "console": int(self._console_counter),
    "dialogs": int(self._dialog_counter),
    "web_storage": int(self._storage_event_counter),
    "indexeddb": int(self._idb_counter),
    "cache_storage": int(self._cache_storage_counter),
    "cookies": int(self._cookie_event_counter),
    "sse": int(self._sse_counter),
    "workers": int(self._worker_counter),
    "messaging": int(self._messaging_counter),
    "webrtc": int(self._webrtc_counter),
    "screenshots": int(self._ss_counter),
    "timing": int(self._timing_counter),
}
```
Note: `screencast` frames are **not** in `get_stream_counters()` (locked to 12 keys by `test_gui_v3_controls.py:25-38`). Read `screencast` count directly via an optional lightweight getter `getattr(bm, "_screencast_counter", 0)` or `Media` view fetch — do **not** alter `get_stream_counters()` keys!

#### D. SSE Hub & Reconnect Hydration (WUI-07)

- Each `/api/events` client registers a bounded `queue.Queue(maxsize=512)` in `SSEHub`.
- **Drop-oldest policy:** On `queue.Full`, pop the oldest item (outside any socket write) and enqueue a `{"type": "resync"}` sentinel so the client calls `GET /api/state` + `GET /api/transactions` to re-hydrate cleanly.
- **Heartbeat:** Send `: ping\n\n` every `15` seconds so dead sockets are detected quickly and threads exit via `finally`.
- **Event pump coalescing:** `SessionController` runs a single daemon pump thread draining `gui_msg_queue` (immediate) and `gui_queue` (up to `100` items per tick, sleeping `~50 ms`), plus coalescing `stats` / `counters` broadcasts to every `~250 ms` so burst traffic (e.g., 500 req/s) never floods SSE or locks `NetworkRecorder.lock`.
- **Zero locks during socket I/O:** Snapshot client queue list under `SSEHub._lock`, release lock, then call `q.put_nowait()`. Each handler thread owns only its own socket write inside `try/except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError)`.
- **SSE reconnect protocol:** When `EventSource` reconnects (or receives `event: resync`), frontend immediately calls `GET /api/state` and `GET /api/transactions` to replace its snapshot cleanly.

---

### 2. Exact On-Disk Schemas (All JSONL Manifests & `TransactionState`) (WUI-05, WUI-06)

Every filename below was verified directly in `storage.py`, `browser_manager.py`, `worker_cdp.py`, and `replay/loader.py`:

#### A. `TransactionState` (`manifest.jsonl`) `[VERIFIED: models.py:114-160]`

Core fields: `id`, `sequence`, `url`, `method`, `request_headers`, `request_time`, `resource_type`, `page_id`, `frame_id`, `frame_url`, `post_data`, `post_data_file`, `post_data_truncated`, `request_body_status`, `request_cookies`, `initiator`, `response_time`, `status`, `status_text`, `response_headers`, `content_type`, `resource` (`{file_path, size, sha256, mime_type, extension}`), `error`, `completed`, `completion_time`, `finalized`, `correlation_state`, `schema_version` (`3`), `body_status` (`PENDING | SAVED | EMPTY | NOT_APPLICABLE | SKIPPED_DISABLED | SKIPPED_TOO_LARGE | UNAVAILABLE | FAILED_WRITE | SKIPPED_QUEUE_OVERFLOW`), `failure_group_id`, `failure_ambiguity`, `post_data_sha256`, `collision_candidates`.

Phase 18 additive fields on `TransactionState` `[VERIFIED: models.py:152-159, network_recorder.py:44-112]`:
- `tls_security_details`: `{"protocol", "cipher", "keyExchange", "issuer", "subjectName", "validFrom", "validTo"}` (plus any CDP keys present) `[VERIFIED: network_recorder.py:45-52]`
- `extra_request_headers`: `Dict[str, str]`
- `extra_response_headers`: `Dict[str, str]`
- `extra_response_status_code`: `Optional[int]`
- `extra_response_headers_text`: `Optional[str]`
- `extra_request_metadata`: `Optional[Dict[str, Any]]`
- `extra_response_metadata`: `Optional[Dict[str, Any]]`
- `response_provenance`: `{"remote_ip", "remote_port", "protocol", "from_disk_cache", "from_service_worker", "from_prefetch_cache", "connection_reused", "connection_id", "encoded_data_length", "security_state", "timing": {requestTime, proxyStart, proxyEnd, dnsStart, dnsEnd, connectStart, connectEnd, sslStart, sslEnd, workerStart, workerReady, sendStart, sendEnd, pushStart, pushEnd, receiveHeadersStart, receiveHeadersEnd}}` `[VERIFIED: network_recorder.py:55-112]`

#### B. `session.json` `[VERIFIED: storage.py:1214-1245]`

Top-level keys: `schema_version`, `session_id`, `start_time`, `end_time`, `browser`, `playwright`, `session_status`, `storage_errors`, `has_required_write_failure`, `stats` (`requests`, `responses`, `failed`, `html`, `js`, `css`, `json`, `images`, `fonts`, `media`, `other`, `bytes_saved`), `capabilities`, `runtime_metrics`, `pages`, `context_cookies`, optional `environment`.
`runtime_metrics` always includes `"dedup_hits"` (int) and `"dedup_bytes_saved"` (int) `[VERIFIED: storage.py:1224-1225]`, plus any `dropped_*` counters merged from `PersistenceWorker` / `NetworkRecorder` / `BrowserManager`.

#### C. Optional Stream JSONL Manifests (Lazy-Created)

| File | Verified Row Variants & Key Fields | Source Citation |
|------|-----------------------------------|-----------------|
| `websocket.jsonl` | `type="connection"` (`id, page_id, url, created_time, handshake_status, handshake_status_text, frame_count, total_bytes, dropped_frames, closed_time, close_code, close_reason, status`); `type="frame"` (`sequence, websocket_id, timestamp, direction, payload_type, payload_size, payload_file, payload, truncated`) | `[VERIFIED: models.py:66-98, storage.py:1380-1391]` |
| `sse.jsonl` | `event_id, page_id, timestamp, request_id, transaction_sequence, event_name, sse_event_id, data, truncated, cdp_timestamp` | `[VERIFIED: browser_manager.py:3939-3951]` |
| `workers.jsonl` | `kind="lifecycle"` (`event: "created"|"closed"|"attached"|"detached"|"attach_error"|"degraded", worker_id, target_type, target_id, session_id, url, source, parent_kind`); `kind="network"` (`event: "request"|"request_extra"|"response"|"response_extra"|"loading_finished"|"loading_failed", request_id, url, method, status, headers, from_disk_cache, from_service_worker, protocol, remote_ip, encoded_data_length, error_text, canceled`); `kind="console"` (`type, text, args, stack_trace, truncated`); `kind="exception"` (`name, text, message, url, line_number, column_number, stack, truncated`). Every row carries `event_id, page_id, timestamp`. | `[VERIFIED: browser_manager.py:3970-4050, worker_cdp.py:535-1177]` |
| `messaging.jsonl` | `event_id, page_id, timestamp, channel ("postMessage"|"BroadcastChannel"), direction ("sent"|"received"), channel_name, origin, target_origin, data, truncated` | `[VERIFIED: browser_manager.py:4070-4075, stream_probes.py:103-147]` |
| `webrtc.jsonl` | `event_id, page_id, timestamp` + WebRTC signaling/state fields from `WEBRTC_HOOK_JS` | `[VERIFIED: browser_manager.py:4090-4094]` |
| `cookies.jsonl` | `event_id, timestamp, change ("added"|"updated"|"deleted"), cookie` | `[VERIFIED: browser_manager.py:1058-1081]` |
| `web_storage.jsonl` | `kind="snapshot"` (`event_id, reason, page_id, origin, timestamp, storages, truncated`) or mutation payload with `event_id, page_id, timestamp` | `[VERIFIED: browser_manager.py:2712-2746]` |
| `indexeddb.jsonl` | Summary snapshot (`snapshot_id, page_id, origin, reason, timestamp, database_count, databases, size, truncated, truncation_reason, artifact_path`); `kind="binary_artifact"` (`snapshot_id, database, store, key_preview, type, byte_length, mime_type, file_name, truncated, truncation_reason, artifact_path`); `kind="mutation"` (`event_id, page_id, origin, timestamp, truncated, truncation_reason, ...`) | `[VERIFIED: browser_manager.py:2773-2790, 2844-2943]` |
| `cache_storage.jsonl` | Summary snapshot (`snapshot_id, page_id, origin, reason, timestamp, cache_count, entry_count, entries, truncated`); `kind="body"` (`snapshot_id, page_id, origin, cache_name, url, method, status, content_type, size, opaque, truncated, truncation_reason, body_path` in `cache_storage_bodies/`) | `[VERIFIED: browser_manager.py:3000-3108]` |
| `console.jsonl` | `kind="console"` (`event_id, page_id, timestamp, type, text, args, location, truncated`); `kind="pageerror"` (`event_id, page_id, timestamp, name, message, stack, truncated`); `kind="crash"` (`event_id, page_id, timestamp, url, message`) | `[VERIFIED: browser_manager.py:3615-3682]` |
| `dialogs.jsonl` | `dialog_id, page_id, timestamp, type, message, default_prompt, action, user_input, source ("playwright"|"cdp_observe"), url?` | `[VERIFIED: browser_manager.py:3712-3765]` |
| `screenshots.jsonl` | `screenshot_id, page_id, url, reason, format, size, timestamp, truncated, truncation_reason?, file_path` (in `screenshots/`) | `[VERIFIED: browser_manager.py:3174-3214]` |
| `screencast.jsonl` | `frame_id, page_id, timestamp, cdp_timestamp, session_id, width, height, format, size, file_path, truncated, truncation_reason?` (in `screencast/`) | `[VERIFIED: browser_manager.py:3284-3298, 3369-3391]` |
| `timing.jsonl` | `snapshot_id, page_id, origin, reason, timestamp, entry_count, entries, truncated` (where `entries` include `paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`, navigation/resource timings) | `[VERIFIED: browser_manager.py:3453-3465, timing_probes.py:16-107]` |

**Allowlist for `/api/streams/<name>`:** Strictly allowlist the exact 14 stream names above (`websocket`, `sse`, `workers`, `messaging`, `webrtc`, `cookies`, `web_storage`, `indexeddb`, `cache_storage`, `console`, `dialogs`, `screenshots`, `screencast`, `timing`) — never pass client strings into filenames! Read with `RecordingLoader.iter_optional_jsonl(f"{name}.jsonl", label=f"{name}.jsonl")` + `?offset=&limit=` pagination (default `limit=200`, max `1000`). Note: `screencast` and `screenshots` thumbnail rendering serves image bytes via `/api/artifact?path=<rel_path>` strictly validated by `RecordingLoader.resolve_path()` and allowed subdirs (`screenshots/`, `screencast/`, `cache_storage_bodies/`, `indexeddb/`, `websocket/`, `resources/`, `request_bodies/`).

---

### 3. Exact `AppConfig` Fields for Settings View (WUI-06)

All 51 fields verified directly from `config.py:139-187` (`49` committed + `browser_mode`, `chrome_channel`). All Settings mutations MUST produce a new `AppConfig` via `dataclasses.replace(self.cfg, **validated_updates)` — **never** mutate `config.config` global singleton! Reject `PUT /api/settings` with HTTP `409 Conflict` while recording, draining, stopping, or resetting (`IDLE` / `SEALED` only).

| Group | Field | Type | Default | UI Control |
|-------|-------|------|---------|------------|
| **Paths & Mode** | `output_dir` | `str` | `"captures"` | Text input |
| | `browser_mode` | `str` | env / `"isolated"` | Header dropdown (`main_chrome`, `isolated`, `main_chrome_cdp`) |
| | `chrome_channel` | `str` | env / `"chrome"` | Text/select (`chrome`, `chrome-beta`, `chrome-dev`, `chrome-canary`, `msedge`) |
| | `headless` | `bool` | `True` (Web UI forces `False`) | Read-only / forced `False` for interactive UI |
| | `enable_stealth_mode` | `bool` | `True` | Toggle |
| | `extension_path` | `str` | `extensions/cookie-editor` or `""` | Text (advanced) |
| | `user_data_dir` | `str` | `user_data` | Text (advanced) |
| **Core Capture & Dedup** | `enable_cdp` | `bool` | `True` | Toggle |
| | `enable_dedup` | `bool` | `True` | Toggle |
| | `save_response_bodies` | `bool` | `True` | Toggle |
| | `save_request_bodies` | `bool` | `True` | Toggle |
| | `save_cookies` | `bool` | `True` | Toggle |
| | `enable_dom_snapshots` | `bool` | `True` | Toggle |
| | `enable_interactions` | `bool` | `True` | Toggle |
| **Streams (v2/v4)** | `enable_console_capture` | `bool` | `True` | Toggle |
| | `enable_dialog_capture` | `bool` | `True` | Toggle |
| | `dialog_policy` | `str` | `"auto"` | Select (`auto`, `observe_cdp`, `auto_safe`, `accept`, `dismiss`) |
| | `enable_web_storage_capture` | `bool` | `True` | Toggle |
| | `enable_indexeddb_capture` | `bool` | `True` | Toggle |
| | `enable_indexeddb_mutations` | `bool` | `True` | Toggle |
| | `enable_cache_storage_capture` | `bool` | `True` | Toggle |
| | `enable_cache_storage_bodies` | `bool` | `True` | Toggle |
| | `enable_live_cookies` | `bool` | `True` | Toggle |
| | `enable_sse_capture` | `bool` | `True` | Toggle |
| | `enable_worker_capture` | `bool` | `True` | Toggle |
| | `enable_messaging_capture` | `bool` | `True` | Toggle |
| | `enable_webrtc_capture` | `bool` | `True` | Toggle |
| | `enable_timing_capture` | `bool` | `True` | Toggle |
| | `enable_env_metadata` | `bool` | `True` | Toggle |
| **Screenshots & Screencast** | `screenshot_mode` | `str` | `"off"` | Select (`off`, `navigation`, `interaction`, `interval`) |
| | `screenshot_format` | `str` | `"jpeg"` | Select (`jpeg`, `png`) |
| | `screenshot_interval_ms` | `int` | `2000` | Number (`>= 100`) |
| | `max_screenshots` | `int` | `100` | Number (`>= 0`) |
| | `max_screenshot_bytes` | `int` | `52428800` (50 MB) | Number (MB/bytes, `>= 0`) |
| | `enable_screencast` | `bool` | `False` | Toggle |
| | `screencast_format` | `str` | `"jpeg"` | Select (`jpeg`, `png`) |
| | `screencast_quality` | `int` | `70` | Range/Number (`0..100`) |
| | `screencast_every_nth_frame` | `int` | `2` | Number (`>= 1`) |
| | `max_screencast_frames` | `int` | `500` | Number (`>= 0`) |
| | `max_screencast_bytes` | `int` | `104857600` (100 MB) | Number (`>= 0`) |
| **Size & Queue Limits** | `max_resource_size` | `int` | `104857600` (100 MB) | Number (`>= 0`) |
| | `max_dom_snapshot_size` | `int` | `52428800` (50 MB) | Number (`>= 0`) |
| | `max_request_body_size` | `int` | `26214400` (25 MB) | Number (`>= 0`) |
| | `max_ws_frame_size` | `int` | `10485760` (10 MB) | Number (`>= 0`) |
| | `max_persist_queue_items` | `int` | `10000` | Number (`>= 1`) |
| | `max_persist_queue_bytes` | `int` | `268435456` (256 MB) | Number (`>= 1`) |
| | `max_indexeddb_size` | `int` | `26214400` (25 MB) | Number (`>= 0`) |
| | `max_idb_binary_bytes` | `int` | `2097152` (2 MB) | Number (`>= 0`) |
| | `max_idb_mutations` | `int` | `1000` | Number (`>= 0`) |
| | `max_cache_storage_body_size` | `int` | `2097152` (2 MB) | Number (`>= 0`) |
| | `max_cache_storage_bytes` | `int` | `26214400` (25 MB) | Number (`>= 0`) |

**Strict server-side validation:** Validate exact types (reject `bool` where `int` expected!), finite ranges, enum allowlists, and reject unknown keys on `PUT /api/settings` with `400 Bad Request`.

---

### 4. Browser Launcher & `config.py` Fixes (WUI-03)

Direct inspection of `config.py:63-109` reveals **three exact gaps** to fix in Phase 21:
1. **macOS (`darwin`)** `[VERIFIED: config.py:92-99]`: Ignores `channel == "msedge"` — only checks Google Chrome paths. Add `/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge` and `~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge` when `channel == "msedge"`.
2. **Linux** `[VERIFIED: config.py:100-106]`: Ignores `channel == "msedge"` — only checks `google-chrome`, `google-chrome-stable`, `chromium-browser`, `chromium`. Check `microsoft-edge`, `microsoft-edge-stable` when `channel == "msedge"`.
3. **Windows (`win32`)** `[VERIFIED: config.py:67-91]`: Checks `msedge.exe` in `PROGRAMFILES(X86)`, `PROGRAMFILES`, `LOCALAPPDATA`, but lacks `winreg` lookup for `SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe`.

**New helper `find_app_window_executable()`** (in `config.py` or `web_ui/launcher.py`):
1. `find_chrome_executable("chrome")`
2. `find_chrome_executable("msedge")`
3. Cached/discoverable Playwright Chromium binary path (never start a full Playwright browser loop just to probe — only inspect known Playwright cache/executable path cleanly or catch cleanly)
4. Fallback: `webbrowser.open(url)`

**Windows `--app=` handoff lifecycle rule (CRITICAL):**
- Launch args: `[exe, f"--app={url}", "--window-size=1360,860", f"--user-data-dir={ui_profile_dir}", "--no-first-run", "--no-default-browser-check"]` (with `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP` on `win32`, `shell=False` always).
- Use a **dedicated UI profile dir** (e.g., `tempfile.mkdtemp(prefix="br_ui_profile_")` or `<repo>/.web_ui_profile`, **never** `user_data/` and **never** the user's real Chrome profile!). Clean up temp profile best-effort on exit.
- **Never** tie Python server shutdown to `Popen.wait()` returning — on Windows, an existing Chrome/Edge process can absorb an `--app=` launch and exit the child process with code `0` in ~100 ms.
- Shutdown is governed by: (a) `SIGINT` / `SIGTERM`, (b) explicit `POST /api/shutdown` (e.g., Quit action), and (c) optional configurable idle grace timer only when `zero` active SSE clients *and* no recording is active (disabled during tests/headless `--no-open`).

---

### 5. Security Architecture (WUI-02)

Full threat model for the loopback HTTP/SSE server handling **unredacted** passwords, cookies, Bearer tokens, and raw captured bodies:

| Control | Implementation | Verification |
|---------|----------------|--------------|
| **Socket binding** | `ThreadingHTTPServer(("127.0.0.1", port), Handler)` (`port=0` default), `daemon_threads = True`, **`allow_reuse_address = False`** (prevents Win32 `SO_REUSEADDR` port hijacking). | Assert `server.server_address[0] == "127.0.0.1"` and `allow_reuse_address is False`. |
| **Per-launch auth** | `token = secrets.token_urlsafe(32)` per launch. Initial window URL is `http://127.0.0.1:<port>/#token=<tok>` (fragment never sent in HTTP requests or `Referer`). `app.js` reads `location.hash`, calls `POST /api/auth` with JSON `{"token": tok}`, strips hash immediately via `history.replaceState(null, "", "/")`. Server validates via `hmac.compare_digest` and sets cookie `br_session=<sid>; HttpOnly; SameSite=Strict; Path=/`. **Never log the token or cookie to `application.log` or stdout.** | Missing/wrong token on `/api/*` or `/api/events` returns `401`. Never accept `?token=` query string. |
| **DNS rebinding guard** | Validate `Host` header strictly against `{f"127.0.0.1:{bound_port}"}` (and `localhost:{bound_port}` if requested — recommend exact `127.0.0.1:{bound_port}` match for maximum strictness). Return `421 Misdirected Request` on mismatch on **every** route including `/` and `/static/*`. | `Host: evil.example:<port>` returns `421`. |
| **CSRF guard** | On all `POST`/`PUT`/`DELETE`: require `Origin` (when present, and strictly required on mutations) to equal `http://127.0.0.1:{bound_port}`; reject `Sec-Fetch-Site` in `("cross-site", "same-site")` if not `"same-origin"`; require `Content-Type: application/json` (blocks HTML `<form>` CSRF). | Cross-origin `POST /api/session/stop` or `PUT /api/settings` returns `403`. |
| **CSP & response headers** | Every response sends: `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`. *(Note: avoid `'unsafe-inline'` in `style-src` if possible — use CSS classes/vars for waterfall bar widths or SVG attributes/data, or document clearly if dynamic percentage `style="width:..."` needs `style-src 'self' 'unsafe-inline'`. Better: set `el.style.width` via JS CSSOM which works under `style-src 'self'` without needing `'unsafe-inline'`! [ASSUMED — verify live in Chromium during Phase 21])* | Check response headers on `/`, `/static/*`, `/api/*`. |
| **Static asset serving** | Explicit dict allowlist mapping URL path -> file inside `web_ui/static/` (never inherit `SimpleHTTPRequestHandler`). | `/static/../config.py` returns `404`. |
| **Path containment (`/api/body`, `/api/artifact`)** | Validate via `RecordingLoader(capture_dir).resolve_path(rel_path)` — pre-join syntactic rejection (`\x00`, leading `/` or `\`, drive letter `:`, UNC, `..`) + post-join canonical `is_relative_to()` check. Also verify `rel_path` starts with an allowed capture subdir prefix (`resources/`, `request_bodies/`, `websocket/`, `screenshots/`, `screencast/`, `indexeddb/`, `cache_storage_bodies/`). Read & close handle immediately per request (Windows `os.replace()` safety). Cap inline preview at **`1 MiB`** (`1048576` bytes) returning `truncated: true`, `total_bytes`, plus `?download=1` streaming option (`Content-Disposition: attachment`). | Traversal payloads (`../`, `C:\Windows\win.ini`, `\\host\share`, null byte) return `400`/`403`. |
| **Open folder safety (`/api/session/open-folder`)** | Accept **no arbitrary path** from client. Open only server-tracked `capture_dir` (current active or `_last_capture_dir`), verifying canonical `os.path.realpath` is strictly inside configured `output_dir` (and is a directory, not a symlink). Call `os.startfile(resolved)` on `win32`, `subprocess.Popen(["open", resolved])` on `darwin`, `subprocess.Popen(["xdg-open", resolved])` on Linux — **never `shell=True`**. | Client sending `{"path": "C:\\Windows"}` is ignored or rejected (`400`). |
| **HAR export safety (`/api/session/export-har`)** | Validate optional destination filename with `sanitize_filename_component()` and save under configured `output_dir` (or validated parent dir) with `.har` extension in a background daemon thread (never blocking HTTP handler). Emit `HAR_EXPORT_DONE` / `HAR_EXPORT_ERROR` over SSE. | Never overwrites outside allowed destination; rejects `..` / drive traversal. |
| **Inspector XSS defense** | Render **all** captured URLs, headers, cookies, tokens, JSON keys/values, text bodies, console messages, and error stacks exclusively via `document.createElement` + `textContent` (zero `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`). Build syntax-highlighted JSON preview using safe `<span>` token nodes (`textContent`). Optional HTML body preview renders **strictly** inside `<iframe sandbox="" srcdoc="...">` (no `allow-scripts`, no `allow-same-origin`). | Captured `<img src=x onerror="window.__xss=1">` leaves `window.__xss === undefined`. |

---

### 6. Visual & Layout Specification (Extracted from Approved Mockups) (WUI-04, WUI-05, WUI-06)

Direct visual analysis of [v4-light-hybrid.jpg](file:///C:/Users/Naveen%20Jajra/browser_recorder/.planning/design/v4-light-hybrid.jpg) and [v4-vscode-dark.jpg](file:///C:/Users/Naveen%20Jajra/browser_recorder/.planning/design/v4-vscode-dark.jpg):

#### A. Design Token Palette (CSS Custom Properties in `theme.css`)

| Token | Light Hybrid (`[data-theme="light"]`) | VS Code Dark Modern (`[data-theme="dark"]`) | Usage |
|-------|---------------------------------------|---------------------------------------------|-------|
| `--bg-app` | `#F5F7FB` | `#181818` | Main content canvas |
| `--bg-surface` | `#FFFFFF` | `#1F1F1F` | Top bar, left rail, cards, table, inspector |
| `--bg-elevated` | `#F8F9FC` | `#252526` | Table headers, code preview box, KPI chips |
| `--border` | `#E3E6EE` | `#2D2D30` | Hairline 1px dividers & card borders |
| `--text-primary` | `#181B23` | `#E4E4E7` | Primary text, headings, URLs |
| `--text-secondary` | `#5F6676` | `#A1A1AA` | Labels, header names, secondary metadata |
| `--text-muted` | `#8A92A6` | `#71717A` | Placeholders, disabled labels |
| `--accent` | `#4F5BF5` | `#0078D4` | Active chip (`All`), `Export HAR`, active rail bar, active tab underline |
| `--accent-soft` | `#EEF0FF` | `#094771` | Selected row highlight & active nav background |
| `--danger` | `#EF4444` | `#DC2626` | `■ Stop · MM:SS` button, `5xx`/error status |
| `--danger-soft` | `#FEE2E2` | `rgba(220, 38, 38, 0.16)` | Failed KPI chip border/tint, `500` pill |
| `--success` | `#16A34A` | `#22C55E` | `200 OK` badge, `Dedup Saved` value, download segment |
| `--success-soft` | `#DCFCE7` | `rgba(34, 197, 94, 0.16)` | `Dedup Saved` KPI chip tint, `200` status pill |
| `--warning` | `#D97706` | `#F59E0B` | `PUT` badge, onboarding banner accent |
| `--purple` | `#7C3AED` | `#A855F7` | `WSS` / `101` badge, TLS/Download timing segment |

*(Exact hex values are close approximations sampled visually from the JPEGs `[ASSUMED]` — fine-tune contrast for WCAG AA `>= 4.5:1` during implementation.)*

#### B. Typography
- **UI Sans:** `-apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif` (sizes: `16px` brand title, `13px` controls/table/tabs, `12px` badges/KPIs/waterfall labels).
- **Mono:** `"Cascadia Code", "JetBrains Mono", "Consolas", ui-monospace, monospace` (sizes: `12.5px` headers, JSON preview, code, capture path, timer).

#### C. Shell Layout (Left-to-Right / Top-to-Bottom)
1. **Top Header Bar (`~56px`, full width, bottom border):**
   - Left: Brand icon (indigo/blue rounded square) + bold `Browser Recorder`
   - Mode selector pill dropdown: `Main Chrome ▾` (`main_chrome` / `isolated` / `main_chrome_cdp`)
   - Clickable folder pill: `📁 captures/2026-12-25` (triggers `POST /api/session/open-folder`; disabled in `IDLE` before first session or opens `output_dir`)
   - Right: Segmented theme toggle (`☀ | ☾`, persisted in `localStorage` applied synchronously via inline script or pre-paint CSS class? Note: to avoid inline `<script>` under strict `script-src 'self'`, load a tiny synchronous `<script src="/static/theme-init.js"></script>` in `<head>`!), `Launch` button, `New` button, `Start` (shown/enabled when READY & IDLE/SEALED) / live red `■ Stop · MM:SS` button (pulsing square + elapsed timer while recording), primary accent `Export HAR` button.
2. **Collapsible Chrome Remote-Debugging Onboarding Banner (shown only on `WAITING_FOR_CHROME_DEBUG` / `CONNECTING_CHROME`):**
   - Warning amber surface directly under header bar with 3 numbered steps (`chrome://inspect/#remote-debugging`, check *Allow remote debugging for this browser instance*, click *Allow*), one-click `Copy URL` button, and `Cancel` launch button.
3. **Left Navigation Rail (`~164px` desktop, collapsible to icon strip on narrow widths):**
   - Top items: `Network` (active left accent bar + tint), `Streams`, `Storage`, `Console`, `Media`
   - Bottom-pinned: `Settings` (plus optional subtle `Quit` shutdown control)
   - Show crisp small live count badges where helpful.
4. **Main Workspace Canvas (for `Network` view):**
   - **6-chip KPI Strip:** `Requests [N]`, `Failed [N]` (red tint when > 0), `WS/SSE [N]`, `Console [N]`, `Storage [N]` (sum of `web_storage + indexeddb + cache_storage + cookies`), `Dedup Saved [X.X MB]` (green tint). Clicking `Failed` applies `Errors` filter; clicking `WS/SSE`, `Console`, or `Storage` switches to the matching rail view!
   - **Two-column Split Pane (resizable/flex, ~58% table / ~42% inspector):**
     - **Left card — Filter Toolbar + Network Table:**
       - Search input (`Filter URLs, methods, or status...`) + quick filter pills (`All`, `Fetch`, `Doc`, `WS/SSE`, `Errors`).
       - Columns: `Method` (pill: `GET`, `POST`, `PUT`, `DELETE`, `WSS`), `Status` (pill: `200`, `201`, `101`, `4xx`/`5xx`/`FAILED`), `Path / URL` (truncated cleanly with full tooltip), `Size` (formatted B/KB/MB), `Time` (total ms computed from `response_provenance.timing` or `completion_time - request_time`).
       - Live cap: 2,000 rows matching `InspectorRingBuffer`, with subtle eviction indicator when older rows drop.
       - Optional tiny row badges for `dedup` or `SW`/`disk` cache provenance (`from_service_worker` / `from_disk_cache`).
     - **Right card — Request Inspector:**
       - Header: Title `Request Inspector`, subtitle `<METHOD> <path>` + status pill (`200 OK`, etc.), action buttons (`Copy` / `Download` / `Copy cURL`).
       - Underline Tabs: `Headers | Body | Timing | TLS`
         - **`Headers`:** Key-value table of Request Headers, Wire Extra Request Headers (badge if from `extraInfo`), Response Headers, Wire Extra Response Headers (`Set-Cookie` preserved verbatim multi-line), **ALL 100% UNREDACTED** (no dot-masking!), plus compact inline JSON payload preview card below when present.
         - **`Body`:** Toggle `Response | Request`, MIME + byte size + `body_status` badge (`SAVED`, `TRUNCATED` notice when > `1 MiB`), syntax-highlighted JSON tree/code (safe `<span>` DOM nodes), plain text view, sandboxed HTML `<iframe sandbox="">` toggle, image preview for image MIMEs, and full `Download` button.
         - **`Timing`:** Detailed breakdown table + segmented horizontal waterfall bar (`DNS`, `TCP`, `TLS`, `TTFB`, `Download`) rendered from `response_provenance.timing` (and explicit "No CDP timing available" note when absent).
         - **`TLS`:** Full `tls_security_details` (`protocol`, `cipher`, `keyExchange`, `issuer`, `subjectName`, `validFrom`, `validTo`) + CDP `response_provenance` (`remote_ip:remote_port`, `protocol`, `connection_id`, `connection_reused`, `from_disk_cache`, `from_service_worker`, `from_prefetch_cache`, `encoded_data_length`, `security_state`).
   - **Bottom Waterfall Footer:** Matches both mockups by showing the selected request's segmented bar (`DNS 2ms`, `TCP 4ms`, `TLS 12ms`, `TTFB 62ms`, `Download 4ms`) cleanly pinned at the bottom of the Request Inspector card.

---

### 7. Existing Contract Tests & `main.py` Integration (WUI-08)

Verified directly by reading every test file:

| Test File | Exact Contract Asserted | Impact in Phase 21 |
|-----------|------------------------|--------------------|
| `recorder_tests/test_gui_v3_controls.py` | Imports `gui.AppGUI`, `_format_stream_counters`, `_V2_TOGGLE_SPECS` (`len == 12`); asserts `_EXPECTED_STREAM_KEYS` (exact 12 keys from `get_stream_counters()`); asserts `_har_export_worker` has no Tk calls; asserts `_sync_cfg_from_controls()` never mutates global `config`. | **ZERO breakage** if `gui.py` and `BrowserManager.get_stream_counters()` stay untouched! |
| `recorder_tests/test_gui_async_ux.py` | Imports `gui.AppGUI`, `_put_control`; asserts `gui_queue.maxsize == 4096`, `gui_msg_queue.maxsize == 256`, worker function names (`_stop_worker`, `_new_session_worker`, `_close_worker`), no `min(self.tree_item_map.keys())`, no `root.after` in workers. | **ZERO breakage** if `gui.py` stays untouched! |
| `recorder_tests/test_pure_cdp_mode.py` | Asserts `"Main Chrome (Pure CDP"` and `"main_chrome_cdp"` exist in `gui.py`; asserts `PureCDPClient` forbids `Runtime.*`, `Log.enable`, `Debugger.enable`. | **ZERO breakage** (do NOT remove Pure CDP from `gui.py` or `web_ui/`). |
| `recorder_tests/test_config_honesty.py` | Asserts `len(field_names) in (49, 51)`, exact `_EXPECTED_COMMITTED_FIELDS`, dead flags absent, `AppConfig` docstring terms, and no global `config` refs in `BrowserManager` or `AppGUI` outside `__init__`. | **Do NOT add new `AppConfig` fields in Phase 21** — all 51 fields needed for Settings already exist! |
| `recorder_tests/test_deduplication.py` | Asserts `"enable_dedup" not in gui_src` and `"enable_dedup" not in record_cli_src` `[VERIFIED: recorder_tests/test_deduplication.py:397-402]`. | **Safe for Phase 21!** Putting `enable_dedup` in `web_ui/static/views.js` keeps `gui.py` clean and `test_deduplication.py` green! |
| `recorder_tests/test_phase5_repo_gates.py` | Asserts exact `requirements.txt`, `requirements.lock`, `requirements-dev.txt` contents and LF line endings. | **ZERO breakage** (zero new deps!). |
| `recorder_tests/test_recorder_unit_ported.py` | Imports `gui.AppGUI` at line 160 for `test_poll_queues_updates_stats_for_small_batches`. | **ZERO breakage** if `gui.py` stays untouched! |

**`main.py` Selection Logic:**
- Parse CLI args via `argparse`: `--tk` (force legacy Tkinter `gui.AppGUI`), `--no-open` (start Web UI server and print authenticated URL origin to stderr without launching a window), `--port <int>` (default `0`). Also respect env `BROWSER_RECORDER_UI=tk`.
- Default: lazy-import `web_ui.run_web_ui()` -> start `SessionController` + `ThreadingHTTPServer` + launch Chrome/Edge `--app=` window -> wait on `shutdown_event` (`SIGINT`/`SIGTERM` clean finalize).
- Fallback: if `web_ui` raises an unexpected startup `OSError` (and `--port` wasn't explicitly colliding) and `tkinter` is importable, log the error and launch legacy Tkinter `AppGUI`.
- Keep the red unredacted data warning visible inside both the Tkinter window (`--tk`) and subtly inside the Web UI Settings/footer note (without cluttering the clean mockup layout).

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Path containment validation | Custom `startswith` / `normpath` check | `RecordingLoader.resolve_path()` (`replay/loader.py:318-366`) | Already guards `\x00`, UNC, Windows drive-relative (`C:foo`), `..`, and symlink escapes via `Path.resolve()` + `is_relative_to()`. |
| Session teardown & cookie flush | Duplicate stop/drain sequence in `server.py` | `finalize_capture_session()` (`network_recorder.py:3184`) | Enforces exact order: final snapshot → drain → wait inflight → cookie snapshot → seal → storage finalize. |
| Safe filename sanitization | Regex stripping | `sanitize_filename_component()` (`resource_classifier.py`) | Handles Windows reserved names (`CON`, `NUL`, `COM1`), trailing dots/spaces, and Unicode safely. |
| HAR export | Custom HAR serializer | `export_capture_to_har()` (`har_exporter.py`) | Already supports v1/v2/v3 read-only via `RecordingLoader`. |
| Terminal control-queue preservation | Plain `put_nowait` | Reuse `_put_control()` logic (extract shared helper or call from `session_controller.py`) | Prevents `ERROR`/`CLOSED`/`RECORDING_STOPPED` from being dropped when `gui_msg_queue` fills. |
| Cross-platform Chrome/Edge discovery | Hardcoded `C:\Program Files\...` | `config.find_chrome_executable()` (patched for macOS/Linux `msedge` + Win `winreg`) | Single source of truth used by both `BrowserManager` and `web_ui/launcher.py`. |

## Common Pitfalls

### Pitfall 1: Treating `GUIEvent(type="COMPLETED")` as Finalized With `resource`
**What goes wrong:** Every clicked request in the live Network table shows "No body saved" until recording stops.
**Why it happens:** `network_recorder.py:2937` fires `GUIEvent("COMPLETED")` before `PersistenceWorker` runs `finalize_transaction` (`persistence_worker.py:448-467`).
**How to avoid:** Wire an optional metadata-only `on_txn_finalized` callback from `PersistenceWorker` into `SessionController` updating `InspectorRingBuffer` with `(resource, body_status, post_data_file, request_body_status)`, plus `202 pending` fallback in `inspector.py`.

### Pitfall 2: Keeping `txn.post_data` in `InspectorRingBuffer`
**What goes wrong:** 2,000 POST requests with 5 MB payloads balloon server RAM by gigabytes.
**How to avoid:** Strip/null `post_data` on ingress to `InspectorRingBuffer`, keeping only `has_post_data: bool`, `post_data_file`, `post_data_sha256`, `request_body_status`, and lazily reading from disk on Inspector click.

### Pitfall 3: Relying Only on `event.type == "FAILED"`
**What goes wrong:** Failed KPI chip and `Errors` filter show `0` even on `500` or aborted requests.
**How to avoid:** `network_recorder.py` emits `"COMPLETED"` even on failures — always evaluate `event.type == "FAILED" or bool(txn.error) or (txn.status is not None and txn.status >= 400)`.

### Pitfall 4: Windows `SO_REUSEADDR` and `--app=` Handoff Exit
**What goes wrong:** Another local process can hijack the port on Windows if `allow_reuse_address = True`; or waiting on `Popen.wait()` kills the server immediately when an existing Chrome instance absorbs `--app=` and exits `0`.
**How to avoid:** Explicitly set `allow_reuse_address = False`, `daemon_threads = True`, launch `--app=` with a dedicated UI `--user-data-dir`, and never tie server exit solely to child process exit.

### Pitfall 5: `EventSource` Auth Failure & Token Leakage
**What goes wrong:** Browser `EventSource` cannot send custom headers (`Authorization: Bearer`), leading developers to pass `?token=...` (leaks to logs/`Referer`).
**How to avoid:** Deliver `#token=...` in URL fragment -> `POST /api/auth` -> `HttpOnly; SameSite=Strict` cookie -> `history.replaceState` to clear fragment. `EventSource` automatically sends same-origin cookies!

### Pitfall 6: Stored XSS in Unredacted Request Inspector
**What goes wrong:** Rendering captured HTML, URLs, header values, or JSON with `innerHTML` executes attacker JS inside the privileged loopback UI origin (holding session cookie + `/api/session/open-folder` + `/api/session/export-har`).
**How to avoid:** Strict `textContent` / DOM creation everywhere, safe `<span>`-based JSON highlighter, `script-src 'self'`, and `<iframe sandbox="">` for HTML preview.

### Pitfall 7: Mutating `config.config` Global Singleton or Breaking `gui.py` Tests
**What goes wrong:** Changes leak between sessions or break `test_config_honesty.py` / `test_gui_v3_controls.py` / `test_gui_async_ux.py` / `test_deduplication.py`.
**How to avoid:** Leave `gui.py` intact, keep all `AppConfig` fields unchanged in Phase 21, and always use `dataclasses.replace(self.cfg, ...)`.

### Pitfall 8: Open File Handles Blocking Windows `os.replace()`
**What goes wrong:** Long-lived readers prevent file replacement or directory cleanup on Windows.
**How to avoid:** Stateless open → read bounded bytes → close immediately inside `with open(...)` on every `/api/body`, `/api/artifact`, and `/api/streams/*` request.

## Code Examples

### 1. Hardened `ThreadingHTTPServer` Setup
```python
# Source: Python stdlib http.server + project security invariants
class LocalWebUIServer(ThreadingHTTPServer):
    allow_reuse_address = False  # Critical on Windows (prevents SO_REUSEADDR hijacking)
    daemon_threads = True        # Lingering SSE threads must not hang process exit

server = LocalWebUIServer(("127.0.0.1", port), handler_cls)
bound_port = int(server.server_address[1])
allowed_host = f"127.0.0.1:{bound_port}"
allowed_origin = f"http://{allowed_host}"
```

### 2. Bounded Drop-Oldest SSE Client Publish (Zero Locks Held on Socket I/O)
```python
def publish(self, event_name: str, payload: dict) -> None:
    msg = (event_name, json.dumps(payload, ensure_ascii=False))
    with self._lock:
        queues = list(self._clients)
    for q in queues:
        try:
            q.put_nowait(msg)
        except queue.Full:
            try:
                q.get_nowait()  # drop oldest
            except queue.Empty:
                pass
            try:
                q.put_nowait(("resync", "{}"))
            except queue.Full:
                pass
```

### 3. Safe Theme Init Without Inline Script (CSP `script-src 'self'`)
```html
<!-- web_ui/static/index.html -->
<head>
  <meta charset="utf-8">
  <title>Browser Recorder</title>
  <script src="/static/theme-init.js"></script>
  <link rel="stylesheet" href="/static/theme.css">
  <link rel="stylesheet" href="/static/app.css">
</head>
```
```javascript
// web_ui/static/theme-init.js
(() => {
  try {
    const saved = localStorage.getItem("br_theme");
    const theme = saved === "dark" || saved === "light" ? saved : "light";
    document.documentElement.setAttribute("data-theme", theme);
  } catch (_) {
    document.documentElement.setAttribute("data-theme", "light");
  }
})();
```

## State of the Art

| Old Approach (v3.0) | Current Approach (v4.0 Phase 21) | Impact |
|---------------------|----------------------------------|--------|
| Tkinter `gui.py` owning both widgets and session state machine | UI-agnostic `SessionController` + `InspectorRingBuffer` + hardened loopback Web UI (`gui.py` kept as `--tk`) | Modern dual-theme UX with lazy Inspector, filterable views, and zero new deps |
| Live table only (no Request Inspector, no stream/storage/media viewers) | Full `Headers | Body | Timing | TLS` Inspector + `Streams`, `Storage`, `Console`, `Media`, `Settings` | Operators inspect unredacted wire headers, provenance, TLS, and Web Vitals directly |
| `config.find_chrome_executable()` ignoring `msedge` on macOS/Linux | Cross-platform Chrome + Edge discovery + Win `winreg` + Playwright Chromium / `webbrowser` fallbacks | Reliable `--app=` launch across Windows, macOS, and Linux |

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Exact hex color approximations sampled visually from `v4-light-hybrid.jpg` and `v4-vscode-dark.jpg` | Visual & Layout Specification | Minor visual tint tweaking needed during human visual review |
| A2 | JS CSSOM `el.style.width = ...` works under `style-src 'self'` without `'unsafe-inline'` in Chromium 1255 | Security Architecture | If blocked, use SVG `<rect width="...">` or add `'unsafe-inline'` for `style-src` only (never `script-src`) |
| A3 | `main_chrome` default label in `gui.py` / header dropdown renders `"Main Chrome"` matching mockups while mapping to `"main_chrome"` (plus `"isolated"` and `"main_chrome_cdp"` options) | Visual & Layout Specification | Pure label wording tweak |

## Open Questions

1. **P2 Scope Cut Line in Phase 21:** Should `Copy-as-cURL`, in-UI `ffmpeg` screencast video export trigger (calling `screencast_exporter.py` — note `ffmpeg` is available on this machine!), and read-only historical capture directory browser ship in Phase 21 or defer to v4.1? Recommendation: include lightweight `Copy` / `Copy Header` / `Copy Body` / `Download` in Phase 21; defer historical capture switcher and `ffmpeg` modal to optional polish or Phase 22 if plan gets large.
2. **Dynamic `post_data` preview for inline-only small POSTs:** When `save_request_bodies=True` and `post_data` is saved to `request_bodies/`, `GET /api/transactions/<seq>/body?side=request` reads from disk cleanly. What if `save_request_bodies=False`? Return explicit `{"status": "unavailable", "body_status": "SKIPPED_DISABLED", "post_data_sha256": ...}` so the UI is 100% honest.
3. **Idle auto-shutdown timeout on `--app=` close:** Should Web UI shut down automatically after N seconds of zero SSE clients when *not* recording, or only on explicit `Quit` / `Ctrl+C`? Recommendation: ship an explicit `Quit` button (`POST /api/shutdown`) + `SIGINT`/`SIGTERM` handler as the primary deterministic contract, and keep any SSE-disconnect grace timer opt-in/disabled in tests and `--no-open` mode so reloads never kill active sessions.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All backend / Web UI / tests | ✓ | `3.12.10` | — |
| `pytest` | Validation suite | ✓ | `9.2.0` | — |
| Playwright for Python | Recording runtime / Chromium fallback | ✓ | `1.65.2` (locked) | — |
| Google Chrome | `--app=` window launch (`chrome`) | ✓ | `C:\Program Files\Google\Chrome\Application\chrome.exe` | Edge → PW Chromium → `webbrowser.open()` |
| Microsoft Edge | `--app=` fallback (`msedge`) | ✗ (not found in default paths on this host) | — | Chrome is available; code still supports Edge cross-platform |
| `ffmpeg` | Optional screencast video export | ✓ | `c:\users\naveen jajra\.local\bin\ffmpeg.EXE` | CLI `export_screencast_cli.py` hints install |
| `tkinter` | Legacy `--tk` fallback & Tk contract tests | ✓ (stdlib Windows install) | — | Skip Tk tests when display unavailable |

**Missing dependencies with no fallback:** None.
**Missing dependencies with fallback:** `msedge` absent on this host (Chrome is installed and verified).

## Validation Architecture

`workflow.nyquist_validation` is `true` in `.planning/config.json`.

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest 9.2.0` with `pytest-timeout==2.4.0` (`timeout = 60`, `timeout_method = thread`) |
| Config file | `pytest-recorder.ini` (`testpaths = recorder_tests`) |
| Quick run command | `pytest -c pytest-recorder.ini recorder_tests/test_session_controller.py recorder_tests/test_web_ui_security.py recorder_tests/test_web_ui_api.py -q` |
| Full suite command | `pytest -c pytest-recorder.ini -q` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| WUI-01 | `SessionController` lifecycle (`Launch`/`Start`/`Stop`/`New`/`HAR`), `InspectorRingBuffer` `maxlen=2000` O(1) eviction, no `post_data` bytes retained in RAM, `is_error` detection on `COMPLETED` with `status>=400`/`error`, `on_txn_finalized` metadata update | unit | `pytest -c pytest-recorder.ini recorder_tests/test_session_controller.py -q` | ❌ Wave 0 |
| WUI-02 | `127.0.0.1:0` bind, `allow_reuse_address is False`, `#token` -> `POST /api/auth` -> `HttpOnly; SameSite=Strict` cookie, `401` unauthenticated, `421` wrong `Host`, `403` bad `Origin`/`Sec-Fetch-Site`, CSP headers, `/api/body`/`/api/artifact`/`/api/open-folder`/`/api/export-har` path-traversal rejection, `1 MiB` preview cap, `202 pending` flush-race response | unit | `pytest -c pytest-recorder.ini recorder_tests/test_web_ui_security.py recorder_tests/test_web_ui_api.py -q` | ❌ Wave 0 |
| WUI-03 | `find_chrome_executable()` handles `msedge` on `darwin`/`linux` + `winreg` on `win32`; `launcher.py` uses dedicated UI `--user-data-dir`, `shell=False`, fallbacks (Chrome → Edge → PW Chromium → `webbrowser.open`), and does NOT terminate server on child `--app=` handoff exit `0` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_web_ui_launcher.py -q` | ❌ Wave 0 |
| WUI-04 | Light Hybrid & VS Code Dark Modern CSS/HTML shell assets served with strict CSP; theme toggle persists; unredacted header/token rendering (zero dot-masking `••••` anywhere in JS/CSS/backend); onboarding banner + 6-chip KPI strip present | unit + manual visual | `pytest -c pytest-recorder.ini recorder_tests/test_web_ui_integration.py -q` + visual check in Chromium against `v4-light-hybrid.jpg` & `v4-vscode-dark.jpg` | ❌ Wave 0 |
| WUI-05 | Filterable Network table (`All/Fetch/Doc/WS/SSE/Errors`), Request Inspector (`Headers | Body | Timing | TLS`), **stored XSS payload (`<img src=x onerror=window.__xss=1>`) leaves `window.__xss === undefined`**, full unredacted `Authorization`/`Set-Cookie`, waterfall timing bar rendered from `response_provenance.timing` | integration (PW Chromium + ephemeral server) | `pytest -c pytest-recorder.ini recorder_tests/test_web_ui_integration.py -m integration -q` | ❌ Wave 0 |
| WUI-06 | `/api/streams/<name>` allowlist reads all 14 JSONL streams cleanly; unknown stream name rejected (`404`/`400`); `PUT /api/settings` validates all 51 `AppConfig` fields, never mutates global `config`, and returns `409` while recording | unit | `pytest -c pytest-recorder.ini recorder_tests/test_web_ui_api.py -q` | ❌ Wave 0 |
| WUI-07 | `SSEHub` per-client bounded `Queue(maxsize=512)` drops oldest + emits `resync` sentinel under burst without blocking `NetworkRecorder.lock`; dead sockets clean up threads | unit | `pytest -c pytest-recorder.ini recorder_tests/test_web_ui_api.py -k sse -q` | ❌ Wave 0 |
| WUI-08 | `main.py` defaults to Web UI, `--tk` / `BROWSER_RECORDER_UI=tk` selects legacy `gui.AppGUI`, startup `OSError` falls back to Tk; existing `test_gui_v3_controls.py`, `test_gui_async_ux.py`, `test_pure_cdp_mode.py`, `test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py` all stay green | unit | `pytest -c pytest-recorder.ini recorder_tests/test_main_entrypoint.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_gui_async_ux.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 (`test_main_entrypoint.py`) |

### Manual Visual Verification Items (End of Phase)
1. Launch Web UI in headless/headed Chromium screenshots for both Light Hybrid (`data-theme="light"`) and VS Code Dark Modern (`data-theme="dark"`) and compare side-by-side against `v4-light-hybrid.jpg` and `v4-vscode-dark.jpg` — confirm full unredacted `Authorization: Bearer ...` display with zero dot-masking.
2. Verify Windows `--app=` window launch while Chrome is already open (server stays alive after launcher handoff exit `0`, and `Quit` shuts down cleanly with zero lingering `python.exe` processes).

### Sampling Rate
- **Per task commit:** Quick unit command for touched module
- **Per wave merge:** Full `recorder_tests/` targeted batch including Tk & repo-gate tests
- **Phase gate:** Full suite `pytest -c pytest-recorder.ini -q` green before `/gsd-verify-work`

### Wave 0 Gaps
- [ ] `recorder_tests/test_session_controller.py` — covers WUI-01
- [ ] `recorder_tests/test_web_ui_security.py` — covers WUI-02 (DNS rebinding, CSRF, auth cookie, traversal, open-folder)
- [ ] `recorder_tests/test_web_ui_api.py` — covers WUI-02, WUI-06, WUI-07 (REST endpoints, Settings validation/409, SSE hub backpressure, 14 stream allowlist)
- [ ] `recorder_tests/test_web_ui_launcher.py` — covers WUI-03 (cross-platform `msedge`, winreg, fallback chain, handoff safety)
- [ ] `recorder_tests/test_web_ui_integration.py` — covers WUI-04, WUI-05 (Playwright Chromium XSS test, dual-theme rendering, unredacted Inspector, waterfall bar)
- [ ] `recorder_tests/test_main_entrypoint.py` — covers WUI-08 (`main.py` default, `--tk`, `--no-open`, startup fallback)

## Security Domain

`security_enforcement` is `true` in `.planning/config.json` (ASVS Level 1, block on `high`).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | yes | Per-launch `secrets.token_urlsafe(32)` validated via `hmac.compare_digest` |
| V3 Session Management | yes | `HttpOnly; SameSite=Strict; Path=/` cookie exchanged from URL `#token=` fragment (never `?token=`), immediately stripped via `history.replaceState` |
| V4 Access Control | yes | Loopback-only `127.0.0.1:0`, `allow_reuse_address=False`, strict `Host` check (`421`), `Origin` + `Sec-Fetch-Site` check (`403`) |
| V5 Input Validation | yes | Strict type/range/allowlist validation on `PUT /api/settings`, `/api/streams/<name>` allowlist, `RecordingLoader.resolve_path()` on `/api/body` & `/api/artifact`, zero client path accepted by `/api/session/open-folder` |
| V6 Cryptography | yes | Stdlib `secrets` + `hmac.compare_digest` (no hand-rolled crypto) |

### Known Threat Patterns for Loopback Stdlib HTTP/SSE Unredacted Inspector

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| DNS rebinding to `127.0.0.1:<port>` | Information Disclosure | Exact `Host: 127.0.0.1:<bound_port>` validation returning `421` on mismatch |
| Cross-site CSRF driving `/api/session/*` or `/api/settings` | Tampering / Elevation | `Origin` == `http://127.0.0.1:<bound_port>` + `Sec-Fetch-Site` check + `Content-Type: application/json` + `SameSite=Strict` cookie |
| Stored XSS via unredacted captured HTML/headers/URLs/console | Elevation / Info Disclosure | Strict `textContent` DOM rendering, safe `<span>` JSON highlighter, CSP `script-src 'self'`, `<iframe sandbox="">` HTML preview |
| Path traversal / arbitrary file read or Explorer launch | Information Disclosure / RCE | `RecordingLoader.resolve_path()` + subdir allowlist + no client path in `open-folder` + `os.startfile`/argv `Popen` (never `shell=True`) |
| Windows `SO_REUSEADDR` port hijacking | Spoofing / Info Disclosure | `allow_reuse_address = False` on `ThreadingHTTPServer` subclass |
| Auth token leakage in logs / `Referer` | Information Disclosure | Fragment `#token=` delivery + never log token/cookie values |

## Sources

### Primary (HIGH confidence)
- Direct repo reads (this session): `main.py`, `gui.py`, `config.py`, `models.py`, `storage.py`, `persistence_worker.py`, `network_recorder.py`, `browser_manager.py`, `worker_cdp.py`, `timing_probes.py`, `stream_probes.py`, `replay/loader.py`, `har_exporter.py`, `export_har_cli.py`, `export_screencast_cli.py`, `screencast_exporter.py`, `record_cli.py`, `pytest-recorder.ini`.
- Locked contract tests read (this session): `recorder_tests/test_gui_v3_controls.py`, `recorder_tests/test_gui_async_ux.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_phase5_repo_gates.py`, `recorder_tests/test_pure_cdp_mode.py`, `recorder_tests/test_deduplication.py`, `recorder_tests/test_recorder_unit_ported.py`.
- Approved design mockups visually inspected (this session): `.planning/design/v4-light-hybrid.jpg`, `.planning/design/v4-vscode-dark.jpg`.
- Prior v4.0 research docs: `.planning/research/{ARCHITECTURE,STACK,PITFALLS,SUMMARY}.md`.
- Live environment probe (this session): Python `3.12.10`, pytest `9.2.0`, Chrome found, `ffmpeg` found, `msedge` absent on this host.

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — zero new packages, all stdlib + locked Playwright `1.65.2`.
- Architecture & schemas: HIGH — every event shape, JSONL manifest filename, `AppConfig` field, and test contract read directly from live source.
- Security & launcher: HIGH — full ASVS L1 controls specified against loopback unredacted threat model; minor hex/CSSOM checks flagged in Assumptions Log.
- Pitfalls: HIGH — caught three real live-code subtleties (`GUIEvent` pre-finalization missing `resource`, missing `"FAILED"` emission, `GUIEvent` carrying `post_data`).

**Research date:** 2026-12-25
**Valid until:** 2027-01-24 (stable stdlib/repo contracts)
