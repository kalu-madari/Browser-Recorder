---
phase: 16-continuous-screencast-recording
plan: "02"
subsystem: recorder-screencast-export
tags: [screencast, ffmpeg, cli, testing, replay]
requires:
  - "16-01 (screencast AppConfig, CLI flags, CDP lifecycle, screencast.jsonl)"
provides:
  - "screencast_exporter.py exporting export_screencast_video() strictly via ffmpeg on PATH"
  - "export_screencast_cli.py standalone CLI mirroring export_har_cli.py exit codes 0/1/2"
  - "recorder_tests/test_screencast.py covering SCR-01..SCR-03, D-01..D-11, and T-16-01..T-16-09"
affects: []
tech-stack:
  added: []
  patterns:
    - "Read-only RecordingLoader streaming and SAF-06 resolve_path() containment for every frame"
    - "ffmpeg concat demuxer manifest with backslash-to-slash normalization and single-quote escaping"
    - "ffmpeg invoked strictly via argv list with shell=False and -nostdin"
    - "Atomic output promotion via closed sibling temp file + os.replace() with cleanup on failure"
key-files:
  created:
    - screencast_exporter.py
    - export_screencast_cli.py
    - recorder_tests/test_screencast.py
    - .planning/phases/16-continuous-screencast-recording/16-02-SUMMARY.md
  modified: []
decisions:
  - "Checked shutil.which('ffmpeg') before opening RecordingLoader so missing-ffmpeg always raises RuntimeError with install hint (D-10)"
  - "Kept gcode, gemini_code/, pyproject.toml, gui.py, har_exporter.py, export_har_cli.py, README.md, SKILL.md, ROADMAP.md, REQUIREMENTS.md, STATE.md, and state.json untouched"
  - "Used minimal stdlib zlib PNG encoder in test_screencast.py for odd-dimension (17x15) real-ffmpeg tests with zero Pillow dependency"
metrics:
  tasks: 2
  files: 3
  commits: 2
  plan_head_before: 3767f9592893b00551d69d0ab89df4f67372b5a4
  plan_head_after: da3fe2024d55d3dc106a89e835d29055526220c3
status: complete
---

# Phase 16 Plan 02: Screencast Video Exporter and Verification Summary

Implemented the optional `ffmpeg`-on-PATH video exporter (`screencast_exporter.py` and `export_screencast_cli.py`) for `SCR-03` honoring locked decisions `D-09`..`D-11`, and added `recorder_tests/test_screencast.py` verifying `SCR-01`..`SCR-03` end-to-end with zero new Python dependencies and a green full regression suite (`537 passed`).

## Completed Tasks

| Task | Name | Commit | Files |
| ---- | ---- | ------ | ----- |
| 1 | Create `screencast_exporter.py` and `export_screencast_cli.py` with safe ffmpeg muxing and exit codes 0/1/2 | `3c624a0` | `screencast_exporter.py`, `export_screencast_cli.py` |
| 2 | Add comprehensive screencast test suite and run full recorder regression suite | `da3fe20` | `recorder_tests/test_screencast.py` |

## Key Changes

