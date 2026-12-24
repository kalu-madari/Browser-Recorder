# Requirements: Browser Recorder v2.0 — Full-Fidelity Browser Capture

**Defined:** 2026-12-24
**Core Value:** Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## v2.0 Requirements

All 26 requirements across 6 categories (`SCH`, `DOM`, `EVT`, `STO`, `STR`, `VIS`) are committed in v2.0 scope. Full unredacted capture of every tab, password, token, cookie, and input value remains intentional product behavior. All new streams target default Playwright + CDP modes (`isolated` and `main_chrome`).

### Schema & Replay Compatibility (`SCH`)

- [x] **SCH-01**: Bump `SCHEMA_VERSION` from `2` to `3` in `models.py`, `session.json`, and manifests, while `replay/loader.py` accepts `v1`, `v2`, and `v3` (warning on legacy `v1` and rejecting future/invalid versions).
- [x] **SCH-02**: Record explicit per-feature capability flags in `session.json` (`capabilities`) and have strict replay report new un-replayed captured streams honestly rather than falsely passing or crashing.
- [x] **SCH-03**: Route every new v2.0 disk write through the bounded single-consumer `PersistenceWorker` with configurable item/byte caps and structured `StorageWriteResult` error propagation.

### Client-Side Storage & State (`STO`)

- [x] **STO-01**: User can capture `localStorage` and `sessionStorage` snapshots (per-origin, per-page) on navigation/load and session stop, written to `web_storage.jsonl`.
- [x] **STO-02**: User can capture live `localStorage` / `sessionStorage` mutations (`setItem`, `removeItem`, `clear`) as they happen during `RECORDING`.
- [x] **STO-03**: User can capture `IndexedDB` database/object-store/record snapshots bounded by configurable size limits (`max_indexeddb_size`), written to `indexeddb.jsonl` / `indexeddb/`.
- [x] **STO-04**: User can capture `Cache Storage` metadata (cache names, request URLs, response headers, sizes) bounded by configurable limits, written to `cache_storage.jsonl`.
- [x] **STO-05**: User can capture live cookie jar changes (`cookies.jsonl`) during `RECORDING` (in addition to the final cookie snapshot at Stop).

### Console, Errors, Dialogs & Browser Events (`EVT`)

- [x] **EVT-01**: User can capture `console.*` messages (`log`, `warn`, `error`, `info`, `debug`, serialized args, source location, timestamp, `page_id`) to `console.jsonl`.
- [x] **EVT-02**: User can capture uncaught page errors and unhandled promise rejections (`pageerror`) with message, stack trace, and `page_id` to `console.jsonl`.
- [x] **EVT-03**: User can capture browser dialogs (`alert`, `confirm`, `prompt`, `beforeunload`) with type, message, default value, and user/default action to `dialogs.jsonl` without breaking normal interaction.
- [x] **EVT-04**: User can capture renderer `crash` events and `filechooser` events (metadata + selected file names/sizes) and link popup/new-tab `opener_page_id` relationships across `session.json` / `navigation.jsonl`.

### SSE, Workers & Cross-Context Messaging (`STR`)

- [x] **STR-01**: User can capture Server-Sent Events via CDP `Network.eventSourceMessageReceived` (event name, id, data, timestamp, request correlation) to `sse.jsonl` with bounded size caps.
- [x] **STR-02**: User can capture Web Worker, Service Worker, and Shared Worker lifecycle and network requests via `page.on("worker")` and CDP `Target.setAutoAttach` (with graceful fallback when a target rejects attachment).
- [x] **STR-03**: User can capture cross-frame `window.postMessage` and `BroadcastChannel` messages (origin, serialized payload, direction, timestamp) to `messaging.jsonl`.
- [x] **STR-04**: User can capture `RTCPeerConnection` signaling metadata (SDP offers/answers, ICE candidates, connection state changes, DataChannel open/close/messages) to `webrtc.jsonl`.

### DOM & Interaction Completeness (`DOM`)

