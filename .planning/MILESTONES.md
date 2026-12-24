# Milestones

## v3.0 Operator UX, Deduplication, Replay & Media (Shipped: 2026-12-25)

**Phases completed:** 6 phases (Phases 12–17), 9 plans, 19/19 requirements verified
**Test suite:** 558 passed (`pytest -c pytest-recorder.ini -q`, exit 0; +72 tests over v2.0 baseline)
**Git range:** `v2.0..eb3b066` (47 commits, 64 files changed, +11,149 / -174)
**Closeout note:** Override closeout — Phases 12, 13, 17 show `passed` in `init.manager`; Phases 14, 15, 16 individually passed when shipped (`14-VERIFICATION.md`, `15-VERIFICATION.md`, `16-VERIFICATION.md`) and became fingerprint-`stale` solely because later phases updated shared covered files (`test_config_honesty.py`, `replay/session.py`, `browser_manager.py`). Full suite green at 558/558.

**Key accomplishments:**
- **Phase 12 (`CLI-01..03`, `DOC-05`)**: Added pre-drain `snapshot_final_state()` (`web_storage`, `indexeddb`, `cache_storage`, `timing`, final `cookies` diff) strictly before `begin_drain()`, exposed all v2.0 flags + `--no-*` toggles + stdout-pure `--export-har` in `record_cli.py`, and synced `README.md` / `SKILL.md` to `schema_version: 3`.
- **Phase 13 (`GUI-01..03`)**: Added compact v2.0 capture controls + `Options…` modal (non-mutating `dataclasses.replace(self.cfg, ...)`), lock-free `BrowserManager.get_stream_counters()` with distinct `cache_storage` tracking, live Tk counter line, and background daemon-thread **Export HAR…** in `gui.py`.
- **Phase 14 (`DED-01..03`)**: Added config-only `AppConfig.enable_dedup: bool = True`, SHA-256 content-addressed deduplication for `resources/` (incl. 0-byte bodies) and isolated per-subdir `screenshots/` + `screencast/` (with `os.path.islink`/canonical containment + missing-file recovery), `ResourceRecord.extension` preservation in `persistence_worker.py`, and flat `dedup_hits` / `dedup_bytes_saved` in `session.json["runtime_metrics"]`.
- **Phase 15 (`RPL-08..11`)**: Added opt-in Strict Mock Mode replay flags `--seed-storage`, `--replay-sse`, and `--replay-dialogs` (`replay/state.py`, `replay/network.py`, `replay/session.py`, `replay_cli.py`) with real `localStorage`/`sessionStorage` schema seeding, CRLF-safe W3C SSE synthesis, deterministic `(type, message)` dialog matching, strict `UnsupportedReplayFeature` honesty, and real-Chromium `tcp_connections == 0` tests.
- **Phase 16 (`SCR-01..03`)**: Added 6 screencast `AppConfig` fields + `record_cli.py` flags, CDP `Page.startScreencast`/`Page.stopScreencast` with immediate `Page.screencastFrameAck`, logical byte/frame caps with single `truncated=True` marker, Phase 14 dedup reuse, observational `ReplayWarning` classification, and optional `ffmpeg`-on-PATH exporter (`screencast_exporter.py` + `export_screencast_cli.py`).
- **Phase 17 (`DWN-01..02`)**: Added browser-level CDP download capture in `main_chrome` mode (`Browser.setDownloadBehavior(behavior="allowAndName", downloadPath=.cdp_staging, eventsEnabled=True)`), `IDLE` pre-Start deferral, GUID canonical containment, in-flight `max_resource_size` cancellation (`SKIPPED_TOO_LARGE`), Stop cancellation (`CANCELLED`) + `behavior="default"` restore, dynamic `capabilities["downloads"]` (`"supported_cdp_behavior"` vs `"unsupported_main_chrome_no_defaults"`), and isolated temp Chromium `connect_over_cdp()` test.

---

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
