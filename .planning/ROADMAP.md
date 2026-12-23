# Roadmap: Browser Recorder

## Overview

Hardening Browser Recorder and its offline Strict Mock Mode replay engine to remediate all 37 audited findings (`R1–R14`, `S1–S11`, `P1–P7`, `T1`, `D1–D4`). Work proceeds in five dependency-ordered phases: locking the capture lifecycle and `schema_version=2` contract first (with incremental `pytest` harness bootstrap), rebuilding replay truthfulness and offline isolation against that finalized schema, introducing bounded async persistence and non-blocking GUI/CLI queues, completing capture fidelity and config cleanup, and closing with dependency pinning, CI, retiring `run_all.bat`, and docs/licensing alignment.

### Repository & Product Boundaries

- **Full unredacted capture preserved:** Capturing every tab, password, token, cookie, and input value is intentional product behavior; only misleading flags and documentation implying filtering are updated (`REC-13`).
- **Unrelated `gcode` workspace isolated:** `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, and `requirements-gcode.txt` remain untouched.
- **Legacy artifact safety:** Do not modify gitignored `network_recorder_old.py`, overwrite existing `captures/`, or run tests against real `user_data/`.
- **WIP baseline guard:** Before Phase 1 edits, snapshot the uncommitted 6-file `main_chrome` / `recorded_hosts` diff (`README.md`, `browser_manager.py`, `config.py`, `gui.py`, `network_recorder.py`, `record_cli.py`) and preserve existing CRLF/LF line endings throughout.

## Phases

**Phase Numbering:**
- Integer phases (1, 2, 3, 4, 5): Planned milestone work
- Decimal phases (e.g., 2.1, 2.2): Urgent insertions (created via `/gsd-phase --insert`)

- [x] **Phase 1: Capture Contract, Lifecycle & Test Bootstrap** - Lock the `CaptureState` lifecycle, correlation/body/failure integrity, `schema_version=2` on-disk contract, collision-proof storage with error propagation, safe Windows extensions, and incremental `recorder_tests/` bootstrap. (completed 2026-12-23)
- [x] **Phase 2: Replay Truthfulness, Strict Isolation & Path Safety** - Enforce capture-root path containment, strict offline isolation (`service_workers="block"`, `route_web_socket`, TLS policy), binary `post_data_sha256` matching, two-phase consume-after-dispatch, sequence notification, EOF corruption handling, single-pass streaming load, and honest `PASS`/`PARTIAL` verdicts. (completed 2026-12-23)
- [x] **Phase 3: Async Persistence, Resource Bounds & Non-Blocking UX** - Move disk I/O onto a bounded single-consumer `PersistenceWorker`, cap request/response/WS memory, separate control vs UI/command queues, and make Tkinter Stop/New Session non-blocking with O(1) Treeview eviction. (completed 2026-12-23)
- [x] **Phase 4: Capture Completeness, Cleanup & Honest Config** - Fix Shadow DOM serialization, persist real downloads to disk, close frame/nav memory leaks, add bounded CDP-only reconciliation, validate `DevToolsActivePort`, and audit/document `AppConfig` flags. (completed 2026-12-23)
- [x] **Phase 5: Full Quality Gate, Dependency Pinning, CI & Docs** - Complete the `recorder_tests/` regression suite and retire `run_all.bat`, pin Playwright runtime/dev manifests, enable Windows GitHub Actions CI, align `README.md`/`SKILL.md`, and bundle Cookie-Editor GPL-3.0 notices. (completed 2026-12-23)

## Phase Details

### Phase 1: Capture Contract, Lifecycle & Test Bootstrap
**Goal**: Recordings strictly respect the Start/Stop interval, never corrupt or silently lose transactions/errors/directories, emit a finalized `schema_version=2` contract ready for replay, and run inside an isolated `pytest` harness.
**Depends on**: Nothing (first phase; pre-condition: snapshot uncommitted 6-file `main_chrome` / `recorded_hosts` WIP diff before editing)
**Requirements**: REC-01, REC-02, REC-03, REC-04, REC-05, REC-12, REC-14, SAF-01, SAF-05, SAF-07, SAF-09
**Success Criteria** (what must be TRUE):
  1. Events occurring in `IDLE`/`SEALED` are dropped across all capture entry points, while `DRAINING` rejects new initiations and accepts only already-tracked in-flight completions through a single idempotent `finalize_capture_session()` owner.
  2. Identical concurrent requests never cross-wire via blind `pop(0)` (ambiguous collisions emit `AMBIGUOUS_COLLISION`), Path-2 correlations preserve response bodies via the shared body-finalization helper, valid empty `200`/`HEAD`/`204`/`304` responses record `body_status="EMPTY"` instead of `Body unavailable`, and duplicate uncorrelatable CDP/Playwright failures carry deterministic `failure_group_id` links.
  3. New sessions create unique microsecond+UUID directories with `exist_ok=False`, refuse to overwrite/truncate existing captures, sanitize resource extensions to `^\.[a-z0-9]{1,9}$` with `.bin` fallback and Windows reserved-name safety, and emit `schema_version=2` with `post_data_sha256`, `body_status`, `failure_group_id`, and `duration.total_seconds()`.
  4. Storage write failures propagate via `StorageWriteResult` / `SessionFinalizeResult` into sticky session error state, fail finalize, and cause `record_cli.py` to exit `3` (`1` browser/startup failure, `2` bad args including negative/NaN `--duration`), with zero `print("DEBUG: ...")` stdout leaks.
  5. Session start/end resets `loader_to_seq` and `recorded_hosts` while preserving live `FrameRegistry` mappings (using `weakref.WeakKeyDictionary` + CDP `frameId` instead of `_impl_obj._guid`), and the bootstrapped `pytest -c pytest-recorder.ini` harness executes real assertions in `recorder_tests/` without collecting any `gcode` tests in `tests/`.
**Notes**:
  - `TST-01` test harness bootstrap starts incrementally in this phase (`requirements-dev.txt`, `pytest-recorder.ini`, `recorder_tests/`) and completes in Phase 5; `TST-01` is mapped solely to Phase 5 in Traceability so every requirement maps to exactly one phase.
  - Lands all on-disk schema additions (`schema_version=2`, `body_status`, `failure_group_id`, `post_data_sha256`) together so Phase 2 never revises the format a second time.
  - Adds non-breaking optional `cfg: Optional[AppConfig] = None` constructor injection (full flag audit completed under `REC-13` in Phase 4).
  - Keeps drain timeouts configurable so existing fast unit tests (e.g., `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw`) stay fast, and preserves uncommitted `main_chrome`/`recorded_hosts` behavior.
**Plans**: 4/4 plans complete
- [x] 01-01-PLAN.md
- [x] 01-02-PLAN.md
- [x] 01-03-PLAN.md
- [x] 01-04-PLAN.md

### Phase 2: Replay Truthfulness, Strict Isolation & Path Safety
**Goal**: Offline Strict Mock Mode replay prevents path traversal and live network escapes, matches and dispatches transactions strictly without silent coercion, streams manifests within memory bounds, and reports `PASS` only when replay was genuinely complete and isolated.
**Depends on**: Phase 1 (consumes `schema_version=2`, `body_status`, `failure_group_id`, and `post_data_sha256`)
**Requirements**: RPL-01, RPL-02, RPL-03, RPL-04, RPL-05, RPL-06, RPL-07, SAF-06
**Success Criteria** (what must be TRUE):
  1. `replay/loader.py` `resolve_path` rejects `""`, `\x00`, absolute, drive-relative, UNC, leading-slash, and `..` inputs pre-join and enforces `Path.resolve(strict=False).is_relative_to(base_real)`, rejecting escapes and cross-drive paths with corruption errors.
  2. Strict replay runs with `service_workers="block"`, context-level `route_web_socket(re.compile(r"^wss?://", re.IGNORECASE))` closing sockets without `connect_to_server()`, and `ignore_https_errors=False` default — verified against live local ephemeral HTTP and WS/WSS servers with zero outbound packets.
  3. `RequestMatcher` enforces exact binary `post_data_sha256` equality and full response identity (status, headers per explicit documented policy, body hash, error), while `NetworkInterceptor` runs two-phase `peek -> dispatch -> commit`, rejects missing/zero/out-of-range status codes (never coercing to `200`), handles `204`/`304` with no body, treats `route.fulfill`/`route.abort` errors as fatal, and fires `SequenceCoordinator.notify()` exactly once after confirmed dispatch.
  4. Strict `PASS` (exit `0`) requires zero fatal mismatches, zero pending required transactions, zero required unsupported features (popups, secondary pages, nav errors, zero-nav sessions, un-replayed WS/interactions/mutations/downloads), and zero truncated JSONL tails; `--non-strict` reports `PARTIAL` explicitly.
  5. `replay/loader.py` parses `manifest.jsonl` in a single streaming pass (no blank-line `None` yields, malformed final lines surfaced per policy), accepts legacy `v1` manifests with warning while rejecting future/invalid `schema_version`, and keeps `tracemalloc` under 10 MB on 100k manifest lines.
**Research Flags**:
  - **Spike needed (`P3`, `P4`):** Empirically verify in Playwright `1.65.2` that (a) `route_web_socket` blocks both `ws://` and `wss://` across pages, iframes, and workers with zero TCP packets hitting a local server, (b) `route.fulfill()` works for mocked `https://` with `ignore_https_errors=False`, (c) SPA `navigator.serviceWorker.register()` behavior under `service_workers="block"` is handled cleanly, and (d) the exact response header normalization policy for `_candidates_interchangeable()` is finalized.