- [x] **DOM-01**: Pending DOM mutations flush automatically on an idle timer, on `pagehide`/`beforeunload`, and before SPA navigations so the final `<= 50` JS-driven mutations are never dropped.
- [x] **DOM-02**: Mutation records capture bounded serialized HTML for `childList` additions/removals and `oldValue` / `oldText` for `attributes` and `characterData` mutations.
- [x] **DOM-03**: Interaction capture includes `pointer*`, `touch*`, `drag*`/`drop`, `wheel`, `contextmenu`, `resize`, `visibilitychange`, `selectionchange`, and hover events alongside existing events (with throttling/bounds for high-frequency events).
- [x] **DOM-04**: Interaction records include keyboard modifier flags (`ctrlKey`, `shiftKey`, `altKey`, `metaKey`, `code`, `repeat`), clipboard event content (`copy`/`cut`/`paste`), `contenteditable` text values, and file input metadata (names/sizes/types).
- [x] **DOM-05**: The `attachShadow` hook tracks newly created `closed` shadow roots in a `WeakMap` so `__recorder_serializeDOM` can serialize them alongside `open` shadow roots (still documenting pre-existing closed roots as unavailable).
- [x] **DOM-06**: DOM snapshots trigger automatically on SPA route changes (`pushState`/`replaceState`/`popstate`/`hashchange`) and before unload in addition to `page.on("load")`.

### Visual, HAR & Session Metadata (`VIS`)

- [x] **VIS-01**: User can enable configurable screenshot capture (`off` / `navigation` / `interaction` / `interval`, defaulting to `off` or explicit opt-in) saved to `screenshots/` + `screenshots.jsonl` with bounded max count and byte size.
- [x] **VIS-02**: User can export any recorded session directory to standard **HAR 1.2** JSON via a dedicated exporter module / CLI (`export_har_cli.py`).
- [x] **VIS-03**: Recorder captures Navigation Timing and Resource Timing waterfall metrics (DNS, TCP connect, TLS, TTFB, download, DOMContentLoaded, load) to `timing.jsonl`.
- [x] **VIS-04**: Recorder captures session environment metadata (`viewport`, `devicePixelRatio`, `userAgent`, `locale`, `timezone`) in `session.json` and CDP TLS `securityDetails` (protocol, cipher, issuer, subject, validity) on HTTPS responses.

## Future Requirements (Deferred)

- **FUT-01**: Full interactive replay of IndexedDB / WebRTC / screenshots / dialogs / BroadcastChannel.
- **FUT-02**: Continuous video/screencast recording (`Page.startScreencast` -> MP4/WebM).
- **FUT-03**: Downloads in `main_chrome` mode (currently blocked by `no_defaults=True`).
- **FUT-04**: Content-addressed deduplication of identical response bodies and screenshots across transactions.

## Out of Scope

| Feature | Reason |
|---------|--------|
| Redacting/filtering passwords, tokens, cookies, tabs, or input values | Full unredacted capture is intentional product behavior. |
| Expanding `main_chrome_cdp` (pure-CDP) mode | Intentionally minimal-privilege (no `Runtime.enable` / injected JS). |
| Non-browser OS packet sniffing or raw audio/video media streams | Outside browser-level recorder scope. |
| Modifying unrelated `gcode` / `gemini_code/` / `pyproject.toml` files | Separate tool sharing the workspace. |
| Overwriting existing `captures/` or testing against real `user_data/` | Risk of data loss and profile contamination. |

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| SCH-01 | Phase 6 | Complete |
| SCH-02 | Phase 6 | Complete |
| SCH-03 | Phase 6 | Complete |
| DOM-01 | Phase 7 | Complete |
| DOM-02 | Phase 7 | Complete |
| DOM-03 | Phase 7 | Complete |
| DOM-04 | Phase 7 | Complete |
| DOM-05 | Phase 7 | Complete |
| DOM-06 | Phase 7 | Complete |
| EVT-01 | Phase 8 | Complete |
| EVT-02 | Phase 8 | Complete |
| EVT-03 | Phase 8 | Complete |
| EVT-04 | Phase 8 | Complete |
| STO-01 | Phase 9 | Complete |
| STO-02 | Phase 9 | Complete |
| STO-03 | Phase 9 | Complete |
| STO-04 | Phase 9 | Complete |
| STO-05 | Phase 9 | Complete |
| STR-01 | Phase 10 | Complete |
| STR-02 | Phase 10 | Complete |
| STR-03 | Phase 10 | Complete |
| STR-04 | Phase 10 | Complete |
| VIS-01 | Phase 11 | Complete |
| VIS-02 | Phase 11 | Complete |
| VIS-03 | Phase 11 | Complete |
| VIS-04 | Phase 11 | Complete |

**Coverage:**
- v2.0 requirements: 26 total
- Mapped to phases: 26
- Unmapped: 0

---
*Requirements defined: 2026-12-24*
*Last updated: 2026-12-24 after roadmap drafting*
