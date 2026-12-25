# Architecture Research — Browser Recorder v4.0

**Domain:** Local Web UI (stdlib HTTP/SSE) + CDP Worker & Provenance Capture + Bounded Storage Dedup
**Researched:** 2026-12-25
**Confidence:** HIGH (grounded in direct inspection of repo source and empirical verification against installed Playwright `1.65.2`)

---

## Executive Summary

v4.0 integrates cleanly into Browser Recorder's existing three-tier concurrency architecture **without adding Python dependencies**, **without weakening `PersistenceWorker` boundedness**, and **without breaking `replay/` strict offline isolation**. The core architectural principle is **controller extraction + additive sidecars**:

1. Extract the session-lifecycle orchestration currently embedded inside Tkinter (`gui.py`) into a thin, UI-agnostic `SessionController` (`session_controller.py`) that owns `StorageManager`, `NetworkRecorder`, `BrowserManager`, `gui_queue`, `gui_msg_queue`, and a bounded `InspectorRingBuffer` (e.g., `2,000` transactions) so both the new stdlib `web_ui/` server (`ThreadingHTTPServer` + SSE hub) and legacy Tkinter (`gui.py`) reuse the exact same state machine.
2. **Critical empirical discovery (Playwright `1.65.2`):** `CDPSession.send(method, params)` has **no `sessionId` envelope argument**, and `Target.setAutoAttach(flatten=True)` **rejects** `Target.sendMessageToTarget` while silently applying `send("Network.enable", {"sessionId": sid})` to the **page** session instead of the worker. Dedicated workers **must** use page-level `Target.setAutoAttach(flatten=False)` with `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`; Service Workers and Shared Workers **must** use browser-level `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)` (because browser-level `Target.setAutoAttach` rejects `flatten=False`). This keeps worker traffic **100% isolated** from page-level `NetworkRecorder.pending_cdp`.
3. **Critical bug discovered in `network_recorder.py`:** `_snapshot_txn()` (lines 235–286) currently **omits `tls_security_details`**, silently dropping it before `PersistenceWorker` writes `manifest.jsonl`. v4.0 must copy `tls_security_details` and all new `extraInfo` / `response_provenance` fields in `_snapshot_txn()`.
4. **Critical dedup invariant discovered in `storage.py` / `persistence_worker.py`:** Extending SHA-256 dedup to `request_bodies/` requires a **path-override reconciliation map** in `PersistenceWorker` because `NetworkRecorder._submit_request_body()` assigns `txn.post_data_file` using `predict_request_body_path(pw_id)` **before** `save_request_body()` executes. Without reconciling `txn.post_data_file` in `finalize_transaction`, dedup hits would produce dangling paths in `manifest.jsonl`.
5. **Schema recommendation:** **Keep `SCHEMA_VERSION = 3`** for strictly additive optional fields (`response_provenance`, `extra_request_headers`, `extra_response_headers`, optional `body_path` in `cache_storage.jsonl`, new `entryType` rows in `timing.jsonl`, new `kind` rows in `workers.jsonl`) and advertise them via `session.json["capabilities"]`. `replay/matcher.py` compacts rows to `_COMPACT_FIELDS`, so `replay/` stays zero-impact and `test_record_cli_contract.py` line 442 (`== 3`) remains green.

---

## Standard Architecture

### System Overview

```text
┌──────────────────────────────────────────────────────────────────────────────┐
│                         UI / Entry Layer (main.py)                           │
│   default: web_ui/ (Chrome/Edge --app=)  │  fallback: --tk / gui.py (Tkinter)│
│   headless: record_cli.py                │  replay: replay_cli.py (replay/)  │
└──────────────────────────┬───────────────────────────────────────────────────┘
                           │ REST JSON + SSE (/api/events)   (or tk.after poll)
┌──────────────────────────▼───────────────────────────────────────────────────┐
│              Session & Broadcast Layer (session_controller.py)               │
│  ┌──────────────────────┐  ┌───────────────────────┐  ┌───────────────────┐  │
│  │  SessionController   │  │  InspectorRingBuffer  │  │  web_ui/sse.py    │  │
│  │ (Launch/Start/Stop/  │  │ (bounded deque + dict │  │ (bounded per-     │  │
│  │  New/ExportHAR/Open) │  │  max 2,000 txns,      │  │  client queues,   │  │
│  └──────────┬───────────┘  │  no raw body bytes)   │  │  drop-oldest)     │  │
│             │              └──────────▲────────────┘  └─────────▲─────────┘  │
└─────────────┼─────────────────────────┼─────────────────────────┼────────────┘
              │ commands / cfg          │ ui_event_queue (4096)   │ control_q
┌─────────────▼─────────────────────────┴─────────────────────────┴────────────┐
│                        Capture Engine (existing core)                        │
│  ┌────────────────────────────────────┐  ┌────────────────────────────────┐  │
│  │ BrowserManager (Playwright thread) │  │ NetworkRecorder (RLock SM)     │  │
│  │  ├─ page CDP (Network/Page/SSE)    │  │  ├─ pending_cdp / pending_pw   │  │
│  │  ├─ worker_cdp.py (NEW sidecar):   │  │  ├─ _pending_extra_req / _resp │  │
│  │  │   • page setAutoAttach(flat=F)  │  │  │  (bounded 4096 FIFO cache)  │  │
│  │  │   • browser attachToTarget(F=F) │  │  ├─ active_transactions        │  │
│  │  ├─ storage_probes.py (IDB/CS)     │  │  └─ _snapshot_txn() [FIXED]    │  │
│  │  ├─ timing_probes.py (Web Vitals)  │  └───────────────┬────────────────┘  │
│  │  └─ dom_serializer (adoptedCSSOM)  │                  │ WriteTask         │
│  └────────────────────────────────────┘                  ▼                   │
│                                      ┌────────────────────────────────────┐  │
│                                      │ PersistenceWorker (single thread)  │  │
│                                      │  bounded items/bytes FIFO          │  │
│                                      │  _staged_resources +               │  │
│                                      │  _req_body_resolved_paths [NEW]    │  │
│                                      └───────────────────┬────────────────┘  │
└──────────────────────────────────────────────────────────┼───────────────────┘
                                                           ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                     Storage Layer (storage.py — RLock)                       │
│  manifest.jsonl | workers.jsonl | timing.jsonl | cache_storage.jsonl | ...   │
│  Dedup maps (per-subdir, symlink + realpath + missing-file safe):            │
│   • _dedup_resources       → resources/                                      │
│   • _dedup_request_bodies  → request_bodies/ [NEW]                           │
│   • _dedup_websocket       → websocket/      [NEW, keyed (digest, is_text)]  │
│   • _dedup_stream_artifacts → {screenshots, screencast, indexeddb,           │
│                                cache_storage_bodies} [EXPANDED]              │
└──────────────────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

| Component | Status | Responsibility | File |
|-----------|--------|----------------|------|
| `main.py` launcher | Modified | Selects `web_ui` (default) vs legacy Tkinter (`--tk` / fallback if browser `--app=` unavailable or `--no-web`); handles `--port`, `--no-open` | `main.py` |
| `SessionController` | **New** | UI-agnostic lifecycle owner extracted from `gui.py` (`launch`, `start`, `stop`, `new_session`, `export_har`, `open_capture_dir`, `get_state`, `get_stream_counters`, `drain_events`) + `InspectorRingBuffer` | `session_controller.py` |
| Web UI HTTP Server | **New** | Stdlib `ThreadingHTTPServer` bound strictly to `127.0.0.1:0` (ephemeral port), per-launch `secrets.token_urlsafe(32)` auth, strict `Host` + `Origin` validation, serves static assets and JSON REST API | `web_ui/server.py` |
| Web UI Auth/Security | **New** | Token comparison (`hmac.compare_digest`), CSRF/Origin guard, Host allowlist (`127.0.0.1:<port>`, `localhost:<port>`), safe folder-open helper (`os.startfile` / `open` / `xdg-open` restricted to `capture_dir`) | `web_ui/security.py` |
| Web UI SSE Hub | **New** | Fan-out broadcaster consuming `SessionController`'s pump thread; bounded per-client `queue.Queue(maxsize=512)` with drop-oldest policy, heartbeat comments every 15s, clean disconnect teardown | `web_ui/sse.py` |
| Web UI Browser Launcher | **New** | Launches Chrome/Edge `--app=<url>` using existing `find_chrome_executable()` (`config.py`) with `webbrowser.open()` fallback; passes token via URL fragment `#token=...` or HttpOnly `SameSite=Strict` cookie exchange | `web_ui/launcher.py` |
| Web UI Static Frontend | **New** | Zero-build ES module SPA implementing Light Hybrid + VS Code Dark Modern (`☀ \| ☾` CSS custom properties), icon rail (`Network`, `Streams`, `Storage`, `Console`, `Media`, `Settings`), 6-chip KPI strip, filterable table, Request Inspector (`Headers \| Body \| Timing \| TLS`), Chrome debug banner | `web_ui/static/` |
| Worker CDP Router | **New** | Isolated helper owning page-level `Target.setAutoAttach(flatten=False)` + browser-level `Target.setDiscoverTargets` / `Target.attachToTarget(flatten=False)`, message correlation map (`sessionId → target metadata`), bounded request/console forwarding to `workers.jsonl` | `worker_cdp.py` |
| `BrowserManager` | Modified (minimal) | Delegates worker CDP attach/detach/routing to `worker_cdp.py`; wires `extraInfo` CDP events to `NetworkRecorder`; calls updated probes; keeps `DOM_SERIALIZER_JS` + `adoptedStyleSheets` CSSOM | `browser_manager.py` |
| `NetworkRecorder` | Modified | Adds bounded `_pending_extra_req` / `_pending_extra_resp` caches, attaches `response_provenance` + `extra_*_headers` onto `TransactionState`, fixes missing `tls_security_details` in `_snapshot_txn()` | `network_recorder.py` |
| `PersistenceWorker` | Modified (minimal) | Adds `_req_body_resolved_paths` reconciliation map so deduplicated `request_bodies/` paths rewrite `txn.post_data_file` atomically in `finalize_transaction` | `persistence_worker.py` |
| `StorageManager` | Modified | Extends dedup to `request_bodies/`, `websocket/`, `indexeddb/`, and optional `cache_storage_bodies/` reusing `_resolve_dedup_hit()` | `storage.py` |
| `models.py` | Modified | Adds optional `extraInfo` + `response_provenance` fields on `TransactionState` (default `None` / `{}`); keeps `SCHEMA_VERSION = 3` (documented below) | `models.py` |
| Probes | Modified | `storage_probes.py` (Cache Storage bodies + IDB binary/mutation hooks), `timing_probes.py` (Web Vitals: `paint`/FCP, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) | `storage_probes.py`, `timing_probes.py` |
| `gui.py` | Preserved / thin fallback | Remains intact as `--tk` fallback (no feature expansion needed; optional reuse of `SessionController` later if desired) | `gui.py` |

