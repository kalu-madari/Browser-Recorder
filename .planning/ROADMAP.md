# Roadmap: Browser Recorder

## Milestones

- ✅ **v1.0 Audit Remediation** — Phases 1–5 (37 findings remediated; archived in `.planning/milestones/v1.0-phases/`)
- ✅ **v2.0 Full-Fidelity Browser Capture** — Phases 6–11 (shipped 2026-12-24; 12/12 plans, 26/26 requirements, 486/486 tests green)
- 🚧 **v3.0 Operator UX, Deduplication, Replay & Media** — Phases 12–17 (in progress; 19 requirements)

## Completed Milestones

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

## Active Phases (v3.0)

- [x] **Phase 12: Stop-Time Snapshots, CLI & Docs** - Trigger final storage/timing/cookie snapshots before `begin_drain()`, expose all v2.0 flags + `--export-har` in `record_cli.py`, and update `README.md` / `SKILL.md` for `schema_version: 3`. (completed 2026-12-24)
- [x] **Phase 13: GUI Controls, Live Counters & HAR Export** - Add v2.0 capture controls, non-blocking live v2.0 stream counters, and background **Export HAR…** in `gui.py`. (completed 2026-12-24)
- [x] **Phase 14: Content-Addressed Deduplication** - Add SHA-256 deduplication (`enable_dedup`) for `resources/`, `screenshots/`, and `screencast/` with `dedup_hits` / `dedup_bytes_saved` metrics. (completed 2026-12-24)
- [x] **Phase 15: Replay Expansion for State, SSE & Dialogs** - Add opt-in `--seed-storage`, `--replay-sse`, and `--replay-dialogs` on `ReplaySession` / `replay_cli.py` while keeping strict isolation truthful. (completed 2026-12-24)
- [x] **Phase 16: Continuous Screencast Recording** - Add bounded CDP `Page.startScreencast` recording (`screencast/` + `screencast.jsonl`) and optional `ffmpeg`-on-PATH video muxing helper. (completed 2026-12-25)
- [x] **Phase 17: `main_chrome` Download Capture via CDP** - Implement CDP `Browser.setDownloadBehavior` + `downloadWillBegin`/`downloadProgress` in `main_chrome` mode with honest fallback reporting. (completed 2026-12-25)

## Phase Details (v3.0)

### Phase 12: Stop-Time Snapshots, CLI & Docs
**Goal**: Ensure Stop captures final storage/timing/cookie state cleanly, expose every v2.0 option via `record_cli.py`, and bring `README.md` and `SKILL.md` up to `schema_version: 3`.
**Depends on**: v2.0
**Requirements**: CLI-01, CLI-02, CLI-03, DOC-05
**Success Criteria**:
  1. `finalize_capture_session()` captures final `web_storage`, `indexeddb`, `cache_storage`, `timing`, and `cookies` diff before `begin_drain()` without hanging on unresponsive tabs.
  2. `record_cli.py` accepts all v2.0 toggles/caps and `--export-har <path>`.
  3. `README.md` and `SKILL.md` accurately document `schema_version: 3`, all manifests, `export_har_cli.py`, and new CLI flags.
**Plans**: 2/2 plans complete
- [x] 12-01-PLAN.md — Pre-drain `snapshot_final_state()`, full v2.0 `record_cli.py` flags & `--export-har` (`CLI-01`..`CLI-03`)
- [x] 12-02-PLAN.md — Sync `README.md` and `SKILL.md` to `schema_version: 3` (`DOC-05`)

### Phase 13: GUI Controls, Live Counters & HAR Export
**Goal**: Give desktop operators direct control, live visibility into v2.0 streams, and one-click background HAR 1.2 export without blocking Tkinter.
**Depends on**: Phase 12
**Requirements**: GUI-01, GUI-02, GUI-03
**Success Criteria**:
  1. Operators can configure `screenshot_mode`, `screenshot_format`, `dialog_policy`, and v2.0 capture toggles before Start.
  2. Live v2.0 event counters update smoothly on the Tk main thread without lock contention or queue growth.
  3. **Export HAR…** runs in a background thread and reports success/error cleanly.
