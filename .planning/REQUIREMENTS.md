# Requirements: Browser Recorder & Replay Hardening

**Defined:** 2026-12-22
**Core Value:** Recording and replay must be **truthful and strictly bounded** — records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## v1 Requirements

All 37 audited findings (`R1–R14`, `S1–S11`, `P1–P7`, `T1`, `D1–D4`) are committed in v1 scope. Full unredacted capture of every tab, password, token, cookie, and input value is intentional product behavior.

### Recording & Data Integrity (`REC`)

- [x] **REC-01** *(R1)*: Enforce `IDLE -> RECORDING -> DRAINING -> SEALED` capture state machine across all browser, DOM, interaction, navigation, mutation, download, and network entry points; during `DRAINING` accept only already-tracked in-flight completions and reject new initiations.
- [x] **REC-02** *(R2)*: Eliminate blind `pop(0)` correlation on fingerprint collisions; require `(url, method, page_id)` identity match and mark unresolvable collisions `AMBIGUOUS_COLLISION` without cross-wiring headers, bodies, page/frame IDs, or responses.
- [x] **REC-03** *(R3)*: Route every completed transaction with a response and no saved resource through one shared response-body finalization routine so Path-2 (and Path-1/Path-3) correlations preserve bodies.
- [x] **REC-04** *(R4)*: Track `body_status` separately from body length so valid empty `200`, `HEAD`, `204`, and `304` responses are recorded explicitly as `EMPTY` rather than flagged as `Body unavailable`.
- [x] **REC-05** *(R5)*: Assign deterministic `failure_group_id` / ambiguity links connecting uncorrelatable duplicate CDP + Playwright failures within `(page_id, method, normalised_url, failure_time_window)` so strict replay consumes one physical failure per group without collapsing distinct retries.
- [x] **REC-06** *(R6)*: Move blocking disk I/O off `NetworkRecorder.lock` and Playwright event callbacks onto a bounded single-consumer `PersistenceWorker` while keeping Playwright Sync API reads strictly on the Playwright thread (off-lock).
- [x] **REC-07** *(R7)*: Invoke fixed `__recorder_serializeDOM` with correct HTML escaping and void-element handling so DOM snapshots capture open shadow roots (documenting closed shadow roots as unavailable).
- [x] **REC-08** *(R8)*: Persist downloads to disk via `download.save_as()` into synthetic `downloads/<dl_id><safe_ext>` paths with real SHA-256 hash, byte size, and `download.failure()` / completion status (never fake `success=True`), handling `isolated` vs `main_chrome` remote CDP modes honestly.
- [x] **REC-09** *(R9)*: Fix `FrameRegistry.remove_frame` leak by discarding GUIDs from `_page_frames` and deleting empty sets.
- [x] **REC-10** *(R10)*: Remove write-only `recent_navs` and purge `frame_urls`, `latest_nav_id`, and `latest_dom_id` entries on frame detach and page close.
- [x] **REC-11** *(R11)*: Add bounded grace-window reconciliation and finalization for successful CDP-only pending records (`CDP_ONLY_UNCORRELATED`).
- [x] **REC-12** *(R12)*: Reset `loader_to_seq` and `recorded_hosts` at session start/end while preserving live `FrameRegistry` across GUI Stop/Start, replacing private `_impl_obj._guid` (and unsafe `id()` fallback) with `weakref.WeakKeyDictionary` + CDP `frameId`.
- [x] **REC-13** *(R13)*: Wire practical `AppConfig` flags, remove or document dead/misleading ones (including `record_text_input_values=False`, `save_headers`, `save_initiators`, `save_images`, `save_fonts`, `save_media`, `enable_har`, `enable_screenshots`), add optional `cfg: Optional[AppConfig] = None` constructor injection, and explicitly document full unredacted capture.
- [x] **REC-14** *(R14)*: Emit and validate `SCHEMA_VERSION = 2` in `session.json` and manifests (missing = legacy `v1` compat + warning; future/invalid versions rejected), landing `body_status`, `failure_group_id`, and `post_data_sha256` together before replay consumes them.

### Capture Safety, Storage, CLI & GUI (`SAF`)

