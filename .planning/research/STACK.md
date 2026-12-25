# Stack Research — Browser Recorder v4.0

**Domain:** Local desktop-grade Web UI + full-fidelity Chromium/CDP browser session recording (zero new runtime Python dependencies)  
**Researched:** 2026-12-25  
**Confidence:** HIGH (all Playwright 1.65.2, CDP, and Python 3.12.10 APIs verified directly against the installed runtime and repository)

> **Hard Constraint:** Runtime dependencies remain strictly locked at `playwright==1.65.2` + `greenlet==3.5.6` (`requirements.txt` / `requirements.lock`). Zero new runtime Python packages are required or recommended for v4.0. `websockets==15.0.1` is **dev-only** (`requirements-dev.txt`) and must NOT be imported by runtime v4.0 features. Do NOT touch `gcode/`, `gemini_code/`, `GCODE.md`, `gcode.py`, `tests/`, or `pyproject.toml`.

---

## Recommended Stack

### Core Technologies

| Technology | Version | Purpose | Why Recommended |
|------------|---------|---------|-----------------|
| Python stdlib `http.server.ThreadingHTTPServer` + `BaseHTTPRequestHandler` | Python `>=3.10` (local `3.12.10`) | Local Web UI static asset server, REST control API, and live SSE (`/api/events`) backend | Zero new deps; handles concurrent SSE streams + REST calls via `daemon_threads = True`; native `127.0.0.1` ephemeral port binding (`("127.0.0.1", 0)`). |
| Server-Sent Events (`text/event-stream`) over HTTP/1.1 | Browser `EventSource` + stdlib `wfile.write` | Unidirectional live push of request events, KPI counters, capture state, and onboarding banner state | Simpler and more reliable than hand-rolled RFC 6455 WebSockets over stdlib; automatic browser reconnect, `Last-Event-ID` support, works cleanly with `ThreadingHTTPServer`. |
| Vanilla HTML5 / CSS3 (custom properties) / ES6+ JS | Modern Chromium/Edge | Light Hybrid + VS Code Dark Modern UI (left icon rail, KPI strip, virtualized/capped request table, Request Inspector) | Zero bundler/npm/Node build step; matches repo's script-run-only packaging (`README.md`); CSS custom properties make `☀ \| ☾` theme switching instant (`data-theme="light\|dark"`). |
| Chrome/Edge `--app=` launcher via `subprocess.Popen` | System Chrome/Edge or Playwright Chromium fallback | Native-feeling chromeless desktop window for the Local Web UI | Zero GUI toolkit deps (no Electron/pywebview); reuses `find_chrome_executable()` in `config.py` with targeted macOS/Linux/fallback fixes (see below). |
| Playwright for Python `CDPSession` | `1.65.2` (locked) | Page-level CDP events (`extraInfo`, provenance, `Target.setAutoAttach`), worker/SW session multiplexing, and browser interactions | Already the sole runtime dependency; public `send()` / `on()` API covers every v4.0 capture upgrade **except** flattened child-session routing (see critical empirical finding below). |
| Browser Web APIs (`caches`, `indexedDB`, `CSSStyleSheet`, `PerformanceObserver`, `WeakMap`) | Chromium 1255 (Playwright 1.65.2) | Bounded `Cache Storage` body capture, `IndexedDB` binary/mutation hooks, `adoptedStyleSheets`/CSSOM serialization, expanded Web Vitals | Native in-page APIs inside `storage_probes.py`, `timing_probes.py`, and `DOM_SERIALIZER_JS` (`browser_manager.py`); zero external JS libs. |
| Python stdlib `hashlib.sha256` + `threading.RLock` + `os.replace` | Python `>=3.10` | Content-addressed deduplication extended to `request_bodies/`, `websocket/`, and `indexeddb/` | Directly reuses existing `_resolve_dedup_hit()`, `_write_bytes_atomic_chunked()`, and `StorageManager.dedup_hits`/`dedup_bytes_saved` in `storage.py`. |

### Supporting Stdlib / Existing Repo Helpers