---

## Detailed Design of All 5 Integration Areas

### 1. Local Web UI Module Layout & `main.py` Selection

#### Recommended Layout

```text
browser_recorder/
├── session_controller.py      # NEW: UI-agnostic lifecycle + InspectorRingBuffer
├── worker_cdp.py              # NEW: Isolated non-flattened worker CDP router
├── web_ui/                    # NEW: Zero-dependency stdlib local Web UI package
│   ├── __init__.py            # Docstring + lazy run_web_ui() entry (no barrel imports)
│   ├── server.py              # ThreadingHTTPServer (127.0.0.1:0) + REST route dispatch
│   ├── security.py            # Per-launch token, Host/Origin checks, safe path/open guards
│   ├── sse.py                 # Bounded SSE fan-out hub + keepalive
│   ├── launcher.py            # Chrome/Edge --app= launcher + webbrowser fallback
│   ├── inspector.py           # Lazy body/header/timing reader backed by RecordingLoader
│   └── static/
│       ├── index.html         # Single-page shell (no external CDNs — offline-safe)
│       ├── theme.css          # Light Hybrid & VS Code Dark Modern tokens
│       ├── app.css            # Layout: rail, top bar, KPI strip, table, inspector drawer
│       ├── app.js             # State store, SSE client, reconnect/snapshot sync
│       ├── views.js           # Network, Streams, Storage, Console, Media, Settings views
│       └── inspector.js       # Headers | Body | Timing (waterfall SVG) | TLS tabs
├── main.py                    # Modified: Web UI default, --tk legacy fallback
├── record_cli.py              # Modified: CLI parity flags for v4.0 capture-gap toggles
├── gui.py                     # Existing Tkinter fallback (untouched or minimal)
└── ...
```

#### Structure Rationale

