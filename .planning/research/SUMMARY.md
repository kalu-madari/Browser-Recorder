# Project Research Summary

**Project:** Browser Recorder v4.0
**Domain:** Zero-dependency local desktop-grade Web UI + full-fidelity Chromium/CDP browser session recording & extended deduplication
**Researched:** 2026-12-25
**Confidence:** HIGH

## Executive Summary

Browser Recorder v4.0 upgrades an already-validated v3.0 Python/Playwright capture-and-replay engine with (1) a modern local Web UI matching approved Light Hybrid and VS Code Dark Modern designs, (2) the remaining browser-layer capture upgrades (Worker/Service Worker CDP `Network`+`Runtime`, CDP `extraInfo` wire headers & response provenance, `Cache Storage` bodies, `IndexedDB` binary/mutations, `adoptedStyleSheets`/CSSOM, and expanded Web Vitals), and (3) v3.0 backlog polish (extended SHA-256 deduplication for `request_bodies/`, `websocket/`, and `indexeddb/`, plus docs/docstring sync). All four research tracks converge on a **zero-new-runtime-dependency** architecture: Python stdlib `http.server.ThreadingHTTPServer` + Server-Sent Events (`text/event-stream`) + vanilla HTML5/CSS3/ES6+ static assets launched in a Chrome/Edge `--app=` window (with Playwright Chromium and `webbrowser.open()` fallbacks), preserving legacy Tkinter (`gui.py`) intact under `--tk` fallback.

The recommended approach centers on **controller extraction, additive sidecars, and strict boundary preservation**. Session lifecycle orchestration currently embedded in `gui.py` is extracted into a UI-agnostic `SessionController` + metadata-only `InspectorRingBuffer` (`maxlen=2000`) feeding both the SSE hub and lazy disk-backed Request Inspector. All new capture artifacts flow exclusively through the existing bounded `PersistenceWorker` (`stream_jsonl` / `stream_artifact`) with explicit byte/count caps. Crucially, research recommends **keeping `SCHEMA_VERSION = 3`** with strictly additive optional fields and capability flags in `session.json["capabilities"]`, ensuring zero breakage for `replay/`, `har_exporter.py`, and locked v3.0 contract tests.

Several high-severity empirical discoveries shape the roadmap directly:
- **Playwright `1.65.2` worker CDP constraint:** Flattened (`flatten: True`) child-session routing does **not** work via Playwright Python's public `CDPSession` (lacks `sessionId` param and drops child events), and Chromium rejects browser-level `setAutoAttach(flatten=False)`. The empirically verified zero-new-dep solution uses **non-flattened** page-level `Target.setAutoAttach(flatten=False)` for dedicated workers and a **dedicated browser-level CDP session** running `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)` for Service/Shared Workers, isolated inside a new `worker_cdp.py` sidecar.
- **Data fidelity & silent bugs caught in existing code:** `network_recorder.py:_snapshot_txn()` currently **omits `tls_security_details`** (would leave the new TLS Inspector tab empty); `network_recorder.py:1079` overwrites `pending_cdp[request_id]` across redirect hops (would swap `extraInfo` headers on `302 -> 200`); and `request_bodies/` dedup requires a `PersistenceWorker._req_body_resolved_paths` causal remap because `txn.post_data_file` is pre-predicted before disk write.
- **Security & data-policy alignment:** Because Browser Recorder intentionally stores **full unredacted** passwords, cookies, tokens, and bodies (note: the dot-masked `Authorization: Bearer ••••••••` drawn in `v4-light-hybrid.jpg` **conflicts** with project policy and must be rendered unredacted), the loopback Web UI must enforce `127.0.0.1:0`, `allow_reuse_address = False` (Windows), per-launch `#token=...` -> `HttpOnly; SameSite=Strict` cookie exchange, strict `Host`/`Origin`/`Sec-Fetch-Site` validation, CSP, `textContent`-only Inspector rendering (`<iframe sandbox="">` for HTML preview), and `RecordingLoader.resolve_path()` containment on every file/folder endpoint.

---

## Key Findings

### Recommended Stack

See [STACK.md](STACK.md) for full details and empirical verification logs. Zero packages are added to `requirements.txt`, `requirements.lock` (locked at `playwright==1.65.2`, `greenlet==3.5.6`), or `requirements-dev.txt` (`websockets==15.0.1` stays strictly dev-only).

