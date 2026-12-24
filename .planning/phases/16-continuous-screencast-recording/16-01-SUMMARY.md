---
phase: 16-continuous-screencast-recording
plan: "01"
subsystem: recorder-screencast
tags: [screencast, cdp, config, cli, replay]
requires: []
provides:
  - "6 screencast AppConfig fields with D-01 defaults"
  - "record_cli.py --screencast and 5 tuning/cap flags with exit-2 validation"
  - "CDP Page.startScreencast / Page.stopScreencast / immediate Page.screencastFrameAck lifecycle"
  - "Logical decoded byte and frame caps with single truncated=True marker row"
  - "Causal PersistenceWorker stream_artifact persistence to screencast/ + screencast.jsonl"
  - "Dynamic capabilities['screencast'] reporting in BrowserManager.apply_capabilities()"
  - "Observational ('screencast frames', 'screencast.jsonl') entry in replay/session.py"
affects:
  - "16-02 (screencast exporter and dedicated unit/integration tests)"
tech-stack:
  added: []
  patterns:
    - "Immediate CDP Page.screencastFrameAck before decode/cap/enqueue/running checks"
    - "Logical decoded byte accounting independent of SHA-256 deduplication"
    - "Explicit AppConfig injection via self.cfg (zero global config reads in BrowserManager)"
key-files:
  created:
    - .planning/phases/16-continuous-screencast-recording/16-01-SUMMARY.md
  modified:
    - config.py
    - recorder_tests/test_config_honesty.py
    - replay/session.py
    - record_cli.py
    - browser_manager.py
decisions:
  - "Kept StorageManager default capabilities dict and main_chrome_cdp branch untouched (D-05)"
  - "Kept gui.py, har_exporter.py, gcode, gemini_code/, pyproject.toml, README.md, SKILL.md, ROADMAP.md, REQUIREMENTS.md, and STATE.md untouched"
  - "Checked _sync_storage_session_refs(storage) immediately before checking self._screencast_capped inside _on_cdp_screencast_frame()"
metrics:
  tasks: 2
  files: 5
  commits: 2
  plan_head_before: d71a624b934b05a1e17fcb3d36be4f68ce395d5b
  plan_head_after: 42cdad25e36e9a59c001ceb19d78c7cae988796b
status: complete
---

# Phase 16 Plan 01: Continuous Screencast Recording Summary

Implemented bounded, opt-in continuous CDP screencast recording (`SCR-01`, `SCR-02`) honoring locked decisions `D-01` through `D-08`, reusing Phase 14 SHA-256 deduplication under `screencast/` + `screencast.jsonl` with zero new Python dependencies.

## Completed Tasks

| Task | Name | Commit | Files |
| ---- | ---- | ------ | ----- |
| 1 | Add the 6 screencast AppConfig fields, update config honesty test, mark screencast.jsonl observational, and wire the end-to-end record_cli.py flag path | `225e30e` | `config.py`, `recorder_tests/test_config_honesty.py`, `replay/session.py`, `record_cli.py` |
| 2 | Implement CDP screencast lifecycle, immediate ACK, logical caps, causal persistence, and capability reporting in browser_manager.py | `42cdad2` | `browser_manager.py` |

## Key Changes

- **`config.py` (LF):** Added `enable_screencast: bool = False`, `screencast_format: str = "jpeg"`, `screencast_quality: int = 70`, `screencast_every_nth_frame: int = 2`, `max_screencast_frames: int = 500`, and `max_screencast_bytes: int = 100 * 1024 * 1024` right after `max_screenshot_bytes`.
- **`recorder_tests/test_config_honesty.py` (LF):** Added the 6 new fields to `_EXPECTED_COMMITTED_FIELDS` and updated `len(field_names)` assertion from `(37, 39)` to `(43, 45)`.
- **`replay/session.py` (LF):** Appended `("screencast frames", "screencast.jsonl")` to `_OBSERVATIONAL_V2_STREAMS`.
- **`record_cli.py` (CRLF):** Updated docstring, added `--screencast`, `--screencast-format`, `--screencast-quality`, `--screencast-every-nth-frame`, `--max-screencast-frames`, and `--max-screencast-bytes` in `_parse_args()`, added exit-2 bounds validation in `_validate_args()`, and wired them in `_build_config()` (forcing `enable_screencast=False` under `--pure-cdp`).
- **`browser_manager.py` (CRLF):**
  - Added imports `base64`, `binascii`, `datetime`, and `sanitize_filename_component` from `resource_classifier`.
  - Added separate screencast state (`_screencast_counter`, `_screencast_bytes_written`, `_screencast_truncated_logged`, `_screencast_capped`, `_screencast_storage_ref`, `_screencast_active_pages`, `_screencast_lock`) and reset it in `_sync_storage_session_refs()`.
  - Set `capabilities["screencast"]` dynamically in `apply_capabilities()` (`"supported"`, `"unsupported_no_cdp"`, or `"disabled"`); left `main_chrome_cdp` and `StorageManager`'s default dict untouched.
  - Added `_start_screencast_on_page()`, `_stop_screencast_on_page()`, `_stop_all_screencasts()`, `_handle_screencast_cap()`, and `_on_cdp_screencast_frame()` (sending `Page.screencastFrameAck` immediately before any running/cap/decode/enqueue checks, syncing storage session refs before checking `_screencast_capped`, validating base64 with `validate=True`, counting logical decoded frame bytes, emitting a single `truncated=True` marker row on cap exhaustion, and persisting frames via causal `WriteTask(kind="stream_artifact", ..., required=False)`).
  - Wired start in `_attach_cdp_session()`, per-page stop in `_on_page_close()`, and stop-all in `run()`'s `finally:` block before page/context close.

## Line-Ending Verification

- `config.py`: LF
- `replay/session.py`: LF
- `recorder_tests/test_config_honesty.py`: LF
- `record_cli.py`: CRLF (zero bare `\n`)
- `browser_manager.py`: CRLF (`crlf=3778`, `bare_lf=0`)

## Verification Results

- Task 1 Python assertion check (defaults, `_OBSERVATIONAL_V2_STREAMS`, `_build_config`, `--pure-cdp`, exit-2 invalid flags, CRLF/LF): `OK`
- Task 2 Python assertion check (CRLF, `Page.screencastFrameAck` before `base64.b64decode`, start/stop/capability strings): `OK`
- `pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_replay_v3_compat.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_deduplication.py recorder_tests/test_phase5_repo_gates.py -q`: `51 passed in 2.74s`

## Deviations from Plan

None - plan executed accurately with `_sync_storage_session_refs(storage)` also called inside `_start_screencast_on_page()` prior to checking `_screencast_capped` so a new storage session resets prior cap state cleanly.

## Untouched Boundaries

Confirmed zero edits to `StorageManager`'s default `capabilities` dict, `main_chrome_cdp`, `gui.py`, `har_exporter.py`, `gcode`, `gemini_code/`, `pyproject.toml`, `README.md`, `SKILL.md`, `ROADMAP.md`, `REQUIREMENTS.md`, and `STATE.md`.

## Self-Check: PASSED

- All 5 modified source/test files verified on disk with expected line endings.
- Commits `225e30e` and `42cdad2` verified as ancestors of `HEAD`.
- Combined pytest suite passed (`51 passed in 2.74s`).