| Component / Module | API / Helper | Purpose | When to Use |
|--------------------|--------------|---------|-------------|
| `secrets` (stdlib) | `secrets.token_urlsafe(32)` | Per-launch auth token for Local Web UI REST + SSE endpoints | Mandatory on every server startup to block cross-site/local-process unauthorized access. |
| `hmac` (stdlib) | `hmac.compare_digest()` | Constant-time token validation on `Authorization` / header / query token | Every `/api/*` request and `/api/events` SSE handshake. |
| `webbrowser` (stdlib) | `webbrowser.open(url)` | Fallback launcher if no Chrome, Edge, or Playwright Chromium binary is found | When `--app=` executable discovery returns `""`. |
| `os` / `subprocess` (stdlib) | `os.startfile(path)` (`win32`), `open` (`darwin`), `xdg-open` (`linux`) | Clickable `captures/<date>` open-folder button | After canonical `os.path.realpath` + `os.path.commonpath` check against `cfg.output_dir`. |
| `config.py` | `find_chrome_executable(channel)` & `chrome_user_data_dir(channel)` | Cross-platform browser detection for `--app=` window launch and `main_chrome` attach | Reuse directly; fix `msedge` channel handling on macOS/Linux and add Chrome → Edge → Playwright Chromium fallback helper. |
| `storage.py` | `_DEDUP_STREAM_SUBDIRS`, `_resolve_dedup_hit()`, `_write_bytes_atomic_chunked()` | Safe SHA-256 dedup with symlink & traversal checks and missing-file recovery | Extending dedup to `indexeddb/` (and `cache_storage/` bodies), `request_bodies/`, and `websocket/`. |
| `persistence_worker.py` | `WriteTask(kind="stream_artifact" \| "stream_jsonl" \| "request_body" \| "ws_frame")` | Bounded async disk persistence off the event thread and off `NetworkRecorder.lock` | All new v4.0 capture streams (`cache_storage` bodies, `indexeddb` binaries/mutations, worker events, Web Vitals). |
| `base64` (stdlib) | `base64.b64encode` / `b64decode` | Transporting bounded binary payloads (`ArrayBuffer`, `TypedArray`, `Blob`, Cache bodies) across Playwright `page.evaluate()` JSON boundary | Only when byte size ≤ per-entry cap; avoid returning raw byte arrays as JSON integer lists (8–10× bloat). |
| `json` (stdlib) | `json.dumps` / `json.loads` | JSON envelopes for `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`, REST API responses, SSE `data:` payloads | Standard serialization across backend and CDP worker multiplexer. |

### Development Tools (Existing — No Additions)

| Tool | Purpose | Notes |
|------|---------|-------|
| `pytest` (`>=8.4.2,<10`) + `pytest-timeout==2.4.0` | Isolated recorder test suite | Run via `pytest -c pytest-recorder.ini -q` (existing 558 tests). |
| `websockets==15.0.1` | Dev/test only (`requirements-dev.txt`) | Do **not** import from v4.0 runtime code (`requirements.txt` does not include it). |

---

## Feature-by-Feature Technical Verification

### 1. Local Web UI (`127.0.0.1` HTTP + SSE + `--app=` Window)

**Exact stdlib server pattern:**
- Subclass `http.server.ThreadingHTTPServer` with:
  - Bind address `("127.0.0.1", 0)` (strictly loopback, OS-assigned ephemeral port).
  - `daemon_threads = True` (so lingering SSE client sockets never hang process exit).
  - **`allow_reuse_address = False`** (CRITICAL on Windows: `SO_REUSEADDR` allows a second local process to bind the same port).
  - `protocol_version = "HTTP/1.1"` on the handler class so `Content-Length` / streaming SSE responses behave predictably; send `Connection: keep-alive`, `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-cache`, and `X-Accel-Buffering: no` for `/api/events`.
  - Wrap `wfile.write()` / `wfile.flush()` in `try/except (BrokenPipeError, ConnectionResetError, OSError)` to cleanly remove disconnected SSE subscribers.
  - Because `EventSource` in browsers **cannot send custom `Authorization` headers**, accept the per-launch token either via `X-Recorder-Token` / `Authorization: Bearer <token>` on `fetch()` calls, **or** set an `HttpOnly; SameSite=Strict` session cookie from the initial URL fragment exchange (`POST /api/auth` reading `#token=...`), **or** `?token=<token>` on `/api/events` (preferred: fragment `#token=...` → `POST /api/auth` → `HttpOnly; SameSite=Strict` cookie avoids leaking the token into browser history/referrer/proxy logs).
  - Enforce `Host` header validation (`127.0.0.1:<port>` only, blocking DNS rebinding) and `Origin` header validation (when present, must match `http://127.0.0.1:<port>`).
  - Set `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'` and `X-Content-Type-Options: nosniff`.
  - **Queue separation:** Subscribe the SSE hub to a bounded UI fan-out queue / ring buffer (never block `BrowserManager` or `PersistenceWorker` when a UI tab is slow or backgrounded). Coalesce high-frequency KPI counter updates (e.g., 100–250 ms flush interval).
  - **Data policy:** Request Inspector serves **unredacted** headers, cookies, bodies, and JSON previews from the active recording/capture directory — verify canonical `os.path.realpath` + `commonpath` containment against `capture_dir` before serving any body file.

