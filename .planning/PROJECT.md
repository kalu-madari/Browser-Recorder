# Browser Recorder

## What This Is

Browser Recorder is a Python 3.10+ / Playwright desktop (Tkinter GUI) and headless CLI tool that captures browser sessions — network transactions (CDP + Playwright dual-source), request/response bodies, WebSockets, DOM snapshots, navigations, interactions, mutations, and downloads — to disk as JSONL/binary capture directories, paired with an offline Strict Mock Mode replay engine (`replay/`). It is used by operators, automated agents (`SKILL.md` / `record_cli.py`), and CI workflows that need faithful, reproducible session capture and offline replay.

## Core Value

Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## Current Milestone: v2.0 Full-Fidelity Browser Capture

**Goal:** Close every identified capture gap in the default Playwright + CDP modes (`isolated` and `main_chrome`) so Browser Recorder captures client-side state, runtime events, workers/SSE/messaging, complete DOM/interactions, and visual/HAR/timing metadata — truthfully, boundedly, and unredacted.

**Target features:**
- Client-side storage & state (`localStorage`, `sessionStorage`, `IndexedDB`, `Cache Storage` metadata, and live cookie change timeline)
- Console, errors, dialogs & browser events (`console.*`, `pageerror`, `dialog`, `crash`, `filechooser`, popup `opener` relationships)
- SSE, workers & cross-context messaging (`Network.eventSourceMessageReceived`, Web/Service/Shared Workers via `Target.setAutoAttach`, `postMessage`, `BroadcastChannel`, `RTCPeerConnection` signaling metadata)
- DOM & interaction completeness (idle/unload mutation flush, rich `childList` & old attribute/text values, missing pointer/touch/drag/wheel/contextmenu/resize/visibility/selection/hover events, keyboard modifiers, clipboard content, `contenteditable`/file input metadata, closed Shadow DOM snapshot via `WeakMap`, SPA/unload DOM snapshots)
- Visual, HAR & session metadata (configurable screenshots, HAR 1.2 exporter, Navigation/Resource Timing waterfall, viewport/`devicePixelRatio`/`userAgent`/`locale`/`timezone`, CDP TLS `securityDetails`)

## Requirements

### Validated

- ✓ Desktop Tkinter GUI (`main.py`, `gui.py`) with browser launch/stop, mode selector (`main_chrome` / `isolated`), live stats, and 2,000-row capped Treeview — existing
- ✓ Headless recording CLI (`record_cli.py`) driving `BrowserManager`, `NetworkRecorder`, and `StorageManager` — existing
- ✓ Dual-source CDP + Playwright capture and `FrameRegistry` frame identity tracking (`browser_manager.py`, `network_recorder.py`) — existing
- ✓ Thread-safe JSONL/binary session storage with SHA-256 resource digests (`storage.py`, `models.py`, `resource_classifier.py`) — existing
- ✓ Offline replay foundation (`replay/`, `replay_cli.py`) with `ReplaySession`, `RecordingLoader`, `RequestMatcher`, `NetworkInterceptor`, `PageManager`, and `SequenceCoordinator` — existing
- ✓ Full unredacted capture of every tab, password, token, cookie, and input value — intentional existing behavior (explicitly retained)
- ✓ **REC-01..14**: Capture lifecycle (`IDLE -> RECORDING -> DRAINING -> SEALED`), collision-safe correlation, shared body finalization, `body_status`, `failure_group_id`, bounded async `PersistenceWorker`, Shadow DOM serializer, real download persistence (`isolated` mode), `FrameRegistry` / nav leak cleanup, bounded CDP-only reconciliation, session resets, honest `AppConfig`, and `SCHEMA_VERSION = 2` — v1.0 (Phases 1, 3, 4)
- ✓ **SAF-01..11**: Collision-proof session dirs, body/request/WS size caps, separated bounded queues & O(1) Treeview eviction, structured storage error propagation & CLI exit codes, `resolve_path` traversal containment, idempotent finalize owner, non-blocking Tkinter Stop/New Session, safe extensions, pinned lockfile (`requirements.lock`), and Windows CI (`.github/workflows/ci.yml`) — v1.0 (Phases 1, 2, 3, 5)
- ✓ **RPL-01..07**: Strict `PASS`/`PARTIAL`/`FAIL` verdict policy, `SequenceCoordinator.notify()` wiring, offline isolation (`service_workers="block"`, `route_web_socket`, proxy lock, `ignore_https_errors=False`), exact binary/header matching, two-phase `peek -> dispatch -> commit`, EOF corruption handling, and single-pass streaming replay loader — v1.0 (Phase 2)
- ✓ **TST-01 & DOC-01..04**: Isolated `pytest -c pytest-recorder.ini` suite (`recorder_tests/`), retired `run_all.bat`, `README.md`/`SKILL.md` alignment, Cookie-Editor GPL-3.0 notices/provenance, and script-run-only packaging docs — v1.0 (Phase 5)
- ✓ Optional pure-CDP attach mode (`main_chrome_cdp` / `pure_cdp_client.py`) without `Runtime.enable`, `main_chrome` helpers, and Windows CI Tk-GC teardown fix (`1a5262a`) — post-v1.0