- [x] **SAF-01** *(S1)*: Generate collision-proof session directory IDs using microseconds + UUID with `exist_ok=False`, refusing to reinitialize or truncate an existing capture directory.
- [x] **SAF-02** *(S2)*: Enforce size limits before unbounded RAM accumulation via preflight `Content-Length`/`encodedDataLength` cutoff, post-read response cap, explicit request-body cap, chunked worker disk write/hash, and path/ID sanitization.
- [x] **SAF-03** *(S3)*: Persist WebSocket frames incrementally to disk and drop unbounded in-memory `WebSocketState.frames` retention (`O(1)` memory per connection).
- [x] **SAF-04** *(S4)*: Separate `control_queue` (low-volume lifecycle), bounded `ui_event_queue` (`maxsize=4096` with drop counter in GUI; `None` null sink in CLI), and bounded `command_queue` (`maxsize=8192`); replace O(N) GUI Treeview eviction with O(1) `deque`.
- [x] **SAF-05** *(S5)*: Return structured `StorageWriteResult` / `SessionFinalizeResult` from `StorageManager`, maintain sticky session error state, fail finalize on required write failures, and exit `record_cli.py` with code `3` (`1` browser/startup failure, `2` bad args).
- [x] **SAF-06** *(S6)*: Enforce capture-root containment in `replay/loader.py` `resolve_path` via pre-join Windows syntactic rejection (`""`, `\x00`, absolute, drive-relative, UNC, leading slashes, `..`) plus `Path.resolve(strict=False).is_relative_to(base_real)`.
- [x] **SAF-07** *(S7)*: Fix CLI startup failure cleanup, validate `--duration` (`isfinite` and `>= 0`), wrap execution in `try/finally`, fix `duration.total_seconds()` 24h wrap, remove `print("DEBUG: ...")` stdout leaks in `browser_manager.py`, and route Stop/CLI through a single idempotent `finalize_capture_session()` owner.
- [x] **SAF-08** *(S8)*: Make Tkinter Stop and New Session non-blocking by offloading stop/flush wait off the Tk thread while gating `new_session()` on full drain + thread exit and keeping cookie snapshots on the Playwright thread via `command_queue`.
- [x] **SAF-09** *(S9)*: Restrict `determine_extension` to strict `^\.[a-z0-9]{1,9}$` allowlist on both URL suffix and MIME-guessed extensions with `.bin` fallback and Windows reserved-name safety.
- [x] **SAF-10** *(S10)*: Raise `requirements.txt` floor to `playwright>=1.60.0,<1.66` (for `no_defaults=True`) and lock `playwright==1.65.2` + `greenlet==3.5.6` in `requirements.lock`.
- [x] **SAF-11** *(S11)*: Add `.github/workflows/ci.yml` running `recorder_tests/` via `pytest -c pytest-recorder.ini` on `windows-latest` (Python `3.10` and `3.12`, `playwright install chromium` without `--with-deps` on Windows, `timeout-minutes: 20`).

### Replay Engine Truthfulness & Isolation (`RPL`)

- [x] **RPL-01** *(P1)*: Define strict `PASS` to require 0 fatal mismatches, 0 pending required transactions, 0 required unsupported features (popups/secondary pages, nav errors, zero-nav sessions, un-replayed WS/interactions/mutations/downloads), and 0 truncated JSONL tails; define explicit `--non-strict` `PARTIAL` policy.
- [x] **RPL-02** *(P2)*: Wire `SequenceCoordinator.notify()` after confirmed fulfill/abort dispatch (preventing double-notify) and enforce expected sequence ordering.
- [x] **RPL-03** *(P3)*: Enforce strict offline replay isolation via `service_workers="block"`, context-level `route_web_socket(re.compile(r"^wss?://", re.IGNORECASE))` closing without `connect_to_server()`, and `ignore_https_errors=False` default, proven against live local HTTP+WS servers with zero outbound packets.
- [x] **RPL-04** *(P4)*: Require exact binary `post_data_sha256` request-body equality and full response identity (status, headers per explicit documented normalization policy, body hash, error) in `RequestMatcher` and interchangeability checks.
- [x] **RPL-05** *(P5)*: Implement two-phase `peek -> dispatch -> commit` in `NetworkInterceptor`; treat `route.fulfill` / `route.abort` failures as fatal, never coerce missing/zero status to `200`, validate int status in `100..599`, and handle `204`/`304` cleanly with no body.
- [x] **RPL-06** *(P6)*: Surface malformed final JSONL lines as corruption warning/fatal per policy rather than silently skipping, and fix blank-line `None` yields in `replay/loader.py`.
- [x] **RPL-07** *(P7)*: Replace multi-pass full-memory replay loading with a single streaming pass populating a compact matcher index, documenting memory limits and keeping `tracemalloc` under 10 MB on 100k manifest lines.

### Tests & Quality Gate (`TST`)

- [x] **TST-01** *(T1)*: Bootstrap `requirements-dev.txt` (`pytest>=8.4.2,<10`, `pytest-timeout==2.5.0` with `timeout_method = thread`, `websockets==15.0.1`), `pytest-recorder.ini`, and `recorder_tests/` without colliding with `gcode`'s `tests/`; add real assertion-based regression tests in every phase using ephemeral `127.0.0.1:0` ports and isolated temp dirs; cover existing tracked unit/replay tests (`test_recorder_unit.py`, `test_replay_foundation.py`, updating conflicting assertions for `P4`/`P6`); retire deceptive `run_all.bat`.

### Docs, Packaging & Licensing (`DOC`)