- **Strict separation from `browser_manager.py` and `network_recorder.py`:** Neither core module imports `http.server` or knows a Web UI exists.
- **`SessionController` + `InspectorRingBuffer`:** Today `gui.py` owns `self.gui_queue`, `self.gui_msg_queue`, `_session_gen`, `_stopping`, `_resetting_session`, and `_begin_async_stop()`. Extracting those into `SessionController` keeps all stop/drain/new-session concurrency invariants in one place.
- **`InspectorRingBuffer` memory bound:**
  - Bounded `collections.deque(maxlen=2000)` + `dict[int, dict]` keyed by `sequence` (mirroring `gui.py`'s existing `_max_tree_rows = 2000` O(1) eviction).
  - Stores **metadata only** (URL, method, status, headers, `extra_*_headers`, `response_provenance`, `tls_security_details`, `resource.file_path`, `post_data_file`, `body_status`, timing milestones). **Never** caches raw response/request body bytes in RAM.
  - When the user clicks a row in the **Request Inspector**, `GET /api/transactions/<seq>/body` reads the file **lazily from disk** via `storage.capture_dir` using `RecordingLoader.resolve_path()` containment (`SAF-06`), capped at a preview limit (e.g., `1 MiB` for inline preview with `"truncated": true` + download link for larger bodies).
  - **Flush-race guard:** If the user selects an in-flight/just-completed transaction whose `stage_resource` task is still in `PersistenceWorker`, the endpoint returns `{"status": "pending", "body_status": txn.body_status}` (HTTP `202` or `200` with explicit status) instead of a false `404` or calling `flush()` on every click.

#### HTTP / SSE API Surface (Bound Strictly to `127.0.0.1`)

| Endpoint | Method | Purpose | Thread / Lock Safety |
|----------|--------|---------|----------------------|
| `/` , `/static/*` | `GET` | Static HTML/CSS/JS (explicit allowlist, no directory traversal, `Cache-Control: no-store`) | Stateless |
| `/api/auth` | `POST` | Exchanges launch token (from URL fragment `#token=...`) for `HttpOnly; SameSite=Strict` cookie | `hmac.compare_digest` |
| `/api/state` | `GET` | Snapshot: lifecycle state, mode, `capture_dir`, KPIs, `get_stream_counters()`, `dropped_ui_events`, capabilities, sanitized `AppConfig` dict, debug banner state | Lock-free / short snapshot under `SessionController.lock` |
| `/api/events` | `GET` | SSE stream: `state`, `txn`, `counters`, `stream`, `stats`, `reset`, `ping` | Subscribes bounded queue (`maxsize=512`) in `SSEHub` |
| `/api/transactions` | `GET` | Returns current `InspectorRingBuffer` rows (filterable by `q`, `type`, `status`, `method`, `page_id`) | Copies list snapshot under ring-buffer lock |
| `/api/transactions/<seq>` | `GET` | Full transaction metadata (`headers`, `extra_*`, `response_provenance`, `timing`, `tls`) | Ring-buffer lookup (O(1)) |
| `/api/transactions/<seq>/body` | `GET` | Lazy disk read of response/request body (`?side=response\|request`) with `resolve_path()` check & 1 MiB preview cap | Disk read off `NetworkRecorder.lock` and off `PersistenceWorker` |
| `/api/streams/<name>` | `GET` | Tail/paged read of lazy JSONL stream (`console`, `workers`, `sse`, `web_storage`, `indexeddb`, `cache_storage`, `cookies`, `dialogs`, `messaging`, `webrtc`, `timing`, `screenshots`, `screencast`) | Allowlisted `<name>` only; reads via `RecordingLoader.iter_optional_jsonl()` |
| `/api/session/launch` | `POST` | Launches browser with validated config overrides | Delegates to `SessionController.launch_browser()` |
| `/api/session/start` | `POST` | Starts recording (handles `SEALED → prepare_next_session` like `gui.py:678`) | Delegates to `SessionController.start_recording()` |
| `/api/session/stop` | `POST` | Async stop & drain (never blocks HTTP handler thread!) | Spawns stop worker like `gui.py:720` |
| `/api/session/new` | `POST` | Async close, finalize, and reset | Spawns reset worker like `gui.py:865` |
| `/api/session/open-folder` | `POST` | Opens current/last `capture_dir` in OS file explorer | Verifies path equals a session dir under configured `output_dir` (realpath containment) |
| `/api/session/export-har` | `POST` | Runs `har_exporter.export_capture_to_har()` in background thread | Emits `HAR_EXPORT_DONE` / `HAR_EXPORT_ERROR` via SSE |
| `/api/settings` | `PUT` | Updates `SessionController.cfg` via `dataclasses.replace()` (rejected with `409` while `RECORDING`/`DRAINING`) | Never mutates global `config.config` singleton |
| `/api/shutdown` | `POST` | Triggers graceful finalize + server stop | Idempotent shutdown event |

#### Security Invariants for `web_ui/`

- Bind strictly to `("127.0.0.1", 0)` — never `0.0.0.0` or `::`.
- Require per-launch random token (`secrets.token_urlsafe(32)`) on **every** `/api/*` request (via `Authorization: Bearer`, `X-Recorder-Token`, or `HttpOnly; SameSite=Strict` cookie exchanged once from `#token=...` fragment, then stripped from URL with `history.replaceState()` so it does not leak via Referer/logs).
- Validate `Host` header strictly against `{f"127.0.0.1:{port}", f"localhost:{port}"}` (DNS-rebinding protection).
- Validate `Origin` header on all state-mutating requests (`POST`/`PUT`/`DELETE`) against `{f"http://127.0.0.1:{port}", f"http://localhost:{port}"}` (CSRF protection).
- Note on **SSE auth**: `EventSource` in browsers cannot set custom headers, so authenticating via `HttpOnly; SameSite=Strict` cookie set by `POST /api/auth` (immediately after load) avoids putting the token in SSE query strings.
- **Unredacted data policy:** Headers, cookies, passwords, tokens, and bodies returned to the authenticated loopback UI remain **100% unredacted**, matching project data policy. Add `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` on all API responses.

#### `main.py` Selection Logic (Web UI vs Legacy Tkinter)

```python
# Proposed CLI flags in main.py (argparse):
#   --tk / --legacy-gui   Force legacy Tkinter GUI (gui.AppGUI)
#   --no-open             Start Web UI server and print URL to stderr without launching a window
#   --port <int>          Optional explicit loopback port (default: 0 = ephemeral)
```

Selection order in `main.py`:
1. If `--tk` (or env `BROWSER_RECORDER_UI=tk`) → launch existing `tk.Tk()` + `AppGUI(root)` verbatim.
2. Otherwise → import `web_ui.run_web_ui()` lazily:
   - Bind `ThreadingHTTPServer(("127.0.0.1", port))`, start daemon HTTP thread + `SessionController` event-pump thread.
   - Launch Chrome/Edge in `--app=http://127.0.0.1:<port>/#token=<tok>` mode via `find_chrome_executable()` (trying `"chrome"`, `"msedge"`), falling back to `webbrowser.open()`.
   - Run main-thread wait loop on `shutdown_event` (handling `SIGINT` / `SIGTERM` cleanly).
   - **Auto-fallback:** If `web_ui` fails to bind or start (unexpected `OSError` other than explicit `--port` collision), log the error and fall back to Tkinter GUI if `tkinter` is importable (with a visible warning).
3. On server shutdown (window close via `beforeunload` beacon + idle-timeout guard optional, or `Ctrl+C`), call `finalize_capture_session(recorder, browser_manager, storage, stop_browser=True)` so no recording is left unsealed. Note: avoid aggressive auto-exit on transient browser reload / SSE reconnect — only finalize on explicit `POST /api/shutdown` or `SIGINT`/`SIGTERM`.

---

### 2. Worker & Service Worker CDP Session Routing (Empirically Verified)

#### Why Current `browser_manager.py` Cannot Enable Worker Domains

In `browser_manager.py:2138-2158`, page attach currently sends:

```python
cdp.send(
    "Target.setAutoAttach",
    {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True},
)
```

Empirical verification against the installed **Playwright `1.65.2`** confirms **three hard protocol constraints**:

| Test Executed (Playwright `1.65.2` headless Chromium) | Result |
|-------------------------------------------------------|--------|
| `CDPSession.send()` signature | `(self, method: str, params: Optional[Dict] = None, *, timeout=None) -> Dict` — **no `sessionId` envelope parameter** |
| Page `setAutoAttach(flatten=True)` + `cdp.send("Network.enable", {"sessionId": sid})` | Silently succeeds on the **PAGE** session; worker `Network` is **never enabled** |
| Page `setAutoAttach(flatten=True)` + `cdp.send("Target.sendMessageToTarget", ...)` | **Error:** `When using flat protocol, messages are routed to the target via the sessionId attribute.` |
| Page `setAutoAttach(flatten=False)` + `Target.sendMessageToTarget` | **SUCCESS:** Receives `Target.receivedMessageFromTarget` with `Network.requestWillBeSent`, `Network.responseReceived`, `Network.loadingFinished`, `Runtime.executionContextCreated`, `Runtime.consoleAPICalled` |
| Page `setAutoAttach(flatten=False)` coexistence | `page.on("worker")` still fires (`1`), page `Network.requestWillBeSent` receives **only** page requests (`blob:...`, `data:...`) — **zero worker leakage** |
| Browser `setAutoAttach(flatten=False)` | **Error:** `Only flatten protocol is supported with browser level auto-attach` |
| Browser `Target.getTargets()` + `Target.attachToTarget(targetId=..., flatten=False)` | **SUCCESS:** Returns `{'sessionId': '...'}` usable with `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` |

#### Recommended Routing Architecture (`worker_cdp.py`)

Create a focused, bounded sidecar module `worker_cdp.py` owned by `BrowserManager`:

```text
Dedicated Web Workers (type == "worker")
  page_cdp ── Target.setAutoAttach(autoAttach=True, waitForDebuggerOnStart=False, flatten=False)
           ├── on Target.attachedToTarget(ev)   → register session_id in WorkerCDPRouter
           │    └─ sendMessageToTarget(sid, {"id": n, "method": "Network.enable"})
           │    └─ sendMessageToTarget(sid, {"id": n+1, "method": "Runtime.enable"})
           ├── on Target.receivedMessageFromTarget(ev) → JSON-decode ev["message"]
           │    └─ route ONLY by ev["sessionId"] (never enters NetworkRecorder.pending_cdp!)
           │    └─ emit bounded records → workers.jsonl (kind="network"|"console"|"lifecycle")
           └── on Target.detachedFromTarget(ev) → evict session_id & pending req map

Service Workers & Shared Workers (type in ("service_worker", "shared_worker"))
  worker_browser_cdp (DEDICATED browser CDP session, NOT self._browser_cdp_session!)
           ── Target.setDiscoverTargets(discover=True, filter=[service_worker, shared_worker])
           ├── Target.getTargets() (initial existing SW/SharedWorkers)
           ├── on Target.targetCreated / targetInfoChanged (filtered to SW/SharedWorker)
           │    └─ Target.attachToTarget(targetId=tid, flatten=False) → sid
           │    └─ sendMessageToTarget(sid, Network.enable) + sendMessageToTarget(sid, Runtime.enable)
           ├── on Target.receivedMessageFromTarget(ev) → emit bounded rows → workers.jsonl
           └── on Target.targetDestroyed / detachedFromTarget → evict session_id
```

#### Critical Ownership & Safety Invariants

1. **Separate browser CDP session:** Do **NOT** reuse `BrowserManager._browser_cdp_session` — `_enable_cdp_downloads()` / `_disable_cdp_downloads()` (`browser_manager.py:3541`, `3877`) set `self._browser_cdp_session = None` on Stop. `WorkerCDPRouter` must hold its own `_worker_browser_cdp` tied to the **browser** lifetime (created lazily when the browser attaches, detached only on browser close).
2. **Zero page-level correlation leakage:** Worker `Network.*` events arrive exclusively via `Target.receivedMessageFromTarget` and **never** call `recorder.attach_cdp_request()` / `recorder.attach_cdp_response()`. They write bounded `kind: "network"` / `kind: "console"` records into `workers.jsonl` via `PersistenceWorker` `"stream_jsonl"` (`required=False`).
3. **Bounded session & request tables:** Cap tracked worker sessions (e.g., `max_worker_sessions = 64`), per-session pending `requestId` metadata map (e.g., `max_worker_inflight = 256` FIFO eviction), console arg/text caps matching `_MAX_CONSOLE_ARGS` / `_MAX_CONSOLE_TEXT_LEN`, and optional bounded `Network.getResponseBody` only if explicitly enabled and within a small byte cap (skip by default or cap at `256 KiB` to avoid blocking worker teardown).
4. **No deadlocks on `waitForDebuggerOnStart`:** Keep `waitForDebuggerOnStart: False` by default (matches existing `browser_manager.py:2146`). If a future flag enables `True` to catch line-1 worker requests, wrap `Network.enable` / `Runtime.enable` in `try ... finally: Runtime.runIfWaitingForDebugger` so a worker never hangs.
5. **Main Chrome (`main_chrome`) scoping:** In `main_chrome`, `Target.getTargets()` returns targets from all tabs/profiles in the user's Chrome. Only emit worker network/console events when `self.recorder.can_admit_new()` is `True`, and tag `page_id` as `"browser"` (or mapped opener origin if known) for browser-level `service_worker`/`shared_worker` targets. Respect `main_chrome_cdp` (pure-CDP) exclusion: do **not** send `Runtime.enable` when `browser_mode == "main_chrome_cdp"`.
6. **Clean detachment on page close / Stop:** On `page` close, remove all worker sessions owned by that `page_id`; on browser teardown, detach `_worker_browser_cdp`. Note that Playwright's `Target.sendMessageToTarget` must always run on the **Playwright thread** (`BrowserManager.run()`), matching all other `CDPSession` calls.

---

### 3. `extraInfo` Wire Headers & Response Provenance Attachment

#### Exact Fields to Add (`models.py`)

Add **optional, nullable/empty-default** fields to `TransactionState` (`models.py:110-152`) and `PendingCDPRecord` (`network_recorder.py:55-84`):

```python
# On TransactionState (and mirrored on PendingCDPRecord):
extra_request_headers: Dict[str, str] = field(default_factory=dict)   # Network.requestWillBeSentExtraInfo.headers
extra_response_headers: Dict[str, str] = field(default_factory=dict)  # Network.responseReceivedExtraInfo.headers
extra_response_status_code: Optional[int] = None                      # wire statusCode (if provided)
response_provenance: Optional[Dict[str, Any]] = None
# response_provenance shape (when CDP responseReceived fires):
# {
#     "remote_ip": resp.get("remoteIPAddress"),
#     "remote_port": resp.get("remotePort"),
#     "protocol": resp.get("protocol"),
#     "from_disk_cache": bool(resp.get("fromDiskCache", False)),
#     "from_service_worker": bool(resp.get("fromServiceWorker", False)),
#     "from_prefetch_cache": bool(resp.get("fromPrefetchCache", False)),
#     "connection_reused": bool(resp.get("connectionReused", False)),
#     "connection_id": resp.get("connectionId"),
#     "encoded_data_length": resp.get("encodedDataLength"),
#     "security_state": resp.get("securityState"),
#     "timing": _extract_compact_cdp_timing(resp.get("timing")),  # dns/tcp/ssl/send/wait ms for Inspector waterfall
# }
```

*(Optionally also preserve raw `request_cookies` / `Set-Cookie` wire headers inside `extra_request_headers` / `extra_response_headers` unredacted per project policy.)*

#### Ordering Race Handling (`NetworkRecorder`)

In Chromium CDP, `requestWillBeSentExtraInfo` and `responseReceivedExtraInfo` can arrive **before** `requestWillBeSent` / `responseReceived`, **after** `responseReceived` (even after `handle_response` has already correlated `PendingCDPRecord` → `active_transactions[cdp_id]`), or on **redirect hops** (same `requestId`).

Handle all three orderings with **bounded FIFO side caches** on `NetworkRecorder`:

1. Add under `self.lock`:
   - `self._pending_extra_req: Dict[str, dict] = {}` (bounded max `4096` entries; FIFO evict oldest when full)
   - `self._pending_extra_resp: Dict[str, dict] = {}` (bounded max `4096` entries; FIFO evict oldest when full)
2. `attach_cdp_request_extra_info(event: dict)`:
   - Ignore unless `_state in (RECORDING, DRAINING)`.
   - Extract `requestId`, `headers`.
   - If `requestId in self.active_transactions`: attach directly (first-seen or redirect update).
   - Else if `requestId in self.pending_cdp`: attach to `cdp_rec.extra_request_headers`.
   - Else: store in bounded `self._pending_extra_req[requestId]`.
3. `attach_cdp_response_extra_info(event: dict)`:
   - Ignore unless `_state in (RECORDING, DRAINING)`.
   - Extract `requestId`, `headers`, `statusCode`.
   - Same 3-way target lookup: `active_transactions` → `pending_cdp` → bounded `self._pending_extra_resp[requestId]`.
4. When `attach_cdp_request()` creates `PendingCDPRecord`: `.pop(request_id, None)` from `_pending_extra_req` and `_pending_extra_resp` if pre-arrived.
5. Clear both caches in `seal_and_flush()` and `prepare_next_session()`.
6. **Bug fix in `_snapshot_txn()` (`network_recorder.py:235-286`):** Copy ALL of:
   - `tls_security_details=copy.deepcopy(txn.tls_security_details) if txn.tls_security_details is not None else None` *(currently MISSING — existing silent bug!)*
   - `response_provenance=copy.deepcopy(txn.response_provenance) if txn.response_provenance is not None else None`
   - `extra_request_headers=dict(txn.extra_request_headers) if txn.extra_request_headers else {}`
   - `extra_response_headers=dict(txn.extra_response_headers) if txn.extra_response_headers else {}`
   - `extra_response_status_code=txn.extra_response_status_code`
7. Propagate the same fields in **all 4** `TransactionState(...)` construction sites:
   - `_build_cdp_only_txn()` (`network_recorder.py:1362`)
   - `handle_response()` (`network_recorder.py:1756`)
   - `handle_request_finished()` (`network_recorder.py:1921`)
   - `handle_request_failed()` (`network_recorder.py:2172`)
8. **Wire headers in `Inspector`:** Keep `request_headers` / `response_headers` unmerged with `extra_*` in storage (or clearly separated) so `extraInfo` never alters Playwright-header comparisons used elsewhere, while the Request Inspector UI displays merged/badged wire headers (e.g., `Cookie`, `Set-Cookie`, HTTP/2 pseudo-headers `:authority`, `:method`, `:path`, `:scheme`).
9. **Timing waterfall data:** Attach compact normalized CDP `timing` milestones (relative ms) inside `response_provenance["timing"]` so the Web UI Inspector **Timing** tab draws an exact per-request waterfall bar (`DNS`, `TCP`, `TLS`, `Send`, `Wait/TTFB`, `Download`) without needing to cross-join `timing.jsonl` by URL!

#### `SCHEMA_VERSION` Recommendation: Keep `3` (vs Bump to `4`)

| Criterion | Keep `SCHEMA_VERSION = 3` (Recommended) | Bump `SCHEMA_VERSION = 4` |
|-----------|-----------------------------------------|---------------------------|
| Required new manifest files | None (all additions are optional fields / new `kind` or `entryType` rows) | Only justified if a breaking layout/field change exists |
| Existing `replay/loader.py` & `validate_schema_version()` | Works unchanged (`1..3`) | Requires accepting `1..4` |
| Existing `replay/matcher.py` | Ignores unknown fields via `_COMPACT_FIELDS` | Same |
| Existing `har_exporter.py` | Works unchanged (`v1/v2/v3`), can read optional `response_provenance` via `.get()` | Same + test matrix expansion |
| Existing test churn | **Zero** (`test_record_cli_contract.py:442` checks `== 3`) | Touches `test_record_cli_contract.py`, `test_gui_v3_controls.py`, `test_har_exporter.py`, `test_replay_expansion.py` |
| Capability discovery | Explicit flags in `session.json["capabilities"]`: `"worker_cdp_network"`, `"extra_info_headers"`, `"cache_storage_bodies"`, `"indexeddb_mutations"`, `"adopted_stylesheets"`, `"web_vitals"` | Same |

**Recommendation:** **Keep `SCHEMA_VERSION = 3`** and advertise v4.0 capabilities via `session.json["capabilities"]`. Reserve `SCHEMA_VERSION = 4` for a future breaking schema change (e.g., mandatory new top-level manifest or renamed fields).

#### `replay/` Compatibility Impact

- `replay/loader.py`: **Zero changes needed** (`iter_transactions()` yields dicts; `resolve_path()` already validates any relative path under `capture_dir`).
- `replay/matcher.py`: **Zero changes needed** (`_COMPACT_FIELDS` strips `extra_*` and `response_provenance`, so replay RAM and matching keys are unchanged).
- `replay/network.py`: **Zero changes needed** (`_STRIP_RESPONSE_HEADERS` unaffected; `response_headers` format unchanged).
- `replay/session.py`: **Zero changes needed** (no new top-level optional JSONL manifests introduced — Cache Storage bodies use `cache_storage.jsonl` + `cache_storage_bodies/` artifacts; worker CDP events reuse `workers.jsonl`; Web Vitals reuse `timing.jsonl`).
- `har_exporter.py`: Optional enhancement — map `response_provenance.remote_ip` → HAR `serverIPAddress`, `connection_id` → `connection`, and `_extraRequestHeaders` / `_extraResponseHeaders` / `_provenance` vendor extensions via `.get()` so v1/v2/v3 captures remain fully supported.

---

### 4. `Cache Storage` Bodies, `IndexedDB` Binary/Mutations, `adoptedStyleSheets`/CSSOM, and Web Vitals Integration

Every new capture artifact routes exclusively through `PersistenceWorker` (`"stream_jsonl"` or `"stream_artifact"`) with strict byte/item caps — **never** doing disk I/O on the Playwright thread or under `NetworkRecorder.lock`.

| Feature | Integration Point | Disk Layout / Manifest | `PersistenceWorker` Task | Bound / Cap Strategy |
|---------|-------------------|------------------------|--------------------------|----------------------|
| **Cache Storage response bodies** | `storage_probes.py` (`CACHE_STORAGE_SNAPSHOT_JS`) + `browser_manager.py:_capture_cache_storage()` | `cache_storage_bodies/<id>.bin` (or `.json`/ext-sanitized) + `body_path`, `body_size`, `body_sha256`, `body_truncated`, `body_error` on each entry in `cache_storage.jsonl` | `"stream_artifact"` (`subdir="cache_storage_bodies"`, `manifest_filename="cache_storage.jsonl"`, `path_field="body_path"`, `required=False`) | New `AppConfig` fields: `enable_cache_storage_bodies: bool = True`, `max_cache_storage_body_size: int = 2 * 1024 * 1024` (per entry), `max_cache_storage_bytes: int = 25 * 1024 * 1024` (per session). **Skip opaque responses (`resp.type === 'opaque'`) cleanly** with `body_error: "opaque"` instead of failing. Note: `PersistenceWorker` `"stream_artifact"` writes **one artifact per manifest row** — emit one row per entry with a body (or a separate `kind: "entry_body"` row referencing `snapshot_id` + `cache_name` + `url`) so snapshot metadata rows never explode in size. Base64-decode in Python and reject oversized strings inside JS *before* crossing the Playwright IPC bridge! |
| **IndexedDB binary values** | `storage_probes.py` (`INDEXEDDB_SNAPSHOT_JS`) | Inline small binary (`<= max_idb_inline_binary`, e.g., `64 KiB` base64) **OR** out-of-band `indexeddb/` artifact via `stream_artifact` with `{"__type": "ArrayBuffer", "byteLength": N, "encoding": "base64", "data": "..."}` | Existing `"stream_artifact"` (`subdir="indexeddb"`, `required=False`) | Enforce per-value binary cap + cumulative `max_indexeddb_size` (`25 MB`) already tracked by `BrowserManager._idb_bytes_written`. Keep existing `safeVal` metadata fallback when a value exceeds cap (`truncated: true`). |
| **IndexedDB live mutations** | `storage_probes.py` (new `INDEXEDDB_HOOK_JS` injected via `add_init_script`) + `browser_manager.py` `expose_binding("record_indexeddb_mutation", ...)` | Rows in existing `indexeddb.jsonl` with `"kind": "mutation"` (`db_name`, `store_name`, `operation`: `add\|put\|delete\|clear\|createObjectStore\|deleteObjectStore`, `key`, `value_preview`, `truncated`) | `"stream_jsonl"` (`"indexeddb"`, `"indexeddb.jsonl"`, `required=False`) | Wrap `IDBObjectStore.prototype.{add,put,delete,clear}` and `IDBDatabase.prototype.{createObjectStore,deleteObjectStore}` idempotently (guarded by non-writable `window.__recorder_idbHookInstalled`). Per-value preview cap (`64 KiB`) + per-session mutation count cap (e.g., `max_indexeddb_mutations = 5000`) to avoid flooding IPC on high-frequency writes. Respect `self._idb_storage_ref` session reset. |
| **`adoptedStyleSheets` & CSSOM** | `browser_manager.py` `DOM_SERIALIZER_JS` (lines 297–420) | Inside existing `dom/<page>/<frame>/<seq>.html` (no new manifest file!) | Existing `"dom_snapshot"` | Add a `serializeStyleSheets(root)` helper invoked for both `document` and every serialized `ShadowRoot` (`open` and `WeakMap`-tracked `closed`): iterate `root.adoptedStyleSheets`, read `sheet.cssRules` safely (`try/catch` for cross-origin `SecurityError`), emit `<style data-recorder-adopted="true" data-media="..."><![CDATA/text]]></style>`. Also serialize runtime-inserted CSSOM rules on `<style>` elements whose `sheet.cssRules.length > 0` while `textContent.trim() === ''` (e.g., CSS-in-JS `styled-components` / Emotion / Vite HMR `insertRule()`). Cap total serialized CSS per root (e.g., `2 MiB` with `data-recorder-truncated="true"`). **Avoid touching `<link rel="stylesheet">` cross-origin rules** (already captured in `resources/`). |
| **Expanded Web Vitals** | `timing_probes.py` (new `WEB_VITALS_OBSERVER_JS` + extended `TIMING_SNAPSHOT_JS`) | Rows in existing `timing.jsonl` with existing schema (`entryType`: `paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) | `"stream_jsonl"` (`"timing"`, `"timing.jsonl"`, `required=False`) | Use `PerformanceObserver` (buffered: `true`) via `add_init_script` + flush on `visibilitychange` (`hidden`), `pagehide`, `beforeunload`, and `snapshot_final_state()`. Deduplicate by `(entryType, name, startTime)` in `BrowserManager._seen_timing_keys`. Cap buffered observer emissions (e.g., `maxEntries = 500` per type/page) so a noisy animation/longtask page cannot overwhelm `PersistenceWorker`. |

#### `stream_artifact` vs `PersistenceWorker` Boundedness Note

Look closely at `storage.py`'s `save_stream_artifact()` (`storage.py:846-950`) and `PersistenceWorker._execute_task("stream_artifact")` (`persistence_worker.py:567-609`):
- `PersistenceWorker` already treats `"stream_artifact"` as a **large binary task** (`_is_large_binary_task`, line 142), applying the shorter `2.0s` backpressure wait and rejecting payloads larger than `max_persist_queue_bytes` (`TOO_LARGE`) with proper `dropped_stream_events[stream_name]` accounting.
- **No new `WriteTask.kind` is needed** for Cache Storage bodies or IndexedDB binary snapshots — `"stream_artifact"` already handles failure/None fallback and atomic JSONL manifest appending!
- Note one existing quirk: `BrowserManager._capture_indexeddb()` increments `self._idb_bytes_written` on submission *before* dedup runs. With dedup enabled, that stays a conservative **logical-bytes** cap (matching Phase 16's logical-bytes screencast cap — predictable, avoids race with worker thread). Document the same logical-byte cap semantics for `max_cache_storage_bytes`.

---

### 5. Dedup Extension to `request_bodies/`, `websocket/`, and `indexeddb/` (and `cache_storage_bodies/`)

#### Exact `storage.py` & `persistence_worker.py` Changes

`StorageManager` already implements `_resolve_dedup_hit(dedup_map, digest, logical_size)` (`storage.py:397-429`) enforcing:
- syntactic path safety (no `\x00`, `\`, leading `/`, or `..`),
- `not os.path.islink(cached_abs)`,
- canonical `os.path.realpath()` containment inside `self.capture_dir`,
- missing-file recovery (`not os.path.isfile(cached_abs)` → evict & rewrite),
- counter updates (`self.dedup_hits += 1`, `self.dedup_bytes_saved += logical_size`) under `self.lock`.

Extend it cleanly with **per-subdir isolated dedup maps** (zero cross-subdir aliasing):

| Subdir | Method | Dedup Map | Key | Extra Requirement |
|--------|--------|-----------|-----|-------------------|
| `resources/` *(existing)* | `save_resource()` | `self._dedup_resources` | `sha256` | Already handles 0-byte bodies & preserves `ResourceRecord.extension` |
| `screenshots/`, `screencast/` *(existing)* | `save_stream_artifact()` | `self._dedup_stream_artifacts[safe_subdir]` | `sha256` | Already in `_DEDUP_STREAM_SUBDIRS` |
| **`indexeddb/`** | `save_stream_artifact()` | `self._dedup_stream_artifacts["indexeddb"]` | `sha256` | **1-line change:** add `"indexeddb"` to `_DEDUP_STREAM_SUBDIRS` (`storage.py:23`)! |
| **`cache_storage_bodies/`** | `save_stream_artifact()` | `self._dedup_stream_artifacts["cache_storage_bodies"]` | `sha256` | Add `"cache_storage_bodies"` to `_DEDUP_STREAM_SUBDIRS` (`storage.py:23`) |
| **`websocket/`** | `save_websocket_frame()` | `self._dedup_websocket: Dict[str, str] = {}` (new attr in `__init__`) | `f"{digest}:{'txt' if is_text else 'bin'}"` | Key includes frame type so `.txt` and `.bin` never cross-alias. `PersistenceWorker` `ws_frame` (`persistence_worker.py:546`) **already** assigns `frame_snap.payload_file = res.path` — zero worker change needed! |
| **`request_bodies/`** | `save_request_body()` | `self._dedup_request_bodies: Dict[str, str] = {}` (new attr in `__init__`) | `sha256` | **MUST reconcile predicted path in `PersistenceWorker`!** (See below.) |

#### Critical Causal Reconciliation Fix for `request_bodies/` Dedup

Today, `NetworkRecorder._submit_request_body()` (`network_recorder.py:1199-1231`) predicts `rel_path = self.storage.predict_request_body_path(pw_id)` and stores it on `txn.post_data_file` **before** `PersistenceWorker` executes `save_request_body()`.

If `save_request_body("pw-000002", body)` deduplicates and returns `res.path = "request_bodies/pw-000001_request.bin"`, `manifest.jsonl` would point to the **missing** `pw-000002_request.bin` unless `PersistenceWorker` rewrites it:

```python
# In PersistenceWorker.__init__ (persistence_worker.py):
# Shared under self._cond: predicted rel_path -> deduplicated canonical rel_path
self._req_body_resolved_paths: Dict[str, str] = {}

# In _execute_task("request_body"):
res = self.storage.save_request_body(pw_id, raw_post_bytes)
if res.ok and res.path and res.path != rel_path:
    with self._cond:
        self._req_body_resolved_paths[rel_path] = res.path

# In _execute_task("finalize_transaction"):
if txn.post_data_file:
    with self._cond:
        req_status = self._req_body_path_status.pop(txn.post_data_file, None)
        resolved_path = self._req_body_resolved_paths.pop(txn.post_data_file, None)
    if req_status in _FAILED_REQ_BODY_STATUSES:
        txn.post_data_file = None
        txn.post_data_truncated = True
        txn.request_body_status = req_status
    elif resolved_path is not None:
        txn.post_data_file = resolved_path

# In drain_and_stop():
self._req_body_resolved_paths.clear()
```

#### Symlink, Parent-Directory, and Missing-File Invariants

1. **Parent-directory symlink check:** In `_resolve_dedup_hit()`, verify `not os.path.islink(cached_abs)` **and** `os.path.commonpath([capture_real, cached_real]) == capture_real and cached_real != capture_real`. Because `os.path.realpath()` resolves all intermediate path components, a symlinked `request_bodies/` or `websocket/<ws_id>/` pointing outside `capture_dir` is already rejected and evicted.
2. **Same-subdir prefix invariant:** Optional defense-in-depth inside `_resolve_dedup_hit(dedup_map, digest, logical_size, expected_prefix=...)` verifying `cached_rel.startswith(expected_prefix)` so a bug can never alias across subdirectories.
3. **Zero-byte bodies:** All three newly deduped paths (`request_bodies/`, `websocket/`, `indexeddb/`) must handle `len(data) == 0` identically to `resources/` — first zero-byte file is written atomically, subsequent identical writes return `hit_rel`, increment `dedup_hits`, and add `0` to `dedup_bytes_saved`.
4. **Target missing on disk before hit:** If a cached target file was deleted externally, `_resolve_dedup_hit()` evicts the stale digest entry and `save_*` rewrites the file fresh and updates the map.
5. **Lock ordering preserved:** Never call `os.makedirs` / `_write_bytes_atomic_chunked` while holding `PersistenceWorker._cond` or `NetworkRecorder.lock`. All dedup map access stays strictly inside `StorageManager.lock`.
6. **Cross-platform / Windows safety:** Keep `sanitize_filename_component()` on `req_id` and `ws_id`, forward slashes in `rel_path`, and atomic `os.replace(temp_path, filepath)`.

---

## Key Data Flows

### Live Request Flow (Browser → Core → Inspector UI)

```text
Chromium CDP / Playwright
  ├─ Network.requestWillBeSent         → NetworkRecorder.attach_cdp_request()
  ├─ Network.requestWillBeSentExtraInfo→ NetworkRecorder.attach_cdp_request_extra_info()
  ├─ Network.responseReceived          → NetworkRecorder.attach_cdp_response()  (+ provenance + timing)
  ├─ Network.responseReceivedExtraInfo → NetworkRecorder.attach_cdp_response_extra_info()
  ├─ PW response / requestfinished     → _finalize_response_body() [off-lock]
  │                                        └─ PersistenceWorker("stage_resource")
  │                                              └─ StorageManager.save_resource() [dedup]
  └─ _finalize_txn()
       ├─ _snapshot_txn() [FIXED: includes tls + provenance + extra_*]
       ├─ PersistenceWorker("finalize_transaction")
       │     ├─ attaches staged ResourceRecord
       │     ├─ reconciles deduplicated txn.post_data_file [NEW]
       │     └─ StorageManager.finalize_transaction() → manifest.jsonl
       └─ ui_event_queue (bounded 4096)
             └─ SessionController pump thread
                  ├─ updates InspectorRingBuffer (bounded 2000, metadata only)
                  └─ SSEHub.broadcast() → bounded per-client queues (512, drop-oldest)
                                            └─ Web UI Request Table & KPI Strip

User clicks row in Request Inspector → GET /api/transactions/<seq>/body
  └─ web_ui/inspector.py → RecordingLoader.resolve_path() → lazy disk read (1 MiB cap)
```

### Worker CDP Flow (Isolated from Page Correlation)

```text
Dedicated Worker:  page_cdp (Target.setAutoAttach flatten=False)
                     → Target.receivedMessageFromTarget(sessionId, msg)
Service/Shared W:  worker_browser_cdp (Target.setDiscoverTargets + attachToTarget flatten=False)
                     → Target.receivedMessageFromTarget(sessionId, msg)
                                       │
                                       ▼
                           WorkerCDPRouter (worker_cdp.py)
                            ├─ Network.requestWillBeSent/response/finished/failed
                            └─ Runtime.consoleAPICalled / exceptionThrown
                                       │ (NEVER touches NetworkRecorder.pending_cdp!)
                                       ▼
                      PersistenceWorker("stream_jsonl", "workers", "workers.jsonl")
```

---

## Anti-Patterns to Avoid

1. **Passing `{"sessionId": sid}` in `cdp.send("Network.enable", ...)` with `flatten=True`:** Silently enables `Network` on the **page** session and receives zero worker events in Playwright `1.65.2`. Always use `flatten=False` + `Target.sendMessageToTarget`.
2. **Sharing `BrowserManager._browser_cdp_session` with worker tracking:** `_disable_cdp_downloads()` nulls `_browser_cdp_session` on Stop, which would silently kill Service Worker tracking across Stop → Start sessions. Give `WorkerCDPRouter` its own browser CDP session.
3. **Using browser-level `Target.setAutoAttach(flatten=False)`:** Chromium rejects this with `Only flatten protocol is supported with browser level auto-attach`. Use `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)`.
4. **Caching raw response/request bodies in `InspectorRingBuffer` or SSE payloads:** Blows memory under media/bundle workloads and defeats `PersistenceWorker` boundedness. Stream metadata only; read bodies lazily from disk on click.
5. **Re-opening `manifest.jsonl` or calling `flush()` on every HTTP Inspector poll:** Adds I/O stalls and lock contention. Serve table rows from `InspectorRingBuffer` and return `"status": "pending"` if a just-completed body is still queued.
6. **Deduplicating `request_bodies/` without updating `txn.post_data_file`:** Produces broken `post_data_file` references in `manifest.jsonl` because `_submit_request_body()` predicts the path before `save_request_body()` runs.
7. **Binding the Web UI to `0.0.0.0` or skipping `Host`/`Origin` checks:** Exposes unredacted cookies, passwords, tokens, and session controls to LAN attackers and DNS-rebinding/CSRF pages.
8. **Putting raw `DOM_SERIALIZER_JS` or Web UI HTML/JS routes inside `browser_manager.py`:** `browser_manager.py` is already `4,361` lines. Extract `worker_cdp.py`, `session_controller.py`, and `web_ui/`.
9. **Adding third-party HTTP/frontend frameworks (FastAPI/uvicorn/Node build):** Violates zero-new-runtime-dependency constraint; stdlib `ThreadingHTTPServer` + SSE + vanilla ES modules handles single-operator loopback traffic trivially.

---

## Queue & Thread-Safety Invariants

| Resource | Owner / Lock | Bound | Overflow Policy |
|----------|--------------|-------|-----------------|
| `ui_event_queue` (`gui_queue`) | `NetworkRecorder._emit_ui_event` | `4096` | Evict oldest, increment `dropped_ui_events` |
| `control_queue` (`gui_msg_queue`) | `BrowserManager._put_control` / `SessionController` | `256` | Preserve terminal states via latch deque |
| `command_queue` | `BrowserManager._enqueue_command` | `8192` | Non-blocking drop, count `dropped_commands` |
| `PersistenceWorker` queue | `PersistenceWorker._cond` (never calls `StorageManager` while held!) | `10,000` items / `256 MiB` | Backpressure wait (`2s` binary, `5s` metadata), then drop + record metric/error |
| `InspectorRingBuffer` | `threading.Lock` (metadata only) | `2000` txns | O(1) FIFO eviction matching `gui.py` |
| `SSEHub` per-client queue | `SSEHub._lock` | `512` events | Drop oldest non-terminal event; send `resync` hint if lag > threshold |
| `NetworkRecorder._pending_extra_{req,resp}` | `NetworkRecorder.lock` | `4096` each | FIFO evict oldest |
| `WorkerCDPRouter` sessions / inflight | Playwright thread only | `64` sessions / `256` inflight/session | Ignore excess with single warning log |

**Lock ordering rule (never violate):**
`SessionController.lock` → (never held while joining threads or calling `finalize_capture_session`)
`NetworkRecorder.lock` → (never held while calling `PersistenceWorker.submit` or `StorageManager`)
`PersistenceWorker._cond` → (never held while calling `StorageManager`)
`StorageManager.lock` → leaf lock (disk I/O + dedup maps + open handles)

---

## Files: New vs Modified

### New Files

| File | Purpose |
|------|---------|
| `session_controller.py` | UI-agnostic session lifecycle manager + `InspectorRingBuffer` |
| `worker_cdp.py` | Non-flattened dedicated + service/shared worker CDP router |
| `web_ui/__init__.py` | Package docstring + lazy `run_web_ui()` wrapper |
| `web_ui/server.py` | `ThreadingHTTPServer` (`127.0.0.1:0`) + REST endpoints |
| `web_ui/security.py` | Launch token, `Host`/`Origin` guards, safe `open-folder` containment |
| `web_ui/sse.py` | Bounded per-client SSE fan-out hub |
| `web_ui/launcher.py` | Chrome/Edge `--app=` launcher + `webbrowser.open()` fallback |
| `web_ui/inspector.py` | Lazy body & stream reader via `RecordingLoader.resolve_path()` |
| `web_ui/static/*` | `index.html`, `theme.css`, `app.css`, `app.js`, `views.js`, `inspector.js` |

### Modified Files

| File | Exact Scope of Changes |
|------|------------------------|
| `models.py` | Add optional `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `response_provenance` on `TransactionState` (keep `SCHEMA_VERSION = 3`) |
| `network_recorder.py` | Add bounded `_pending_extra_req`/`_pending_extra_resp`, `attach_cdp_request_extra_info()`, `attach_cdp_response_extra_info()`, `_extract_response_provenance()`, update 4 `TransactionState(...)` sites, **fix `_snapshot_txn()`** to copy `tls_security_details` + new fields |
| `persistence_worker.py` | Add `_req_body_resolved_paths` reconciliation for deduplicated `request_bodies/` |
| `storage.py` | Add `"indexeddb"` & `"cache_storage_bodies"` to `_DEDUP_STREAM_SUBDIRS`; add `_dedup_request_bodies` & `_dedup_websocket` (keyed `(digest, is_text)`) reusing `_resolve_dedup_hit()` |
| `browser_manager.py` | Delegate worker CDP to `worker_cdp.py`; wire `Network.requestWillBeSentExtraInfo` / `responseReceivedExtraInfo`; wire `INDEXEDDB_HOOK_JS` & `WEB_VITALS_OBSERVER_JS`; update `CACHE_STORAGE_SNAPSHOT_JS` caller for bounded bodies; extend `DOM_SERIALIZER_JS` with `adoptedStyleSheets` / CSSOM; register dynamic v4.0 capabilities |
| `storage_probes.py` | Bounded Cache Storage response body extraction (skip opaque); IDB binary inline/artifact support + `INDEXEDDB_HOOK_JS` mutation hooks |
| `timing_probes.py` | Add `WEB_VITALS_OBSERVER_JS` (`paint`/FCP, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) and extend `TIMING_SNAPSHOT_JS` |
| `config.py` | Add v4.0 toggles/caps (`enable_worker_cdp_network`, `enable_extra_info_headers`, `enable_cache_storage_bodies`, `max_cache_storage_body_size`, `max_cache_storage_bytes`, `enable_indexeddb_mutations`, `max_indexeddb_mutations`, `enable_adopted_stylesheets`, `enable_web_vitals`); refresh stale docstring (remove outdated "HAR export and screenshot capture are not implemented" line!) |
| `har_exporter.py` | Optional vendor extensions / `serverIPAddress` from `response_provenance` (backward-compatible) |
| `record_cli.py` | Add CLI flags matching new v4.0 config fields |
| `main.py` | Default to `web_ui` with `--tk` / fallback to legacy Tkinter `AppGUI` |
| `README.md`, `SKILL.md` | Sync v3.0 + v4.0 flags, Web UI usage, dedup & screencast docs |

### Explicitly Untouched

- `gcode` / `gemini_code/` / `GCODE.md` / `gcode.py` / `gcode.cmd` / `tests/` / `pyproject.toml` / `requirements-gcode.txt`
- `replay/` core isolation & matcher modules (`replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/session.py`, `replay/state.py`) — verified compatible with zero required changes.

---

## Recommended Phase Build Order

Dependencies drive a clean, testable 5-phase sequence:

1. **Phase A — Dedup Completion + `extraInfo` / Provenance + `_snapshot_txn()` Fix (Data Layer)**
   - Delivers: `request_bodies/`, `websocket/`, `indexeddb/` dedup + `PersistenceWorker._req_body_resolved_paths`; `TransactionState` optional `extraInfo` + `response_provenance` + `tls_security_details` snapshot bugfix; `config.py` new flags + docstring refresh.
   - **Why first:** Every downstream layer (Request Inspector `Headers | Timing | TLS` tabs, `har_exporter.py`, and storage upgrades) consumes `TransactionState` provenance and deduped paths. Pure Python unit + integration tests, zero UI risk.

2. **Phase B — Worker & Service Worker CDP Routing (`worker_cdp.py`)**
   - Delivers: Non-flattened page `Target.setAutoAttach(flatten=False)` + browser `Target.setDiscoverTargets`/`attachToTarget(flatten=False)` forwarding worker `Network.*` + `Runtime.*` cleanly into `workers.jsonl`.
   - **Why second:** High protocol risk isolated into its own module and verified against real headless Chromium (dedicated worker, Service Worker, Shared Worker, zero leakage into `manifest.jsonl`, Stop/Start session reuse).

3. **Phase C — Browser-Layer Capture Upgrades (`Cache Storage` bodies, `IndexedDB` binary/mutations, `adoptedStyleSheets`/CSSOM, Web Vitals)**
   - Delivers: Bounded probes reusing `PersistenceWorker` `"stream_artifact"` / `"stream_jsonl"` and Phase A's `indexeddb/` + `cache_storage_bodies/` dedup.
   - **Why third:** Independent of Web UI, directly populates `Storage` and `Timing` views once built.

4. **Phase D — `SessionController` + Local Web UI (`web_ui/`) + `main.py` Switch**
   - Delivers: `session_controller.py`, `InspectorRingBuffer`, `web_ui/` (auth/Host/Origin/SSE/REST/static Light Hybrid + VS Code Dark Modern matching `.planning/design/v4-light-hybrid.jpg` and `.planning/design/v4-vscode-dark.jpg`), Chrome/Edge `--app=` launcher, `main.py` `--tk` fallback.
   - **Why fourth:** By now **all** data fields (`extraInfo`, `response_provenance`, `tls_security_details`, per-request timing milestones, worker network/console, Cache Storage bodies, Web Vitals, dedup counters) already exist on disk and in `ui_event_queue` — zero mockup stubs needed!

5. **Phase E — CLI Parity, Optional HAR Polish & Documentation Sync**
   - Delivers: `record_cli.py` flags for v4.0 toggles, optional `har_exporter.py` `serverIPAddress` / `_provenance` mapping, `README.md` & `SKILL.md` synced for v3.0 + v4.0, full regression & CI verification.

---

## Sources & Verification Basis

- **Direct repository inspection:** `models.py` (`SCHEMA_VERSION = 3`, `validate_schema_version`, `TransactionState`), `network_recorder.py` (`_snapshot_txn` lines 235–286, `attach_cdp_*`, `_submit_request_body`, `handle_response`, `prepare_next_session`), `persistence_worker.py` (`WriteTask`, `_execute_task`), `storage.py` (`_DEDUP_STREAM_SUBDIRS`, `_resolve_dedup_hit`, `save_resource`, `save_request_body`, `save_websocket_frame`, `save_stream_artifact`), `browser_manager.py` (`DOM_SERIALIZER_JS`, `_attach_cdp_session`, `_browser_cdp_session`, `_capture_indexeddb`, `_capture_cache_storage`, `_capture_timing_snapshot`, `_submit_stream_event`), `storage_probes.py`, `timing_probes.py`, `config.py`, `gui.py`, `main.py`, `record_cli.py`, `har_exporter.py`, `replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/session.py`.
- **Empirical runtime verification (Playwright `1.65.2`, isolated in-memory headless Chromium, zero profile/capture mutation):** Confirmed `CDPSession.send()` lacks top-level `sessionId`, `flatten=True` breaks `Target.sendMessageToTarget` and misroutes `Network.enable` to the page, page-level `Target.setAutoAttach(flatten=False)` isolates worker events cleanly with `page.on("worker")` intact, browser-level `Target.setAutoAttach(flatten=False)` is rejected by Chromium, and browser-level `Target.attachToTarget(flatten=False)` succeeds.
- **Test-suite impact check:** Verified `recorder_tests/test_record_cli_contract.py:442` asserts `session_data["schema_version"] == 3` and `replay/matcher.py` compacts rows via `_COMPACT_FIELDS`.

---
*Architecture research for: Browser Recorder v4.0*
*Researched: 2026-12-25*