**Exact browser detection in `config.py` (verified lines 63–109):**
- `find_chrome_executable(channel: str = "chrome") -> str`:
  - Checks `BROWSER_RECORDER_CHROME_EXE` env var first.
  - **Windows (`win32`):** checks `msedge.exe` when `channel == "msedge"` (in `PROGRAMFILES(X86)`, `PROGRAMFILES`, `LOCALAPPDATA`); otherwise checks `chrome.exe` + `winreg` `App Paths\chrome.exe` (`HKLM`, `HKCU`). **Gap:** no `winreg` lookup for `msedge.exe`, and no fallback if `chrome` is missing while `msedge` is installed.
  - **macOS (`darwin`):** checks only `/Applications/Google Chrome.app/...` and `~/Applications/Google Chrome.app/...`. **Gap:** ignores `channel == "msedge"` (missing `/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge`).
  - **Linux:** checks `shutil.which` for `google-chrome`, `google-chrome-stable`, `chromium-browser`, `chromium`. **Gap:** ignores `channel == "msedge"` (missing `microsoft-edge`, `microsoft-edge-stable`).
- **Playwright Chromium fallback (verified empirically):** `p.chromium.executable_path` resolves to `...\ms-playwright\chromium-1255\chrome-win64\chrome.exe` on this machine — works as a fallback when neither system Chrome nor Edge is found (only invoke without starting a browser if reusing a cached path or launching once).
- **Recommended launcher helper (e.g., `find_app_window_executable()`):** try `find_chrome_executable("chrome")` → `find_chrome_executable("msedge")` → Playwright Chromium executable → fallback to `webbrowser.open(url)`.

**Windows `--app=` process launch gotchas:**
- Launch with `[exe, f"--app={url}", f"--window-size=1280,820", f"--user-data-dir={app_profile_dir}", "--no-first-run", "--no-default-browser-check"]`.
- **Why a dedicated `--user-data-dir` matters on Windows:** Without it, if Chrome/Edge is already running, the launched process hands off the URL to the existing browser instance and **immediately exits with code 0**. Using a small dedicated UI profile dir (separate from `user_data/`!) gives independent window sizing, dark title-bar/profile isolation, and reliable exit detection (still pair with `/api/shutdown` + SSE disconnect grace timer so server shuts down cleanly even if user closes the tab/handoffs).
- Pass `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP` on `win32` (no `shell=True`!) so Ctrl+C in the CLI doesn't race badly with the child UI window.
- Never reuse the user's real Chrome profile or the recorder's `user_data/` directory for the Web UI window.
- For the `captures/<date>` open-folder button: use `os.startfile(resolved_path)` on `win32`, `subprocess.Popen(["open", resolved_path])` on `darwin`, `subprocess.Popen(["xdg-open", resolved_path])` on Linux — never `shell=True`.

---

### 2. Worker & Service Worker CDP `Network.enable` / `Runtime.enable`

> **CRITICAL EMPIRICAL FINDING (Playwright 1.65.2 + Chromium 1255):**  
> **Flattened (`flatten: True`) child-session CDP routing does NOT work through Playwright Python's public `CDPSession` API!**

Verified live against Playwright `1.65.2`:
- `CDPSession.send(self, method: str, params: Optional[Dict] = None, *, timeout: ...)` (in `playwright/_impl/cdp_session.py`) has **no `sessionId` parameter**.
- `CDPSession` only emits events for its own target; flattened child events with `sessionId` are dropped (`raw events with sessionId: 0`).
- Calling `page_cdp.send("Target.sendMessageToTarget", {"sessionId": sid, ...})` when `flatten: True` fails with:  
  `Protocol error (Target.sendMessageToTarget): When using flat protocol, messages are routed to the target via the sessionId attribute.`
- Calling `browser_cdp.send("Target.setAutoAttach", {..., "flatten": False})` fails with:  
  `Protocol error (Target.setAutoAttach): Only flatten protocol is supported with browser level auto-attach`

**Verified Working Zero-New-Dep Pattern (100% live-tested on Playwright 1.65.2):**
On the **page-level** `CDPSession` (`self.context.new_cdp_session(page)` in `browser_manager.py:2113`):
1. Replace `"flatten": True` with **`"flatten": False`** in `Target.setAutoAttach` (lines 2142–2149):
   ```python
   cdp.send(
       "Target.setAutoAttach",
       {
           "autoAttach": True,
           "waitForDebuggerOnStart": False,
           "flatten": False,
       },
   )
   ```