**Core technologies:**
- **Python stdlib `http.server.ThreadingHTTPServer` (`daemon_threads=True`, `allow_reuse_address=False`)** — Loopback `127.0.0.1:0` REST + static asset server; zero deps and safe ephemeral binding on Windows.
- **Server-Sent Events (`text/event-stream` over HTTP/1.1)** — Unidirectional live push for KPIs, requests, state, and Chrome debug banner; simpler and more reliable than hand-rolled RFC 6455 WebSockets over stdlib.
- **Vanilla HTML5 / CSS3 custom properties / ES6+ modules (`web_ui/static/`)** — Zero bundler/Node/npm step, 100% offline-ready, instant `data-theme="light|dark"` switching.
- **Chrome/Edge `--app=` launcher (dedicated ephemeral UI `--user-data-dir`)** — Native-feeling window reusing `config.find_chrome_executable()` (adding missing `msedge` support on macOS/Linux and Windows `winreg`), falling back to Playwright Chromium then `webbrowser.open()`.
- **Playwright `1.65.2` `CDPSession` (non-flattened `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`)** — Live-verified worker & Service Worker `Network.*` + `Runtime.*` routing with zero new deps.
- **Native browser Web APIs (`caches`, `indexedDB`, `CSSStyleSheet.cssRules`, `PerformanceObserver({buffered: true})`)** — Bounded in-page probes inside `storage_probes.py`, `timing_probes.py`, and `DOM_SERIALIZER_JS`.
- **Stdlib `secrets`, `hmac`, `hashlib.sha256`, `threading.RLock`, `os.replace`** — Per-launch auth token, constant-time validation, and safe per-subdir SHA-256 deduplication reusing `StorageManager._resolve_dedup_hit()`.

**Explicitly avoided:** FastAPI/Flask/uvicorn/aiohttp, runtime `websockets`, Electron/pywebview/Tauri, React/Vite/Node builds, `SimpleHTTPRequestHandler`, `shell=True`, `allow_reuse_address=True` on Windows, `Runtime.enable` in `main_chrome_cdp`, and touching `gcode`/`gemini_code/`/`pyproject.toml`.

### Expected Features

See [FEATURES.md](FEATURES.md) for full prioritization matrix and competitor comparison.

**Must have (table stakes — v4.0 P1):**
- **Hardened localhost HTTP/SSE backend** — `127.0.0.1:0`, token auth (`#token=...` -> `HttpOnly; SameSite=Strict` cookie), `Host`/`Origin`/`Sec-Fetch-Site` guards, CSP, safe `open-folder`, background `Export HAR`, Chrome `--app=` launcher with fallback.
- **Header bar, dual themes & 6-icon rail** — Exact Light Hybrid & VS Code Dark Modern tokens (`localStorage`-persisted, zero flash), mode dropdown (`main_chrome` / `isolated` / `main_chrome_cdp`), clickable `captures/<date>`, `☀ | ☾` toggle, `Launch` / `New` / `Start` / `■ Stop · MM:SS` / `Export HAR`, Chrome `chrome://inspect/#remote-debugging` onboarding banner, and rail (`Network`, `Streams`, `Storage`, `Console`, `Media`, `Settings`).
- **6-chip KPI strip & filterable Network table (2,000-row ring buffer)** — `Requests`, `Failed`, `WS/SSE`, `Console`, `Storage`, `Dedup Saved` chips (with click-to-navigate/filter) + text search, quick filter pills (`All`, `Fetch`, `Doc`, `WS/SSE`, `Errors`), Method/Status pills, eviction indicator.
- **Live unredacted Request Inspector (`Headers | Body | Timing | TLS`)** — Wire `extraInfo` + parsed headers (**unredacted**, no `••••` dot-masking), lazy disk-read body preview (1 MiB cap + truncation badge + JSON formatting), segmented timing waterfall (`DNS/TCP/TLS/Send/TTFB/Download`), TLS cert details + CDP response provenance.
- **Full `Streams`, `Storage`, `Console`, `Media`, and `Settings` views** — Real lazy-loaded viewers backed by `RecordingLoader.resolve_path()`; `Settings` covers all v3.0 toggles, `enable_dedup`, screencast, and new v4.0 capture-gap toggles (locked during `RECORDING`/`DRAINING`).
- **Capture-gap upgrades** — Worker/SW CDP `Network` + `Runtime` (gated off `main_chrome_cdp`), CDP response provenance + `extraInfo` wire headers, bounded `Cache Storage` response bodies (skip opaque), `IndexedDB` binary & live mutation hooks, `adoptedStyleSheets`/CSSOM serialization (read-only), expanded Web Vitals (`paint`/FCP, LCP, CLS, `longtask`, `mark`, `measure`).
- **Extended dedup & docs sync** — `request_bodies/` (with path redirect reconciliation), `websocket/` (keyed `(digest, is_text)`), `indexeddb/` (and `cache_storage_bodies/`); update stale `config.py` docstring, `README.md`, and `SKILL.md`.
- **Legacy Tkinter fallback preserved** — Keep `gui.py` intact under `--tk` so `test_gui_async_ux.py` and `test_gui_v3_controls.py` stay green.