**Plans**: 1/1 plan complete
- [x] 13-01-PLAN.md — `get_stream_counters()`, compact GUI controls + `Options…` modal, live counter line, and background **Export HAR…** (`GUI-01`..`GUI-03`)

### Phase 14: Content-Addressed Deduplication
**Goal**: Shrink capture directories transparently by deduplicating identical response bodies, screenshots, and screencast frames by SHA-256.
**Depends on**: v2.0
**Requirements**: DED-01, DED-02, DED-03
**Success Criteria**:
  1. Duplicate `resources/` bodies and `screenshots/` / `screencast/` artifacts reuse existing on-disk files with matching SHA-256 and exact `size`.
  2. `session.json["runtime_metrics"]` exports `dedup_hits` and `dedup_bytes_saved`.
  3. `replay/loader.py` and `har_exporter.py` read deduplicated captures identically.
**Plans**: TBD

### Phase 15: Replay Expansion for State, SSE & Dialogs
**Goal**: Allow operators to opt into replaying recorded cookies, Web Storage, SSE streams, and dialogs inside Strict Mock Mode with zero network leakage.
**Depends on**: v2.0
**Requirements**: RPL-08, RPL-09, RPL-10, RPL-11
**Success Criteria**:
  1. `--seed-storage` seeds cookies and per-origin `localStorage` / `sessionStorage` before navigation.
  2. `--replay-sse` serves recorded `sse.jsonl` events as synthetic `text/event-stream` responses with `tcp_connections == 0`.
  3. `--replay-dialogs` resolves dialogs deterministically from `dialogs.jsonl`.
  4. Replayed features clear their corresponding `UnsupportedReplayFeature` entries while un-replayed streams stay honestly reported.
**Plans**: TBD

### Phase 16: Continuous Screencast Recording
**Goal**: Provide bounded, opt-in continuous visual recording via CDP `Page.startScreencast` with zero required external dependencies.
**Depends on**: Phase 14 (reuses SHA-256 dedup for identical frames)
**Requirements**: SCR-01, SCR-02, SCR-03
**Success Criteria**:
  1. `enable_screencast=True` captures acknowledged CDP screencast frames to `screencast/` + `screencast.jsonl` respecting frame/byte caps.
  2. `screencast.jsonl` is treated as observational (`ReplayWarning`).
  3. Optional `export_screencast_video()` muxes frames cleanly when `ffmpeg` is available on `PATH` and fails gracefully when absent.
**Plans**: TBD

### Phase 17: `main_chrome` Download Capture via CDP
**Goal**: Capture real downloaded files in `main_chrome` mode via CDP `Browser.setDownloadBehavior` where Chromium permits it, falling back honestly otherwise.
**Depends on**: v2.0
**Requirements**: DWN-01, DWN-02
**Success Criteria**:
  1. `main_chrome` attempts `Browser.setDownloadBehavior` and captures downloads bounded by `max_resource_size` into `downloads/`.
  2. `session.json["capabilities"]["downloads"]` truthfully reflects `"supported_cdp_behavior"` or `"unsupported_main_chrome_no_defaults"`.
  3. Verified safely against an isolated temp Chromium CDP instance (zero real profile access).
**Plans**: TBD

## Progress

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 12. Stop-Time Snapshots, CLI & Docs | 2/2 | Complete | 2026-12-24 |
| 13. GUI Controls, Live Counters & HAR Export | 1/1 | Complete | 2026-12-24 |
| 14. Content-Addressed Deduplication | 1/1 | Complete    | 2026-12-24 |
| 15. Replay Expansion for State, SSE & Dialogs | 2/2 | Complete    | 2026-12-24 |
| 16. Continuous Screencast Recording | 2/2 | Complete    | 2026-12-25 |
| 17. `main_chrome` Download Capture via CDP | 1/1 | Complete    | 2026-12-25 |
