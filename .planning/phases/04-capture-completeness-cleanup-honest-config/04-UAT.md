---
status: complete
phase: 04-capture-completeness-cleanup-honest-config
source: [04-01-SUMMARY.md, 04-02-SUMMARY.md, 04-03-SUMMARY.md]
started: 2026-12-23T11:20:00Z
updated: 2026-12-23T11:30:57.191Z
---

## Current Test

[testing complete]

## Tests

### 1. Open Shadow DOM & live unredacted form snapshot capture (REC-07)
expected: Run `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k shadow -v` (or inspect a live session's `dom/*.html` on a page with an open shadow root and password input). Snapshots start with `<!DOCTYPE html>`, serialize open shadow roots as `<template shadowrootmode="open">`, escape text/attributes, preserve live unredacted form values (including `input[type="password"]`), omit closed shadow roots, and still work with `enable_interactions=False` (and ignore tampered `window.__recorder_serializeDOM`).
result: pass

### 2. Real download persistence & honest `main_chrome` capability reporting (REC-08)
expected: Run `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k download -v` (or trigger a download in `isolated` mode via `python main.py`). `isolated` mode saves real bytes under synthetic `downloads/dl-XXXXXX.<ext>` (never `suggested_filename` on disk) with verified `size`, `sha256`, and `status="COMPLETED"` (`FAILED`/`CANCELLED`/`SKIPPED_TOO_LARGE` when aborted/oversized), keeps `downloads.jsonl` lazy when unused, and `main_chrome` mode logs a warning and writes `capabilities.downloads="unsupported_main_chrome_no_defaults"` in `session.json` across Session 1 and Session 2+.
result: pass

### 3. Honest `AppConfig`, clean `self.cfg` isolation & no-leak cleanup (REC-09, REC-10, REC-11, REC-13)
expected: Run `pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_record_cli_contract.py -v` and `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k "frame_registry or nav_cleanup or devtools_active_port" -v`. Dead flags (`save_headers`, `save_initiators`, `save_images`, `save_fonts`, `save_media`, `enable_har`, `enable_screenshots`, `record_text_input_values`) are absent, `AppConfig` documents full unredacted capture and post-`save_as()` download cap, `record_cli.py` and `AppGUI` do not mutate global `config.config`, `FrameRegistry` and nav/DOM frame maps purge cleanly on detach/close, and invalid `DevToolsActivePort` files are rejected.
result: pass

## Summary

total: 3
passed: 3
issues: 0
pending: 0
skipped: 0
blocked: 0

## Gaps

[none]
