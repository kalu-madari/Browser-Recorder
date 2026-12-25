# Roadmap: Browser Recorder

## Milestones

- ✅ **v1.0 Audit Remediation** — Phases 1–5 (37 findings remediated; archived in `.planning/milestones/v1.0-phases/`)
- ✅ **v2.0 Full-Fidelity Browser Capture** — Phases 6–11 (shipped 2026-12-24; 12/12 plans, 26/26 requirements, 486/486 tests green)
- ✅ **v3.0 Operator UX, Deduplication, Replay & Media** — Phases 12–17 (shipped 2026-12-25; 9/9 plans, 19/19 requirements, 558/558 tests green)
- 🚧 **v4.0 Modern GUI & Full-Fidelity Capture** — Phases 18–22 (in progress)

## Phases

<details>
<summary>✅ v3.0 Operator UX, Deduplication, Replay & Media (Phases 12–17) — SHIPPED 2026-12-25</summary>

- [x] Phase 12: Stop-Time Snapshots, CLI & Docs (2/2 plans) — completed 2026-12-24
- [x] Phase 13: GUI Controls, Live Counters & HAR Export (1/1 plan) — completed 2026-12-24
- [x] Phase 14: Content-Addressed Deduplication (1/1 plan) — completed 2026-12-24
- [x] Phase 15: Replay Expansion for State, SSE & Dialogs (2/2 plans) — completed 2026-12-24
- [x] Phase 16: Continuous Screencast Recording (2/2 plans) — completed 2026-12-25
- [x] Phase 17: `main_chrome` Download Capture via CDP (1/1 plan) — completed 2026-12-25

Full archive: [v3.0-ROADMAP.md](milestones/v3.0-ROADMAP.md) | [v3.0-REQUIREMENTS.md](milestones/v3.0-REQUIREMENTS.md)

</details>

<details>
<summary>✅ v2.0 Full-Fidelity Browser Capture (Phases 6–11) — SHIPPED 2026-12-24</summary>

- [x] Phase 6: Schema v3 Foundation & Replay Compatibility (2/2 plans) — completed 2026-12-24
- [x] Phase 7: DOM & Interaction Completeness (2/2 plans) — completed 2026-12-24
- [x] Phase 8: Console, Errors, Dialogs & Browser Events (2/2 plans) — completed 2026-12-24
- [x] Phase 9: Client-Side Storage & Live State (2/2 plans) — completed 2026-12-24
- [x] Phase 10: SSE, Workers & Cross-Context Messaging (2/2 plans) — completed 2026-12-24
- [x] Phase 11: Visual Capture, HAR Export & Timing Metadata (2/2 plans) — completed 2026-12-24

Full archive: [v2.0-ROADMAP.md](milestones/v2.0-ROADMAP.md) | [v2.0-REQUIREMENTS.md](milestones/v2.0-REQUIREMENTS.md)

</details>

### 🚧 v4.0 Modern GUI & Full-Fidelity Capture

- [x] **Phase 18: Data Layer — Extended Dedup, `extraInfo`/Provenance & TLS Fix** - Dedup `indexeddb/`, `cache_storage_bodies/`, `websocket/`, and `request_bodies/` with path reconciliation; fix missing `tls_security_details`; add hop-aware CDP `extraInfo` and provenance fields keeping `SCHEMA_VERSION = 3`. (completed 2026-12-25)
- [x] **Phase 19: Worker & Service Worker CDP Capture** - Isolate non-flattened dedicated/Service/Shared Worker CDP `Network` and `Runtime` capture in `worker_cdp.py` with zero `pending_cdp` leakage and `main_chrome_cdp` exclusion. (completed 2026-12-25)
- [x] **Phase 20: Browser-Layer Capture Upgrades** - Add bounded `Cache Storage` bodies, `IndexedDB` binary reads and live mutations, read-only `adoptedStyleSheets`/CSSOM serialization, and buffered Web Vitals probes. (completed 2026-12-25)
- [x] **Phase 21: `SessionController` & Hardened Local Web UI** - Extract `SessionController` + metadata-only ring buffer and launch a hardened zero-dep Light Hybrid / VS Code Dark Modern local Web UI (default in `main.py`, `--tk` preserved). (completed 2026-12-25)
- [x] **Phase 22: CLI Parity, HAR Polish, Docs Sync & Regression Suite** - Expose v4.0 flags in `record_cli.py`, refresh `config.py` docstring, sync `README.md`/`SKILL.md`, map optional HAR provenance, and verify all contract tests green on Windows. (completed 2026-12-25)

