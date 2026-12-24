# Requirements: Browser Recorder v3.0 — Operator UX, Deduplication, Replay & Media

**Defined:** 2026-12-24
**Core Value:** Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

## v3.0 Requirements

All 19 requirements across 7 categories (`CLI`, `DOC`, `GUI`, `DED`, `RPL`, `SCR`, `DWN`) are committed in v3.0 scope. Full unredacted capture and `gcode` / `gemini_code/` isolation remain mandatory.

### Stop-Time Snapshots, CLI & Docs (`CLI`, `DOC`)

- [x] **CLI-01**: `finalize_capture_session()` triggers a bounded final Stop snapshot (`web_storage`, `indexeddb`, `cache_storage`, `timing`, and final `cookies` diff) strictly **before** `begin_drain()` / `seal_and_flush()`, without stalling on closed/unresponsive tabs.
- [x] **CLI-02**: `record_cli.py` exposes all v2.0 configuration options (`--screenshot-mode`, `--screenshot-format`, `--screenshot-interval-ms`, `--max-screenshots`, `--max-screenshot-bytes`, `--dialog-policy`, `--max-indexeddb-size`, and `--no-*` toggles for each v2.0 stream).
- [x] **CLI-03**: `record_cli.py` supports `--export-har <path>` to export the finalized session cleanly to HAR 1.2 right after recording finishes (without mutating the capture directory).
- [x] **DOC-05**: Update `README.md` and `SKILL.md` for `schema_version: 3`, all v2.0/v3.0 manifests and capability flags, `export_har_cli.py`, and new `record_cli.py` flags.

### GUI Operator Controls (`GUI`)

- [x] **GUI-01**: `gui.py` provides compact controls for key v2.0 capture settings (`screenshot_mode`, `screenshot_format`, `dialog_policy`, and stream toggles) applied cleanly before recording starts (disabled while recording).
- [x] **GUI-02**: `gui.py` displays live non-blocking v2.0 stream counters (console/errors, dialogs, SSE, workers, screenshots, cookies) polled from bounded snapshots without blocking Tkinter or `NetworkRecorder.lock`.
- [x] **GUI-03**: `gui.py` includes an **Export HAR…** button running `har_exporter.export_capture_to_har()` in a background thread with non-blocking completion/error feedback.

### Content-Addressed Deduplication (`DED`)

- [x] **DED-01**: `StorageManager` deduplicates identical `resources/` response bodies by SHA-256 (controlled by `AppConfig.enable_dedup: bool = True`), reusing the existing file path on disk while keeping full `sha256`, `size`, and Windows path safety intact.
- [x] **DED-02**: `StorageManager.save_stream_artifact()` deduplicates identical `screenshots/` and `screencast/` artifacts by SHA-256 within each subdir when `enable_dedup=True`.
- [x] **DED-03**: Export `dedup_hits` and `dedup_bytes_saved` counters in `session.json["runtime_metrics"]`, keeping `replay/loader.py` and `har_exporter.py` 100% compatible with deduplicated captures.

### Replay Expansion (`RPL`)

- [x] **RPL-08**: Add opt-in `--seed-storage` on `replay_cli.py` / `ReplaySession` to seed recorded cookies and per-origin `localStorage` / `sessionStorage` snapshots before navigation.
- [x] **RPL-09**: Add opt-in `--replay-sse` on `replay_cli.py` / `ReplaySession` to fulfill recorded `sse.jsonl` streams as synthetic `text/event-stream` responses inside `NetworkInterceptor` (strictly offline, `tcp_connections == 0`).
- [x] **RPL-10**: Add opt-in `--replay-dialogs` on `replay_cli.py` / `ReplaySession` to deterministically resolve `alert`/`confirm`/`prompt`/`beforeunload` dialogs using recorded `dialogs.jsonl` actions and `user_input`.
- [x] **RPL-11**: Preserve strict replay honesty: replayed features clear their corresponding `UnsupportedReplayFeature` entries while un-replayed streams (`webrtc`, `indexeddb`, `workers`, `messaging`, etc.) remain honestly reported.

### Continuous Screencast (`SCR`)

- [x] **SCR-01**: Add `AppConfig` flags (`enable_screencast: bool = False`, `screencast_format: str = "jpeg"`, `screencast_quality: int = 70`, `screencast_every_nth_frame: int = 2`, `max_screencast_frames: int = 500`, `max_screencast_bytes: int = 100 * 1024 * 1024`).
- [x] **SCR-02**: Capture CDP `Page.startScreencast` frames (calling `Page.screencastFrameAck` immediately so Chromium never stalls) via causal `PersistenceWorker` `"stream_artifact"` to `screencast/` + `screencast.jsonl` (dedup-aware, capped with single `truncated=True` marker, observational `ReplayWarning`).
- [x] **SCR-03**: Provide optional `export_screencast_video()` helper (and `export_har_cli.py` or dedicated flag) that muxes captured frames into WebM/MP4 **only** when `ffmpeg` is present on `PATH` (zero new required Python dependencies).

### `main_chrome` Downloads (`DWN`)

- [x] **DWN-01**: In `main_chrome` mode (`_cdp_attached=True`), attempt CDP `Browser.setDownloadBehavior(behavior="allowAndName", downloadPath=..., eventsEnabled=True)` + `Browser.downloadWillBegin` / `Browser.downloadProgress` to capture real downloaded files into `downloads/` (bounded by `max_resource_size`, Windows-safe finalized names).
- [x] **DWN-02**: Report capability honestly (`"supported_cdp_behavior"` when Chrome accepts `Browser.setDownloadBehavior`, falling back to `"unsupported_main_chrome_no_defaults"` if rejected or unsupported), verified safely against an isolated temp Chromium CDP instance (never touching real user profiles).

## Out of Scope

| Feature | Reason |
|---------|--------|
| Redacting/filtering passwords, tokens, cookies, tabs, or input values | Full unredacted capture is intentional product behavior. |
| Expanding `main_chrome_cdp` (pure-CDP) mode | Intentionally minimal-privilege (no `Runtime.enable` / injected JS). |
| Bundling `ffmpeg` or adding heavy media dependencies (`opencv-python`, `moviepy`) | Keep runtime dependencies minimal and pinned. |
| Testing against real Chrome user profiles or overwriting `captures/` / `user_data/` | Safety and isolation requirement. |
| Touching unrelated `gcode` / `gemini_code/` / `pyproject.toml` files | Separate tool sharing the workspace. |

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| CLI-01 | Phase 12 | Complete |
| CLI-02 | Phase 12 | Complete |
| CLI-03 | Phase 12 | Complete |
| DOC-05 | Phase 12 | Complete |
| GUI-01 | Phase 13 | Complete |
| GUI-02 | Phase 13 | Complete |
| GUI-03 | Phase 13 | Complete |
| DED-01 | Phase 14 | Complete |
| DED-02 | Phase 14 | Complete |
| DED-03 | Phase 14 | Complete |
| RPL-08 | Phase 15 | Complete |
| RPL-09 | Phase 15 | Complete |
| RPL-10 | Phase 15 | Complete |
| RPL-11 | Phase 15 | Complete |
| SCR-01 | Phase 16 | Complete |
| SCR-02 | Phase 16 | Complete |
| SCR-03 | Phase 16 | Complete |
| DWN-01 | Phase 17 | Complete |
| DWN-02 | Phase 17 | Complete |

**Coverage:**
- v3.0 requirements: 19 total
- Mapped to phases: 19
- Unmapped: 0

---
*Requirements defined: 2026-12-24*
