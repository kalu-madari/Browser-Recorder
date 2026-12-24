# Retrospective: Browser Recorder

## Milestone: v3.0 — Operator UX, Deduplication, Replay & Media

**Shipped:** 2026-12-25
**Phases:** 6 (Phases 12–17) | **Plans:** 9 | **Requirements:** 19/19
**Test Suite:** 558 passed (`pytest -c pytest-recorder.ini -q`, exit 0)

### What Was Built
- Phase 12: Pre-drain `snapshot_final_state()`, full v2.0 `record_cli.py` flags + stdout-pure `--export-har`, and `README.md` / `SKILL.md` synced to `schema_version: 3`.
- Phase 13: Compact GUI v2.0 capture controls + `Options…` modal, lock-free live v2.0 stream counters (`get_stream_counters()`), and background **Export HAR…** in `gui.py`.
- Phase 14: `AppConfig.enable_dedup`, SHA-256 content-addressed deduplication for `resources/`, `screenshots/`, and `screencast/` with missing-file/symlink safety, `ResourceRecord.extension` preservation, and `dedup_hits` / `dedup_bytes_saved` in `session.json["runtime_metrics"]`.
- Phase 15: Opt-in Strict Mock Mode replay expansion (`--seed-storage`, `--replay-sse`, `--replay-dialogs` via `replay/state.py`), honest `UnsupportedReplayFeature` reporting, and real-Chromium `tcp_connections == 0` tests.
- Phase 16: Bounded CDP `Page.startScreencast` recording (immediate ACK, logical caps, single `truncated=True` marker, Phase 14 dedup reuse, observational `ReplayWarning`) and optional `ffmpeg`-on-PATH video exporter (`screencast_exporter.py` + `export_screencast_cli.py`).
- Phase 17: Browser-level CDP `Browser.setDownloadBehavior` download capture in `main_chrome` mode (`.cdp_staging`, `IDLE` pre-Start deferral, GUID containment, in-flight size cap cancel, Stop cleanup + `behavior="default"` restore, dynamic capability truth) verified against isolated temp Chromium.

### What Worked
- Plan-checker caught real high-impact bugs **before** execution: Phase 15's `localStorage`/`sessionStorage` producer schema mismatch + duplicate `page.on("dialog")` registration, Phase 16's duplicate `T-16-SC` threat ID, and Phase 17's pre-Start `IDLE` download hijack!
- Probing isolated Chromium during Phase 17 planning surfaced the real `test_download_main_chrome_cdp_honesty` contract change cleanly before writing code.
- Rule 1 executor fixes (`DialogReplayer` `dialog_message=` kwarg collision in Phase 15; early `_handle_download()` return before ID allocation in Phase 17) kept code minimal and tests truthful.

### Key Lessons
- Always verify producer JSON schemas against live probe files (e.g., `storage_probes.py`), never memory or CONTEXT prose.
- Cross-phase edits to shared files (`test_config_honesty.py`, `replay/session.py`, `browser_manager.py`) naturally mark earlier phase verification fingerprints `stale` — run a full suite pass (558/558) at milestone close to validate the integrated tree.
- In `main_chrome` mode, browser-level CDP `setDownloadBehavior` must be deferred until recording starts (`can_admit_new()`) so pre-Start user downloads are never redirected or deleted.

## Milestone: v2.0 — Full-Fidelity Browser Capture

**Shipped:** 2026-12-24
**Phases:** 6 (Phases 6–11) | **Plans:** 12 | **Requirements:** 26/26
**Test Suite:** 486 passed (Windows CI `51628422719` green on Python 3.10 & 3.12)

### What Was Built
- Phase 6: `SCHEMA_VERSION = 3`, v1/v2/v3 replay compatibility, 14 explicit capability flags, lazy stream helpers, generic `PersistenceWorker` `"stream_jsonl"` / `"stream_artifact"` tasks, and split replay verdict policy.
- Phase 7: `250 ms` idle/unload/pre-SPA mutation flushing (`takeRecords()`), bounded rich mutation previews & old values, expanded throttled interactions with modifiers/clipboard/`contenteditable`/file metadata, `WeakMap`-tracked closed Shadow DOM serialization, and debounced SPA DOM snapshots.
- Phase 8: Bounded `console.*` / `pageerror` / renderer `crash` capture, auto dialog policy (`observe_cdp` headed + `auto_safe` headless), dual popup `opener_page_id` links, and non-blocking `filechooser` tracking.
- Phase 9: `storage_probes.py`, `localStorage`/`sessionStorage` hooks & snapshots, bounded `IndexedDB` `"stream_artifact"` snapshots (`25 MB` cap), `Cache Storage` metadata, and `1.5 s` live cookie diff polling.
- Phase 10: SSE capture (`Network.eventSourceMessageReceived`), Web/Service/Shared Worker tracking (`page.on("worker")` + `Target.setAutoAttach`), and `stream_probes.py` (`postMessage`, `BroadcastChannel`, `RTCPeerConnection` & `RTCDataChannel`).
- Phase 11: Configurable bounded viewport screenshots, standalone HAR 1.2 exporter CLI (`har_exporter.py` + `export_har_cli.py`), Navigation/Resource Timing waterfalls (`timing_probes.py`), session `environment` metadata, and CDP TLS `securityDetails`.

### What Worked
- Building Phase 6's generic `"stream_jsonl"` / `"stream_artifact"` `PersistenceWorker` tasks once made Phases 7–11 plug in cleanly with consistent bounds, lazy file creation, and truthful drop metrics.
- Extracting browser JS probes into dedicated modules (`storage_probes.py`, `stream_probes.py`, `timing_probes.py`) prevented `browser_manager.py` from growing unwieldy.
- `test_config_honesty.py` caught dead-flag collisions (`enable_screenshots`) and kept every new `AppConfig` field explicitly tracked.
- Live Playwright integration tests caught real Chromium behaviors immediately (e.g., `MutationObserver` same-tick `oldValue`, Chromium blocking `window.open` during an active file chooser, `isolated` mode skipping `apply_capabilities()`, and `finalize_capture_session()` draining before final cookie diff).

### Key Lessons
- Calling `apply_capabilities(storage)` inside `isolated` mode too (not just `main_chrome` / `main_chrome_cdp`) fixed stale `session.json["capabilities"]` defaults.
- `MutationObserver.takeRecords()` before `history.pushState` / `replaceState` is essential to flush synchronous DOM updates right before SPA transitions.
- Avoid attaching Playwright `page.on("filechooser")` or `page.on("dialog")` unconditionally in headed mode when native OS picker / user dialog interaction matters; use non-blocking tracking and CDP `Page.javascriptDialogOpening`/`Closed` observation instead.

## Cross-Milestone Trends

| Milestone | Phases | Plans | Tests | CI Status |
|-----------|--------|-------|-------|-----------|
| v1.0 Audit Remediation | 5 | 16 | 424 | Passed |
| v2.0 Full-Fidelity Browser Capture | 6 | 12 | 486 | Passed (`51628422719`) |
| v3.0 Operator UX, Deduplication, Replay & Media | 6 | 9 | 558 | Local green (558/558; not yet pushed) |