2. Listen on `cdp.on("Target.receivedMessageFromTarget", handler)`. Each event carries `{"sessionId": str, "message": str}` where `message` is a JSON-encoded CDP event or JSON-RPC command response (`id`, `result` / `error`, or `method` + `params`).
3. Inside `Target.attachedToTarget` for `ttype in ("worker", "service_worker", "shared_worker")`, send child commands via:
   ```python
   cdp.send(
       "Target.sendMessageToTarget",
       {
           "sessionId": session_id,
           "message": json.dumps({"id": cmd_id, "method": method, "params": params}),
       },
   )
   ```
   Verified methods delivering live events on **both** dedicated `Worker` and `ServiceWorker`:
   - `Network.enable` → delivers `Network.requestWillBeSent`, `Network.responseReceived`, `Network.loadingFinished`, `Network.loadingFailed` (live-verified on `/sw.js` and `/sw-backend` inside Service Worker).
   - `Runtime.enable` → delivers `Runtime.executionContextCreated`, `Runtime.consoleAPICalled`, `Runtime.exceptionThrown` (live-verified on both Worker and Service Worker).
   - `Runtime.runIfWaitingForDebugger` → safe no-op when `waitForDebuggerOnStart=False`, mandatory if `waitForDebuggerOnStart=True`.
   - `Network.getResponseBody` → send with tracked `cmd_id` and match the async JSON-RPC response (`{"id": cmd_id, "result": {"body": ..., "base64Encoded": ...}}`) in `Target.receivedMessageFromTarget`!
4. Maintain a bounded per-session `pending_child_rpc: dict[int, tuple[str, dict]]` with timeout/cleanup on `Target.detachedFromTarget` so detached workers never leak memory.
5. **Known tradeoff (`waitForDebuggerOnStart`):**
   - `False` (recommended default): zero risk of deadlocking a worker if the page closes or session detaches mid-attach, but ultra-fast initial fetches inside a brand-new worker can occasionally race ahead of `Network.enable`.
   - `True`: catches the very first worker fetch, **but** requires guaranteed `Runtime.runIfWaitingForDebugger` delivery in a `try/finally` (otherwise the worker hangs forever).
6. **Deprecation note:** CDP marks `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` as deprecated upstream in favor of flat mode, so guard with `try/except` and fall back cleanly to lifecycle-only tracking (`attach_error` / capability downgrade) if a future Chromium build removes legacy non-flat page auto-attach.
7. **Alternative (NOT recommended for default runtime):** Direct `DevToolsActivePort` WebSocket supports `flatten: true` with `sessionId`, **but** requires `websockets` (currently dev-only) and doesn't work in Playwright-launched `isolated` mode without passing `--remote-debugging-port`. Do NOT add `websockets` to runtime just for this.
8. **Pure-CDP boundary:** Do NOT enable `Runtime.enable` in `pure_cdp_client.py` (`main_chrome_cdp` explicitly forbids `Runtime.*` and is Out of Scope).

---

### 3. CDP `extraInfo` Wire Headers & Response Provenance Fields

Verified live on Playwright 1.65.2 + Chromium 1255. Wire onto existing page `CDPSession` (`browser_manager.py:_attach_cdp_session`) and extend `PendingCDPRecord` (`network_recorder.py:55`), `TransactionState` (`models.py:114`), and `NetworkRecorder.attach_cdp_response()` (`network_recorder.py:1550`).