**Should have (high-value differentiators — v4.0 P2):**
- Read-only historical capture browser (`captures/<session>` opened via `RecordingLoader`).
- Copy-as-cURL / Copy Header / Copy Body helpers in Request Inspector.
- `extraInfo` wire-header diff badge & `dedup` artifact pill + Worker/SW origin badge in Network table.
- In-UI `ffmpeg` Screencast Export trigger on `Media` tab via `screencast_exporter.py` (with missing-`ffmpeg` hint).

**Defer (v4.1+ / P3):**
- Non-HTTP stream HAR/trace parity, side-by-side session diff viewer, and formal deprecation/removal of legacy Tkinter `gui.py`.

**Policy conflict resolved:** `v4-light-hybrid.jpg` depicts `Authorization: Bearer ••••••••` (dot-masked). Per `PROJECT.md` / `config.py` data policy, **both** themes must render full **unredacted** values (CSS wrap/ellipsis + copy/expand button permitted; dot-masking forbidden).

### Architecture Approach

See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams, API endpoints, lock ordering, and queue bounds.

The architecture extracts lifecycle state out of `gui.py` into a thin controller and isolates high-risk CDP worker multiplexing into a dedicated sidecar while keeping `browser_manager.py` (already 4,361 lines) minimal and `replay/` untouched.

