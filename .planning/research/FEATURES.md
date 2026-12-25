# Feature Research: Browser Recorder v4.0

**Domain:** Local browser session recorder, full-fidelity DevTools capture engine, and operator Web UI  
**Researched:** 2026-12-25  
**Confidence:** HIGH (grounded directly in existing v3.0 codebase, approved design references `.planning/design/v4-light-hybrid.jpg` & `.planning/design/v4-vscode-dark.jpg`, and verified test contracts)

> **Scope note:** Covers **only NEW v4.0 features** across (1) the Modern Local Web UI, (2) remaining browser-layer capture-gap upgrades, and (3) v3.0 backlog polish (extended dedup + docs sync). Existing validated v1.0–v3.0 features are referenced strictly as dependencies.

---

## Critical Policy Conflict Identified in Design Mockup

Before breaking down features, one visual detail in `.planning/design/v4-light-hybrid.jpg` conflicts with Browser Recorder's core data policy:

- **Mockup (`v4-light-hybrid.jpg`):** Shows `Authorization: Bearer ••••••••` (dot-masked token).
- **Dark mockup (`v4-vscode-dark.jpg`):** Shows `Authorization: Bearer eyJhbGciOiJIUzI1Ni...` (raw unredacted token, visually ellipsized).
- **Project Data Policy (`PROJECT.md` / `config.py`):** **Full unredacted capture** of every tab, password, token, cookie, header, and input value is mandatory intentional behavior. No masking or redaction flags may exist.
- **Required v4.0 Behavior:** Both Light Hybrid and VS Code Dark Modern themes **MUST render full unredacted header values** (visual line wrap / CSS ellipsis with expand-or-copy button for long tokens is fine; dot-masking `••••` is **forbidden**).

---

## Feature Landscape

### Table Stakes (Users Expect These in v4.0)

Features required for v4.0 to feel complete, trustworthy, and faithful to the approved designs and `PROJECT.md` core value.

#### 1. Modern Local Web UI (`webui/` + stdlib HTTP/SSE backend)