### Active

#### 1. Client-Side Storage & State (`STO`)
- [ ] Capture `localStorage` and `sessionStorage` snapshots (per-origin, per-page, on nav/stop) and live mutation events
- [ ] Capture `IndexedDB` database/store/record snapshots with configurable size bounds
- [ ] Capture `Cache Storage` metadata (cache names, request URLs, headers/sizes) with configurable size bounds
- [ ] Capture live cookie jar changes over time (not just end-of-session `_collect_cookies_now()`)

#### 2. Console, Errors, Dialogs & Browser Events (`EVT`)
- [ ] Capture `console.*` messages (`log`, `warn`, `error`, `info`, `debug`, args/location/timestamp)
- [ ] Capture `pageerror` (uncaught JS exceptions and unhandled promise rejections with stack traces)
- [ ] Capture `dialog` (`alert`, `confirm`, `prompt`, `beforeunload`) without blocking/breaking user interaction
- [ ] Capture renderer `crash`, `filechooser` (metadata/selected files), and popup `opener` relationships (`page_id` <-> `opener_page_id`)

#### 3. SSE, Workers & Cross-Context Messaging (`STR`)
- [ ] Capture Server-Sent Events (`Network.eventSourceMessageReceived`) and streaming chunk progress
- [ ] Attach CDP to Web Workers, Service Workers, and Shared Workers (`Target.setAutoAttach` + `page.on("worker")`)
- [ ] Capture cross-frame `window.postMessage` and `BroadcastChannel` messages
- [ ] Capture `RTCPeerConnection` signaling metadata (SDP offer/answer, ICE candidates, DataChannel lifecycle/messages)

#### 4. DOM & Interaction Completeness (`DOM`)
- [ ] Flush pending mutations on idle timer, `pagehide`/`beforeunload`, and SPA navigation (never drop the last <= 50 JS mutations)
- [ ] Enrich `childList`, `attributes`, and `characterData` mutations with bounded serialized HTML / `oldValue` / `oldText`
- [ ] Expand interaction capture (`pointer*`, `touch*`, `drag*`/`drop`, `wheel`, `contextmenu`, `resize`, `visibilitychange`, `selectionchange`, hover), keyboard modifiers (`ctrlKey`, `shiftKey`, `altKey`, `metaKey`, `code`, `repeat`), clipboard content, `contenteditable`, and file input metadata
- [ ] Track closed Shadow DOM roots created after init script in a `WeakMap` inside the `attachShadow` hook so DOM snapshots can serialize them when available
- [ ] Trigger DOM snapshots on SPA route changes (`pushState`/`replaceState`/`popstate`/`hashchange`) and before unload

#### 5. Visual, HAR & Session Metadata (`VIS`)
- [ ] Add configurable screenshot capture (off by default or explicit mode: on-navigation / on-interaction / interval) with bounded size/count
- [ ] Add HAR 1.2 exporter converting recorded session captures cleanly to standard `.har` JSON
- [ ] Capture Navigation & Resource Timing waterfall metrics (DNS, connect, TLS, TTFB, load)
- [ ] Capture session environment metadata (`viewport`, `devicePixelRatio`, `userAgent`, `locale`, `timezone`) and CDP TLS `securityDetails`
- [ ] Bump `SCHEMA_VERSION` to `3` with full `v1`/`v2` backward compatibility in `replay/loader.py` and honest strict/non-strict replay reporting

