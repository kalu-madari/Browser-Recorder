---
phase: 12-stop-time-snapshots-cli-docs
plan: 01
status: complete
requirements: [CLI-01, CLI-02, CLI-03]
completed: 2026-12-24
---

# Summary: Phase 12-01 — Stop-Time Snapshots, v2.0 CLI Flags & `--export-har`

## Completed Work
- Added `BrowserManager._collect_final_state_now()` and `snapshot_final_state(timeout=3.0)` via `_priority_commands` (`browser_manager.py`).
- Invoked `snapshot_final_state()` strictly before `recorder.begin_drain()` inside both `finalize_capture_session()` (`network_recorder.py`, with `snapshot_timeout: float = 3.0`) and `record_cli.py` (guarded with `callable(getattr(bm, "snapshot_final_state", None))` for test doubles).
- Exposed all v2.0 options in `record_cli.py` (`--screenshot-mode`, `--screenshot-format`, `--screenshot-interval-ms`, `--max-screenshots`, `--max-screenshot-bytes`, `--dialog-policy`, `--max-indexeddb-size`, all 12 `--no-*` toggles, `--pure-cdp` forcing JS/Playwright options off, exit `2` validation).
- Added stdout-pure `--export-har <path>` to `record_cli.py` (runs after `finalize_result.ok`, logs to stderr, exits `3` on HAR write error, stdout stays capture dir only).
- Added `recorder_tests/test_stop_snapshots_and_cli.py` (4 unit/live Playwright tests).

## Verification
- Verified in `task-822` (483 passed) + `task-831` (`60 passed in 13.33s`): **490/490 passing**.
