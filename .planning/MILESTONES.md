# Milestones

## v2.0 Full-Fidelity Browser Capture (Shipped: 2026-12-24)

**Phases completed:** 6 phases (Phases 6–11), 12 plans, 26/26 requirements verified
**Test suite:** 486 passed (Python 3.10 & 3.12 Windows CI run `51628422719` green; +62 tests over v1.0 baseline)
**Git range:** `4af3732..ef5da90` (145 files changed, +9,747 / -382)

**Key accomplishments:**
- **Phase 6 (`SCH-01..03`)**: Bumped `SCHEMA_VERSION = 3` (with `v1`/`v2`/`v3` replay compatibility), added 14 explicit v2.0 capability flags, lazy stream helpers, generic `PersistenceWorker` `"stream_jsonl"` / `"stream_artifact"` tasks with per-stream drop counters, and split replay verdict policy (observational `ReplayWarning` vs behavioral `UnsupportedReplayFeature`).
- **Phase 7 (`DOM-01..06`)**: Added `250 ms` idle/unload/pre-SPA mutation flushing (with `takeRecords()` draining), bounded rich `childList`/`attributes`/`characterData` previews & old values, expanded throttled interaction events (`pointer*`, `touch*`, `drag*`, `wheel`, `contextmenu`, `resize`, `visibilitychange`, `selectionchange`, hover), keyboard modifiers/`code`/`repeat`/clipboard/`contenteditable`/file metadata, `WeakMap`-tracked closed Shadow DOM serialization, and debounced SPA DOM snapshots.
- **Phase 8 (`EVT-01..04`)**: Added bounded `console.*` and `pageerror`/unhandled rejection capture, renderer `crash` capture (`required=True`), auto dialog handling (headed CDP `observe_cdp` + headless Playwright `auto_safe`), dual popup `opener_page_id` linking (`session.json["pages"]` + `NavigationRecord.opener_page_id`), and non-blocking `filechooser` tracking.
- **Phase 9 (`STO-01..05`)**: Added `storage_probes.py`, `localStorage`/`sessionStorage` hooks & snapshots, bounded `IndexedDB` `"stream_artifact"` snapshots (`max_indexeddb_size = 25 MB`, safe binary summaries), `Cache Storage` metadata snapshots, and `1.5 s` live cookie jar diff polling (`cookies.jsonl`, honoring `recorded_hosts` in `main_chrome`).
- **Phase 10 (`STR-01..04`)**: Added SSE capture (`Network.eventSourceMessageReceived` with HTTP sequence correlation), Web/Service/Shared Worker tracking (`page.on("worker")` + `Target.setAutoAttach` with graceful `attach_error` fallback), and `stream_probes.py` (`window.postMessage`, `BroadcastChannel`, `RTCPeerConnection` SDP/ICE/state transitions, and `RTCDataChannel` text/binary summaries).
- **Phase 11 (`VIS-01..04`)**: Added configurable bounded viewport screenshots (`screenshot_mode`, JPEG q=80/PNG, count & byte caps), Navigation/Resource Timing waterfalls (`timing_probes.py`, deduped `timing.jsonl`), session `environment` metadata, CDP TLS `securityDetails` (`TransactionState.tls_security_details`), and standalone HAR 1.2 exporter CLI (`har_exporter.py` + `export_har_cli.py`).

## v1.0 Audit Remediation (Shipped prior to v2.0)

**Phases completed:** 5 phases (Phases 1–5), 16 plans, 37 audited findings (`REC-01..14`, `SAF-01..11`, `RPL-01..07`, `TST-01`, `DOC-01..04`)
**Archive:** `.planning/milestones/v1.0-phases/`

---