**Notes**:
  - Intentionally update conflicting existing test assertions (`test_truncated_final_line_tolerated` for `RPL-06` and `test_candidates_interchangeable_helper` for `RPL-04`) in the same plan that lands those behavior changes.
**Plans**: 3/3 plans complete
- [x] 02-01-PLAN.md — Loader containment, `schema_version` validation, EOF/blank-line handling & single-pass streaming (`SAF-06`, `RPL-06`, `RPL-07`)
- [x] 02-02-PLAN.md — Matcher binary/header identity, failure groups, two-phase dispatch & `SequenceCoordinator.notify()` (`RPL-02`, `RPL-04`, `RPL-05`)
- [x] 02-03-PLAN.md — Strict offline isolation (`service_workers="block"`, `route_web_socket`, `ignore_https_errors=False`), honest `PASS`/`PARTIAL`/`FAIL` verdicts & live HTTP+WS+SW tests (`RPL-01`, `RPL-03`)

### Phase 3: Async Persistence, Resource Bounds & Non-Blocking UX
**Goal**: Recording stays responsive under heavy traffic and long sessions with bounded RAM and queue usage, disk I/O off the lock and Playwright hot path, and a Tkinter UI that never freezes on Stop or New Session.
**Depends on**: Phase 1, Phase 2 (builds on Phase 1's lifecycle/error contracts; ordered after Phase 2 to keep the replay refactor isolated)
**Requirements**: REC-06, SAF-02, SAF-03, SAF-04, SAF-08
**Success Criteria** (what must be TRUE):
  1. Disk writes run exclusively on a dedicated single-consumer `PersistenceWorker` (`persistence_worker.py`) with causal resource-before-manifest ordering and item/byte backpressure budgets, while all Playwright Sync API calls remain strictly on `BrowserManager.run()` outside `NetworkRecorder.lock`; worker errors propagate honestly to session finalize status.
  2. Oversized responses and request bodies are bounded via preflight `Content-Length`/`encodedDataLength` cutoffs, post-read response caps, explicit request-body caps, chunked worker disk write/hash, and path/ID sanitization before unbounded RAM accumulation occurs.
  3. WebSocket frames persist incrementally to disk with no unbounded `WebSocketState.frames` retention (`O(1)` memory per connection), and queues are separated into `control_queue`, bounded `ui_event_queue` (`maxsize=4096` with drop counter in GUI; `None` null sink in CLI), and bounded `command_queue` (`maxsize=8192`).
  4. Tkinter Stop and New Session never block the UI thread; `new_session()` waits for full drain and worker/browser thread exit (keeping cookie snapshots on the Playwright thread via `command_queue`), and Treeview row eviction runs in `O(1)` via `collections.deque`.
**Research Flags**:
  - **Conditional spike (`S2`):** Evaluate CDP streaming (`Network.streamResourceContent` / `Fetch.takeResponseBodyAsStream` + `IO.read`) only if Phase 3 testing reveals unlabelled streaming responses bypassing preflight `Content-Length`/`encodedDataLength` caps and causing unacceptable RAM spikes.
**Plans**: TBD
**UI hint**: yes

### Phase 4: Capture Completeness, Cleanup & Honest Config
**Goal**: DOM snapshots capture open shadow trees cleanly, downloads record real verified files and statuses, long-running frame/navigation maps do not leak, delayed CDP-only transactions reconcile deterministically, and `AppConfig` accurately reflects implemented behavior including full unredacted capture.
**Depends on**: Phase 3 (builds on bounded persistence worker, queue separation, and non-blocking Stop)
**Requirements**: REC-07, REC-08, REC-09, REC-10, REC-11, REC-13
**Success Criteria** (what must be TRUE):
  1. DOM snapshots execute the fixed `__recorder_serializeDOM` serializer with proper HTML escaping, void-element handling, and open shadow root capture (explicitly documenting closed shadow roots as unavailable).
  2. Downloads persist via `download.save_as()` into synthetic `downloads/<dl_id><safe_ext>` paths (never `suggested_filename` on disk) with real byte size, SHA-256 hash, and `download.failure()` / completion status — never fabricating `success=True` — and report `isolated` vs `main_chrome` remote CDP limitations honestly.
  3. `FrameRegistry.remove_frame` discards GUIDs from `_page_frames` and deletes empty sets, dead `recent_navs` is removed, `frame_urls`/`latest_nav_id`/`latest_dom_id` are purged on detach/close, `DevToolsActivePort` values are validated (`1..65535`, `/devtools/`), and successful CDP-only pending records reconcile cleanly inside a bounded grace window (`CDP_ONLY_UNCORRELATED`).
  4. Every `AppConfig` flag is either wired, removed, or explicitly documented as fixed/unimplemented (including `record_text_input_values=False`, `save_headers`, `save_initiators`, `save_images`, `save_fonts`, `save_media`, `enable_har`, `enable_screenshots`), and docs explicitly confirm full unredacted capture.
**Research Flags**:
  - **Spike needed (`R8`):** Empirically verify with a slow local HTTP download server under both `launch_persistent_context` (`accept_downloads=True`) and `main_chrome` remote CDP mode how `download.save_as()` behaves (greenlet blocking on concurrent asset capture, cancellation semantics, remote CDP exception behavior, and Windows `WinError 32` timing).
**Plans**: 3/3 plans complete
- [x] 04-01-PLAN.md — Shadow DOM serializer (`REC-07`), `FrameRegistry`/nav map cleanup (`REC-09`, `REC-10`) & `DevToolsActivePort` validation
- [x] 04-02-PLAN.md — Honest download persistence (`REC-08`) & bounded CDP-only reconciliation (`REC-11`)
- [x] 04-03-PLAN.md — `AppConfig` honesty audit, dead-flag removal & full `self.cfg` injection (`REC-13`, `I-06`)

### Phase 5: Full Quality Gate, Dependency Pinning, CI & Docs
**Goal**: All 37 remediations are guarded by a fast, deterministic, Windows-first `pytest` suite in CI with pinned manifests, deceptive `run_all.bat` is retired, documentation matches shipped CLI/disk artifacts, and vendored Cookie-Editor carries accurate GPL-3.0 provenance.
**Depends on**: Phase 1, Phase 2, Phase 3, Phase 4
**Requirements**: TST-01, SAF-10, SAF-11, DOC-01, DOC-02, DOC-03, DOC-04
**Success Criteria** (what must be TRUE):
  1. `pytest -c pytest-recorder.ini` runs `recorder_tests/` with `timeout_method = thread`, ephemeral `127.0.0.1:0` ports, isolated temp dirs, and real assertions covering existing unit/replay suites and regressions for all 37 findings (collecting zero `gcode` tests); `run_all.bat` is retired and legacy `test_reliability_*.py` scripts are explicitly migrated or retired.
  2. `requirements.txt` specifies `playwright>=1.60.0,<1.66`, `requirements.lock` pins `playwright==1.65.2` and `greenlet==3.5.6`, and `requirements-dev.txt` declares `pytest>=8.4.2,<10`, `pytest-timeout==2.5.0`, and `websockets==15.0.1`.
  3. `.github/workflows/ci.yml` runs `recorder_tests/` on `windows-latest` for Python `3.10` and `3.12` (installing Chromium without `--with-deps` on Windows, `timeout-minutes: 20`) and fails nonzero on any test or dependency failure.
  4. `README.md` and `SKILL.md` use `--non-strict` (not `--no-strict`), document actual disk filenames (`manifest.jsonl`, `resources/`, `interaction.jsonl`), identify Browser Recorder as script-run-only separate from `gcode`'s `pyproject.toml`, and `extensions/cookie-editor/` bundles verbatim GPL-3.0 `LICENSE`, notices, and verified `1.13.0` `PROVENANCE.md`.
**Plans**: 3/3 plans complete
- [x] 05-01-PLAN.md — Port `test_recorder_unit.py` (6) & `test_replay_foundation.py` (40), add live WS lifecycle test (`websockets==15.0.1`), retire `run_all.bat` & 4 `test_reliability_*.py` (`TST-01`)
- [x] 05-02-PLAN.md — Pin `requirements.txt`/`requirements.lock`/`requirements-dev.txt`, add Windows CI workflow & repo gate tests (`SAF-10`, `SAF-11`, `TST-01`)
- [x] 05-03-PLAN.md — Align `README.md`/`SKILL.md` (preserving WIP lines 40–42), bundle Cookie-Editor GPL-3.0 `LICENSE`/`NOTICE`/`PROVENANCE.md` & `DOC-01..04` gates (`DOC-01..04`)

## Progress

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Capture Contract, Lifecycle & Test Bootstrap | 4/4 | Complete    | 2026-12-23 |
| 2. Replay Truthfulness, Strict Isolation & Path Safety | 3/3 | Complete    | 2026-12-23 |
| 3. Async Persistence, Resource Bounds & Non-Blocking UX | 3/3 | Complete    | 2026-12-23 |
| 4. Capture Completeness, Cleanup & Honest Config | 3/3 | Complete    | 2026-12-23 |
| 5. Full Quality Gate, Dependency Pinning, CI & Docs | 3/3 | Complete    | 2026-12-23 |
