# Pitfalls Research: Browser Recorder v4.0

**Domain:** Local Web UI (stdlib HTTP/SSE), Flattened CDP Worker/Service Worker Capture, `extraInfo`/Provenance, Cache Storage/IndexedDB/CSSOM/Web Vitals, and Extended Deduplication (Windows Python 3.12 + Playwright 1.65.2)
**Researched:** 2026-12-25
**Confidence:** HIGH (grounded directly in installed Playwright `1.65.2` `coreBundle.js`, repository source files, existing test suites, and CDP specification)

---

## Critical Pitfalls

### Pitfall 1: Playwright `1.65.2` `CDPSession` Silently Drops Flattened Worker/Service Worker Events

**What goes wrong:**
Enabling `Network.enable` / `Runtime.enable` on a worker or Service Worker via `page` `CDPSession` + `Target.setAutoAttach({"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})` **cannot receive worker CDP events or send commands to worker `sessionId`s** in Playwright Python `1.65.2`.

**Why it happens (verified in installed Playwright `1.65.2`):**
1. Python's `CDPSession.send` signature is strictly:
   `(self, method: str, params: Optional[Dict] = None, *, timeout: ... = None) -> Dict`
   — there is **no `session_id` parameter** (passing `session_id=...` raises `TypeError`).
2. In Playwright's driver (`driver/package/lib/coreBundle.js`), `CDPSessionDispatcher.send` forwards only `{ method, params }` without `sessionId`, and `CDPSessionDispatcher` event emission strips `sessionId`, forwarding only `{ method, params }`.
3. `CRSession.send` hardcodes `this._connection._rawSend(this._sessionId, method, params)` — scoped strictly to the page's own `_sessionId`.
4. `CRConnection._onMessage` dispatches strictly via `this._sessions.get(message.sessionId || "")`. Because Playwright's user-facing `CDPSession` exposes no `createChildSession(sessionId)` API, any worker event arriving with the child `worker_session_id` is **silently dropped** on the user's `CDPSession`.
5. `browser_manager.py:2143` currently calls `Target.setAutoAttach` with `flatten: True` on the page `CDPSession`, which only surfaces `Target.attachedToTarget` / `Target.detachedFromTarget` lifecycle metadata on the parent session — it does **not** let you send `Network.enable` to the worker!

**How to avoid:**
- **Do NOT** assume online snippets showing `client.send("Network.enable", {}, session_id=session_id)` work in Playwright Python — they do not.
- Choose one of two honest designs before writing code:
  1. **Preferred for real worker/SW `Network` + `Runtime` capture:** Route worker/SW attachment through a direct browser-level CDP WebSocket client (mirroring `pure_cdp_client.py`, which already handles top-level `sessionId` multiplexing!). **Dependency constraint:** `test_phase5_repo_gates.py:72` locks `requirements.lock` to `playwright==1.65.2` and `greenlet==3.5.6`, and `websockets==15.0.1` is dev-only in `requirements-dev.txt`. Either build a tiny stdlib RFC-6455 WebSocket client for loopback CDP (zero new deps) OR explicitly update the repo gate decision to move `websockets` to runtime.
  2. **Playwright-only fallback:** Honestly scope worker network/console capture to Playwright's `page.on("worker")` / `context.service_workers` (`Worker.evaluate` / `worker.on("console")` if available) and keep `capabilities["workers"]` truthfully labeled (e.g., `"lifecycle_only"` vs `"cdp_network_runtime"`) instead of claiming CDP worker network capture works.
- Note on `main_chrome_cdp`: **Never** send `Runtime.enable` or `Log.enable` in `main_chrome_cdp` mode (enforced by `test_pure_cdp_mode.py:27`). Gate any worker `Runtime.enable` strictly behind `browser_mode != "main_chrome_cdp"`.

**Warning signs:**
- `Target.attachedToTarget` logs worker URLs, yet zero worker `Network.requestWillBeSent` events ever arrive.
- `TypeError: CDPSession.send() got an unexpected keyword argument 'session_id'`.
- Attempting `Target.sendMessageToTarget` with `flatten: True` throws a CDP protocol error (`"Message routing requires a non-flattened session"`).

**Phase to address:**
Worker & Service Worker CDP Capture phase (spike/verify transport before planning implementation).

---

### Pitfall 2: `Target.setAutoAttach` Recursion, `waitForDebuggerOnStart` Deadlocks, and Duplicate SW Events

**What goes wrong:**
1. Setting `waitForDebuggerOnStart: True` without immediately sending `Runtime.runIfWaitingForDebugger` on the **exact child `sessionId`** (including error paths!) permanently freezes Service Workers, Dedicated Workers, and page navigations waiting for them.
2. Sending `Target.setAutoAttach` on *every* page `CDPSession` (which `browser_manager.py:2143` does per tab) causes **duplicate** `Target.attachedToTarget` events for browser-level Service Workers and Shared Workers across tabs.
3. Re-calling `Target.setAutoAttach` recursively on attached sub-targets without deduplicating by `targetId` / `sessionId` creates attachment loops or event storms (every worker event emitted N times, once per attached tab).
4. In `isolated` vs `main_chrome`, Service Workers that were **already running** before attach will not fire `Target.attachedToTarget` on `setAutoAttach` alone unless discovered via `Target.getTargets()` (or `autoAttach` on a browser-level session).

**Why it happens:**
Service Workers and Shared Workers are profile/context-scoped in Chromium, not page-scoped. Meanwhile, `main_chrome` attaches to a user's live browser where pre-existing Service Workers (e.g., extensions, pinned tabs, Gmail) are already running.

**How to avoid:**
- Prefer `waitForDebuggerOnStart: False` unless early bootstrap request interception is explicitly required; if `True` is ever used, wrap the child-session setup in `try ... finally` that **always** calls `Runtime.runIfWaitingForDebugger` on that `sessionId` even if `Network.enable` fails, and enforces a short timeout so a dropped handler can never wedge a worker.
- Deduplicate worker attachments by `targetId` (not just `sessionId`, which rotates on re-attach) in a recorder-level registry shared across pages.
- Skip `chrome-extension://` Service Workers when not desired (or tag `target_origin`/`is_extension` cleanly without flooding `workers.jsonl` in `main_chrome`).
- Always track `session_id` ownership so `Target.detachedFromTarget` cleans up both `_attached_worker_sessions` and any pending worker `PendingCDPRecord`s (preventing unbounded memory leaks).
- Never mutate `pure_cdp_client.py` to emit `Runtime.enable` on workers.

**Warning signs:**
- Sites using Service Workers hang indefinitely on reload or offline fetch.
- `workers.jsonl` contains duplicate `attached` entries for the same `targetId` across `page-001` and `page-002`.
- Memory grows linearly during long sessions with short-lived dedicated workers.

**Phase to address:**
Worker & Service Worker CDP Capture phase.

---

### Pitfall 3: `extraInfo` Correlation Races and Redirect Chains Sharing `requestId`