| CDP Event / Source | Exact Verified Fields | Notes / Gotchas |
|--------------------|-----------------------|-----------------|
| `Network.responseReceived` (`event["response"]`) | `remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `fromPrefetchCache`, `connectionReused`, `connectionId` | Already arrives in `attach_cdp_response(event)` — zero extra CDP commands needed. Store under a compact provenance dict or explicit optional fields on `TransactionState` (default `None` for v1/v2/v3 replay compat). |
| `Network.requestWillBeSentExtraInfo` | `requestId`, `associatedCookies`, `headers`, `connectTiming`, `siteHasCookieInOtherPartition` | Can arrive **before or after** `Network.requestWillBeSent` (or even after `responseReceived`). Buffer in a bounded map (e.g., max 2,048 entries, FIFO evict) keyed by `requestId` and merge on correlation/finalize. Contains wire headers Chromium omits from `requestWillBeSent` (e.g., `Cookie`, `Origin`, `Referer`, `sec-ch-*`). |
| `Network.responseReceivedExtraInfo` | `requestId`, `blockedCookies`, `headers`, `resourceIPAddressSpace`, `statusCode`, `headersText`, `cookiePartitionKey`, `cookiePartitionKeyOpaque`, `exemptedCookies` | Contains raw multi-value headers (notably **`Set-Cookie`**, which Playwright / `responseReceived.headers` often omits or collapses). **Do NOT overwrite** `response_headers` destructively — merge cleanly (preserving full unredacted values per data policy). Also note `headersText` can contain `HTTP/1.x` raw status/header block. Can arrive out of order relative to `responseReceived`; buffer in the same bounded `requestId` map and purge on finalize/page close! |

**Important header-case & replay compatibility note:**
- ExtraInfo `headers` preserve wire casing (`Content-Type`, `Set-Cookie`, etc.) and may join duplicate `Set-Cookie` headers with `\n`. Keep existing `response_headers` lookup case-insensitive (`network_recorder.py:1566`).
- Adding optional fields with `default=None` on `TransactionState` stays compatible with `SCHEMA_VERSION = 3` (or bump carefully only if required by replay validation — check `models.py:validate_schema_version`).

---

### 4. Bounded `Cache Storage` Bodies, `IndexedDB` Binary/Mutations, `adoptedStyleSheets`/CSSOM, & Expanded Web Vitals

All implemented in existing modular probe files (`storage_probes.py`, `timing_probes.py`, and `DOM_SERIALIZER_JS` in `browser_manager.py`). No new runtime deps.

#### A. Bounded `Cache Storage` Body Capture (`storage_probes.py` + `browser_manager.py`)
- Existing `CACHE_STORAGE_SNAPSHOT_JS` already enumerates `caches.keys()` → `cache.keys()` → `cache.match(req)` (lines 410–490).
- **Upgrade pattern:**
  - Check `resp.type === 'opaque' || resp.type === 'opaqueredirect'` (body is unreadable, `status === 0` — record `body_status: "opaque"`, never throw).
  - Read via `await resp.clone().arrayBuffer()` (clone first so nothing consumes the cached body stream if mutated).
  - Enforce **both** per-entry byte cap (e.g., `maxEntryBytes`) **and** total session byte cap (e.g., `max_cache_storage_bytes` on `AppConfig`) **before** Base64 encoding to cross `page.evaluate()`.
  - Encode bounded `Uint8Array` to Base64 in chunked loops (avoid `String.fromCharCode(...largeArr)` — throws `RangeError: Maximum call stack size exceeded` on > ~65 KB buffers in V8!).
  - Decode in Python with `base64.b64decode` and persist via existing `PersistenceWorker` `WriteTask(kind="stream_artifact", subdir="cache_storage", ...)`.

#### B. `IndexedDB` Binary & Mutation Capture (`storage_probes.py`)
- Existing `INDEXEDDB_SNAPSHOT_JS` already dumps object stores up to `maxRecordsPerStore=1000` with `safeVal()` returning metadata summaries for `ArrayBuffer`, `TypedArray`, `File`, and `Blob` (lines 257–300).
- **Binary upgrade:** Add an explicit bounded binary capture budget (`maxBinaryBytesPerRecord`, `maxBinaryBytesTotal` within `max_indexeddb_size = 25 MB`). For `ArrayBuffer` / `ArrayBuffer.isView` emit chunked Base64 (or save as separate artifact under `indexeddb/`). For `Blob`/`File`, read asynchronously via `await v.arrayBuffer()` **only** outside synchronous cursor callbacks (in IndexedDB, `await` inside `cursor.onsuccess` **auto-commits the transaction** and throws `TransactionInactiveError` on `cursor.continue()`!). Collect `Blob`/`File` handles during cursor scan, finish the transaction, then read their bytes in a second pass!
- **Mutation hook upgrade (follow `WEB_STORAGE_HOOK_JS` pattern):** Monkey-patch idempotently (`Object.defineProperty(window, '__recorder_idbHookInstalled', ...)`) on `IDBObjectStore.prototype.put`, `.add`, `.delete`, `.clear` (and optionally `IDBFactory.prototype.deleteDatabase`), forwarding bounded records via `window.expose_binding` (`record_indexeddb_mutation`) using the exact same non-blocking `.catch(() => {})` bridge pattern as `WEB_STORAGE_HOOK_JS`.

#### C. `adoptedStyleSheets` & CSSOM Serialization (`DOM_SERIALIZER_JS` in `browser_manager.py:297`)
- Verified live on Chromium 1255: `document.adoptedStyleSheets` (and `ShadowRoot.adoptedStyleSheets`) exposes `CSSStyleSheet` objects whose rules are readable via `Array.from(sh.cssRules || []).map(r => r.cssText)`.
- **Cross-origin gotcha:** Accessing `sheet.cssRules` on a cross-origin `<link rel="stylesheet">` without CORS throws `SecurityError: Failed to read the 'cssRules' property` — always wrap each sheet in `try/catch` and record `{ error: "cross_origin_security_error", href: sh.href }`.
- **Serialization pattern:** Inside `serializeNode()` (for each `document` and each open/tracked closed `shadowRoot`), serialize `adoptedStyleSheets` into `<style data-recorder-adopted-sheet="true" ...>...</style>` (or a companion JSON block if strict HTML fidelity matters), respecting `disabled` and a per-sheet/total CSS byte budget so `max_dom_snapshot_size` is never blown.
- Also capture dynamically inserted CSSOM rules (e.g., `sheet.insertRule()` on `<style>` elements with empty `textContent`) by checking `node.sheet.cssRules` when `tag === 'style'` and `node.textContent.trim() === ''`.

#### D. Expanded Web Vitals (`timing_probes.py`)
- Live-verified `PerformanceObserver.supportedEntryTypes` on Chromium 1255:
  `['element', 'event', 'first-input', 'interaction-contentful-paint', 'largest-contentful-paint', 'layout-shift', 'long-animation-frame', 'longtask', 'mark', 'measure', 'navigation', 'paint', 'resource', 'soft-navigation', 'visibility-state']`.
- **Upgrade pattern:**
  - In `TIMING_SNAPSHOT_JS` (snapshot on nav/finalize), add `performance.getEntriesByType(...)` for `'paint'` (`first-paint`, `first-contentful-paint`), `'mark'`, `'measure'` (bounded per category).
  - For buffered observer-only entries (`'largest-contentful-paint'`, `'layout-shift'`, `'longtask'`, and optionally `'event'` / INP proxy), install an idempotent init script (`WEB_VITALS_HOOK_JS`) using `new PerformanceObserver(list => ...).observe({ type: t, buffered: true })` (wrapped individually in `try/catch` so unsupported types in older Chromium fail softly).
  - Compute CLS excluding entries with `entry.hadRecentInput === true`.
  - Keep payload strictly bounded (max entry counts, truncate `detail` on `mark`/`measure` to JSON string cap). Note: `largest-contentful-paint` and `layout-shift` entries are **not** reliably returned by `performance.getEntriesByType()` alone — `buffered: true` `PerformanceObserver` is required.

---

### 5. Extended SHA-256 Deduplication (`request_bodies/`, `websocket/`, `indexeddb/`)

Existing infrastructure in `storage.py` already handles symlink safety, path-traversal checks, missing-file recovery, and `dedup_hits` / `dedup_bytes_saved` (`storage.py:404–441`, `1163–1164`).

| Directory | Current Status (`storage.py`) | Required Change | Subtle Invariant |
|-----------|-------------------------------|-----------------|------------------|
| `indexeddb/` (and `cache_storage/` bodies) | Not in `_DEDUP_STREAM_SUBDIRS` (`frozenset({"screenshots", "screencast"})` at line 22) | Add `"indexeddb"` (and `"cache_storage"` when body artifacts are added) to `_DEDUP_STREAM_SUBDIRS`. | Per-subdir isolated dedup map already enforced by `self._dedup_stream_artifacts.setdefault(safe_subdir, {})` — zero cross-subdir collisions. |
| `websocket/` | `save_websocket_frame()` (line 1212) writes unconditionally to `websocket/<ws_id>/<seq>.txt\|.bin` | Add `self._dedup_ws_frames: Dict[str, str]` (or per-subdir map) inside `StorageManager`; call `self._resolve_dedup_hit()` under `self.lock`. | **Already safe in `PersistenceWorker`!** Line 539 sets `frame_snap.payload_file = res.path` directly from `save_websocket_frame()` return value. Check `replay/` loader accepts a `payload_file` pointing to an earlier `<ws_id>/<seq>` file inside `websocket/`. |
| `request_bodies/` | `save_request_body()` (line 528) writes unconditionally to `predict_request_body_path(req_id)` | Add `self._dedup_request_bodies: Dict[str, str]` inside `StorageManager`; call `self._resolve_dedup_hit()` under `self.lock`. | **CRITICAL INVERSION CHECK:** `network_recorder.py:1210` **pre-predicts** `txn.post_data_file = predict_request_body_path(pw_id)` *before* `PersistenceWorker` executes `save_request_body()`. If `save_request_body()` deduplicates and returns an *existing* `res.path != rel_path`, `PersistenceWorker` MUST record `rel_path -> res.path` in a bounded remap dict (mirroring `_req_body_path_status` at `persistence_worker.py:456`) and rewrite `txn.post_data_file = res.path` during `finalize_transaction`! Otherwise `manifest.jsonl` will point to a non-existent file! Also note `pure_cdp_client.py:698` calls `predict_request_body_path` — either leave `pure_cdp_client` un-deduped (via an opt-in parameter / `cfg.enable_dedup`) or handle its remap too (note `main_chrome_cdp` is Out of Scope for v4.0 expansion). |

Also note: `config.py` docstring (lines 110–137) is stale — it still claims `"HAR export and screenshot capture are not implemented."` Update it in v4.0 to reflect shipped v2.0/v3.0/v4.0 capabilities.

---

## Installation

```bash
# Runtime — NO changes needed!
pip install -r requirements.lock

