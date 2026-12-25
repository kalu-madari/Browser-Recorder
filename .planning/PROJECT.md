# Browser Recorder

## What This Is

Browser Recorder is a Python 3.10+ / Playwright desktop (Tkinter GUI) and headless CLI tool that captures browser sessions — network transactions (CDP + Playwright dual-source), request/response bodies, WebSockets, DOM snapshots, navigations, interactions, mutations, and downloads — to disk as JSONL/binary capture directories, paired with an offline Strict Mock Mode replay engine (`replay/`). It is used by operators, automated agents (`SKILL.md` / `record_cli.py`), and CI workflows that need faithful, reproducible session capture and offline replay.

## Core Value

Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## Current State

**Shipped:** **v3.0 Operator UX, Deduplication, Replay & Media** (2026-12-25) — 6 phases (12–17), 9/9 plans, 19/19 requirements, **558/558 tests passing** (`pytest -c pytest-recorder.ini -q`).

Previous milestones:
- **v2.0 Full-Fidelity Browser Capture** (2026-12-24) — Phases 6–11, 12/12 plans, 26/26 requirements, 486/486 tests green (CI `51628422719`).
- **v1.0 Audit Remediation** — Phases 1–5, 16/16 plans, 37 audited findings, 424/424 tests green.

## Current Milestone: v4.0 Modern GUI & Full-Fidelity Capture

**Goal:** Replace the dated Tkinter-only interface with a pixel-faithful Light Hybrid + VS Code Dark Modern local Web UI (zero new Python dependencies), close the remaining browser-layer capture blind spots, and finish the v3.0 dedup & docs backlog.

**Target features:**
- **Modern Local Web UI (Light Hybrid + VS Code Dark Modern):** stdlib HTTP + live SSE backend bound strictly to `127.0.0.1` (per-launch auth token + origin/Host checks) opened in a Chrome/Edge `--app=` window with browser fallback — left icon rail (`Network`, `Streams`, `Storage`, `Console`, `Media`, `Settings`), clickable `captures/<date>` open-folder button, `☀ | ☾` theme toggle, 6-chip KPI strip, filterable request table, live **Request Inspector** (`Headers | Body | Timing | TLS` with unredacted headers, JSON preview & waterfall timing bar), and Chrome remote-debugging onboarding banner.
- **Capture-Gap Upgrades:** Worker & Service Worker CDP `Network.enable` / `Runtime.enable` on flattened worker sessions; CDP response provenance (`remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `connectionReused`) + `requestWillBeSentExtraInfo` / `responseReceivedExtraInfo` wire headers; bounded `Cache Storage` response body capture + `IndexedDB` binary/mutation upgrades; `adoptedStyleSheets` / CSSOM serialization in `DOM_SERIALIZER_JS`; expanded Web Vitals (`paint`/FCP, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`).
- **v3.0 Backlog Polish:** SHA-256 content-addressed dedup extended to `request_bodies/`, `websocket/`, and `indexeddb/`; `README.md` & `SKILL.md` synced for v3.0/v4.0 flags & GUI; `config.py` docstring refresh.

**Approved visual references:**
- Light Mode: `.planning/design/v4-light-hybrid.jpg`
- Dark Mode (VS Code Dark Modern): `.planning/design/v4-vscode-dark.jpg`

## Next Milestone Goals