### Out of Scope

- **Redacting or filtering captured sensitive data** — Capturing every tab, password, token, cookie, and input value is intentional product behavior.
- **Modifying `gcode` / `gemini_code/` / `GCODE.md` / `gcode.py` / `tests/` / `pyproject.toml` packaging** — Those files belong to an unrelated tool and must remain untouched.
- **Expanding `main_chrome_cdp` (pure-CDP) mode** — That opt-in mode intentionally forbids `Runtime.enable` and browser script injection; v2.0 targets default Playwright + CDP modes (`isolated` and `main_chrome`).
- **Full interactive replay of new v2.0 streams** — Strict offline replay continues to validate network/schema truthfulness and report un-replayed captured features honestly rather than inventing speculative emulation for screenshots/IndexedDB/WebRTC/dialogs.
- **Non-browser OS/raw packet capture** — Browser Recorder remains a browser-level recorder, not a Wireshark/mitmproxy replacement.

## Context

- **Codebase state:** `main` is clean and green on CI (`4af3732`). All 5 v1.0 phases (16/16 plans, 37 audited findings) shipped and are verified by `pytest -c pytest-recorder.ini` (424+ tests on Windows Python `3.10` and `3.12`).
- **Environment:** Windows (`win32`) primary observed OS, Python `3.12.10` local (`requires-python >= 3.10`), Playwright `1.65.2` locked, Tkinter stdlib GUI, GitHub Actions Windows CI (`.github/workflows/ci.yml`), `gh` CLI `2.108.0` installed.
- **Architecture baseline:** Bounded single-consumer `PersistenceWorker`, `CaptureState` lifecycle (`IDLE -> RECORDING -> DRAINING -> SEALED`), `schema_version: 2`, separated `control_queue` / `ui_event_queue` / `command_queue`, and strict offline `ReplaySession`.
- **v2.0 origin:** Direct codebase audit of `browser_manager.py`, `storage.py`, `models.py`, and `config.py` identified 5 categories of missing capture capabilities in default Playwright + CDP modes.

## Constraints

- **Compatibility**: Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy**: Preserve full unredacted capture of every tab, password, token, cookie, and input value.
- **Repo Boundary**: Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies**: Keep runtime dependencies minimal and pinned (Playwright + explicit dev/test group for `websockets` / test runner).
- **Resource Bounds**: Every new capture stream MUST route disk I/O through `PersistenceWorker`, enforce configurable byte/item caps, and never block Tkinter or `NetworkRecorder.lock`.
- **Safety**: Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Full scope: all 37 audit findings (R1–R14, S1–S11, P1–P7, T1, D1–D4) | Complete remediation of High, Medium, and Low findings in v1.0 | ✓ Good |
| R8: Save downloads to disk via `download.save_as()` with real path/hash | Verified download artifacts in `isolated` mode with honest `main_chrome` capability reporting | ✓ Good |
| D4: Leave `gcode`/`gemini_code/` untouched & Out of Scope | Keeps unrelated tool isolated and avoids unauthorized changes to `pyproject.toml` | ✓ Good |
| v2.0: Target default Playwright + CDP modes (`isolated`, `main_chrome`) | Pure-CDP mode (`main_chrome_cdp`) is rare opt-in and structurally forbids injected JS / `Runtime.enable` | — Pending |
| v2.0: Bump `SCHEMA_VERSION = 3` keeping `v1`/`v2` replay compatibility | Cleanly signals new capture manifests (`storage`, `console`, `dialogs`, `sse`, `workers`, `messaging`, `screenshots`, `timing`, etc.) without breaking old captures | — Pending |
| v2.0: Keep strict replay truthful on new streams | Replay stays offline-isolated and flags unsupported captured streams honestly instead of pretending to emulate WebRTC/IndexedDB/etc. | — Pending |
| v2.0: Skip research pass | All v2.0 gaps were audited directly from the codebase; proceed directly to requirements and roadmap | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-12-24 after starting v2.0 milestone*