**Major components:**
1. **`session_controller.py` (new)** — UI-agnostic owner of `Launch`/`Start`/`Stop`/`New`/`Export HAR`/`open_capture_dir`, `AppConfig` copy management, and `InspectorRingBuffer` (`deque(maxlen=2000)`, metadata only — never raw body bytes).
2. **`web_ui/` package (new)** — `server.py` (`ThreadingHTTPServer` on `127.0.0.1:0`), `security.py` (token, `Host`/`Origin`/`Sec-Fetch-Site`, CSP, realpath containment), `sse.py` (bounded per-client `Queue(maxsize=512)`, drop-oldest + `resync`, zero locks held during socket I/O), `launcher.py` (Chrome/Edge `--app=` + dedicated UI profile + fallbacks), `inspector.py` (lazy disk read via `RecordingLoader.resolve_path()`, 1 MiB preview cap, `202 pending` flush-race guard), and `static/` (zero-build ES modules).
3. **`worker_cdp.py` (new)** — Owns page-level `Target.setAutoAttach(flatten=False)` for dedicated workers and a **dedicated browser-level CDP session** (separate from `BrowserManager._browser_cdp_session`, which Stop clears!) running `Target.setDiscoverTargets` + `Target.getTargets()` + `Target.attachToTarget(flatten=False)` for Service/Shared Workers. Routes exclusively to `workers.jsonl` — zero leakage into `NetworkRecorder.pending_cdp`.
4. **`network_recorder.py` + `models.py` (modified)** — Adds optional `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, and `response_provenance` (incl. compact CDP `timing` milestones for waterfall rendering) while **keeping `SCHEMA_VERSION = 3`**. Adds bounded `_pending_extra_req`/`_pending_extra_resp` FIFO caches (4,096 max) with hop-aware redirect handling, and **fixes `_snapshot_txn()` to copy `tls_security_details` + new fields** across all 4 `TransactionState(...)` construction sites.
5. **`storage.py` + `persistence_worker.py` (modified)** — Reuses `_resolve_dedup_hit()` with isolated per-subdir maps for `indexeddb/`, `cache_storage_bodies/` (both added to `_DEDUP_STREAM_SUBDIRS`), `websocket/` (keyed `f"{digest}:{'txt' if is_text else 'bin'}"`), and `request_bodies/` (paired with `PersistenceWorker._req_body_resolved_paths` to rewrite `txn.post_data_file` in `finalize_transaction`).
6. **`storage_probes.py` + `timing_probes.py` + `DOM_SERIALIZER_JS` (modified)** — Bounded Cache Storage bodies (skip opaque, stream-capped), IDB binary artifacts (read after cursor completes) + non-blocking live mutation hooks, read-only `adoptedStyleSheets`/CSSOM serialization (per-sheet `try/catch`), and buffered `PerformanceObserver` Web Vitals.

**Design reconciliations (across the 4 research files):**
- **Worker CDP transport:** Supersedes `FEATURES.md`'s initial mention of `flatten=True` with `STACK.md`/`ARCHITECTURE.md`'s live-verified `flatten=False` solution (page auto-attach for dedicated workers + dedicated browser `attachToTarget` for SW/Shared Workers).
- **Package & artifact naming:** Use `web_ui/` (Python package matching repo conventions) and `cache_storage_bodies/` (cleanly separated from `cache_storage.jsonl` in `_DEDUP_STREAM_SUBDIRS`).
- **Inline body preview cap:** Standardize on `1 MiB` (configurable) with explicit truncation metadata and full-artifact download path.

### Critical Pitfalls

See [PITFALLS.md](PITFALLS.md) for the complete checklist, recovery strategies, and integration gotchas.

1. **Playwright `1.65.2` `CDPSession` drops flattened worker events (P1/P2)** — Never use `flatten=True` with `Target.sendMessageToTarget` or pass `sessionId` to `cdp.send()`. Use `worker_cdp.py`'s non-flattened dual-scope routing with `waitForDebuggerOnStart=False` (zero deadlock risk), deduplicate SWs by `targetId`, skip `chrome-extension://` noise, cap sessions (64) & inflight requests (256), and strictly bypass `Runtime.enable` in `main_chrome_cdp` (`test_pure_cdp_mode.py`).
2. **`extraInfo` arrival-order races & redirect `requestId` reuse (P3)** — Chromium reuses `requestId` across 301/302/307 hops and emits `*ExtraInfo` out of order. Track per-hop state `(request_id, hop_index)` advancing on `redirectResponse`, buffer orphan `*ExtraInfo` in bounded FIFO dicts cleared on `seal_and_flush()` / `prepare_next_session()`, and preserve newline-joined multi-value `Set-Cookie` headers unredacted.
3. **Local Web UI security traps (P4)** — Binding `127.0.0.1` alone does not prevent DNS rebinding, CSRF, stored XSS from unredacted captured payloads, or path traversal. Enforce `Host` allowlist, `Origin`/`Sec-Fetch-Site` check, `#token=...` -> `HttpOnly; SameSite=Strict` cookie + `hmac.compare_digest`, `allow_reuse_address=False`, strict CSP, `textContent`-only rendering (`<iframe sandbox="">` for HTML preview), and `RecordingLoader.resolve_path()` / `realpath`+`commonpath` containment (never `shell=True`).
4. **Dangling `post_data_file` pointers in `request_bodies/` dedup (P5)** — `NetworkRecorder._submit_request_body()` pre-predicts `post_data_file` before `save_request_body()` runs. Without `PersistenceWorker._req_body_resolved_paths` rewriting `txn.post_data_file` in `finalize_transaction`, dedup breaks `manifest.jsonl` and `replay/loader.py` (`MissingBinaryBody`). Also leave `pure_cdp_client.py` un-deduped or reconcile its predicted paths, guard 0-byte frames (`dedup_bytes_saved += 0`), and keep per-subdir maps isolated.
5. **Browser probe hazards (P6)** — Skip opaque `Cache Storage` responses (`resp.type === "opaque"`), cap via streaming `getReader()` + chunked Base64 (never `String.fromCharCode(...largeArr)`, avoids V8 stack overflow). Never `await` inside an `IDBObjectStore` hook or `openCursor()` loop (causes `TransactionInactiveError`); close DBs on `onversionchange`. Wrap every `sheet.cssRules` in `try/catch` (`SecurityError`) and never mutate the live DOM. Use `PerformanceObserver({buffered: true})` (wrapped per type) and flush on `pagehide`/`visibilitychange`.
6. **Windows `--app=` zombie lifecycle & Inspector memory blowups (P7)** — Existing Chrome/Edge absorbs `--app=` launches and exits immediately with code 0; never tie server shutdown to `Popen.wait()`. Use a dedicated UI `--user-data-dir`, explicit Quit + `/api/shutdown` + configurable SSE grace timer, `daemon_threads=True`, metadata-only `InspectorRingBuffer`, and lazy disk reads that close handles immediately (Windows `os.replace()` safety).
7. **Existing locked test-contract friction** — Plan intentional updates alongside owning phases for `test_config_honesty.py` (exact `AppConfig` field count & `_EXPECTED_COMMITTED_FIELDS`), `test_deduplication.py` (currently asserts `idb`/`req`/`ws` are NOT deduped and `"enable_dedup" not in gui_src`), `test_phase5_repo_gates.py` (minimal lockfile & LF-ended doc tokens), and `test_record_cli_contract.py` (`schema_version == 3`).