| Feature | Why Expected | Complexity | Concrete Observable Behavior & Existing Module Dependencies |
|---------|--------------|------------|---------------------------------------------------------------|
| **Hardened localhost HTTP + SSE backend** | Zero new Python deps constraint; must be safe on multi-user/browser hosts | MEDIUM | `ThreadingHTTPServer` bound strictly to `127.0.0.1:0` (ephemeral port). Generates per-launch `secrets.token_urlsafe(24)` token passed via query param / cookie / header; validates `Host` and `Origin` headers on every API/POST/SSE route (rejects DNS rebinding & CSRF with `403`). Launches Chrome/Edge `--app=http://127.0.0.1:<port>/?token=...` using `config.find_chrome_executable()` with `webbrowser.open()` fallback. Serves static assets from disk with zero CDN calls (100% offline-ready). |
| **Header bar & session lifecycle controls** | Shown identically in both Light Hybrid and VS Code Dark Modern mockups | MEDIUM | Brand icon + `Browser Recorder` title; browser mode dropdown (`Main Chrome` / `Isolated Chromium` / `Main Chrome Pure CDP`) mapped to `main_chrome` / `isolated` / `main_chrome_cdp` (disabled while running/recording/draining); clickable `captures/<date>` folder button opening the active session dir (or base `output_dir`) via OS shell restricted strictly under configured `output_dir`/`capture_dir`; `☀ \| ☾` theme toggle; vertical divider; `Launch`, `New`, `Start` / red `■ Stop · MM:SS` live elapsed timer button, and `Export HAR` button. Delegates async stop/drain/new-session semantics to `network_recorder.finalize_capture_session()` (same state machine as `gui.py`, never mutating global `config.config`). |
| **Dual themes: Light Hybrid + VS Code Dark Modern** | Both reference mockups are explicitly approved | LOW | CSS custom properties (`:root[data-theme="light"]` / `:root[data-theme="dark"]`) switching palette, borders, selection highlights, status pills, and syntax colors seamlessly with zero reload. Persists choice in `localStorage`. Light Hybrid matches `v4-light-hybrid.jpg` (crisp white panels, `#F5F6FA` canvas, indigo `#3B4FE4` active accent, soft green/red/purple pills). Dark matches `v4-vscode-dark.jpg` (`#1E1E1E` / `#252526` / `#2D2D2D` surfaces, `#007ACC` active accent & selection bar, `#3C3C3C` borders). |
| **Left icon rail (6 views)** | Primary navigation skeleton in both mockups | LOW | Fixed slim vertical rail with `Network`, `Streams`, `Storage`, `Console`, `Media` at top and `Settings` pinned to bottom. Active item has accent left indicator bar and tinted surface. Keyboard shortcuts (`1`–`6` or `Alt+1`–`6`) optional. |
| **6-chip KPI strip** | At-a-glance live capture health in both mockups | LOW | Live SSE-pushed chips: `Requests` (total txns), `Failed` (error-tinted count), `WS/SSE` (combined WS + SSE count), `Console` (console + error + dialog count), `Storage` (web_storage + indexeddb + cache_storage + cookies count), and `Dedup Saved` (green-tinted human-formatted bytes saved from `StorageManager.dedup_bytes_saved` / `runtime_metrics`). Powered by lock-free `BrowserManager.get_stream_counters()` + `StorageManager.stats` snapshot. Shows dropped counters warning tooltip/badge if any `dropped_* > 0`. |
| **Filterable Network table (bounded)** | Core operator workflow; matches `gui.py` 2,000-row cap invariant | MEDIUM | Text search box (`Filter URLs, methods, or status...`), quick filter pills (`All`, `Fetch`, `Doc`, `WS/SSE`, `Errors`), columns: `Method` pill (`GET`, `POST`, `PUT`, `WSS`, etc.), `Status` pill (`200` green, `101` purple, `4xx`/`5xx`/failed red), `Path / URL`, `Size`, `Time` (`ms`). Maintains O(1) ring-buffer cap (default 2,000 live rows, matching `gui.py._max_tree_rows`) with explicit indicator when older rows evicted from view (still on disk!). Clicking a row selects it into Request Inspector. |
| **Live Request Inspector (`Headers \| Body \| Timing \| TLS`)** | Signature v4.0 upgrade over `gui.py` flat table | MEDIUM | Right-hand split panel showing `<METHOD> <path> <status pill>`. **Headers:** full **unredacted** request & response headers (grouped: Wire `extraInfo` / Parsed, Request, Response, Initiator, plus raw copy button). **Body:** lazy-fetched from backend (bounded preview, e.g. first 256 KB with "Load full / truncated" indicator) for both Request (`post_data` / `post_data_file`) and Response (`resource.file_path`) with pretty-printed JSON highlighting, plain text, or binary metadata/hex summary. **Timing:** segmented horizontal waterfall bar (`DNS`, `TCP`, `TLS`, `TTFB`, `Download`) with color-coded legend & `ms` values from `timing.jsonl` / CDP timing. **TLS:** certificate & transport details from `TransactionState.tls_security_details` (`protocol`, `cipher`, `keyExchange`, `issuer`, `subjectName`, `validFrom`, `validTo`) plus CDP response provenance (`remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `connectionReused`). |
| **`Streams`, `Storage`, `Console`, `Media` tabs** | Every rail icon must show real captured data, not stubs | MEDIUM | Read-only bounded live/session viewers backed by lazy JSONL/artifact endpoints (using `replay.loader.RecordingLoader` path containment for on-disk files, never raw path traversal): **Streams** (`websocket.jsonl` connections/frames, `sse.jsonl`, `workers.jsonl` incl. worker network/console, `messaging.jsonl`, `webrtc.jsonl`); **Storage** (`web_storage.jsonl`, `indexeddb.jsonl` + binary artifact link, `cache_storage.jsonl` + body preview, `cookies.jsonl` diffs); **Console** (`console.jsonl`, `dialogs.jsonl`, renderer crashes); **Media** (`screenshots.jsonl` thumbnail grid, `screencast.jsonl` frame scrubber + optional `ffmpeg` video export button via `screencast_exporter.py`, `downloads.jsonl` list). |
| **`Settings` view (full v3.0 + v4.0 parity)** | Must cover every control from `gui.py` + `enable_dedup` + screencast | MEDIUM | Editable only when `IDLE`/`SEALED` (locked while `RECORDING`/`DRAINING`, matching `gui.py._set_settings_enabled()`). Includes: Output Directory, Browser Mode, `enable_dedup`, `screenshot_mode`/`screenshot_format`/`screenshot_interval_ms`/`max_screenshots`/`max_screenshot_bytes`, `enable_screencast`/`screencast_format`/`screencast_quality`/`screencast_every_nth_frame`/`max_screencast_frames`/`max_screencast_bytes`, `dialog_policy`, `max_indexeddb_size`, `max_resource_size`, all 12 v2.0 stream toggles (`_V2_TOGGLE_SPECS`), plus new v4.0 toggles (worker CDP capture, Cache Storage bodies, IDB mutations/binary, CSSOM, Web Vitals). Persists cleanly to an `AppConfig` copy passed to `BrowserManager`/`NetworkRecorder`/`StorageManager`. |
| **Chrome remote-debugging onboarding banner** | Existing `gui.py` workflow for Chrome 136+ `main_chrome` mode | LOW | Appears inline below header whenever backend emits `WAITING_FOR_CHROME_DEBUG` or `CONNECTING_CHROME`. Displays the 3-step instructions, `chrome://inspect/#remote-debugging` **Copy URL** button (with feedback), and **Cancel** button triggering `browser_manager.stop()`. Auto-hides on `READY` / `CLOSED` / `ERROR`. |
| **Background `Export HAR` action** | Matches header button & `gui.py.export_har()` | LOW | Runs `har_exporter.export_capture_to_har()` in a background daemon thread (never blocking HTTP/SSE threads). Shows in-progress state, supports choosing output path (OS save dialog or safe default inside/next to capture dir), and emits completion toast with entry/page/WS counts or error banner. |
| **Legacy Tkinter compatibility preserved** | Avoids breaking existing `test_gui_async_ux.py` and `test_gui_v3_controls.py` | LOW | Keep `gui.py` intact and importable (`python main.py --tk` fallback or dedicated `webui_main.py` / `main.py` mode switch). Do not remove or break existing `AppGUI` APIs unless explicitly retired in a dedicated migration plan. |

#### 2. Capture-Gap Upgrades (Bounded, `PersistenceWorker`-routed, Unredacted)

| Feature | Why Expected | Complexity | Concrete Observable Behavior & Existing Module Dependencies |
|---------|--------------|------------|---------------------------------------------------------------|
| **Worker / Service Worker CDP `Network` + `Runtime`** | Currently `_on_cdp_target_attached()` only logs lifecycle events (`workers.jsonl`) — worker fetches & logs are invisible | HIGH | In `browser_manager.py`, on `Target.attachedToTarget` for `worker`, `service_worker`, `shared_worker` (when `enable_worker_capture=True` and NOT `main_chrome_cdp`), dispatch `Network.enable` and `Runtime.enable` over the flattened `sessionId`. Capture worker `Network.requestWillBeSent`, `responseReceived`, `loadingFinished`, `loadingFailed`, `responseReceivedExtraInfo`, `Runtime.consoleAPICalled`, and `Runtime.exceptionThrown` tagged with `worker_target_id`, `worker_session_id`, `target_type`. Detach/cleanup cleanly on `Target.detachedFromTarget`. Bound body/message sizes identically to page capture and gate via `PersistenceWorker`. |
| **CDP response provenance & `extraInfo` wire headers** | DevTools shows real wire headers (`Cookie`, `Set-Cookie`, HTTP/2 pseudo-headers) and server IP/cache provenance; `Network.responseReceived` omits some of them | MEDIUM | In `browser_manager.py` & `network_recorder.py`: extract `remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `connectionReused`, `connectionId` inside `attach_cdp_response()`. Subscribe to `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo`, merging wire headers & `associatedCookies` onto `PendingCDPRecord` / `TransactionState` (keeping parsed `request_headers` / `response_headers` intact and storing wire headers additively e.g. `extra_request_headers` / `extra_response_headers` / `response_provenance` so existing replay matching is never disrupted). Handle out-of-order arrival (extraInfo can fire before or after `requestWillBeSent` / `responseReceived`) with bounded pending LRU eviction! |
| **`Cache Storage` response body capture** | Currently `CACHE_STORAGE_SNAPSHOT_JS` records metadata only — offline audits of PWA caches lack actual JS/API/HTML payloads | MEDIUM | Extend `storage_probes.py` (`CACHE_STORAGE_SNAPSHOT_JS`) with opt-in bounded body capture (`max_cache_body_bytes`, `max_cache_storage_size`). Read `resp.clone().arrayBuffer()` safely (skip opaque `resp.type === "opaque"` with honest `opaque: true` note), encode bounded chunks, persist via `PersistenceWorker` `"stream_artifact"` under `cache_storage/` with `artifact_path` + `sha256` + `size` + `truncated` in `cache_storage.jsonl`. |
| **`IndexedDB` binary & mutation upgrades** | Currently `INDEXEDDB_SNAPSHOT_JS` drops binary bytes into `{__type, byteLength}` stubs and misses transient writes between nav/stop | HIGH | In `storage_probes.py` + `browser_manager.py`: (1) Add idempotent live mutation hook (`INDEXEDDB_HOOK_JS`) wrapping `IDBObjectStore.prototype.{put,add,delete,clear}` (and optionally `IDBDatabase.prototype.createObjectStore`/`deleteObjectStore`) emitting bounded mutation records (`kind: "mutation"`) into `indexeddb.jsonl` without breaking return `IDBRequest` semantics. (2) Upgrade binary serialization in `INDEXEDDB_SNAPSHOT_JS` to capture bounded `ArrayBuffer`/`TypedArray`/`Blob` bytes (up to per-value cap + cumulative `max_indexeddb_size`), persisting binary artifacts via `PersistenceWorker` `"stream_artifact"` under `indexeddb/`. Keep graceful fallback to summary stub when oversized or unreadable. |
| **`adoptedStyleSheets` / CSSOM serialization** | Modern SPAs (Lit, Shoelace, styled-components, Emotion, Tailwind v4 constructs) leave empty `<style>` tags in DOM HTML snapshots | MEDIUM | Extend `DOM_SERIALIZER_JS` in `browser_manager.py` to inspect `document.adoptedStyleSheets`, `shadowRoot.adoptedStyleSheets`, and non-empty runtime `CSSStyleSheet.cssRules` (catching `SecurityError` on cross-origin sheets cleanly and recording an honest comment marker). Emit serialized CSS inside `<style data-recorder-cssom="true">` / `<style data-recorder-adopted="true">` inside the serialized document or shadow `<template>` — strictly read-only (never mutate live DOM), bounded by per-sheet and total `max_dom_snapshot_size` budget. |
| **Expanded Web Vitals in `timing_probes.py`** | Currently only `navigation` & `resource` entries are captured; operators analyzing perf want FCP, LCP, CLS, long tasks, marks/measures | LOW | Extend `timing_probes.py` with `paint` (FP/FCP), `largest-contentful-paint` (LCP), `layout-shift` (CLS entries + `hadRecentInput` filtering & cumulative score), `longtask`, `mark`, and `measure`. Use `PerformanceObserver({type, buffered: true})` init hook for buffered metrics that `getEntriesByType()` misses (`largest-contentful-paint`, `layout-shift`, `longtask`) + `getEntriesByType()` fallback in `TIMING_SNAPSHOT_JS`, with per-type entry caps so noisy apps cannot blow `timing.jsonl`. |

#### 3. Extended Dedup & Documentation Sync (v3.0 Backlog Polish)

| Feature | Why Expected | Complexity | Concrete Observable Behavior & Existing Module Dependencies |
|---------|--------------|------------|---------------------------------------------------------------|
| **`request_bodies/` SHA-256 dedup** | Repeated GraphQL/analytics/heartbeat POST payloads waste significant capture disk | MEDIUM | Add `_dedup_request_bodies: Dict[str, str]` in `StorageManager.save_request_body()` gated on `self.cfg.enable_dedup` (reusing existing `_resolve_dedup_hit()` safety & symlink checks). **Critical dependency:** unlike `resources/`, `network_recorder.py` pre-assigns `txn.post_data_file` via `predict_request_body_path()` before enqueueing. Add `_req_body_path_redirect: Dict[str, str]` in `PersistenceWorker` so `finalize_transaction` rewrites `txn.post_data_file` to the canonical deduplicated relative path before writing `manifest.jsonl`! Increments `dedup_hits` & `dedup_bytes_saved`. |
| **`websocket/` SHA-256 dedup** | Polling/ping-pong/ticker WS frames repeat identical payloads thousands of times | LOW | Add `_dedup_websocket: Dict[str, str]` in `StorageManager.save_websocket_frame()` gated on `self.cfg.enable_dedup` (reusing `_resolve_dedup_hit()`, isolated per subdir / extension-safe). `PersistenceWorker` `kind == "ws_frame"` **already** sets `frame_snap.payload_file = res.path` from the return value before appending `websocket.jsonl`, so zero redirect map is needed! |
| **`indexeddb/` SHA-256 dedup** | Repeated nav/SPA/stop snapshots of unchanged IndexedDB state duplicate multi-MB JSON files | LOW | Add `"indexeddb"` to `_DEDUP_STREAM_SUBDIRS` in `storage.py` (currently `frozenset({"screenshots", "screencast"})`). Per-subdir isolation in `self._dedup_stream_artifacts` and `PersistenceWorker` `record[path_field] = res.path` rewriting already exist! |
| **Docs & docstring sync (`config.py`, `README.md`, `SKILL.md`)** | `config.py` docstring actively lies (`"HAR export and screenshot capture are not implemented."`); `README.md`/`SKILL.md` miss v3.0 Phases 13–17 and v4.0 | LOW | Refresh `config.py` `AppConfig` docstring (remove false claims, document `enable_dedup`, `enable_screencast`, and v4.0 options). Update `README.md` and `SKILL.md` with v3.0 flags (`--screencast*`, `export_screencast_cli.py`, `--seed-storage`, `--replay-sse`, `--replay-dialogs`, `enable_dedup`, `main_chrome` CDP downloads) and v4.0 Web UI launch & new capture flags/schemas. |

---

### Differentiators (High-Value Additions Beyond Baseline)

Features that noticeably elevate operator velocity and align with Browser Recorder's "truthful & strictly bounded" core value.

| Feature | Value Proposition | Complexity | Notes |
|---------|-------------------|------------|-------|
| **Offline-capable capture dir browser / loader mode in Web UI** | Lets operators open a *previously recorded* `captures/<session>` folder directly in the modern Inspector UI (not just live recordings) | MEDIUM | Read-only via `replay.loader.RecordingLoader` (enforces `SAF-06` containment + `schema_version` 1/2/3 validation). Huge QA/debugging win with minimal backend code since `RecordingLoader` already streams all manifests! |
| **KPI chip click-to-navigate & filter** | Turns the 6-chip strip from passive telemetry into instant triage (`Failed 2` → jumps to Network + activates `Errors` pill; `WS/SSE 18` → jumps to `Streams`; `Console 5` → jumps to `Console`; `Storage 9` → jumps to `Storage`) | LOW | Zero backend changes; pure UI state wiring. |
| **Live Web UI `extraInfo` vs parsed header diff badge** | Visually flags headers added/stripped by browser networking stack (e.g., `Cookie`, `Set-Cookie`, `sec-ch-ua*`, `:authority`) directly inside the `Headers` tab | LOW | Highlights the real fidelity advantage of capturing `requestWillBeSentExtraInfo` / `responseReceivedExtraInfo` over plain Playwright headers. |
| **Copy-as-cURL / Copy Header / Copy Body buttons** | Operators frequently replay single captured requests outside Playwright | LOW | Pure client-side generator from the selected **unredacted** transaction + wire headers (with honest truncation warning if body exceeded cap or was skipped). |
| **In-UI `ffmpeg` Screencast Export trigger on `Media` tab** | Pairs naturally with `screencast_exporter.py` (like `Export HAR` in header) with honest "ffmpeg not found on PATH" install hint when unavailable | LOW | Background daemon thread mirroring `Export HAR`; checks `shutil.which("ffmpeg")` to disable/hint gracefully. |
| **Per-request `dedup` indicator badge** | When a response/request body points to a deduplicated sibling file (`000004.js` pointing at `resources/000001.js`), show a subtle `dedup` pill explaining disk bytes saved | LOW | Reinforces trust that dedup never dropped data — just pointed at the identical SHA-256 artifact. |
| **Truthful worker target badge in Network table** | Tag requests originating from Web/Service/Shared Workers (`SW`, `Worker`) directly in the Network list & filter pill | LOW | Surfaces the new Worker CDP capture immediately inside the primary workflow. |

---

### Anti-Features (Explicitly Do NOT Build)

| Anti-Feature | Why Requested | Why Problematic | What to Do Instead |
|--------------|---------------|-----------------|--------------------|
| **Redacting / masking sensitive headers, tokens, or passwords** (e.g. `Bearer ••••••••` as drawn in `v4-light-hybrid.jpg`) | Looks cleaner in marketing screenshots | Directly violates project Data Policy (`PROJECT.md` Out of Scope & `config.py`): full unredacted capture is intentional product behavior. | Display full unredacted values (CSS wrap / ellipsis with copy & expand button for long tokens). |
| **Heavy SPA build toolchain (React/Vite/Webpack/Node.js)** | Familiar modern frontend DX | Violates zero-new-dependencies constraint, complicates CI/Windows packaging, adds supply-chain surface and build drift for a script-run-only Python tool. | Serve clean vanilla HTML5 + CSS Custom Properties + modular ES6 JS directly from stdlib Python with zero build step and zero CDN dependencies. |
| **Third-party Python web frameworks (FastAPI, Flask, uvicorn, aiohttp, websockets)** | Nice routing/WS ergonomics | Violates minimal pinned dependencies (`requirements.lock` only pins `playwright` + `greenlet`). Also `websockets` is dev/test-only. | Use stdlib `http.server.ThreadingHTTPServer` + Server-Sent Events (`text/event-stream`) + JSON REST endpoints. |
| **Breaking or deleting `gui.py` / legacy Tk tests in v4.0** | Temptation to delete old UI immediately | Breaks `recorder_tests/test_gui_async_ux.py` and `recorder_tests/test_gui_v3_controls.py` and removes a fallback when no Chromium/Edge binary is installed for `--app=` mode. | Keep `gui.py` intact (callable via `--tk` or direct launch) until a future deprecation phase is explicitly approved. |
| **Streaming unbounded raw bodies or entire 10k-row manifests to the browser** | "Show everything live!" | Freezes browser tab memory, stalls SSE push, risks violating bounded-memory core value. | Cap live UI table at 2,000 rows (matching `gui.py._max_tree_rows`) with FIFO eviction, and lazy-fetch bodies/stream pages with explicit byte/line limits and truncation indicators. |
| **Binding Web UI HTTP server to `0.0.0.0` or skipping auth/Origin checks** | "Access from phone/LAN" | Local Web UI exposes unredacted cookies, passwords, auth tokens, and `open-folder` / `Export HAR` actions! Huge security vulnerability. | Bind strictly to `127.0.0.1:0`, enforce per-launch random token + `Host`/`Origin` verification, and validate folder-open targets against configured `output_dir`/`capture_dir`. |
| **Enabling `Runtime.enable` / JS hooks in `main_chrome_cdp` (pure-CDP) mode** | Feature parity across modes | `main_chrome_cdp` explicitly exists to avoid `Runtime.enable` and script injection (anti-detection / `disable-devtool` sites). | Gate all Worker `Runtime.enable`, IDB hooks, CSSOM, and Web Vitals init scripts OFF when `browser_mode == "main_chrome_cdp"` and report `unsupported_pure_cdp` honestly in `capabilities`. |
| **Bumping `SCHEMA_VERSION` without updating `test_schema_v3_foundation.py` & `replay/loader.py`** | Nice round `4` for v4.0 | `recorder_tests/test_schema_v3_foundation.py` strictly asserts `SCHEMA_VERSION == 3` and rejects `4`. A gratuitous bump breaks compatibility unnecessarily if all new fields are additive/optional! | Decide explicitly in the schema phase: prefer keeping `SCHEMA_VERSION = 3` with additive optional fields + new `capabilities` keys (zero breakage for v3 replay/exporters), OR intentionally bump to `4` with full `validate_schema_version()` + test + doc migration in one atomic phase. |
| **Mutating live DOM during CSSOM / `adoptedStyleSheets` serialization** | Easy shortcut (`appendChild(<style>)`) | Alters app styling, fires `MutationObserver`, breaks layout/tests, and violates probe read-only guarantee. | Serialize rules purely into the HTML string output inside `DOM_SERIALIZER_JS` without touching the live DOM tree. |
| **Raw arbitrary filesystem path serving in Web UI** | Simple file viewer route | Allows `../../` traversal outside `captures/` to read any user file. | Route all artifact reads through `RecordingLoader.resolve_path()` (existing `SAF-06` canonical containment + symlink check). |
| **Modifying unrelated `gcode` / `gemini_code/` / `tests/` / `pyproject.toml`** | Repo cleanup temptation | Strictly forbidden by repo boundary constraint. | Leave all `gcode` files untouched. |
| **Auto-replaying new v4.0 streams (Web Vitals, CSSOM, IDB binary, Worker CDP)** | Full symmetry with capture | Out of scope per `PROJECT.md`: Strict Mock Mode replay must remain truthful rather than inventing speculative emulation. | Keep replay strictly honest (ignore purely diagnostic metadata like Web Vitals/provenance; warn on un-replayed streams if needed). |

---

## Feature Dependencies

```text
[Hardened HTTP/SSE Server (127.0.0.1 + token + Host/Origin)]
    ├──requires──> [AppConfig + BrowserManager + NetworkRecorder + StorageManager + finalize_capture_session]
    ├──enables───> [Header Bar & Lifecycle Controls]
    ├──enables───> [Chrome Remote-Debugging Banner]
    ├──enables───> [6-Chip KPI Strip] <──reads── [BrowserManager.get_stream_counters() + StorageManager.stats + dedup_bytes_saved]
    ├──enables───> [Dual Theme Shell & 6-Icon Rail]
    ├──enables───> [Settings View] ──mutates copy of──> [AppConfig]
    ├──enables───> [Export HAR Button] ──uses──> [har_exporter.export_capture_to_har()]
    ├──enables───> [Filterable Network Table + Request Inspector]
    │                  ├──enhanced by──> [CDP Response Provenance & extraInfo Wire Headers]
    │                  ├──enhanced by──> [Timing Waterfall (timing.jsonl + Web Vitals)]
    │                  └──enhanced by──> [Dedup Badge]
    ├──enables───> [Streams View] <──enhanced by── [Worker/SW CDP Network + Runtime]
    ├──enables───> [Storage View] <──enhanced by── [Cache Storage Bodies] + [IDB Binary & Mutations]
    ├──enables───> [Console View] <──enhanced by── [Worker/SW Runtime console/exceptions]
    └──enables───> [Media View] ──uses──> [screencast_exporter.py] + [screenshots.jsonl] + [downloads.jsonl]

[Extended Dedup (request_bodies/, websocket/, indexeddb/)]
    ├──request_bodies/──requires──> [PersistenceWorker._req_body_path_redirect] + [StorageManager._dedup_request_bodies]
    ├──websocket/──────uses───────> [StorageManager._dedup_websocket] (WS frame path already set from res.path!)
    └──indexeddb/──────uses───────> [StorageManager._DEDUP_STREAM_SUBDIRS += "indexeddb"] (per-subdir isolated!)

[Open-Folder / Artifact Reader]
    └──requires──> [replay.loader.RecordingLoader.resolve_path()] (SAF-06 containment)

[Web UI Visual Polish] ──conflicts with──> [Redacting Authorization header (mockup error)]
[Worker/IDB/CSSOM/WebVitals Probes] ──conflicts with──> [main_chrome_cdp (pure CDP, no Runtime.enable)]
```

### Critical Dependency Notes

1. **`request_bodies/` dedup requires `PersistenceWorker` redirect mapping:**  
   In `network_recorder.py:1249`, `txn.post_data_file` is pre-populated with `predict_request_body_path(pw_id)` *before* the `WriteTask("request_body", ...)` executes. If `save_request_body()` returns an earlier canonical path on a dedup hit, `manifest.jsonl` would point to a nonexistent file unless `PersistenceWorker` stores `_req_body_path_redirect[predicted_rel] = actual_rel` and remaps `txn.post_data_file` during `finalize_transaction` (same pattern as `_staged_resources`).
2. **`websocket/` and `indexeddb/` dedup do NOT need redirects:**  
   `persistence_worker.py` sets `frame_snap.payload_file = res.path` (line 539) and `record[path_field] = res.path` (line 586) *after* `StorageManager` returns.
3. **`extraInfo` wire headers require correlation buffer bounds:**  
   `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` can fire out of order relative to `requestWillBeSent` / `responseReceived` (and for redirected/cached/failed requests). Buffer orphan extraInfo entries in a bounded FIFO/LRU dict keyed by `requestId` so memory cannot leak.
4. **Worker CDP `Network` + `Runtime` MUST bypass `main_chrome_cdp`:**  
   Guard behind `self.browser_mode != "main_chrome_cdp"` and `self.cfg.enable_worker_capture`. Also use `flatten: True` (already enabled on `Target.setAutoAttach` in `browser_manager.py:2147`) and track/clean up worker `sessionId` state on `Target.detachedFromTarget`.
5. **CSSOM / `adoptedStyleSheets` & `IDB` hooks require `DOM_SERIALIZER_JS` / `storage_probes.py` test compatibility:**  
   Ensure `DOM_SERIALIZER_JS` keeps producing valid HTML with existing `<template shadowrootmode="open|closed">` output so `test_shadow_dom_and_spa_snapshots.py` continues passing; emit adopted/CSSOM sheets in clearly tagged `<style data-recorder-adopted>` / `<style data-recorder-cssom>` elements.
6. **Docs sync should run LAST:**  
   Updating `README.md`, `SKILL.md`, and `config.py` docstring after the Web UI, capture-gap flags, and extended dedup land guarantees zero doc drift on newly introduced CLI flags, `capabilities` keys, or launch commands.

---

## v4.0 MVP / Phasing Recommendation

### Core Must-Ship (v4.0 P1)

- [ ] **Extended dedup** (`request_bodies/` with `PersistenceWorker` redirect, `websocket/`, `indexeddb/`) — small, high-impact disk savings, zero UI dependency.
- [ ] **Capture-gap upgrades** (CDP response provenance + `extraInfo` wire headers, Worker/SW CDP `Network` + `Runtime`, `Cache Storage` bodies, `IndexedDB` binary/mutations, `adoptedStyleSheets`/CSSOM, Web Vitals) — closes all remaining browser blind spots so the new Inspector has rich data to display!
- [ ] **Hardened Local Web UI backend** (stdlib `ThreadingHTTPServer` on `127.0.0.1:0`, token + `Host`/`Origin` guards, SSE stream, safe `open-folder`, `Export HAR`, Chrome `--app=` launcher with fallback, preserving `gui.py` untouched).
- [ ] **Modern Web UI frontend (Light Hybrid + VS Code Dark Modern)** — Header bar, 6-icon rail, 6-chip KPI strip, Chrome onboarding banner, filterable Network table + live unredacted **Request Inspector** (`Headers | Body | Timing | TLS`), `Streams`, `Storage`, `Console`, `Media`, and `Settings` (incl. `enable_dedup`, screencast, all toggles/limits).
- [ ] **Docs sync** (`config.py` docstring, `README.md`, `SKILL.md`).

### Nice-to-Have Inside v4.0 (P2)

- [ ] Open historical `captures/<session>` folder in read-only Inspector mode (via `RecordingLoader`).
- [ ] Copy-as-cURL / Copy Header / Copy Body helpers in Request Inspector.
- [ ] `extraInfo` wire-header diff badge & `dedup` artifact badge in Inspector.
- [ ] `Export Video` (`ffmpeg`) button in `Media` tab via `screencast_exporter.py`.

### Defer to v4.1+ (P3)

- [ ] Full Playwright/CDP trace export or HAR timing parity for non-HTTP streams.
- [ ] Side-by-side capture session diff viewer.
- [ ] Formal deprecation/removal of legacy Tkinter `gui.py` (only after Web UI is battle-tested across Windows/macOS/Linux).

---

## Feature Prioritization Matrix

| Feature | User Value | Implementation Cost | Priority | Primary Existing Modules Touched |
|---------|------------|---------------------|----------|----------------------------------|
| Hardened localhost HTTP/SSE server + `--app=` launcher | HIGH | MEDIUM | P1 | `config.py`, `network_recorder.py`, `browser_manager.py`, `storage.py`, `har_exporter.py`, new `webui/` |
| Header bar, dual themes, 6-icon rail, 6-chip KPI strip, Chrome banner | HIGH | MEDIUM | P1 | new `webui/` static assets |
| Filterable Network table + unredacted Request Inspector (`Headers\|Body\|Timing\|TLS`) | HIGH | MEDIUM | P1 | new `webui/`, `models.py`, `replay/loader.py` |
| `Streams`, `Storage`, `Console`, `Media`, `Settings` views | HIGH | MEDIUM | P1 | new `webui/`, `screencast_exporter.py`, `browser_manager.py` |
| CDP response provenance & `extraInfo` wire headers | HIGH | MEDIUM | P1 | `browser_manager.py`, `network_recorder.py`, `models.py`, `har_exporter.py` |
| Worker / Service Worker CDP `Network` + `Runtime` | HIGH | HIGH | P1 | `browser_manager.py`, `config.py`, `storage.py` |
| `Cache Storage` response body capture | MEDIUM | MEDIUM | P1 | `storage_probes.py`, `browser_manager.py`, `config.py` |
| `IndexedDB` binary & mutation upgrades | MEDIUM | HIGH | P1 | `storage_probes.py`, `browser_manager.py`, `config.py` |
| `adoptedStyleSheets` / CSSOM serialization | MEDIUM | MEDIUM | P1 | `browser_manager.py` (`DOM_SERIALIZER_JS`), `config.py` |
| Expanded Web Vitals (FCP/LCP/CLS/longtask/mark/measure) | MEDIUM | LOW | P1 | `timing_probes.py`, `browser_manager.py` |
| Extended dedup (`request_bodies/`, `websocket/`, `indexeddb/`) | HIGH | LOW–MED | P1 | `storage.py`, `persistence_worker.py` |
| Docs sync (`config.py`, `README.md`, `SKILL.md`) | MEDIUM | LOW | P1 | `config.py`, `README.md`, `SKILL.md` |
| Open past capture dir (read-only Inspector) | HIGH | MEDIUM | P2 | `replay/loader.py`, new `webui/` |
| Copy-as-cURL / `dedup` badge / `extraInfo` diff badge | MEDIUM | LOW | P2 | new `webui/` |
| In-UI `ffmpeg` screencast export button | LOW | LOW | P2 | `screencast_exporter.py`, new `webui/` |

---

## Competitor Feature Comparison

| Feature | Chrome DevTools | mitmproxy web | Browser Recorder v4.0 |
|---------|----------------|---------------|-----------------------|
| Dual theme (Light + VS Code Dark) | Yes (custom) | Light only | Yes (pixel-faithful Light Hybrid + VS Code Dark Modern) |
| Full unredacted capture persisted to disk | Manual HAR export | Flow dump | Yes (automatic JSONL + SHA-256 dedup artifacts) |
| Offline Strict Mock Mode replay | No | Partial (server replay) | Yes (`replay_cli.py`, zero TCP verified) |
| Worker / SW network + console | Yes | Network only (no console) | Yes (CDP flattened sessions, gated off pure-CDP) |
| DOM + Shadow DOM + CSSOM snapshots | Live only | No | Yes (persisted HTML with Shadow DOM + CSSOM) |
| Storage (WebStorage + IDB binary/mut + Cache bodies + cookies) | Live view | No | Yes (persisted & bounded) |
| Extra Python / Node deps | Built-in | Heavy Python deps | Zero new deps (stdlib HTTP/SSE + vanilla JS) |
| Main Chrome profile attach (logins/cookies) | Built-in | Requires CA cert install | Yes (`chrome://inspect/#remote-debugging`, no CA install) |

---

## Sources

- `.planning/PROJECT.md` — v4.0 milestone goals, validated v1.0–v3.0 baseline, Out of Scope & data policy
- `.planning/design/v4-light-hybrid.jpg` — approved Light Hybrid layout reference (flagged `Authorization` dot-masking conflict)
- `.planning/design/v4-vscode-dark.jpg` — approved VS Code Dark Modern layout reference
- `gui.py` — existing Tkinter controls, `_V2_TOGGLE_SPECS`, `_max_tree_rows = 2000`, async stop/new-session, HAR export, onboarding banner
- `config.py` — `AppConfig` fields, Chrome discovery helpers, outdated docstring lines 123–124
- `models.py` — `SCHEMA_VERSION = 3`, `TransactionState`, `WebSocketState`, `ResourceRecord`, `tls_security_details`
- `storage.py` — `_DEDUP_STREAM_SUBDIRS`, `_resolve_dedup_hit()`, `save_resource()`, `save_request_body()`, `save_websocket_frame()`, `dedup_hits` / `dedup_bytes_saved`
- `persistence_worker.py` — `stage_resource` / `finalize_transaction` / `request_body` / `ws_frame` / `stream_artifact` write paths (verified why `request_bodies/` needs a redirect map and `websocket/`/`indexeddb/` do not)
- `browser_manager.py` — `DOM_SERIALIZER_JS`, `_on_cdp_target_attached()` (lifecycle-only today), `get_stream_counters()`, `apply_capabilities()`, `_capture_indexeddb()`, `_capture_cache_storage()`
- `network_recorder.py` — `attach_cdp_response()` (missing provenance fields & `extraInfo` handlers), `_submit_request_body()` / `_persist_fallback_request_body()`
- `storage_probes.py` — `WEB_STORAGE_HOOK_JS`, `INDEXEDDB_SNAPSHOT_JS` (binary stubs only), `CACHE_STORAGE_SNAPSHOT_JS` (metadata only)
- `timing_probes.py` — `TIMING_SNAPSHOT_JS` (`navigation` + `resource` only), `ENV_METADATA_JS`
- `har_exporter.py` & `screencast_exporter.py` — existing read-only exporters built on `replay.loader.RecordingLoader`
- `recorder_tests/test_schema_v3_foundation.py` — strict `SCHEMA_VERSION == 3` assertion (verified schema bump impact)
- `README.md` & `SKILL.md` — current docs baseline missing v3.0 Phases 13–17 and v4.0

---
*Feature research for: Browser Recorder v4.0 Modern GUI & Full-Fidelity Capture*  
*Researched: 2026-12-25*