# Dev / test — NO changes needed!
pip install -r requirements-dev.txt
```

Zero packages added to `requirements.txt`, `requirements.lock`, or `requirements-dev.txt`.

---

## Alternatives Considered

| Recommended | Alternative | When to Use Alternative |
|-------------|-------------|-------------------------|
| stdlib `ThreadingHTTPServer` + SSE (`text/event-stream`) | FastAPI / uvicorn / Flask | Only if the project were willing to add multi-package ASGI/HTTP runtime dependencies (violates v4.0 zero-new-dep constraint). |
| SSE (`EventSource`) for live updates | Hand-rolled stdlib WebSocket server (RFC 6455) | Only if high-rate bidirectional binary streaming were needed; UI commands are low-rate REST `POST`s, so SSE + `fetch()` is strictly simpler and less bug-prone. |
| Chrome/Edge `--app=` window (with Playwright Chromium fallback) | Electron / pywebview / Tauri / PyQt | Only if packaging a standalone installer with native OS trays/menus and accepting a 100+ MB runtime or new pip/C++ dependency. |
| Vanilla HTML/CSS/ES6+ static assets | React / Vue / Vite / Tailwind build pipeline | Only if the repo adds Node.js tooling and a compiled frontend build step (violates script-run-only packaging). |
| Page-level `CDPSession` with `Target.setAutoAttach(flatten=False)` + `Target.sendMessageToTarget` | Direct raw CDP WebSocket (`websockets.sync.client`) with `flatten=True` | Only if `websockets` is promoted to a runtime dependency **and** `isolated` mode launches with `--remote-debugging-port` (or if a future Chromium removes non-flat page auto-attach). |
| `PerformanceObserver({ buffered: true })` for LCP/CLS/longtask | CDP `Performance.getMetrics` polling | Use `Performance.getMetrics` only for engine-level heap/layout counters; it does not provide LCP/CLS/longtask attribution entries. |

---

## What NOT to Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| `fastapi`, `flask`, `uvicorn`, `aiohttp`, `starlette`, `websockets` (runtime), `pywebview`, `PyQt`, `nicegui`, `gradio` | Violates zero-new-runtime-dependency constraint; bloats install and breaks `requirements.lock` minimal footprint. | Python stdlib `http.server.ThreadingHTTPServer` + SSE + Chrome/Edge `--app=` window. |
| `Target.setAutoAttach(..., flatten=True)` via Playwright Python `CDPSession` for worker command routing | Empirically broken in Playwright `1.65.2`: `CDPSession.send()` lacks `sessionId`, drops flattened child events, and `Target.sendMessageToTarget` throws a protocol error when `flatten=True`. | Page-level `CDPSession` with `flatten=False` + `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`. |
| `browser_cdp.send("Target.setAutoAttach", {"flatten": False})` | Empirically fails on Chromium 1255: `Only flatten protocol is supported with browser level auto-attach`. | Attach via page-level `context.new_cdp_session(page)` with `flatten=False`. |
| `allow_reuse_address = True` on Windows `ThreadingHTTPServer` | On Windows `SO_REUSEADDR` allows another local process to bind the same port. | `allow_reuse_address = False` with ephemeral port `("127.0.0.1", 0)`. |
| `shell=True` in `subprocess.Popen` for browser launch or open-folder | Command injection risk on Windows/POSIX paths with spaces or special characters. | Argument list `Popen([exe, ...])` / `os.startfile()` (`win32`) after path containment check. |
| Serving `request_bodies/` dedup without remapping `txn.post_data_file` | `network_recorder.py:1210` pre-predicts `post_data_file`; dedup returns a different path, leaving dangling pointers in `manifest.jsonl`. | Remap `predicted_path -> actual_path` in `PersistenceWorker` before `finalize_transaction()`. |
| `await blob.arrayBuffer()` inside an IndexedDB `cursor.onsuccess` callback | Triggers `TransactionInactiveError` by auto-committing the IDB transaction across microtasks. | Collect metadata + `Blob`/`File` refs during cursor scan; read bytes in a second pass after transaction finishes. |
| `String.fromCharCode(...new Uint8Array(buf))` for Base64 encoding | Throws `RangeError: Maximum call stack size exceeded` on buffers larger than ~65 KB in V8. | Chunked loop (e.g., 8 KB–32 KB chunks) before `btoa()`. |
| `Runtime.enable` in `pure_cdp_client.py` | Violates `main_chrome_cdp` contract and triggers anti-bot `console`/`Performance` checks; Out of Scope for v4.0. | Keep v4.0 worker/SW `Runtime.enable` strictly in default `BrowserManager` (`isolated` / `main_chrome`). |
| Redacting headers/cookies/tokens in the Web UI Inspector | Violates project Data Policy (full unredacted capture and inspection). | Render full unredacted values with safe DOM escaping (`textContent`, never raw `innerHTML` for captured strings). |
| Adding `node_modules` / Vite / npm scripts or touching `pyproject.toml` | Breaks repo boundary (`pyproject.toml` owns `gcode` only) and script-run-only architecture. | Static `.html`/`.css`/`.js` directory served directly by stdlib HTTP server. |

---

## Stack Patterns by Variant

**If launching the Local Web UI on Windows (`win32`) with Chrome installed:**
- Use `find_chrome_executable("chrome")` + `--app=http://127.0.0.1:<port>/#token=<tok>` + dedicated `--user-data-dir=<temp_ui_profile>` + `CREATE_NEW_PROCESS_GROUP`.
- Because Chrome can hand off if reusing a profile, govern server shutdown via explicit `/api/shutdown` + SSE disconnect grace timer (not child PID exit alone).