---

## Implications for Roadmap

Based on dependencies across data layer, CDP protocol risk, browser probes, UI shell, and locked contract tests, a **5-phase roadmap** minimizes risk and eliminates mockup stubs:

### Phase 1: Data Layer — Extended Dedup, `extraInfo`/Provenance & `_snapshot_txn()` Fix
**Rationale:** Every downstream component (Request Inspector `Headers | Timing | TLS` tabs, `har_exporter.py`, and Phase 3 storage artifacts) consumes `TransactionState` provenance and per-subdir dedup. Pure Python unit/integration tests with zero UI or CDP-worker risk.
**Delivers:**
- `models.py`: optional `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `response_provenance` (keep `SCHEMA_VERSION = 3`).
- `network_recorder.py`: bounded `_pending_extra_req`/`_pending_extra_resp` caches, hop-aware `(request_id, hop_index)` redirect handling, `attach_cdp_request_extra_info()` / `attach_cdp_response_extra_info()`, provenance + compact CDP timing extraction, 4 `TransactionState(...)` sites updated, and **`_snapshot_txn()` bugfix copying `tls_security_details` + new fields**.
- `browser_manager.py`: subscribe page `CDPSession` to `Network.requestWillBeSentExtraInfo` / `Network.responseReceivedExtraInfo`.
- `storage.py` + `persistence_worker.py`: `_DEDUP_STREAM_SUBDIRS += {"indexeddb", "cache_storage_bodies"}`, `_dedup_websocket` keyed `(digest, is_text)`, `_dedup_request_bodies` + **`_req_body_resolved_paths` causal remap** (0-byte, symlink, missing-file safe; `pure_cdp_client.py` checked/guarded).
- `config.py`: new v4.0 toggles/caps + stale docstring fix (update `test_config_honesty.py` and `test_deduplication.py` atomically).
**Addresses:** CDP response provenance & `extraInfo`, extended dedup (`request_bodies/`, `websocket/`, `indexeddb/`), `config.py` docstring fix.
**Avoids:** Pitfall 3 (redirect/ordering races), Pitfall 5 (dangling `post_data_file` & cross-subdir collisions), silent missing `tls_security_details`.

### Phase 2: Worker & Service Worker CDP Routing (`worker_cdp.py`)
**Rationale:** Highest protocol-risk item isolated into its own cohesive module and verified live against real headless Chromium before UI integration.
**Delivers:**
- `worker_cdp.py`: non-flattened page `Target.setAutoAttach(flatten=False)` for dedicated workers + **dedicated browser-level CDP session** (`Target.setDiscoverTargets` + `Target.getTargets()` + `Target.attachToTarget(flatten=False)`) for Service/Shared Workers.
- `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` JSON-RPC multiplexer with bounded sessions (64), inflight maps (256), `targetId` deduplication, `waitForDebuggerOnStart=False`, clean `Target.detachedFromTarget` eviction, and graceful fallback if a future Chromium removes non-flat page auto-attach.
- Bounded `kind="network"` / `"console"` / `"lifecycle"` records emitted strictly to `workers.jsonl` via `PersistenceWorker` (zero leakage into `NetworkRecorder.pending_cdp`), gated off in `main_chrome_cdp` mode.
- Dynamic `capabilities["worker_cdp_network"]` reporting.
**Uses:** Verified Playwright `1.65.2` non-flattened `CDPSession` pattern.
**Implements:** `WorkerCDPRouter` sidecar component.
**Avoids:** Pitfall 1 (dropped flattened events), Pitfall 2 (recursion, deadlocks, duplicate SW events, `main_chrome_cdp` violation, `_browser_cdp_session` Stop-clearing bug).

### Phase 3: Browser-Layer Capture Upgrades (`Cache Storage` Bodies, `IndexedDB` Binary/Mutations, CSSOM, Web Vitals)
**Rationale:** Independent of Web UI and directly reuses Phase 1's `indexeddb/` + `cache_storage_bodies/` dedup and `PersistenceWorker` `"stream_artifact"` / `"stream_jsonl"` tasks. Populates rich real data for `Storage`, `Timing`, and `DOM` views before Phase 4 builds the UI.
**Delivers:**
- `storage_probes.py` + `browser_manager.py`: bounded `Cache Storage` body capture (skip opaque, `resp.clone()` + bounded stream reader, chunked Base64, `cache_storage_bodies/` artifacts); `IndexedDB` bounded binary capture (second-pass read outside cursor!) + non-blocking idempotent `INDEXEDDB_HOOK_JS` mutations (`add`/`put`/`delete`/`clear`/`createObjectStore`/`deleteObjectStore`, `onversionchange` close guard).
- `DOM_SERIALIZER_JS`: read-only `document.adoptedStyleSheets`, `ShadowRoot.adoptedStyleSheets` (open + tracked closed), and dynamic empty-`<style>` CSSOM `cssRules` serialization with per-sheet `try/catch` (`SecurityError`) and byte cap.
- `timing_probes.py`: `WEB_VITALS_OBSERVER_JS` (`PerformanceObserver({buffered: true})` for `paint`/FCP, `largest-contentful-paint`, `layout-shift` with `hadRecentInput`, `longtask`, `mark`, `measure`) flushed on `load`/`visibilitychange`/`pagehide`/Stop, deduped in `BrowserManager`.
- Guard all JS hooks/probes OFF in `main_chrome_cdp`; advertise `capabilities` honestly.
**Addresses:** All remaining browser-layer capture gaps.
**Avoids:** Pitfall 6 (opaque bodies, RAM/stack blowup, `TransactionInactiveError`, `SecurityError`, missed buffered LCP/CLS).

### Phase 4: `SessionController` + Hardened Local Web UI (`web_ui/`) + `main.py` Integration
**Rationale:** With **every** capture field (`extraInfo`, provenance, `tls_security_details`, per-request timing milestones, worker network/console, Cache Storage bodies, IDB binary/mutations, Web Vitals, dedup counters) already live on disk and in `ui_event_queue`, the Web UI builds against real data end-to-end with zero stubs.
**Delivers:**
- `session_controller.py`: extracted UI-agnostic lifecycle controller + metadata-only `InspectorRingBuffer` (`maxlen=2000`).
- `web_ui/{server,security,sse,launcher,inspector}.py`: stdlib `ThreadingHTTPServer` (`127.0.0.1:0`, `allow_reuse_address=False`, `daemon_threads=True`), `#token=...` -> `HttpOnly; SameSite=Strict` cookie auth, `Host`/`Origin`/`Sec-Fetch-Site`/CSP enforcement, bounded SSE hub (`Queue(512)` drop-oldest + `resync`), lazy disk body reader (`RecordingLoader.resolve_path()`, 1 MiB preview cap, `202 pending` guard), safe `open-folder`, background `Export HAR`, Chrome/Edge `--app=` launcher (dedicated UI profile + macOS/Linux `msedge` fix in `config.py` + Playwright Chromium / `webbrowser.open()` fallbacks).
- `web_ui/static/*`: Light Hybrid + VS Code Dark Modern themes (full **unredacted** values, no dot-masking), header bar & Chrome debug banner, 6-icon rail, 6-chip KPI strip (click-to-filter), filterable Network table, Request Inspector (`Headers | Body | Timing | TLS` + P2 Copy-as-cURL / `dedup` & `extraInfo` badges), `Streams`, `Storage`, `Console`, `Media` (optional P2 `ffmpeg` export button), `Settings` (incl. `enable_dedup` & v4.0 toggles), and P2 read-only historical capture dir loader if scoped in.
- `main.py`: Web UI default with `--tk` legacy Tkinter fallback (`gui.py` preserved intact).
**Uses:** Stdlib HTTP/SSE, vanilla HTML/CSS/JS, `config.py` cross-platform browser discovery.
**Avoids:** Pitfall 4 (DNS rebinding, CSRF, XSS, path traversal, Windows `SO_REUSEADDR`) and Pitfall 7 (Windows `--app=` handoff zombie lifecycle, Inspector RAM blowup, SSE slow-consumer leaks, open file handles).