## Phase Details

### Phase 18: Data Layer — Extended Dedup, `extraInfo`/Provenance & TLS Fix
**Goal**: Complete SHA-256 content-addressed deduplication across remaining artifact stores, fix dropped TLS metadata in finalized manifests, and capture accurate hop-aware CDP wire headers and response provenance while keeping `SCHEMA_VERSION = 3`.
**Depends on**: Nothing (first phase of v4.0; builds on v3.0 Phase 14 dedup foundation)
**Requirements**: DED-04, DED-05, DED-06, NET-01, NET-02, NET-03
**Success Criteria** (what must be TRUE):
  1. Recording duplicate `indexeddb/` (and `cache_storage_bodies/`) artifacts with `enable_dedup=True` stores each unique SHA-256 digest once inside its isolated subdir and updates `dedup_hits` / `dedup_bytes_saved` in `session.json["runtime_metrics"]`.
  2. Recording identical WebSocket text or binary payloads stores one file per `(sha256, kind)` inside `websocket/`, preserving `frame.payload_file`, `size`, and offline replay loading without cross-kind collisions.
  3. Recording identical request bodies deduplicates inside `request_bodies/`, and `PersistenceWorker` rewrites `txn.post_data_file` via `_req_body_resolved_paths` before `finalize_transaction` so `manifest.jsonl` has zero dangling paths.
  4. Every HTTPS transaction in `manifest.jsonl` preserves `tls_security_details` from `_snapshot_txn()` alongside optional additive CDP provenance fields (`remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `fromPrefetchCache`, `connectionReused`, `connectionId`, compact timing phases) while `SCHEMA_VERSION` remains `3`.
  5. Multi-hop redirects and out-of-order `Network.requestWillBeSentExtraInfo` / `Network.responseReceivedExtraInfo` events correlate to the correct `(requestId, hop_index)` with unredacted wire headers, multi-value `Set-Cookie`, `headersText`, blocked/SameSite metadata, and bounded orphan buffers cleared on drain/reset.
**Plans**: 2/2 plans complete
- [x] 18-01-PLAN.md
- [x] 18-02-PLAN.md

### Phase 19: Worker & Service Worker CDP Capture
**Goal**: Capture dedicated Worker, Service Worker, and Shared Worker network requests, console messages, and exceptions via an isolated non-flattened CDP router without disturbing `BrowserManager._browser_cdp_session`, `NetworkRecorder.pending_cdp`, or pure-CDP mode.
**Depends on**: Phase 18
**Requirements**: WRK-01, WRK-02, WRK-03
**Success Criteria** (what must be TRUE):
  1. `worker_cdp.py` attaches to dedicated Workers via page-level `Target.setAutoAttach(flatten=False)` and to Service/Shared Workers via a dedicated browser-level CDP session (`Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)`), routing child traffic via `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` without touching `BrowserManager._browser_cdp_session`.
  2. In `isolated` and `main_chrome` modes, attached worker sessions record bounded `fetch`/XHR requests, responses, console logs, and exceptions into `workers.jsonl` with explicit `worker_id`, `target_type`, and `session_id` provenance; `main_chrome_cdp` leaves `Runtime.enable` strictly disabled; and rejected non-flat attaches degrade cleanly to `lifecycle_only`.
  3. An automated test against isolated headless Chromium verifies dedicated Worker and Service Worker capture, clean Stop/teardown detachment, and zero leakage into `NetworkRecorder.pending_cdp`.
**Plans**: 2/2 plans complete
- [x] 19-01-PLAN.md
- [x] 19-02-PLAN.md

### Phase 20: Browser-Layer Capture Upgrades
**Goal**: Close remaining browser-layer capture blind spots for Cache Storage response bodies, IndexedDB binary payloads and live mutations, read-only `adoptedStyleSheets`/CSSOM serialization, and buffered Web Vitals while enforcing strict bounds and `main_chrome_cdp` exclusion.
**Depends on**: Phase 18
**Requirements**: CAP-01, CAP-02, CAP-03, CAP-04, CAP-05
**Success Criteria** (what must be TRUE):
  1. Non-opaque `Cache Storage` entries persist bounded response bodies into `cache_storage_bodies/` via `PersistenceWorker` `"stream_artifact"`, skipping opaque `no-cors` responses and enforcing per-entry/total caps with `truncated` flags.
  2. `IndexedDB` snapshots export bounded binary record values (`ArrayBuffer`, TypedArray, `Blob`, `File`) via a second post-cursor read pass and chunked Base64 encoding to `PersistenceWorker` `"stream_artifact"` without triggering `TransactionInactiveError`.
  3. Live `IndexedDB` mutations (`add`, `put`, `delete`, `clear`, `objectStore` operations) emit bounded records to `indexeddb.jsonl` with safe `onversionchange` and transaction handling.
  4. DOM snapshots include read-only `document.adoptedStyleSheets` and runtime CSSOM rules while handling cross-origin `sheet.cssRules` `SecurityError` cleanly and never mutating the live page.
  5. Buffered `PerformanceObserver` probes capture `paint` (FP/FCP), `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, and `measure` entries flushed into `timing.jsonl` before Stop/unload.