**What goes wrong:**
Attaching CDP `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` naively by `self.pending_cdp.get(request_id)` corrupts headers/cookies on redirects and silently drops wire headers whenever `ExtraInfo` arrives before `requestWillBeSent` or after `loadingFinished` / `responseReceived`.

**Why it happens:**
- **No ordering guarantee in CDP:** `requestWillBeSentExtraInfo` can arrive **before or after** `requestWillBeSent`; `responseReceivedExtraInfo` can arrive **before or after** `responseReceived` (and even after `loadingFinished` or `request_failed` for cached/fast localhost responses!).
- **Redirect `requestId` reuse:** On 301/302/303/307/308 redirects, Chromium reuses the **exact same `requestId`** for every hop! Look at `network_recorder.py:1079`:
  ```python
  self.pending_cdp[request_id] = record
  ```
  `network_recorder.py` currently **overwrites** `self.pending_cdp[request_id]` on a redirect hop without tracking hops! If `responseReceivedExtraInfo` for hop 1 arrives *after* `requestWillBeSent(redirectResponse=...)` for hop 2, a flat `pending_cdp[request_id]` map attaches hop 1's `Set-Cookie` / `Location` wire headers to hop 2!
- **Missing `ExtraInfo` on non-network legs:** Internal redirects, `data:` URLs, certain memory/disk-cache hits, and aborted requests never emit `*ExtraInfo`. On redirects, `requestWillBeSent.redirectHasExtraInfo` indicates whether the redirected leg had extra info.