### Phase 5: CLI Parity, Optional HAR Polish, Docs Sync & Full Regression Verification
**Rationale:** Closing phase aligns CLI/exporters/documentation with shipped reality last so zero doc drift occurs, and verifies every CI gate across Windows Python `3.10`/`3.12`.
**Delivers:**
- `record_cli.py`: CLI flags for new v4.0 capture-gap config fields.
- `har_exporter.py` (optional, backward-compatible): map `response_provenance.remote_ip` -> `serverIPAddress`, `connection_id` -> `connection`, and `_extraRequestHeaders`/`_extraResponseHeaders`/`_provenance` extensions via `.get()`.
- `README.md` & `SKILL.md`: synced for v3.0 (Phases 13–17) + v4.0 (Web UI, flags, dedup, worker CDP, capabilities), preserving LF endings and `test_phase5_repo_gates.py` tokens.
- Full verification: `pytest -c pytest-recorder.ini` green + live security/XSS/DNS-rebinding/dedup-replay/worker-fetch/Windows-`--app=` smoke tests + repo-boundary audit (`gcode` untouched).
**Addresses:** Docs sync backlog, CLI parity, P2 polish verification.
**Avoids:** Stale docs, `test_phase5_repo_gates.py` regressions, unverified edge cases.

### Phase Ordering Rationale