**If neither Chrome nor Edge is found (headless server / minimal Linux / macOS):**
- Fall back to Playwright's `chromium.executable_path` (when already installed), then `webbrowser.open(url)`, and print the authenticated localhost URL cleanly to stdout/stderr.

**If attaching to workers in `BrowserManager`:**
- Use page-level `CDPSession` with `Target.setAutoAttach(flatten=False)` + `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`.
- Gracefully degrade to lifecycle-only worker records if a future Chromium build rejects `flatten=False` on page auto-attach.

**If running `main_chrome_cdp` (`pure_cdp_client.py`):**
- Do not enable `Runtime.enable` or inject JS probes; keep v4.0 enhancements in `BrowserManager` (`isolated` and `main_chrome`).

---

## Version Compatibility

| Component A | Compatible With | Notes |
|-------------|-----------------|-------|
| Python `3.10–3.13` (verified `3.12.10`) | `ThreadingHTTPServer`, `secrets`, `hmac`, `hashlib`, `os.startfile` (`win32`) | Zero version-specific 3.13+ features used. |
| Playwright `1.65.2` | Chromium `1255` (bundled) | `CDPSession.send()` lacks `sessionId`; must use `flatten=False` on page `CDPSession` for worker `Network.enable`/`Runtime.enable`. |
| `requirements.txt` (`playwright>=1.60.0,<1.66`) | `requirements.lock` (`playwright==1.65.2`, `greenlet==3.5.6`) | Unchanged in v4.0. |
| `SCHEMA_VERSION = 3` (`models.py`) | v1 / v2 / v3 captures in `replay/` | Optional provenance/`extraInfo` fields (`default=None`) keep old captures loadable; verify `validate_schema_version()` if adding new top-level manifest files. |
| `config.py` `find_chrome_executable()` | Windows / macOS / Linux | Needs `channel == "msedge"` handling added for macOS & Linux + optional Windows `winreg` Edge lookup. |
| Tkinter `gui.py` | Coexists alongside new Web UI | Keep Tkinter fallback intact or selectable (`--gui web\|tk`) until Web UI parity is verified by tests & CI. |

