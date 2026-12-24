# Roadmap: Browser Recorder v2.0 — Full-Fidelity Browser Capture

## Overview

Closing every identified capture gap in the default Playwright + CDP modes (`isolated` and `main_chrome`) across 26 requirements (`SCH`, `DOM`, `EVT`, `STO`, `STR`, `VIS`). Phase numbering continues from v1.0 (Phases 1–5 archived under `.planning/milestones/v1.0-phases/`). Work starts with the `SCHEMA_VERSION = 3` and `PersistenceWorker` foundation so every downstream phase plugs into one consistent, bounded, replay-truthful contract.

### Repository & Product Boundaries

- **Full unredacted capture preserved:** Capturing every tab, password, token, cookie, and input value remains intentional product behavior.
- **Unrelated `gcode` workspace isolated:** `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, and `requirements-gcode.txt` remain untouched.
- **Default modes targeted:** All v2.0 streams target `isolated` and `main_chrome` Playwright + CDP modes; `main_chrome_cdp` stays opt-in minimal-privilege.
- **Strict resource bounds:** Every new capture stream routes disk I/O through `PersistenceWorker` with configurable item/byte caps and structured `StorageWriteResult` error propagation.

## Phases

**Phase Numbering:**
- Integer phases (6, 7, 8, 9, 10, 11): Planned v2.0 milestone work (continues from v1.0 Phases 1–5)
- Decimal phases (e.g., 6.1, 6.2): Urgent insertions (created via `/gsd-phase --insert`)

- [x] **Phase 6: Schema v3 Foundation & Replay Compatibility** - Bump `SCHEMA_VERSION = 3` (with `v1`/`v2` replay compat), standardize `session.json` capability reporting for new streams, and define generic bounded `PersistenceWorker` write paths. (completed 2026-12-24)
- [x] **Phase 7: DOM & Interaction Completeness** - Flush pending mutations on idle/unload/SPA nav, capture rich `childList`/`oldValue`/`oldText`, expand interaction events with modifiers/clipboard/`contenteditable`/file metadata, track new closed shadow roots via `WeakMap`, and snapshot on SPA route changes. (completed 2026-12-24)
- [x] **Phase 8: Console, Errors, Dialogs & Browser Events** - Capture `console.*`, `pageerror`/unhandled rejections, dialogs (`alert`/`confirm`/`prompt`/`beforeunload`), renderer crashes, `filechooser` metadata, and popup `opener_page_id` links. (completed 2026-12-24)
- [x] **Phase 9: Client-Side Storage & Live State** - Capture `localStorage`/`sessionStorage` snapshots and live mutations, bounded `IndexedDB` and `Cache Storage` snapshots, and live cookie jar changes. (completed 2026-12-24)
- [x] **Phase 10: SSE, Workers & Cross-Context Messaging** - Capture SSE streams (`Network.eventSourceMessageReceived`), Web/Service/Shared Worker lifecycles and network traffic (`Target.setAutoAttach`), `postMessage`/`BroadcastChannel`, and `RTCPeerConnection` signaling metadata. (completed 2026-12-24)
- [x] **Phase 11: Visual Capture, HAR Export & Timing Metadata** - Add configurable bounded screenshots, a standalone HAR 1.2 exporter CLI, Navigation/Resource Timing waterfalls, session environment metadata, and CDP TLS `securityDetails`. (completed 2026-12-24)

## Phase Details

### Phase 6: Schema v3 Foundation & Replay Compatibility
**Goal**: Establish the `SCHEMA_VERSION = 3` contract, capability flags, and bounded `PersistenceWorker` extension points so Phases 7–11 add new capture streams cleanly without breaking replay compatibility or existing v1/v2 captures.
**Depends on**: Nothing (first v2.0 phase; builds on completed v1.0 Phases 1–5)
**Requirements**: SCH-01, SCH-02, SCH-03
**Success Criteria** (what must be TRUE):
  1. `models.py` sets `SCHEMA_VERSION = 3`, new captures emit `schema_version: 3` in `session.json` and manifests, and `replay/loader.py` validates `v1` (with warning), `v2`, and `v3` while rejecting future/invalid versions.
  2. `session.json` emits explicit `capabilities` entries for every v2.0 stream, and `replay_cli.py` / `ReplaySession` reports captured un-replayed v2.0 streams honestly under strict and non-strict policies (never crashing or falsely passing).
  3. `PersistenceWorker` and `StorageManager` expose clean bounded JSONL/artifact write helpers that enforce caps and propagate `StorageWriteResult` errors to session finalize status.
  4. All existing v1.0 regression tests (`pytest -c pytest-recorder.ini`) stay green alongside new `v3` contract tests.
**Plans**: 2/2 plans complete
- [x] 06-01-PLAN.md — `SCHEMA_VERSION = 3`, v2.0 capability defaults, lazy stream helpers & generic `PersistenceWorker` tasks (`SCH-01`, `SCH-03`)
- [x] 06-02-PLAN.md — Replay loader v3 compat & split observational/behavioral stream verdict policy (`SCH-01`, `SCH-02`)

### Phase 7: DOM & Interaction Completeness
**Goal**: Eliminate silent mutation drops, enrich DOM/mutation fidelity (including newly created closed shadow roots), capture all modern user interactions and keyboard/clipboard/file details, and snapshot SPA navigations.
**Depends on**: Phase 6
**Requirements**: DOM-01, DOM-02, DOM-03, DOM-04, DOM-05, DOM-06
**Success Criteria** (what must be TRUE):
  1. Pending mutations flush on an idle timer, `pagehide`/`beforeunload`, and before SPA navigations so the final `<= 50` JS-driven mutations are preserved on disk.
  2. `childList`, `attributes`, and `characterData` mutations include bounded serialized HTML / `oldValue` / `oldText` fields in `mutations.jsonl`.
  3. `interaction.jsonl` captures `pointer*`, `touch*`, `drag*`/`drop`, `wheel`, `contextmenu`, `resize`, `visibilitychange`, `selectionchange`, and hover events (with throttling for high-frequency streams) plus modifier flags, `code`, `repeat`, clipboard content, `contenteditable` values, and file input metadata.
  4. Newly created `closed` shadow roots tracked via `WeakMap` inside the `attachShadow` hook appear in DOM snapshots alongside `open` shadow roots (pre-existing closed roots remain documented as unavailable).
  5. SPA route changes (`pushState`/`replaceState`/`popstate`/`hashchange`) and unload transitions trigger DOM snapshots alongside `page.on("load")`.
**Plans**: 2/2 plans complete
- [x] 07-01-PLAN.md — Rich mutations, 250ms idle/unload/SPA flush, expanded throttled interactions & `InteractionRecord` details (`DOM-01`..`DOM-04`)
- [x] 07-02-PLAN.md — Closed shadow DOM `WeakMap` tracking & debounced SPA/unload DOM snapshots (`DOM-05`, `DOM-06`)

### Phase 8: Console, Errors, Dialogs & Browser Events
**Goal**: Capture runtime diagnostics and browser-level UI/lifecycle events without interrupting page behavior.
**Depends on**: Phase 6
**Requirements**: EVT-01, EVT-02, EVT-03, EVT-04
**Success Criteria** (what must be TRUE):
  1. `console.jsonl` records `console.*` messages (`log`, `warn`, `error`, `info`, `debug`, serialized args, source location, timestamp, `page_id`) strictly within the `RECORDING` interval.
  2. `console.jsonl` records uncaught `pageerror` exceptions and unhandled promise rejections with message and stack trace.
  3. `dialogs.jsonl` records `alert`, `confirm`, `prompt`, and `beforeunload` events (type, message, default value, action) without deadlocking Playwright or breaking user interaction.
  4. Renderer `crash` events, `filechooser` metadata (file names/sizes), and popup/new-tab `opener_page_id` links are captured and verified against local test pages.
**Plans**: 2/2 plans complete
- [x] 08-01-PLAN.md — Console, `pageerror`, renderer `crash`, bounded arg serialization & auto dialog handling (`EVT-01`..`EVT-03`)
- [x] 08-02-PLAN.md — Popup `opener_page_id` links & non-blocking `filechooser` tracking (`EVT-04`)

### Phase 9: Client-Side Storage & Live State
**Goal**: Capture full browser-side persistence state — not just end-of-session cookies — with bounded snapshots and live mutation timelines.
**Depends on**: Phase 6
**Requirements**: STO-01, STO-02, STO-03, STO-04, STO-05
**Success Criteria** (what must be TRUE):
  1. `web_storage.jsonl` contains per-origin/per-page `localStorage` and `sessionStorage` snapshots on load/stop and live `setItem`/`removeItem`/`clear` mutations during `RECORDING`.
  2. `indexeddb.jsonl` / `indexeddb/` captures database/object-store/record snapshots bounded by `max_indexeddb_size` (with explicit truncation metadata when capped).
  3. `cache_storage.jsonl` records cache names, request URLs, response headers, and sizes within configured bounds.
  4. `cookies.jsonl` records live cookie jar additions, updates, and deletions during `RECORDING` alongside the final Stop snapshot.
**Plans**: 2/2 plans complete
- [x] 09-01-PLAN.md — Config flags, `storage_probes.py`, Web Storage hooks/snapshots & 1.5s live cookie polling (`STO-01`, `STO-02`, `STO-05`)
- [x] 09-02-PLAN.md — Bounded `IndexedDB` `"stream_artifact"` snapshots & `Cache Storage` metadata (`STO-03`, `STO-04`)

### Phase 10: SSE, Workers & Cross-Context Messaging
**Goal**: Capture streaming events, background worker contexts, cross-frame messaging, and WebRTC signaling so modern reactive/real-time web apps are fully recorded.
**Depends on**: Phase 6
**Requirements**: STR-01, STR-02, STR-03, STR-04
**Success Criteria** (what must be TRUE):
  1. `sse.jsonl` records Server-Sent Events via CDP `Network.eventSourceMessageReceived` (event name, id, data, timestamp, request correlation) with bounded size caps against a live local SSE server.
  2. Web Workers, Service Workers, and Shared Workers are tracked via `page.on("worker")` and CDP `Target.setAutoAttach` with graceful fallback when a target rejects attachment.
  3. `messaging.jsonl` records cross-frame `window.postMessage` and `BroadcastChannel` payloads, origins, directions, and timestamps.
  4. `webrtc.jsonl` records `RTCPeerConnection` SDP offers/answers, ICE candidates, connection state transitions, and DataChannel lifecycle/messages.
**Plans**: 2/2 plans complete
- [x] 10-01-PLAN.md — Config flags, SSE `eventSourceMessageReceived`, Web/Service/Shared Worker tracking (`STR-01`, `STR-02`)
- [x] 10-02-PLAN.md — `stream_probes.py` (`postMessage`, `BroadcastChannel`, `RTCPeerConnection` & `RTCDataChannel`) (`STR-03`, `STR-04`)

### Phase 11: Visual Capture, HAR Export & Timing Metadata
**Goal**: Deliver configurable visual capture, standard HAR 1.2 interoperability, detailed performance waterfalls, and complete session/TLS environment metadata.
**Depends on**: Phase 6 (and integrates with all recorded streams for HAR 1.2 export)
**Requirements**: VIS-01, VIS-02, VIS-03, VIS-04
**Success Criteria** (what must be TRUE):
  1. Screenshot capture supports configurable modes (`off` default / `navigation` / `interaction` / `interval`), writes bounded PNG/JPEG files to `screenshots/` + `screenshots.jsonl`, and enforces max count/byte caps cleanly.
  2. `export_har_cli.py` converts any v1/v2/v3 capture directory into valid HAR 1.2 JSON (verified structurally against HAR 1.2 required fields) without mutating the source capture.
  3. `timing.jsonl` captures Navigation Timing and Resource Timing waterfall metrics (DNS, connect, TLS, TTFB, download, DOMContentLoaded, load).
  4. `session.json` records `viewport`, `devicePixelRatio`, `userAgent`, `locale`, and `timezone`, and HTTPS response records include CDP TLS `securityDetails`.
**Plans**: 2/2 plans complete
- [x] 11-01-PLAN.md — Bounded screenshots, Navigation/Resource Timing waterfalls, env metadata & TLS `securityDetails` (`VIS-01`, `VIS-03`, `VIS-04`)
- [x] 11-02-PLAN.md — Standalone HAR 1.2 exporter module & CLI (`VIS-02`)

## Progress

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 6. Schema v3 Foundation & Replay Compatibility | 2/2 | Complete | 2026-12-24 |
| 7. DOM & Interaction Completeness | 2/2 | Complete | 2026-12-24 |
| 8. Console, Errors, Dialogs & Browser Events | 2/2 | Complete | 2026-12-24 |
| 9. Client-Side Storage & Live State | 2/2 | Complete | 2026-12-24 |
| 10. SSE, Workers & Cross-Context Messaging | 2/2 | Complete | 2026-12-24 |
| 11. Visual Capture, HAR Export & Timing Metadata | 2/2 | Complete | 2026-12-24 |