**Plans**: TBD

### Phase 21: `SessionController` & Hardened Local Web UI
**Goal**: Deliver a modern, zero-dependency, security-hardened local Web UI in Light Hybrid and VS Code Dark Modern themes backed by a UI-agnostic `SessionController`, presenting live unredacted telemetry across all capture streams while retaining legacy Tkinter under `--tk`.
**Depends on**: Phase 18, Phase 19, Phase 20
**Requirements**: WUI-01, WUI-02, WUI-03, WUI-04, WUI-05, WUI-06, WUI-07, WUI-08
**Success Criteria** (what must be TRUE):
  1. Launching `main.py` opens a Chrome/Edge `--app=` window (dedicated UI `--user-data-dir`, macOS/Linux `msedge` + Playwright Chromium/default-browser fallbacks) backed by stdlib `ThreadingHTTPServer` on `127.0.0.1:0` (`allow_reuse_address=False`), rejecting requests lacking valid per-launch auth (`#token=` -> `HttpOnly; SameSite=Strict` cookie), strict `Host`/`Origin`/`Sec-Fetch-Site` headers, or `RecordingLoader.resolve_path()` containment.
  2. Both **Light Hybrid** (`.planning/design/v4-light-hybrid.jpg`) and **VS Code Dark Modern** (`.planning/design/v4-vscode-dark.jpg`) themes render with a persistent `☀ | ☾` toggle, mode selector, clickable `captures/<date>` open-folder button, `Launch`/`New`/`■ Stop · MM:SS`/`Export HAR` controls, Chrome remote-debugging onboarding banner, and 6-chip KPI strip (`Requests`, `Failed`, `WS/SSE`, `Console`, `Storage`, `Dedup Saved`).
  3. The filterable 2,000-row metadata-only Network table opens a lazy disk-backed **Request Inspector** (`Headers | Body | Timing | TLS`) showing **full unredacted** headers/tokens, `1 MiB` capped body preview with syntax-highlighted JSON and Download/Copy, XSS-safe rendering, and segmented waterfall timing bar.
  4. Left-rail views for `Streams`, `Storage`, `Console`, `Media`, and `Settings` (output dir, stream toggles, `enable_dedup`, screenshot/screencast/dialog policies, and limits disabled while recording) update over bounded per-client SSE queues (`512` events drop-oldest with reconnect hydration) without blocking `NetworkRecorder.lock`.
  5. `main.py` defaults to the Web UI while `main.py --tk` (or startup fallback) launches legacy `gui.py` with existing Tkinter contract tests green, and Windows `--app=` handoff exit does not prematurely terminate the server.