---

## Sources

- **Local repository inspection (HIGH confidence):**
  - `requirements.txt`, `requirements.lock`, `requirements-dev.txt` — confirmed locked runtime (`playwright==1.65.2`, `greenlet==3.5.6`) vs dev-only `websockets==15.0.1`.
  - `config.py` (lines 63–183) — verified `find_chrome_executable()`, `chrome_user_data_dir()`, and stale `AppConfig` docstring (lines 118–120).
  - `browser_manager.py` (lines 297–435, 2106–2165, 2395–2495, 3307–3353) — verified `DOM_SERIALIZER_JS`, `_attach_cdp_session()`, `Target.setAutoAttach`, `_capture_indexeddb()`, `_capture_cache_storage()`.
  - `storage.py` (lines 22, 400–575, 825–945, 1212–1260) — verified `_DEDUP_STREAM_SUBDIRS`, `_resolve_dedup_hit()`, `save_resource()`, `save_request_body()`, `save_stream_artifact()`, `save_websocket_frame()`.
  - `network_recorder.py` (lines 55–85, 1200–1245, 1550–1605) — verified `PendingCDPRecord`, `predict_request_body_path()`, `attach_cdp_response()`.
  - `persistence_worker.py` (lines 455–550) — verified pre-predicted `post_data_file` status tracking vs `ws_frame` dynamic `res.path`.
  - `storage_probes.py`, `timing_probes.py`, `models.py`, `pure_cdp_client.py`.
- **Empirical runtime verification against Playwright `1.65.2` + Chromium `1255` + Python `3.12.10` (HIGH confidence):**
  - Inspected `playwright/_impl/cdp_session.py` and `CDPSession.send` signature.
  - Verified live: `Target.setAutoAttach(flatten=True)` fails with `Target.sendMessageToTarget`; `browser_cdp` `flatten=False` fails with `Only flatten protocol is supported`; `page_cdp` `flatten=False` + `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` successfully captures Worker and Service Worker `Network.*` + `Runtime.*` events.
  - Verified live: `Network.responseReceived` provenance keys, `Network.requestWillBeSentExtraInfo`, `Network.responseReceivedExtraInfo` (incl. `Set-Cookie` and `headersText`), `PerformanceObserver.supportedEntryTypes`, `document.adoptedStyleSheets`, and `p.chromium.executable_path`.

---
*Stack research for: Browser Recorder v4.0 (Modern Web UI & Full-Fidelity Capture)*
*Researched: 2026-12-25*
