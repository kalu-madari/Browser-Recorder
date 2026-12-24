# Phase 16: Continuous Screencast Recording - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Add bounded, opt-in continuous visual recording via CDP `Page.startScreencast` (`SCR-01`, `SCR-02`), reusing Phase 14's SHA-256 deduplication under `screencast/` + `screencast.jsonl` (observational `ReplayWarning`), plus an optional `export_screencast_video()` helper and standalone CLI muxing frames strictly via `ffmpeg` on `PATH` with zero new Python runtime dependencies (`SCR-03`).

</domain>

<decisions>
## Implementation Decisions

### Config & CLI Surface (`SCR-01`)
- **D-01:** Add the 6 `AppConfig` fields in `config.py`: `enable_screencast: bool = False`, `screencast_format: str = "jpeg"`, `screencast_quality: int = 70`, `screencast_every_nth_frame: int = 2`, `max_screencast_frames: int = 500`, `max_screencast_bytes: int = 100 * 1024 * 1024` (and update `recorder_tests/test_config_honesty.py` `_EXPECTED_COMMITTED_FIELDS` and length check from `(37, 39)` to `(43, 45)`).
- **D-02:** Expose `--screencast`, `--screencast-format`, `--screencast-quality`, `--screencast-every-nth-frame`, `--max-screencast-frames`, and `--max-screencast-bytes` on `record_cli.py` (with validation exiting `2` on invalid values). Keep `gui.py` untouched in Phase 16.

### Screencast Lifecycle, Ack & Capabilities (`SCR-02`)
- **D-03:** When `enable_screencast=True` and CDP is attached (`enable_cdp=True`), start `Page.startScreencast` on every attached CDP page while recording is active (including pages opened mid-recording), and call `Page.stopScreencast` cleanly on Stop, page close, or cap exhaustion (swallowing closed-target errors).
- **D-04:** Always send `Page.screencastFrameAck` **immediately** upon receiving `Page.screencastFrame` (in a guarded call **before** base64 decoding, cap checks, or enqueuing), even when capped or stopping, so Chromium's compositor never stalls.
- **D-05:** Report `capabilities["screencast"]` dynamically inside `BrowserManager.apply_capabilities()`: `"supported"` when `enable_screencast` and `enable_cdp`, `"unsupported_no_cdp"` when `enable_screencast` and not `enable_cdp`, and `"disabled"` when off. Leave `StorageManager`'s initial default `capabilities` dict untouched (preserving `test_schema_v3_foundation.py`).

### Caps, Dedup & Observational Replay Policy (`SCR-02`)
- **D-06:** Count **logical decoded frame bytes** against `max_screencast_bytes` and frame count against `max_screencast_frames` (matching `_ss_bytes_written` / `_ss_counter` lock separation). Once capped, call `Page.stopScreencast` on active pages and emit a **single** `truncated=True` marker row in `screencast.jsonl`.
- **D-07:** Persist decoded frames via causal `PersistenceWorker` `"stream_artifact"` tasks into `screencast/` + `screencast.jsonl` (`required=False`), automatically reusing Phase 14's per-subdir SHA-256 deduplication. Record fields: `frame_id`, `page_id`, `timestamp`, `cdp_timestamp`, `session_id`, `width`, `height`, `format`, `size`, `file_path`, `truncated`, and optional `truncation_reason`.
- **D-08:** Add `("screencast frames", "screencast.jsonl")` to `_OBSERVATIONAL_V2_STREAMS` in `replay/session.py` so screencast frames emit informational `ReplayWarning` entries without failing strict HTTP replay.

### Video Muxing Helper & CLI Surface (`SCR-03`)
- **D-09:** Create dedicated module `screencast_exporter.py` exporting `export_screencast_video()` (keeping `har_exporter.py` focused on HAR 1.2) and standalone CLI `export_screencast_cli.py` mirroring `export_har_cli.py` exit codes (`0` success, `1` ffmpeg/write/unexpected error, `2` invalid/missing capture dir or empty screencast).
- **D-10:** Check `shutil.which("ffmpeg")` first; if absent, raise `RuntimeError` with a clear install hint (never bundle `ffmpeg` or add Python media dependencies). Invoke `ffmpeg` via argv list with `shell=False` and read-only capture directory access, validating all frame paths through `RecordingLoader.resolve_path()`.
- **D-11:** Infer container/codec from output path extension (`.webm` → `libvpx-vp9`, `.mp4` → `libx264` with `yuv420p`; reject unsupported extensions with `ValueError`), filter frames by optional `page_id` (defaulting to the first recorded page with frames), and use an `ffmpeg` concat demuxer temp file with per-frame durations derived from `cdp_timestamp` (clamped to sane bounds, fallback `fps=10`). Write output atomically via temp file + `os.replace()`.