**Plans**: 3/3 plans complete
**Wave 1**
- [x] 21-01-PLAN.md — `SessionController`, metadata-only `InspectorRingBuffer`, and `PersistenceWorker.on_txn_finalized` hook (`WUI-01`)

**Wave 2** *(blocked on Wave 1 completion)*
- [x] 21-02-PLAN.md — Hardened `web_ui/` loopback HTTP/SSE backend, 14-stream/51-field API, and cross-platform `--app=` launcher (`WUI-02`, `WUI-03`, `WUI-06`, `WUI-07`)

**Wave 3** *(blocked on Wave 2 completion)*
- [x] 21-03-PLAN.md — Dual-theme unredacted vanilla SPA, `main.py` default + `--tk` fallback, Playwright Chromium XSS/E2E tests, and full Phase 21 regression gate (`WUI-04`, `WUI-05`, `WUI-06`, `WUI-08`)
**UI hint**: yes

### Phase 22: CLI Parity, HAR Polish, Docs Sync & Regression Suite
**Goal**: Align CLI flags, `config.py` documentation, optional HAR provenance mapping, user/agent docs (`README.md`, `SKILL.md`), and all locked repository contract tests with shipped v4.0 behavior.
**Depends on**: Phase 18, Phase 19, Phase 20, Phase 21
**Requirements**: CLI-04, DOC-06, DOC-07
**Success Criteria** (what must be TRUE):
  1. `record_cli.py` exposes v4.0 toggles/caps (worker CDP capture, Cache Storage bodies, IndexedDB binary/mutations, Web Vitals), and `config.py`'s docstring removes stale claims (such as claiming HAR export and screenshot capture are unimplemented).
  2. `README.md` and `SKILL.md` reflect v3.0 + v4.0 flags, `export_screencast_cli.py`, new manifests/fields, and Web UI / `--tk` launch commands while preserving LF line endings and all `test_phase5_repo_gates.py` tokens.
  3. `har_exporter.py` maps optional additive provenance fields (`serverIPAddress`, `connection`, `cache`, `_protocol` / `_fromServiceWorker`) backward-compatibly, and the full test suite (`pytest -c pytest-recorder.ini -q`, including `test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, and `test_pure_cdp_mode.py`) passes on Windows with unrelated `gcode` / `gemini_code/` files untouched.
**Plans**: 3/3 plans complete
- [x] 22-01-PLAN.md
- [x] 22-02-PLAN.md
- [x] 22-03-PLAN.md

## Progress

**Execution Order:**
Phases execute in numeric order: 18 → 19 → 20 → 21 → 22 (Phases 19 and 20 depend only on Phase 18 and can run in either order or in parallel).

| Phase | Milestone | Plans Complete | Status | Completed |
|-------|-----------|----------------|--------|-----------|
| 18. Data Layer — Extended Dedup, `extraInfo`/Provenance & TLS Fix | v4.0 | 2/2 | Complete    | 2026-12-25 |
| 19. Worker & Service Worker CDP Capture | v4.0 | 2/2 | Complete    | 2026-12-25 |
| 20. Browser-Layer Capture Upgrades | v4.0 | 2/2 | Complete    | 2026-12-25 |
| 21. `SessionController` & Hardened Local Web UI | v4.0 | 3/3 | Complete    | 2026-12-25 |
| 22. CLI Parity, HAR Polish, Docs Sync & Regression Suite | v4.0 | 3/3 | Complete    | 2026-12-25 |