- **Data -> Protocol -> Probes -> UI -> Docs:** Matches strict runtime dependency flow; Phase 1 fixes latent bugs (`_snapshot_txn()`, redirect hops, dedup remap) that would otherwise produce confusing empty/broken views during Phase 4 UI development.
- **High-risk isolation:** Phase 2 (`worker_cdp.py`) isolates the trickiest Chromium/Playwright protocol constraint so it can be verified or gracefully downgraded without stalling Phase 1, 3, or 4.
- **Zero-stub UI:** Phase 4 launches directly against real provenance, TLS, timing, worker, storage, and dedup telemetry.
- **Contract safety:** Locked test assertions (`test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, `test_pure_cdp_mode.py`, `test_schema_v3_foundation.py`) are updated atomically with the phase that intentionally changes behavior.

### Research Flags

Phases likely needing targeted planning-time verification:
- **Phase 2 (`worker_cdp.py`):** Verify `main_chrome` scoping with pre-existing profile Service Workers (filtering `chrome-extension://` noise + attributing `page_id`) and confirm `Target.sendMessageToTarget` error/timeout cleanup when workers terminate mid-RPC. Also confirm exact `Network.getResponseBody` cap/default policy for worker fetches.
- **Phase 3 (Browser Probes):** Verify `INDEXEDDB_HOOK_JS` compatibility with Dexie/idb-style multi-step transactions and confirm `CACHE_STORAGE_SNAPSHOT_JS` streaming `getReader()` cap behavior across large cached bundles. Check `DOM_SERIALIZER_JS` output stays compatible with `test_shadow_dom_and_spa_snapshots.py`.
- **Phase 4 (Web UI):** Verify exact Windows `--app=` teardown UX (explicit Quit button vs SSE disconnect grace timer when user clicks the OS window `X` button while no recording is active) and confirm P2 scope cutoff (e.g., historical capture dir browser, `ffmpeg` export button).

Phases with well-documented / standard patterns (skip deep research):
- **Phase 1 (Data Layer & Dedup):** All code paths, line numbers, lock rules, and test contracts are already completely mapped in `ARCHITECTURE.md`, `STACK.md`, and `PITFALLS.md`.
- **Phase 5 (CLI Parity & Docs Sync):** Mechanical parity + LF-safe doc updates + existing test suite execution.

---

## Confidence Assessment

| Area | Confidence | Notes |
|------|------------|-------|
| Stack | HIGH | Directly verified against installed Python `3.12.10`, Playwright `1.65.2`, Chromium `1255`, `requirements.txt`/`lock`, and live runtime probes. |
| Features | HIGH | Grounded in v3.0 codebase, both approved design mockups (`v4-light-hybrid.jpg`, `v4-vscode-dark.jpg`), and `PROJECT.md` data policy conflict check. |
| Architecture | HIGH | Full line-level inspection of core modules, empirically tested CDP worker routing, lock ordering table, and `replay/` compatibility audit. |
| Pitfalls | HIGH | Grounded in `coreBundle.js` inspection, repo source bugs (`_snapshot_txn`, `pending_cdp` redirect overwrite, `post_data_file` prediction), and locked pytest contract tests. |

**Overall confidence:** HIGH

### Gaps to Address

- **Upstream CDP deprecation of non-flat page auto-attach:** Chromium marks `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` deprecated in favor of flat mode. Mitigate with clean `try/except` capability downgrade (`lifecycle_only`) in `worker_cdp.py` and keep the design modular enough to swap in a loopback raw CDP WebSocket helper if a future Chromium removes non-flat routing.
- **macOS/Linux `--app=` & `open-folder` live verification:** Current empirical runtime verification was conducted on Windows (`win32`) Python `3.12.10`. Validate `msedge`/`chrome` discovery, `open`/`xdg-open`, and graceful signal shutdown paths on POSIX during CI/manual review.
- **`pure_cdp_client.py` `request_bodies/` dedup interaction:** `STACK.md` noted `pure_cdp_client.py:698` also calls `predict_request_body_path()`. Confirm during Phase 1 whether `main_chrome_cdp` should opt out of `request_bodies/` dedup or share the canonical path reconciliation.
- **`Network.requestWillBeSentExtraInfo` / `responseReceivedExtraInfo` exact multi-value `Set-Cookie` handling:** Preserve raw newline-joined values without lossy lowercasing/overwriting; confirm how `har_exporter.py` and the Web UI Headers tab render duplicate `Set-Cookie` entries.
- **Exact P2 feature cut line in Phase 4:** Confirm during Phase 4 planning whether historical capture browsing, Copy-as-cURL, and in-UI `ffmpeg` export button ship in Phase 4 or defer to v4.1.

---

## Sources

### Primary (HIGH confidence)
- **Empirical runtime verification (Playwright `1.65.2`, Chromium `1255`, Python `3.12.10`):**
  - Inspected `playwright/_impl/cdp_session.py` and `playwright/driver/package/lib/coreBundle.js` (`CRSession.send`, `CRConnection._onMessage`, `CDPSessionDispatcher`).
  - Live-tested page `Target.setAutoAttach(flatten=False)` + `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`, browser `Target.setAutoAttach(flatten=False)` rejection, and browser `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)`.
  - Live-tested `Network.responseReceived` provenance keys, `requestWillBeSentExtraInfo`, `responseReceivedExtraInfo`, `PerformanceObserver.supportedEntryTypes`, `document.adoptedStyleSheets`, and `p.chromium.executable_path`.
- **Direct repository inspection:** `config.py`, `models.py`, `network_recorder.py`, `browser_manager.py`, `persistence_worker.py`, `storage.py`, `storage_probes.py`, `timing_probes.py`, `gui.py`, `main.py`, `record_cli.py`, `har_exporter.py`, `screencast_exporter.py`, `pure_cdp_client.py`, `replay/{loader,matcher,network,session}.py`, `requirements*.txt`, `.github/workflows/ci.yml`, `README.md`, `SKILL.md`.
- **Design & project specs:** `.planning/PROJECT.md`, `.planning/design/v4-light-hybrid.jpg`, `.planning/design/v4-vscode-dark.jpg`.
- **Locked contract tests:** `recorder_tests/test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, `test_schema_v3_foundation.py`, `test_record_cli_contract.py`, `test_gui_async_ux.py`, `test_gui_v3_controls.py`, `test_pure_cdp_mode.py`.

### Secondary (MEDIUM–HIGH confidence)
- Chrome DevTools Protocol docs: `Network.*ExtraInfo` ordering & `redirectHasExtraInfo`; `Target.setAutoAttach` / `waitForDebuggerOnStart` semantics.
- MDN / W3C specs: Fetch API opaque responses (`Cache Storage`), `IndexedDB` transaction auto-commit rules, `CSSStyleSheet.cssRules` CORS `SecurityError`, `adoptedStyleSheets`, `PerformanceObserver({buffered: true})`.

### Synthesized Research Files
- [STACK.md](STACK.md)
- [FEATURES.md](FEATURES.md)
- [ARCHITECTURE.md](ARCHITECTURE.md)
- [PITFALLS.md](PITFALLS.md)

---
*Research completed: 2026-12-25*
*Ready for roadmap: yes*
