# Retrospective: Browser Recorder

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
