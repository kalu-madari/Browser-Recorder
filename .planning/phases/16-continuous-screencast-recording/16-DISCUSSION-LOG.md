# Phase 16: Continuous Screencast Recording - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-24
**Phase:** 16-Continuous Screencast Recording
**Areas discussed:** Screencast lifecycle & stop/ack behavior, Cap & dedup semantics, Video muxing helper & CLI surface, Config/CLI/GUI toggle surface

---

## Screencast lifecycle & stop/ack behavior

### Q1: Which pages should run `Page.startScreencast` when `enable_screencast=True`?
- **Selected:** Every attached CDP page while recording is active (including pages opened mid-recording), calling `Page.stopScreencast` on Stop / page close.

### Q2: When should `Page.screencastFrameAck` be sent?
- **Selected:** Immediately on frame arrival before decoding/enqueuing, even when capped or stopping.

### Q3: How should `capabilities["screencast"]` be reported?
- **Selected:** Dynamically in `apply_capabilities()` (`"supported"` / `"unsupported_no_cdp"` / `"disabled"`); leave `StorageManager` default dict untouched.

---

## Cap & dedup semantics

### Q1: How should `max_screencast_bytes` / `max_screencast_frames` behave with deduplication?
- **Selected:** Count logical decoded frame bytes against `max_screencast_bytes`, call `Page.stopScreencast` once capped, emit single `truncated=True` marker row.

---

## Video muxing helper & CLI surface

### Q1: Where should `export_screencast_video()` live and how should operators invoke it?
- **Selected:** Dedicated `screencast_exporter.py` + standalone `export_screencast_cli.py` mirroring `export_har_cli.py` exit codes (`0`/`1`/`2`).

### Q2: How should `export_screencast_video()` handle format, timing, multi-tab filtering, and missing `ffmpeg`?
- **Selected:** Infer container (`.webm` `libvpx-vp9` / `.mp4` `libx264` `yuv420p`), concat demuxer with clamped `cdp_timestamp` durations (fallback `fps=10`), optional `page_id` filter (default first recorded page), `RuntimeError` if `ffmpeg` absent on `PATH`, no `shell=True`, read-only capture dir.

---

## Config/CLI/GUI toggle surface

### Q1: Where should the new screencast configuration flags be exposed?
- **Selected:** Add 6 `AppConfig` flags (`SCR-01`) and `--screencast` + tuning/cap flags on `record_cli.py`; leave `gui.py` untouched.

---

## Deferred Ideas

- Exposing screencast controls and live frame counter inside `gui.py`.
- Muxing multiple tabs side-by-side in a single video file.