- [x] **DOC-01** *(D1)*: Fix replay flag in `README.md` (`--no-strict` -> `--non-strict`).
- [x] **DOC-02** *(D2)*: Align capture directory filenames in `README.md` and `SKILL.md` (`manifest.jsonl`, `resources/`, `interaction.jsonl`).
- [x] **DOC-03** *(D3)*: Bundle verbatim GPL-3.0 `LICENSE`, notices, and `PROVENANCE.md` for vendored `extensions/cookie-editor/` (`1.13.0` by `Moustachauve`).
- [x] **DOC-04** *(D4)*: Document Browser Recorder as script-run-only, clearly separate from `gcode`'s `pyproject.toml`.

## v2 Requirements

Deferred beyond this remediation milestone. Tracked but not in the current roadmap.

### Enhancements (Deferred)

- **ENH-01**: Content-addressed deduplication of identical response bodies across transactions.
- **ENH-02**: Causal request-to-interaction ID linking.
- **ENH-03**: Opt-in Cookie-Editor extension loading (or removing vendored extension if GPL-3.0 redistribution is undesirable).
- **ENH-04**: SQLite spilled index for multi-gigabyte replay manifests (only if single-pass compact index proves insufficient).
- **ENH-05**: Phase 2+ rich interactive replay (SPA soft-navigation, multi-tab popups, WebSocket message emulation, interaction/mutation replay).
- **ENH-06**: CDP streaming (`Network.streamResourceContent` / `Fetch.takeResponseBodyAsStream`) if Phase 3 reveals unlabelled streaming responses bypassing preflight caps.

## Out of Scope

| Feature | Reason |
|---------|--------|
| Redacting/filtering passwords, tokens, cookies, tabs, or input values | Full unredacted capture is intentional product behavior (only misleading flags/docs are fixed under `REC-13`). |
| Editing/deleting `gcode`, `gemini_code/`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `tests/`, `pyproject.toml`, `requirements-gcode.txt` | Unrelated tool sharing the workspace; explicitly out of scope. |
| Speculative FIFO correlation on ambiguous fingerprints | Causes silent cross-wiring of headers, bodies, and page/frame IDs; replaced by `AMBIGUOUS_COLLISION` (`REC-02`). |
| Cross-thread Playwright Sync API calls | Crashes with `greenlet.error`; all Playwright calls remain on `BrowserManager.run()`. |
| Silent fallback to live network in strict replay | Violates offline strict-replay isolation (`RPL-03`). |
| Overwriting existing `captures/` or testing against real `user_data/` | Risk of data loss and profile contamination. |

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| REC-01 | Phase 1 | Complete |
| REC-02 | Phase 1 | Complete |
| REC-03 | Phase 1 | Complete |
| REC-04 | Phase 1 | Complete |
| REC-05 | Phase 1 | Complete |
| REC-06 | Phase 3 | Complete |
| REC-07 | Phase 4 | Complete |
| REC-08 | Phase 4 | Complete |
| REC-09 | Phase 4 | Complete |
| REC-10 | Phase 4 | Complete |
| REC-11 | Phase 4 | Complete |
| REC-12 | Phase 1 | Complete |
| REC-13 | Phase 4 | Complete |
| REC-14 | Phase 1 | Complete |
| SAF-01 | Phase 1 | Complete |
| SAF-02 | Phase 3 | Complete |
| SAF-03 | Phase 3 | Complete |
| SAF-04 | Phase 3 | Complete |
| SAF-05 | Phase 1 | Complete |
| SAF-06 | Phase 2 | Complete |
| SAF-07 | Phase 1 | Complete |
| SAF-08 | Phase 3 | Complete |
| SAF-09 | Phase 1 | Complete |
| SAF-10 | Phase 5 | Complete |
| SAF-11 | Phase 5 | Complete |
| RPL-01 | Phase 2 | Complete |
| RPL-02 | Phase 2 | Complete |
| RPL-03 | Phase 2 | Complete |
| RPL-04 | Phase 2 | Complete |
| RPL-05 | Phase 2 | Complete |
| RPL-06 | Phase 2 | Complete |
| RPL-07 | Phase 2 | Complete |
| TST-01 | Phase 5 | Complete |
| DOC-01 | Phase 5 | Complete |
| DOC-02 | Phase 5 | Complete |
| DOC-03 | Phase 5 | Complete |
| DOC-04 | Phase 5 | Complete |

**Coverage:**
- v1 requirements: 37 total
- Mapped to phases: 37
- Unmapped: 0

*Note: `TST-01` test harness bootstrap (`requirements-dev.txt`, `pytest-recorder.ini`, `recorder_tests/`) begins incrementally in Phase 1 and completes in Phase 5; it is mapped solely to Phase 5 above so every requirement ID maps to exactly one phase.*

---
*Requirements defined: 2026-12-22*
*Last updated: 2026-12-22 after roadmap creation*