See **Current Milestone: v4.0 Modern GUI & Full-Fidelity Capture** above.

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
- ✓ **SCH-01..03**: `SCHEMA_VERSION = 3` (with `v1`/`v2`/`v3` replay compat), 14 explicit v2.0 capability flags, lazy stream helpers, generic `PersistenceWorker` `"stream_jsonl"` / `"stream_artifact"` tasks, and split replay verdict policy — v2.0 (Phase 6)
- ✓ **DOM-01..06**: Idle/unload/pre-SPA mutation flushing (`takeRecords()`), bounded rich `childList`/`attributes`/`characterData` previews & old values, expanded throttled interaction events, keyboard modifiers/clipboard/`contenteditable`/file metadata, `WeakMap`-tracked closed Shadow DOM serialization, and debounced SPA DOM snapshots — v2.0 (Phase 7)
- ✓ **EVT-01..04**: Bounded `console.*` and `pageerror`/unhandled rejection capture, renderer `crash` capture (`required=True`), auto dialog handling (CDP `observe_cdp` headed + Playwright `auto_safe` headless), dual popup `opener_page_id` linking, and non-blocking `filechooser` tracking — v2.0 (Phase 8)
- ✓ **STO-01..05**: `localStorage`/`sessionStorage` hooks & snapshots, bounded `IndexedDB` `"stream_artifact"` snapshots (`25 MB` cap, safe binary summaries), `Cache Storage` metadata snapshots, and `1.5 s` live cookie jar diff polling (`recorded_hosts` filtered in `main_chrome`) — v2.0 (Phase 9)
- ✓ **STR-01..04**: SSE capture (`Network.eventSourceMessageReceived` with HTTP sequence correlation), Web/Service/Shared Worker tracking (`page.on("worker")` + `Target.setAutoAttach`), `window.postMessage` & `BroadcastChannel` hooks, and `RTCPeerConnection` / `RTCDataChannel` signaling metadata — v2.0 (Phase 10)
- ✓ **VIS-01..04**: Configurable bounded viewport screenshots (`screenshot_mode`), standalone HAR 1.2 exporter CLI (`har_exporter.py` + `export_har_cli.py`), Navigation/Resource Timing waterfalls (`timing.jsonl`), session `environment` metadata, and CDP TLS `securityDetails` — v2.0 (Phase 11)
- ✓ **CLI-01..03 & DOC-05**: Pre-drain `snapshot_final_state()` before `begin_drain()`, full v2.0 `record_cli.py` flags + `--export-har`, and `README.md` / `SKILL.md` synced to `schema_version: 3` — v3.0 (Phase 12)
- ✓ **GUI-01..03**: Compact v2.0 capture controls + `Options…` modal (non-mutating `self.cfg`), lock-free `get_stream_counters()` live counter line, and background **Export HAR…** in `gui.py` — v3.0 (Phase 13)
- ✓ **DED-01..03**: Config-only `AppConfig.enable_dedup`, SHA-256 dedup for `resources/` (incl. 0-byte bodies) and isolated per-subdir `screenshots/` + `screencast/` (missing-file recovery + symlink safety), `ResourceRecord.extension` preservation, and `dedup_hits` / `dedup_bytes_saved` in `session.json["runtime_metrics"]` — v3.0 (Phase 14)
- ✓ **RPL-08..11**: Opt-in Strict Mock Mode replay expansion (`--seed-storage`, `--replay-sse`, `--replay-dialogs` in `replay/state.py`, `replay/network.py`, `replay/session.py`, `replay_cli.py`) with strict `UnsupportedReplayFeature` honesty and `tcp_connections == 0` verified in real Chromium — v3.0 (Phase 15)
- ✓ **SCR-01..03**: Bounded CDP `Page.startScreencast` recording (6 `AppConfig` fields, `record_cli.py` flags, immediate `Page.screencastFrameAck`, logical caps + single `truncated=True` marker, Phase 14 dedup reuse, `ReplayWarning`) + optional `ffmpeg`-on-PATH exporter (`screencast_exporter.py` + `export_screencast_cli.py`) — v3.0 (Phase 16)
- ✓ **DWN-01..02**: Browser-level CDP `Browser.setDownloadBehavior` download capture in `main_chrome` mode (`.cdp_staging`, `IDLE` pre-Start deferral, GUID canonical containment, in-flight `max_resource_size` cancel, Stop cleanup + `behavior="default"` restore, dynamic `capabilities["downloads"]`) verified against isolated temp Chromium — v3.0 (Phase 17)

### Active

- Modern Local Web UI (Light Hybrid + VS Code Dark Modern) with left icon rail, KPI strip, clickable capture-folder button, theme toggle, live Request Inspector, and full `Settings` (incl. `enable_dedup` & screencast) — scoping in `REQUIREMENTS.md`
- Remaining browser-layer capture blind spots (Worker/SW CDP `Network`+`Runtime`, CDP response provenance & `extraInfo` wire headers, `Cache Storage` bodies, `IndexedDB` binary/mutations, `adoptedStyleSheets`/CSSOM, Web Vitals) — scoping in `REQUIREMENTS.md`
- v3.0 backlog polish (`request_bodies/`/`websocket/`/`indexeddb/` dedup, `README.md`/`SKILL.md` sync, `config.py` docstring refresh) — scoping in `REQUIREMENTS.md`

### Out of Scope

- **Redacting or filtering captured sensitive data** — Capturing every tab, password, token, cookie, and input value is intentional product behavior.
- **Modifying `gcode` / `gemini_code/` / `GCODE.md` / `gcode.py` / `tests/` / `pyproject.toml` packaging** — Those files belong to an unrelated tool and must remain untouched.
- **Expanding `main_chrome_cdp` (pure-CDP) mode** — That opt-in mode intentionally forbids `Runtime.enable` and browser script injection; v2.0 targets default Playwright + CDP modes (`isolated` and `main_chrome`).
- **Full interactive replay of new v2.0 streams** — Strict offline replay continues to validate network/schema truthfulness and report un-replayed captured features honestly rather than inventing speculative emulation for screenshots/IndexedDB/WebRTC/dialogs.
- **Non-browser OS/raw packet capture** — Browser Recorder remains a browser-level recorder, not a Wireshark/mitmproxy replacement.

## Context

- **Codebase state:** `main` has shipped **v1.0**, **v2.0**, and **v3.0** (17 phases, 37 plans, **558 tests passing** locally on Windows Python `3.12.10`). Note: commits since `ef5da90` (v2.0 archive + v3.0 Phases 12–17 + tags `v2.0` / `v3.0`) are local and awaiting push if desired.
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
| v2.0: Target default Playwright + CDP modes (`isolated`, `main_chrome`) | Pure-CDP mode (`main_chrome_cdp`) is rare opt-in and structurally forbids injected JS / `Runtime.enable` | ✓ Good |
| v2.0: Bump `SCHEMA_VERSION = 3` keeping `v1`/`v2` replay compatibility | Cleanly signals new capture manifests (`storage`, `console`, `dialogs`, `sse`, `workers`, `messaging`, `screenshots`, `timing`, etc.) without breaking old captures | ✓ Good |
| v2.0: Keep strict replay truthful on new streams | Replay stays offline-isolated and flags unsupported captured streams honestly instead of pretending to emulate WebRTC/IndexedDB/etc. | ✓ Good |
| v2.0: Modular JS probe files (`storage_probes.py`, `stream_probes.py`, `timing_probes.py`) | Keeps `browser_manager.py` maintainable while adding comprehensive browser-side hooks | ✓ Good |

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
*Last updated: 2026-12-25 after starting v4.0 milestone*