- **`screencast_exporter.py` (LF, 281 lines):**
  - Exported `SUPPORTED_EXTENSIONS = {".webm": "libvpx-vp9", ".mp4": "libx264"}` and `export_screencast_video(capture_dir, output_path, *, page_id=None, fps=10.0, min_duration=0.02, max_duration=5.0) -> dict`.
  - Validated output extension, finite positive `fps`, and `0 < min_duration <= max_duration` (`ValueError`), then checked `shutil.which("ffmpeg")` first (`RuntimeError` with install hint if absent).
  - Streamed `screencast.jsonl` read-only via `RecordingLoader.iter_optional_jsonl()`, filtered out `truncated=True` markers, defaulted `page_id` to the first page with frames, and validated every frame via `RecordingLoader.resolve_path()` plus `os.path.isfile()` (`RecordingCorruption`).
  - Added `_escape_concat_path()` rejecting `\r`/`\n`/`\x00`, normalizing `\` to `/`, and escaping `'` as `'\''`.
  - Added `_compute_frame_durations()` deriving clamped `cdp_timestamp` deltas (rejecting booleans/non-finite/non-positive deltas, falling back to clamped `1/fps`).
  - Added `_build_ffmpeg_cmd()` invoking `ffmpeg` via argv list with `-y -nostdin -f concat -safe 0`, `-vf scale=trunc(iw/2)*2:trunc(ih/2)*2` + `libx264` + `yuv420p` + `-movflags +faststart` for `.mp4`, and `libvpx-vp9` + `yuv420p` + `-b:v 0 -crf 32` for `.webm`.
  - Wrote the concat manifest inside `tempfile.TemporaryDirectory`, repeated the final `file` line per concat demuxer semantics, wrote video output to a closed sibling `NamedTemporaryFile` with `subprocess.run(..., shell=False, text=True, encoding="utf-8", errors="replace", check=False)`, promoted atomically via `os.replace()`, and unlinked any leftover temp file in `finally:`.
- **`export_screencast_cli.py` (LF, 80 lines):**
  - Mirrored `export_har_cli.py` CLI layout and exit codes (`0` success, `1` ffmpeg/write/unexpected error, `2` invalid/missing capture dir, unsupported extension, or empty screencast).
- **`recorder_tests/test_screencast.py` (LF, 751 lines):**
  - Added 11 unit tests covering `AppConfig` defaults, `record_cli.py` flags/validation/`--pure-cdp`, dynamic `capabilities["screencast"]` states, immediate `Page.screencastFrameAck` ordering and error guarding, logical frame/byte caps with single `truncated=True` marker and Phase 14 dedup reuse (zero `_ss_*` edits), observational `ReplayWarning` handling, missing-`ffmpeg` `RuntimeError`/exit `1`, bad extension/empty/marker-only exit `2`, path traversal and concat injection rejection, concat escaping and duration clamping, and atomic cleanup on `ffmpeg` failure.
  - Added 2 integration tests: real-Chromium CDP screencast capture against an ephemeral `127.0.0.1:0` animated server (plus `ReplaySession` observational warning verification), and real-`ffmpeg` `.mp4`/`.webm` export from odd-dimension (`17x15`) stdlib PNGs into a path containing spaces and a single quote while confirming `capture_dir` stays completely unchanged.

## Line-Ending Verification

- `screencast_exporter.py`: LF (`crlf=0, lf=281`)
- `export_screencast_cli.py`: LF (`crlf=0, lf=80`)
- `recorder_tests/test_screencast.py`: LF (`crlf=0, lf=751`)

## Verification Results

- Task 1 Python assertion check (CLI exit 2 on missing dir, missing-`ffmpeg` `RuntimeError`, `shell=False`, `resolve_path`, `os.replace`, even-dimension scale filter, LF endings): `OK`
- `pytest -c pytest-recorder.ini recorder_tests/test_screencast.py -v`: `13 passed in 3.19s`
- `pytest -c pytest-recorder.ini -q`: `537 passed in 152.13s (0:02:32)`

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Fixed two test-side import/assertion issues in `recorder_tests/test_screencast.py`**
- **Found during:** Task 2
- **Issue:** Initial draft imported `finalize_capture_session` from `session_lifecycle` instead of `network_recorder`; asserted `record_cli.main(["--url", ..., "--screencast-format", "webp"]) == 2` instead of catching argparse's `SystemExit(2)`; and asserted `"\\" not in escaped` even though the concat escape sequence `'\''` intentionally contains `\`.
- **Fix:** Fixed import to `from network_recorder import NetworkRecorder, finalize_capture_session`, asserted `SystemExit(2)` for invalid `--screencast-format` choice, and asserted `"\\" not in escaped.replace("'\\''", "")`.
- **Files modified:** `recorder_tests/test_screencast.py`
- **Commit:** `da3fe20`

## Untouched Boundaries

Confirmed zero edits to `gcode`, `gemini_code/`, `pyproject.toml`, `gui.py`, `har_exporter.py`, `export_har_cli.py`, `README.md`, `SKILL.md`, `ROADMAP.md`, `REQUIREMENTS.md`, `STATE.md`, and `state.json` (pre-existing working-tree modifications in `.planning/STATE.md` and `.planning/state.json` were left untouched and unstaged).

## Self-Check: PASSED

- All 3 created source/test files exist with LF line endings.
- Commits `3c624a0` and `da3fe20` verified as ancestors of `HEAD` (`commits: 2` measured from `.git/gsd-plan-head-before-16-02`).
- Targeted suite (`13 passed in 3.19s`) and full regression suite (`537 passed in 152.13s`) both exited `0`.