**How to avoid:**
- Model per-`requestId` CDP state as a **bounded list/queue of hops** (or key by `(request_id, hop_index)`), advancing `hop_index` whenever `requestWillBeSent` includes `redirectResponse`.
- Buffer orphaned `*ExtraInfo` payloads in a small bounded dict keyed by `(request_id, hop_index)` (with TTL / size cap and explicit cleanup on `seal_and_flush()` and `prepare_next_session()`!) so early-arriving `ExtraInfo` merges cleanly when `requestWillBeSent` / `responseReceived` arrives.
- Never block `finalize_transaction()` indefinitely waiting for `*ExtraInfo` — use `redirectHasExtraInfo`, `fromDiskCache`, and `fromServiceWorker` flags, and finalize cleanly when `loadingFinished` / Playwright finish arrives (optionally merging late `ExtraInfo` only if still unfinalized within the drain window).
- Preserve `requestWillBeSentExtraInfo` wire headers (e.g., `Cookie`, `Authorization`, `Referer`, `sec-ch-*`) and `responseReceivedExtraInfo` (`Set-Cookie` multi-header lists, exact casing) **unredacted**, noting that multi-value `Set-Cookie` headers are newline-joined (`"\n"`) in CDP `ExtraInfo` and must not be silently collapsed by a single-value dict update if exact provenance is desired.
- Populate provenance fields (`remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `fromPrefetchCache`, `connectionReused`, `connectionId`) from `responseReceived.response` with safe defaults (`None` / `False`) so older `v1`/`v2`/`v3` captures remain valid.

**Warning signs:**
- Final `200 OK` redirect targets suddenly carry a `302` leg's `Location` or `Set-Cookie` header.
- `Cookie` / `Set-Cookie` wire headers disappear intermittently on fast `127.0.0.1` mock server tests (classic arrival-order race).
- `pending_extra_info` grows without bound after aborted requests if not evicted on `loadingFailed` / `prepare_next_session()`.

**Phase to address:**
CDP Provenance & `extraInfo` Wire Headers phase.

---

### Pitfall 4: Local Web UI Security Traps (DNS Rebinding, CSRF, XSS in Unredacted Inspector, Path Traversal)

**What goes wrong:**
Because Browser Recorder **intentionally stores full unredacted passwords, cookies, Bearer tokens, raw HTML, and JSON bodies**, a local HTTP/SSE server bound to `127.0.0.1:<port>` becomes a **high-value local privilege-escalation & credential-exfiltration target** if any of the following are missed:
1. **DNS Rebinding:** Binding only to `127.0.0.1` does NOT stop a malicious website from resolving `evil.example` to `127.0.0.1` and reading `/api/session`, `/api/transactions`, or `/api/body/<id>` because the browser sends `Host: evil.example:<port>`!
2. **CSRF / Cross-Origin Control:** Without a per-launch unguessable token + `Origin`/`Sec-Fetch-Site` check, any open browser tab can `POST` to `/api/start`, `/api/stop`, `/api/settings` (changing `output_dir`!), or `/api/export-har`.
3. **Stored XSS in the Request Inspector:** Rendering unredacted captured HTML, SVG, JSON, URLs, header names/values, console args, or filenames via `innerHTML` executes attacker JavaScript **inside the privileged Local Web UI origin**, which holds the session token and can call `/api/open-folder` or `/api/export-har`!
4. **Path Traversal on `/api/body`, `/api/open-folder`, and `/api/export-har`:** Passing an arbitrary filesystem path from query string or JSON body lets a caller open Explorer on arbitrary folders, overwrite arbitrary files on disk (`.har` write), or read arbitrary local files (like Chrome's `Login Data`!).

**Why it happens:**
Stdlib `http.server.ThreadingHTTPServer` provides zero Host validation, zero CSRF protection, zero CSP headers, and easy footguns around `SimpleHTTPRequestHandler` (which serves arbitrary directory listings and follows symlinks!).

**How to avoid:**
- **Never** inherit from `SimpleHTTPRequestHandler`; write an explicit route table serving embedded/whitelisted static UI assets only.
- Bind strictly to `("127.0.0.1", 0)` (ephemeral port, avoiding conflicts and firewall prompts) and log **only** the `http://127.0.0.1:<port>/` origin cleanly.
- Generate a per-launch `secrets.token_urlsafe(32)` auth token:
  - Pass via URL fragment `#token=...` (NOT query string, so it never leaks into `Referer` headers or access logs) or exchange once into an `HttpOnly; SameSite=Strict; Path=/` cookie with a `303` redirect to `/`.
  - Require the token (via cookie or `X-BR-Token` header / `EventSource` cookie auth) on **every** `/api/*` and `/events` endpoint using `hmac.compare_digest`.
- Strictly validate `Host` header against exact `127.0.0.1:<port>` (or `localhost:<port>` if allowed) — return `421` / `403` on any mismatch (blocks DNS rebinding completely).
- On all state-changing `POST`/`PUT`/`DELETE` requests, require exact `Origin` match (`http://127.0.0.1:<port>`), reject `Sec-Fetch-Site: cross-site`, and require `Content-Type: application/json` (blocks simple HTML form CSRF).
- Set strict response security headers on every response:
  - `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`
  - `X-Content-Type-Options: nosniff`
  - `Cache-Control: no-store`
  - `Referrer-Policy: no-referrer`
- **Inspector XSS defense:** Render all captured URLs, headers, JSON, and text bodies using `textContent` / DOM creation (never `innerHTML`). If an HTML preview mode is offered, render ONLY inside `<iframe sandbox="">` (no `allow-scripts`, no `allow-same-origin`!) via `srcdoc` or a sandboxed blob URL.
- **Path containment:**
  - `/api/open-folder`: accept **no arbitrary path** from the client — open only the server-tracked `self._last_capture_dir` / `storage.capture_dir` (or verify canonical `os.path.realpath` is strictly inside configured `output_dir` and reject symlinks/UNC paths, calling `os.startfile()` or `explorer.exe` with argv list, never `shell=True`).
  - `/api/body` & `/api/artifact`: reuse `RecordingLoader.resolve_path()` / strict capture-root containment (`os.path.commonpath` on `realpath`, reject `\x00`, `..`, backslashes, symlinks, drive letters).
  - `/api/export-har`: sanitize destination filename with `sanitize_filename_component`, restrict output dir to validated local directories (or open a native save dialog server-side if desktop mode), never accept raw shell commands.
  - Note: Set `allow_reuse_address = False` on Windows (`SO_REUSEADDR` on Windows allows another local process to bind the same port!).

**Warning signs:**
- `/api/session` returns JSON when requested with `curl -H "Host: evil.example" http://127.0.0.1:<port>/api/session`.
- Any `innerHTML`, `outerHTML`, or `document.write` in the Web UI JS referencing request/response/header/console data.
- `GET /api/body?path=../../windows/win.ini` or `POST /api/open-folder {"path": "C:\\Windows"}` succeeds.
- `EventSource` fails with 401 because the auth token wasn't placed in a `SameSite=Strict; HttpOnly` cookie (since browser `EventSource` cannot send custom `Authorization` headers!).

**Phase to address:**
Local Web UI Backend & Security phase (must ship with the HTTP server from day one, never "hardened later").

---

### Pitfall 5: Dangling `post_data_file` Pointers When Extending Dedup to `request_bodies/`

**What goes wrong:**
Enabling SHA-256 deduplication inside `StorageManager.save_request_body()` without changing `PersistenceWorker` **silently breaks `manifest.jsonl` integrity and crashes replay** with `MissingBinaryBody`.

**Why it happens (verified in `storage.py:403` and `persistence_worker.py:465-480`):**
1. Unlike `save_resource()` (where `PersistenceWorker._execute_task("stage_resource")` stores the **actual** returned `res.path` into `self._staged_resources[seq]` and writes it onto `txn.resource.file_path` during `finalize_transaction`), `request_bodies/` works backwards:
   - `NetworkRecorder` calls `storage.predict_request_body_path(req_id)` **before** the write runs and assigns that predicted path (e.g., `request_bodies/pw-2_request.bin`) directly to `txn.post_data_file`.
   - `PersistenceWorker._execute_task("request_body")` calls `self.storage.save_request_body(pw_id, raw_post_bytes)` and **discards `res.path`**, only tracking failures in `self._req_body_path_status`.
2. If `save_request_body()` deduplicates `pw-2` to `request_bodies/pw-1_request.bin` and skips writing `pw-2_request.bin`, `manifest.jsonl` still records `post_data_file: "request_bodies/pw-2_request.bin"`, which **does not exist on disk**.
3. `replay/loader.py:456` and `replay/matcher.py:445` then fail to load the request body!

**Also watch out for the other two backlog dedup targets (`websocket/` and `indexeddb/`):**
- **`websocket/`:** `ws_frame` (`persistence_worker.py:512`) DOES assign `frame_snap.payload_file = res.path` after saving, so it doesn't have the prediction bug — **however**:
  - `save_websocket_frame()` emits `.txt` for text frames and `.bin` for binary frames. If identical raw bytes appear first as text (`.txt`) and later as binary (`.bin`), dedup preserves `payload_type` in `websocket.jsonl` while reusing the `.txt` path (mirroring `resources/` `.js`/`.css` behavior) — document and verify this explicitly.
  - Decide scope clearly: global within `websocket/` (e.g., `websocket/ws-1/000001.txt` referenced from `ws-2`'s manifest row) vs per-socket `websocket/<safe_ws_id>/`. Global saves more bytes (e.g. heartbeats/pings across reconnects) and works with `RecordingLoader.resolve_path()`, while per-socket avoids surprising operators who delete one socket subfolder.
  - Guard `0-byte` WebSocket frames (`dedup_bytes_saved += 0`, NOT double-counted) and ensure `max_ws_frame_size` check stays **before** hashing.
- **`indexeddb/`:** `stream_artifact` (`persistence_worker.py:567`) already sets `record[path_field] = res.path` — adding `"indexeddb"` to `_DEDUP_STREAM_SUBDIRS` in `storage.py:23` is structurally safe, **provided** you keep `_dedup_stream_artifacts["indexeddb"]` strictly isolated from `screenshots/`, `screencast/`, `resources/`, `request_bodies/`, and `websocket/`.
- **Cross-subdir collisions:** Never share one dedup dict across `resources/`, `request_bodies/`, `websocket/`, `indexeddb/`, `screenshots/`, `screencast/` — keep separate maps per subdir so `resources/` cleanup or missing-file recovery never points a `manifest.jsonl` row into `indexeddb/` or vice versa.
- **Symlink / traversal / missing-file recovery:** Always route every new dedup map through existing `self._resolve_dedup_hit()` (`storage.py:407`), which checks `islink`, `realpath` + `commonpath`, and `isfile`.
- **Existing test breaks:** `recorder_tests/test_deduplication.py` **explicitly asserts**:
  - Lines 241–252: `idb1.path != idb2.path`, `req1.path != req2.path`, `ws1.path != ws2.path`!
  - Lines 360–366 (`test_enable_dedup_is_config_only_no_cli_or_gui_surface`): asserts `"enable_dedup" not in gui_src`! If v4.0 exposes `enable_dedup` in the Web UI Settings (not `gui.py`), `gui.py` stays clean, or update the test intentionally when shipping the new policy.

**How to avoid:**
- In `PersistenceWorker`, add a causal `self._req_body_path_map: Dict[str, str]` (predicted `rel_path` -> actual `res.path`) populated when `save_request_body()` succeeds, and rewrite `txn.post_data_file = self._req_body_path_map.pop(txn.post_data_file, txn.post_data_file)` inside `_execute_task("finalize_transaction")` — **plus** handle the edge case where two concurrent transactions predict the same path or `request_body` runs out of order (FIFO queue guarantees `request_body` precedes `finalize_transaction` for the same txn; verify this invariant and test it with `ReplaySession` + `RecordingLoader`!).
- Clear `_req_body_path_map` in `drain_and_stop()` alongside `_req_body_path_status` and `_staged_resources`.
- Note: `hashlib.sha256(body)` must stay bounded by `max_request_body_size` / `max_ws_frame_size` / `max_indexeddb_size` before hashing.

**Warning signs:**
- `test_replay_loader` or `ReplaySession` raises `MissingBinaryBody: request_bodies/pw-002_request.bin` after enabling dedup.
- `dedup_hits` increments on `save_request_body()` while `manifest.jsonl` still lists unique `post_data_file` paths.
- `test_deduplication.py::test_stream_artifact_dedup_scoped_and_manifest_schema_preserved` fails.

**Phase to address:**
Extended Deduplication phase.

---

### Pitfall 6: `Cache Storage` Opaque Responses, Massive `IndexedDB` Blobs, Live IDB Transaction Locking, and `adoptedStyleSheets` `SecurityError`

**What goes wrong:**
1. **Cache Storage opaque responses:** Cross-origin `no-cors` responses cached in `Cache Storage` have `resp.type === "opaque"`, `resp.status === 0`, empty unreadable headers, and an **empty/unusable body**. Calling `resp.arrayBuffer()` / `resp.blob()` yields 0 bytes or throws — recording them as empty `"SAVED"` bodies lies about capture fidelity.
2. **Cache Storage body cloning & size blowups:** Reading cached response bodies (e.g., 50 MB WASM, video segments, SPA precache bundles) inside `page.evaluate()` **allocates the entire body twice in renderer RAM** (`arrayBuffer()` + base64 string across CDP JSON IPC!), stalling the tab and tripping `PersistenceWorker`'s `max_persist_queue_bytes` (256 MB) or dropping tasks.
3. **IndexedDB binary/mutation hooks breaking live app transactions:**
   - Wrapping `IDBObjectStore.prototype.put/add/delete/clear` synchronously inside the page can accidentally consume an active `IDBTransaction` microtask turn (auto-committing the transaction and throwing `TransactionInactiveError` in the app!) if any `await` or async read happens inside the hook.
   - Calling `FileReader` / `blob.arrayBuffer()` on a live `Blob`/`File` inside an `indexedDB` `openCursor()` loop **closes the transaction** before `cursor.continue()` runs, silently truncating the rest of the object store!
   - Snapshotting a live DB that is running an `onupgradeneeded` / `versionchange` migration blocks the app's upgrade (`onblocked`) if our readonly snapshot keeps `db` open or runs before `db.close()` executes on error.
4. **Massive `IndexedDB` binary blobs:** Encoding raw binary `ArrayBuffer` / `TypedArray` / `Blob` payloads as base64 inline JSON blows `max_indexeddb_size` (25 MB) on a single image/model entry and stalls `json.dumps()` on the Playwright thread.
5. **`adoptedStyleSheets` & CSSOM `SecurityError`:** Calling `sheet.cssRules` on a cross-origin `<link>` stylesheet without CORS (or browser-extension injected stylesheets, or `file://` pages) throws `DOMException: SecurityError`. Without per-sheet `try/catch`, the **entire `DOM_SERIALIZER_JS` call aborts** and produces an empty DOM snapshot! Also, `adoptedStyleSheets` exist on **both** `document` and every `ShadowRoot` (open and newly closed via `SHADOW_TRACKER_JS`).
6. **Web Vitals `PerformanceObserver` pitfalls:**
   - `performance.getEntriesByType('largest-contentful-paint')` and `'layout-shift'` return **empty arrays** in Chromium unless collected via `PerformanceObserver` with `{ type: ..., buffered: true }`!
   - `layout-shift` entries have `hadRecentInput: true` (must be recorded faithfully or flagged so CLS calculation doesn't double-count user-input shifts).
   - `longtask` (`entryType === 'longtask'`) does NOT support `buffered: true` in all Chromium versions (throws or silently omits historical entries — must wrap `observe()` in `try/catch` and start observing via `add_init_script`).
   - `pagehide` / `visibilitychange` is when Chromium finalizes LCP and CLS; capturing only on `load` misses late LCPs and post-load CLS.

**How to avoid:**
- **Cache Storage bodies:**
  - Check `resp.type === "opaque" || resp.type === "opaqueredirect"`: record `body_status = "UNAVAILABLE"` / `opaque: true` and skip reading body bytes.
  - Check `content-length` header and enforce **per-entry** and **per-session** byte caps (e.g., `max_cache_storage_body_size` / `max_cache_storage_bytes`) *before* `resp.clone().arrayBuffer()`. Always use `resp.clone()` and read via a bounded stream reader (`resp.body.getReader()`) so a 200 MB cached video aborts after cap bytes without crashing renderer RAM.
  - Write bodies via `PersistenceWorker` `"stream_artifact"` (subdir `cache_storage/`), never inline base64 inside `cache_storage.jsonl`.
- **IndexedDB binary & mutations:**
  - In `INDEXEDDB_SNAPSHOT_JS`, **collect raw references synchronously during the cursor**, finish the transaction/cursor cleanly, and **only after** `cursor` completes read bounded `Blob.arrayBuffer()` bytes (strictly capped per-blob and per-session total bytes).
  - Write binary attachments as separate capped `indexeddb/` artifacts (or hash/dedup them) rather than inline base64 in the JSON snapshot.
  - In live mutation hooks (`IDBObjectStore.prototype.add/put/delete/clear`), **never `await`** before calling `orig.apply(this, args)`. Capture a lightweight synchronous summary (store name, operation, bounded key/value preview, byte length for binaries) and emit via fire-and-forget `Promise.resolve().then(...)` / `window.record_indexeddb_mutation(...)` so the app's `IDBTransaction` never auto-commits early.
  - Always call `db.close()` in `finally` AND handle `onversionchange` -> `db.close()` immediately so our snapshot never blocks an app schema upgrade.
- **CSSOM / `adoptedStyleSheets`:**
  - Wrap **every** individual `sheet.cssRules` access in `try { ... } catch (e) { /* record inaccessible: true, href: sheet.href */ }`.
  - Serialize `document.adoptedStyleSheets` AND `sr.adoptedStyleSheets` inside shadow roots (open + WeakMap-tracked closed).
  - Bound total serialized CSSOM bytes per snapshot so huge frameworks (e.g., Tailwind/MUI injected sheets) don't blow `max_dom_snapshot_size` (50 MB) or hang `frame.evaluate()`.
  - Keep `DOM_SERIALIZER_JS` self-contained and idempotent (it is invoked directly in `capture_frame_dom()` at `browser_manager.py:3128` as a fallback for pre-existing tabs).
- **Web Vitals:**
  - Install a tiny buffered `PerformanceObserver` init script (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) with per-type `try/catch` and bounded ring buffer (`max_entries`) so long-lived SPAs never leak memory inside the page.
  - Flush buffered vitals on `load`, `pagehide`, `visibilitychange`, and Stop-time `snapshot_final_state()`.

**Warning signs:**
- Apps using Dexie / idb / Firebase throw `TransactionInactiveError` or hang on DB upgrade when recording is active.
- `DOM_SERIALIZER_JS` suddenly returns `""` on pages with third-party Google Fonts / CDN stylesheets or Chrome extensions.
- `largest-contentful-paint` / `layout-shift` arrays are always empty even on heavy pages.
- Renderer tab OOMs or `PersistenceWorker` reports `dropped_stream_events["cache_storage"] > 0` on PWA sites.

**Phase to address:**
Cache Storage / IndexedDB / CSSOM / Web Vitals Capture phase.

---

### Pitfall 7: Zombie Server Threads, Windows `SO_REUSEADDR` / `--app=` Lifecycle, and Inspector Memory Blowups

**What goes wrong:**
1. **Orphaned Python process on `--app=` window close:** Launching Chrome/Edge with `--app=http://127.0.0.1:<port>/#token=...` spawns a browser window detached from the Python HTTP server. When the operator clicks the window's **X** button:
   - The browser closes, **but the Python HTTP/SSE server thread and Playwright `BrowserManager` keep running forever** in the background (zombie process holding locks on `user_data/`, `captures/`, and the listening port!).
   - Worse: if `chrome.exe` / `msedge.exe` is already running on Windows, `--app=` hands off the URL to the **existing browser process and exits immediately** (exit code 0 in ~100 ms!). If Python naively waits on `proc.wait()` to trigger shutdown, **the UI server shuts down instantly before the window even finishes loading!**
2. **Unbounded Inspector RAM retention:** Caching every transaction's request/response body, DOM HTML, or base64 screenshot in the Web UI backend Python dict (for `/api/body` / `/api/inspect`) **destroys Browser Recorder's bounded-memory guarantee** (violating the `max_persist_queue_bytes` design). Under a 500 MB browsing session, Python RAM climbs to gigabytes.
3. **SSE slow-consumer & thread leak:** In stdlib `ThreadingHTTPServer`, each open SSE tab pins a Python OS thread indefinitely. If a client disconnects abruptly or suspends (Windows sleep / backgrounded tab throttling), unguarded `wfile.write()` hangs or throws `ConnectionAbortedError` / `BrokenPipeError` / `ConnectionResetError`, leaking threads and deadlocking broadcast fan-out if the broadcaster holds a lock while writing to sockets!
4. **Windows `ctypes` / Tk / `os.startfile` quirks:** Running `explorer.exe` / `os.startfile()` on a non-existent dir or path with spaces/Unicode fails or pops modal dialogs; `ThreadingHTTPServer` keeps non-daemon threads alive on `SIGINT`/`Ctrl+C` unless `daemon_threads = True` and `server.shutdown()` is called cleanly from outside the serve loop.

**How to avoid:**
- **Browser `--app=` lifecycle:**
  - Always launch the `--app=` window with a **dedicated ephemeral UI profile** (`--user-data-dir=<temp_ui_dir>`, cleaned up on exit) or **never** tie server shutdown to `proc.wait()`!
  - Use a heartbeat/SSE-connection lifecycle with an explicit **Shutdown / Quit** button in the Web UI AND a graceful grace period (e.g., only auto-shutdown if zero active SSE clients *and* no recording is active *and* grace timer expires — and make auto-shutdown configurable/disabled in tests/headless!).
  - Fallback cleanly to `webbrowser.open()` if neither Chrome nor Edge executable is found via `config.find_chrome_executable()`.
  - Set `daemon_threads = True` and `allow_reuse_address = False` on Windows; ensure `server.shutdown()` + `server.server_close()` runs cleanly during Stop/Exit, and finalize any active recording through `finalize_capture_session()` (same idempotent owner as `gui.py`!).
  - In Windows, handle `Ctrl+C` / `SIGTERM` cleanly so no zombie `python.exe` survives.
- **Bounded Inspector memory (lazy disk read):**
  - Keep **only lightweight metadata** in the Web UI server's bounded ring buffer (e.g., `collections.deque(maxlen=2000)`, matching `gui.py`'s `_max_tree_rows = 2000` — zero raw response/request bodies in RAM!).
  - On Inspector click (`/api/transaction/<seq>` or `/api/body/<seq>`), **lazily read from disk** inside `storage.capture_dir` (validating via `RecordingLoader.resolve_path()` containment) and enforce a **preview cap** (e.g., return first 1–2 MB for JSON/text preview + explicit `truncated: true` + `total_bytes`, plus streaming download link for full artifact).
  - Never mutate `storage.capture_dir` files or hold open read handles across session finalization / Windows file deletion! (On Windows, an open file handle prevents `os.replace()` or directory cleanup.)
- **SSE backpressure & zero-lock fan-out:**
  - Give each connected SSE client its own bounded `queue.Queue(maxsize=512)` (drop oldest / send a `{"type": "resync"}` sentinel when full — never block `NetworkRecorder.lock` or `BrowserManager`!).
  - Snapshot the client list under lock, then call `q.put_nowait()` **outside** socket I/O; each SSE handler thread drains its own queue with a heartbeat timeout (e.g., `: ping\n\n` every 15s) and unregisters itself in `finally` on any `OSError` / `BrokenPipeError` / `ConnectionAbortedError` / `ConnectionResetError`.
- **Keep `NetworkRecorder.lock` clean:** Consume live events exclusively from the existing bounded `ui_event_queue` (`gui_queue`) + lock-free `browser_manager.get_stream_counters()`.

**Warning signs:**
- Clicking the `--app=` window closes immediately on launch (handed off to an existing Chrome process) and kills the server.
- Task Manager shows multiple lingering `python.exe` processes after closing the UI.
- Python RSS climbs past 1 GB when recording media-heavy pages even with `PersistenceWorker` idle.
- Refreshing the UI tab 10 times increases active thread count by 10.
- `OSError: [WinError 10048]` or silent port hijacking by another local process on Windows.

**Phase to address:**
Local Web UI Backend & Launcher phase.

---

## Technical Debt Patterns

| Shortcut | Immediate Benefit | Long-term Cost | When Acceptable |
|----------|-------------------|----------------|-----------------|
| Serving captured HTML/JSON bodies via `innerHTML` with "just local app" assumption | Faster UI prototyping | Full-privilege XSS into unredacted credentials + `/api/open-folder` / `/api/export-har` endpoints | **Never** |
| Keeping `txns[seq].response_body = bytes` in Web UI memory for instant Inspector tabs | Avoids writing a disk reader | OOMs on large captures; violates core bounded-memory contract | **Never** |
| Leaving `gui.py` Tkinter intact while duplicating orchestration logic in `web_gui.py` | Avoids touching existing GUI tests | Lifecycle/finalization drift between Tk GUI and Web UI (`finalize_capture_session`, `snapshot_final_state`, `session_gen`) | Only if shared controller extracted promptly; avoid duplicating state machine logic |
| Adding `websockets` or `aiohttp`/`flask` to `requirements.txt` for Web UI or workers | Shorter server/WS code | Breaks `test_phase5_repo_gates.py::test_manifests_pinned_and_minimal` and zero-new-dep milestone goal | **Never** without explicit milestone decision & gate update |
| Hardcoding `Target.setAutoAttach` with `flatten: True` on Playwright `CDPSession` and assuming child events work | Appears to attach workers cleanly | Zero worker network/runtime events ever arrive (silently dropped in `coreBundle.js`) | **Never** — verify transport first |
| Updating `config.py` fields without updating `test_config_honesty.py` | Saves 2 minutes | Immediate CI failure on `len(field_names) in (43, 45)` and `_EXPECTED_COMMITTED_FIELDS` | **Never** |
| Ignoring `main_chrome_cdp` safety when enabling worker `Runtime.enable` | Less branching in `browser_manager.py` | Breaks stealth/zero-`Runtime.enable` guarantee and fails `test_pure_cdp_mode.py` | **Never** |
| Skipping `README.md` / `SKILL.md` gate token checks | Fast doc edits | Fails `test_docs_storage_artifacts_and_gui_honesty` / `test_docs_script_run_only_and_policy` | **Never** |

---

## Integration Gotchas

| Integration | Common Mistake | Correct Approach |
|-------------|----------------|------------------|
| **Playwright `1.65.2` `CDPSession`** | Calling `cdp.send("Network.enable", session_id=sid)` or expecting flattened worker events on the page session | Playwright Python `CDPSession` has no `session_id` param and drops child `sessionId` frames in `CRConnection._onMessage`. Use a raw browser-level CDP WebSocket or honest Playwright `Worker` API scope. |
| **Chromium `chrome.exe` / `msedge.exe` `--app=` on Windows** | Waiting on `subprocess.Popen.wait()` when an instance of Chrome/Edge is already open | Existing browser absorbs the launch and the child exits immediately. Track lifecycle via dedicated `--user-data-dir` for the UI window or SSE heartbeat + explicit Quit action. |
| **CDP `Network.*ExtraInfo`** | Keying directly on `pending_cdp[request_id]` | Redirects reuse `requestId`; `ExtraInfo` can fire before base event or after finish. Track hops `(request_id, hop_index)` and bound orphan buffer. |
| **CDP `Set-Cookie` in `responseReceivedExtraInfo`** | Storing into a case-insensitive dict overwriting previous values | Multiple `Set-Cookie` headers are newline-separated (`"\n"`) in `headers["set-cookie"]`; preserve raw list/value without collapsing. |
| **`StorageManager.save_request_body()`** | Enabling dedup without updating `PersistenceWorker` | `txn.post_data_file` uses `predict_request_body_path()` before disk write! Track predicted->actual redirect map in `PersistenceWorker` and rewrite in `finalize_transaction`. |
| **`EventSource` auth in browsers** | Putting auth token in a custom `Authorization` header | Browser `EventSource` cannot send custom headers. Exchange URL `#token=...` for an `HttpOnly; SameSite=Strict` cookie (never query-string token logged in `Referer`/server logs). |
| **Windows `os.replace()` & Inspector file reads** | Leaving a body/JSONL file handle open during streaming reads | Read and close immediately per request (stateless bounded read), catching `FileNotFoundError` / `PermissionError` gracefully while session is actively writing or finalizing. |
| **`StorageManager.capabilities`** | Reporting `"workers": "supported"` or `"cache_storage": "supported"` unconditionally | Set accurate granular capability values matching actual mode (`main_chrome_cdp` vs `isolated`/`main_chrome`, metadata-only vs bodies). |
| **Existing `pytest` suites** | Modifying `AppConfig`, `enable_dedup`, `gui.py`, or `README.md` without checking locked contract tests | Run `pytest -c pytest-recorder.ini` early; check `test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, `test_schema_v3_foundation.py`, `test_gui_*.py`, `test_pure_cdp_mode.py`. |

---

## Performance Traps

| Trap | Symptoms | Prevention | When It Breaks |
|------|----------|------------|----------------|
| **Web UI keeping full bodies/headers in Python RAM** | Python RSS grows unboundedly; GC pauses stall SSE | Keep metadata-only ring buffer (`maxlen=2000`); lazy disk read with 1–2 MB preview cap per Inspector request | > 200 MB session or video/bundle-heavy SPA |
| **Unbounded SSE broadcast queue or synchronous socket writes** | One throttled browser tab stalls recording event queue and freezes UI | Per-client bounded `Queue(maxsize=512)`; drop-oldest with `resync` event; zero locks held across socket I/O | > 500 req/s burst or backgrounded Chrome tab |
| **Cache Storage cloning large responses in `page.evaluate()`** | Renderer tab freezes; base64 IPC blows `PersistenceWorker` `max_persist_queue_bytes` | Check `content-length` + skip opaque; bounded `getReader()` stream read with per-entry & per-session byte caps | Any PWA caching > 10 MB WASM/video/bundle |
| **IDB binary blob JSON serialization** | `json.dumps` blocks Playwright thread; single blob blows 25 MB `max_indexeddb_size` | Binary summaries or capped separate artifact files written via `PersistenceWorker`; never inline multi-MB base64 | > 5 MB binary blob in IndexedDB |
| **CSSOM serializing massive `adoptedStyleSheets` on every SPA mutation** | `capture_frame_dom()` hits the 2s slow warning or times out on every route change | Cache/hash stylesheet text per snapshot (or cap total CSSOM bytes); deduplicate unchanged `adoptedStyleSheets` text | Pages with > 2 MB CSS-in-JS / Tailwind / shadow sheets |
| **SSE `/api/transactions` initial full-manifest load on huge capture** | Browser tab hangs opening a 100k-line `manifest.jsonl` | Paginated endpoint (`?offset=&limit=200`) + filter server-side or virtualized table rendering in JS | > 5,000 requests in one session |
| **Windows Defender scanning thousands of tiny dedup/artifact temp writes** | `PersistenceWorker` queue backs up during `stream_artifact` bursts | Reuse `save_stream_artifact` atomic chunked writes; batch `flush()` (already every 256 tasks); skip writing cache hits (`enable_dedup`) | High-rate screencast / WS / Cache Storage bursts |

---

## Security Mistakes

| Mistake | Risk | Prevention |
|---------|------|------------|
| **No `Host` header check on `127.0.0.1` server** | DNS rebinding lets any webpage read unredacted passwords, cookies, tokens, and session bodies | Strict exact match on `Host: 127.0.0.1:<bound_port>` (reject with `421`/`403`) |
| **No per-launch auth token / CSRF protection** | Any local webpage can `POST /api/stop`, change `output_dir`, or trigger `/api/export-har` | `secrets.token_urlsafe(32)` delivered via URL fragment -> `HttpOnly; SameSite=Strict` cookie + `Origin` / `Sec-Fetch-Site` check on mutations |
| **Unescaped `innerHTML` in Request Inspector / Console / Headers viewer** | Recorded malicious site executes JS in privileged Web UI origin (stealing session token + calling `/api/open-folder` or `/api/export-har`) | Strict `textContent` DOM rendering, CSP `script-src 'self'`, and `<iframe sandbox="">` for HTML preview |
| **Passing user-supplied paths to `/api/open-folder`, `/api/body`, `/api/export-har`** | Arbitrary local file read (Chrome `Login Data`, SSH keys), arbitrary file overwrite, or Explorer RCE | Server-side allowlist / `os.path.realpath` + `commonpath` containment, reject symlinks/UNC/drive letters, argv-list `subprocess` (never `shell=True`) |
| **Using `SimpleHTTPRequestHandler` as base class** | Exposes directory listings and local repo/capture files outside intended UI assets | Explicit route allowlist on `BaseHTTPRequestHandler` with embedded/whitelisted asset filenames |
| **`allow_reuse_address = True` on Windows** | Another local process can bind the same loopback port (`SO_REUSEADDR` hijacking on Win32) | Explicitly set `allow_reuse_address = False` on `ThreadingHTTPServer` subclass on Windows |
| **Token passed in URL query string (`?token=...`)** | Token leaks into `Referer`, browser history previews, or diagnostic logs | Pass in URL fragment (`#token=...`), exchange via `POST /api/auth` with `X-BR-Token` into `HttpOnly; SameSite=Strict` cookie, then `history.replaceState` to strip fragment |
| **Printing auth token URL broadly into persistent `application.log`** | Any reader of `application.log` gets full live UI control token | Never log the token value itself; log only `http://127.0.0.1:<port>/` |
| **Breaking `full unredacted capture` policy by "sanitizing" headers in backend** | Violates core product policy (`PROJECT.md` Constraints) — strips `Authorization`, `Cookie`, passwords | Keep backend/storage 100% unredacted; protect via **transport/origin isolation and safe DOM escaping**, never data redaction |

---

## UX Pitfalls

| Pitfall | User Impact | Better Approach |
|---------|-------------|-----------------|
| **Breaking `main.py` / Tkinter fallback silently** | Existing tests (`test_gui_async_ux.py`, `test_gui_v3_controls.py`) and users without Chrome/Edge fail | Keep `gui.py` intact (or opt-in `--tk` flag) until Web UI parity is verified; keep `test_gui_*.py` passing |
| **Non-clickable or misleading `captures/<date>` path before recording starts** | Clicking Open Folder fails with error or opens stale previous session | Show disabled state in `IDLE` before first session, or open parent `output_dir`; switch to exact active/completed `capture_dir` once created |
| **Theme flash (`☀ \| ☾`) on `--app=` launch** | Bright white flash in Dark Mode | Persist theme preference in `localStorage` (UI origin) and apply class/CSS variables synchronously before first paint |
| **Request table freezing during high-rate bursts** | UI becomes unresponsive on pages firing 500+ requests/sec | Batch SSE updates with `requestAnimationFrame` (~60 fps cap) and cap live DOM rows (2,000 rows matching `gui.py`, with explicit eviction indicator) |
| **Silently hiding truncated Inspector bodies** | Operator thinks a 10 MB JSON response was actually 1 MB | Display explicit badge (`Truncated preview: showing 1.0 MB of 10.4 MB`) + full file path/download button + exact `body_status` |
| **Inconsistent `main_chrome` onboarding banner** | Users stuck waiting for `chrome://inspect/#remote-debugging` with no Cancel or Copy URL action | Mirror `gui.py`'s banner: numbered 3-step instructions, one-click Copy URL button (with Clipboard API + fallback), and Cancel launch button |

---

## "Looks Done But Isn't" Checklist

- [ ] **Worker/SW CDP capture:** Often only logs `Target.attachedToTarget` lifecycle events — verify a **real** `fetch()` inside a Dedicated Worker AND inside a Service Worker appears in captured output with non-empty URL/status!
- [ ] **Worker `main_chrome_cdp` safety:** Verify `test_pure_cdp_mode.py` still passes and zero `Runtime.enable` calls ever fire in `main_chrome_cdp`.
- [ ] **CDP `extraInfo` redirect chains:** Verify with a real `302 -> 200` test where hop 1 sets `Set-Cookie: hop=1` and hop 2 sets `Set-Cookie: hop=2` — hop 1 and hop 2 must **never** swap headers regardless of event arrival order.
- [ ] **Local Web UI DNS rebinding:** Verify `Host: evil.example:<port>` returns `403`/`421` on `/api/*`, `/events`, and `/`!
- [ ] **Local Web UI CSRF & token auth:** Verify unauthenticated `GET /api/session`, cross-origin `POST /api/stop`, and `GET /events` without cookie all fail with `401`/`403`.
- [ ] **Local Web UI XSS:** Verify a recorded response/header/URL containing `<img src=x onerror="window.__xss=1">` and `</script><script>window.__xss=1</script>` leaves `window.__xss === undefined` when inspected in Headers, Body, JSON, Timing, and Console tabs.
- [ ] **Local Web UI `--app=` close on Windows:** Verify launching while Chrome is **already running** does NOT immediately kill the Python server, and closing via Quit cleanly flushes `session.json` with zero lingering `python.exe` processes.
- [ ] **Inspector lazy disk read:** Verify inspecting a 10 MB captured resource returns a bounded preview and leaves server Python RSS flat after closing the inspector.
- [ ] **Cache Storage opaque responses:** Verify a cross-origin `no-cors` cached entry records `opaque: true` / `body_status: "UNAVAILABLE"` instead of pretending it saved a 0-byte body.
- [ ] **IndexedDB live hooks + binary:** Verify a page writing a `Blob` inside a multi-step `IDBTransaction` succeeds without `TransactionInactiveError`, and large binary blobs respect `max_indexeddb_size` without stalling Playwright.
- [ ] **`adoptedStyleSheets` CSSOM:** Verify a page containing **both** a cross-origin `<link>` stylesheet without CORS and an open/closed ShadowRoot with `adoptedStyleSheets` produces a complete, non-empty DOM snapshot with zero uncaught `SecurityError`.
- [ ] **Extended dedup (`request_bodies/`):** Verify two identical POST requests produce **1 file** in `request_bodies/`, `manifest.jsonl` points BOTH rows to that existing file, AND `ReplaySession` / `RecordingLoader` loads BOTH bodies with zero `MissingBinaryBody`!
- [ ] **Zero-byte dedup:** Verify two 0-byte payloads in `request_bodies/`, `websocket/`, and `indexeddb/` increment `dedup_hits` by 1 and `dedup_bytes_saved` by **0**.
- [ ] **Contract & repo-gate tests:** Verify `test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, `test_schema_v3_foundation.py`, `test_gui_async_ux.py`, `test_gui_v3_controls.py`, and `test_pure_cdp_mode.py` all pass on Windows Python `3.10` and `3.12` (CI matrix in `.github/workflows/ci.yml`).
- [ ] **Existing `SCHEMA_VERSION` compat:** If any new field is added to `session.json` / `manifest.jsonl`, verify `replay/loader.py` and `validate_schema_version()` remain compatible with `v1`, `v2`, and `v3` captures (and keep `SCHEMA_VERSION` explicit if bumped).

---

## Recovery Strategies

| Pitfall | Recovery Cost | Recovery Steps |
|---------|---------------|----------------|
| Playwright `CDPSession` cannot send to worker `sessionId` | **HIGH** | Stop patching Playwright `CDPSession`; either add a loopback stdlib WebSocket CDP helper (reusing `pure_cdp_client.py` routing design) or scope worker capability flag honestly to Playwright `Worker` events. |
| `request_bodies/` dedup breaks `manifest.jsonl` with dangling paths | **MEDIUM** | Immediately add `_req_body_path_map` in `PersistenceWorker` to rewrite `txn.post_data_file` during `finalize_transaction`; add a unit + `RecordingLoader` round-trip test. |
| `extraInfo` cross-contaminates redirect hop headers | **MEDIUM** | Refactor flat `pending_cdp[request_id]` to per-hop records keyed by `(request_id, hop_index)` with bounded orphan buffer; add deterministic out-of-order unit tests for `302 -> 200`. |
| Local Web UI security gap found late (XSS / DNS rebinding / CSRF) | **MEDIUM** | Centralize request validation (`_check_host`, `_check_auth`, `_check_origin`, `_send_security_headers`) in one handler helper; replace any `innerHTML` with `textContent` and sandboxed `iframe`. |
| `test_config_honesty.py` / `test_deduplication.py` / `test_phase5_repo_gates.py` break on merge | **LOW** | Update `_EXPECTED_COMMITTED_FIELDS`, `len(field_names)`, `config.py` docstring, dedup test assertions, and LF-ended `README.md`/`SKILL.md` tokens atomically in the owning phase. |
| Zombie Web UI server process after `--app=` close on Windows | **LOW** | Decouple server lifetime from `Popen.wait()`; add dedicated UI `--user-data-dir`, SSE heartbeat shutdown grace timer (configurable), and explicit Quit button. |

---

## Pitfall-to-Phase Mapping

| Pitfall | Prevention Phase | Verification |
|---------|------------------|--------------|
| P1: Playwright `1.65.2` `CDPSession` drops flattened worker events | Worker & Service Worker CDP Capture phase | Real Chromium test verifying a `fetch()` inside Dedicated Worker & Service Worker is captured end-to-end (or capability truthfully scoped) |
| P2: `Target.setAutoAttach` recursion, `waitForDebuggerOnStart` deadlock, duplicate SW events | Worker & Service Worker CDP Capture phase | Multi-tab page sharing one SW produces 1 logical `targetId` attachment; SW activates without hang; `main_chrome_cdp` emits zero `Runtime.enable` |
| P3: `extraInfo` arrival-order races & redirect `requestId` reuse | CDP Provenance & `extraInfo` Wire Headers phase | Deterministic unit tests permuting arrival order of `requestWillBeSent` / `ExtraInfo` / `responseReceived` / `redirectResponse` + real `302 -> 200` test |
| P4: Local Web UI security (DNS rebinding, CSRF, token, XSS, path traversal, Windows `SO_REUSEADDR`) | Local Web UI Backend & Security phase | Automated HTTP tests for bad `Host`, missing token, cross-origin `POST`, `../` traversal, XSS payload rendering check, and `allow_reuse_address == False` |
| P5: `request_bodies/` dangling `post_data_file` + `websocket/` / `indexeddb/` dedup isolation + 0-byte/ext/symlink | Extended Deduplication phase | `RecordingLoader` + `ReplaySession` round-trip on deduplicated POSTs, WS frames, and IDB snapshots; symlink/missing-file/0-byte tests; updated `test_deduplication.py` |
| P6: Cache Storage opaque/RAM blowup, IDB transaction lock/binary blobs, `adoptedStyleSheets` `SecurityError`, Web Vitals buffering | Cache Storage / IndexedDB / CSSOM / Web Vitals phase | Integration tests with `no-cors` opaque cache, live IDB Blob writes, cross-origin stylesheet + closed shadow `adoptedStyleSheets`, and `pagehide` LCP/CLS flush |
| P7: `--app=` zombie server lifecycle on Windows, Inspector RAM retention, SSE slow-consumer blocking | Local Web UI Backend & Frontend phase | Stress test with 2,500 requests + 10 MB body (bounded RSS), abrupt SSE disconnect test, Quit button shutdown test, and simulated pre-running browser exit |
| Existing test suite & Windows CI compatibility (`test_config_honesty.py`, `test_phase5_repo_gates.py`, `test_gui_*.py`, `test_schema_v3_foundation.py`) | Every phase touching `config.py`, `storage.py`, `gui.py`, or docs + final Docs/Polish phase | Full `pytest -c pytest-recorder.ini` green on Python `3.10` and `3.12` (Windows CI matrix) |

---

## Sources

### Direct Codebase & Runtime Verification (HIGH confidence)
- Installed Playwright `1.65.2` driver source (`playwright/driver/package/lib/coreBundle.js`): verified `CRSession.send`, `CRConnection._onMessage`, `CDPSessionDispatcher`, and Python `CDPSession.send` signature via `inspect.signature`.
- `browser_manager.py` (lines 297–418, 1006–1038, 2106–2165, 2393–2500, 3105–3155, 3205–3360)
- `network_recorder.py` (lines 1045–1150, 1550–1600)
- `storage.py` (lines 23, 403–565, 826–930, 1212–1255)
- `persistence_worker.py` (lines 1–613)
- `models.py` (lines 1–267)
- `config.py` (lines 1–183)
- `gui.py` (lines 1–800) & `main.py` (lines 1–39)
- `replay/loader.py` (lines 1–160, 456) & `replay/matcher.py` (lines 445–457)
- `pure_cdp_client.py` (CDP `sessionId` multiplexing reference)
- Existing test contracts: `recorder_tests/test_config_honesty.py`, `recorder_tests/test_deduplication.py`, `recorder_tests/test_phase5_repo_gates.py`, `recorder_tests/test_schema_v3_foundation.py`, `recorder_tests/test_gui_async_ux.py`, `recorder_tests/test_gui_v3_controls.py`, `recorder_tests/test_pure_cdp_mode.py`
- `.github/workflows/ci.yml`, `requirements.txt`, `requirements-dev.txt`

### Official Specs & Community References (MEDIUM–HIGH confidence)
- Chrome DevTools Protocol: `Network.requestWillBeSentExtraInfo` / `responseReceivedExtraInfo` ordering & `redirectHasExtraInfo` (`requestId` reuse across redirects)
- Chrome DevTools Protocol: `Target.setAutoAttach` with `flatten: true`, `waitForDebuggerOnStart`, and browser-level vs page-level Service Worker scope
- MDN / W3C Specs: `CSSStyleSheet.cssRules` cross-origin `SecurityError`, `adoptedStyleSheets`, Fetch API opaque responses in `Cache Storage`, `IndexedDB` transaction auto-commit rules, `PerformanceObserver` `buffered: true` semantics

---
*Pitfalls research for: Browser Recorder v4.0*
*Researched: 2026-12-25*