### Agent's Discretion
- Exact CDP frame filename convention (e.g., `<page_id>_<seq:06d>.jpg/.png` sanitized via `sanitize_filename_component()`).
- Exact duration clamp bounds inside `screencast_exporter.py` (e.g., min `0.02s`, max `5.0s`).
- Exact test layout covering `SCR-01`..`SCR-03`, dedup reuse across identical frames, immediate `Page.screencastFrameAck`, cap truncation marker, `ReplayWarning`, missing-`ffmpeg` graceful error, and real `ffmpeg` muxing (if `ffmpeg` is on `PATH`).

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & Roadmap
- `.planning/REQUIREMENTS.md` — `SCR-01`, `SCR-02`, `SCR-03`
- `.planning/ROADMAP.md` — Phase 16 goal and success criteria

### Core Implementation & Patterns
- `config.py` — `AppConfig` dataclass
- `browser_manager.py` — `apply_capabilities()`, `_capture_screenshot()`, CDP session attachment, `_submit_stream_event()` / `_submit_stream_artifact()`
- `storage.py` — `StorageManager.save_stream_artifact()` (already deduplicates `screencast/` by SHA-256)
- `replay/session.py` — `_OBSERVATIONAL_V2_STREAMS`
- `replay/loader.py` — `RecordingLoader.iter_optional_jsonl()`, `resolve_path()`
- `export_har_cli.py` — exit code convention (`0`/`1`/`2`) and CLI layout
- `record_cli.py` — v2.0 flag & validation pattern
- `recorder_tests/test_config_honesty.py` — `_EXPECTED_COMMITTED_FIELDS` and length assertion

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `StorageManager.save_stream_artifact("screencast", ...)` already performs Phase 14 SHA-256 deduplication and Windows-safe path sanitization.
- `RecordingLoader.resolve_path()` enforces canonical capture-root containment (SAF-06) — reuse it for every frame path read by `screencast_exporter.py`.
- `export_har_cli.py` establishes the repo's exact standalone exporter CLI pattern (`0`/`1`/`2` exit codes, read-only capture dir, atomic output replace).
- `ffmpeg` is present on `PATH` in this workspace (`c:\users\naveen jajra\.local\bin\ffmpeg.exe`), enabling both real-`ffmpeg` muxing tests and monkeypatched missing-`ffmpeg` tests.

### Integration Points
- `config.py`: add 6 screencast fields (`enable_screencast`, `screencast_format`, `screencast_quality`, `screencast_every_nth_frame`, `max_screencast_frames`, `max_screencast_bytes`).
- `browser_manager.py`: wire CDP `Page.screencastFrame` listener, immediate `Page.screencastFrameAck`, `Page.startScreencast` / `Page.stopScreencast` lifecycle, cap + single `truncated=True` marker, `capabilities["screencast"]`.
- `replay/session.py`: add `("screencast frames", "screencast.jsonl")` to `_OBSERVATIONAL_V2_STREAMS`.
- `record_cli.py`: add `--screencast` + 5 tuning/cap flags.
- `screencast_exporter.py` + `export_screencast_cli.py`: new optional video exporter modules.
- `recorder_tests/test_config_honesty.py`: update field inventory to `(43, 45)`.

</code_context>

<specifics>
## Specific Ideas

- Never modify `gcode` / `gemini_code/` / `pyproject.toml`, `gui.py`, or `har_exporter.py`.
- Never bundle `ffmpeg` or add Python media dependencies (`opencv-python`, `moviepy`, etc.).
- Keep `main_chrome_cdp` (pure-CDP) minimal-privilege (no screencast added there).
- Keep `ffmpeg` concat manifest escaping safe for Windows paths and spaces/apostrophes (use forward slashes and escape single quotes `'` → `'\''`, never `shell=True`).
- Always ensure `test_config_honesty.py` stays green!

</specifics>

<deferred>
## Deferred Ideas

- Exposing screencast controls and live frame counter inside `gui.py`.
- Muxing multiple tabs side-by-side in a single video file.

</deferred>

---

*Phase: 16-Continuous Screencast Recording*
*Context gathered: 2026-12-24*
