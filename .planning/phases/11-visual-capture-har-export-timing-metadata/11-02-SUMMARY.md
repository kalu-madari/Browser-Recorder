---
phase: 11-visual-capture-har-export-timing-metadata
plan: 02
status: complete
requirements: [VIS-02]
completed: 2026-12-24
---

# Summary: Phase 11-02 — Standalone HAR 1.2 Exporter & CLI

## Completed Work
- Created `har_exporter.py` (`build_har_dict()` + atomic `export_capture_to_har()`) reusing `replay.loader.RecordingLoader`:
  - Supports v1/v2/v3 captures with zero mutation of the source capture directory.
  - Emits valid HAR 1.2 JSON (`log.version == "1.2"`, `log.creator`, `log.pages`, `log.entries`, `_webSocketMessages` extension, optional `_tlsSecurityDetails`).
  - Inlines response bodies by default up to `5 MB` (UTF-8 text / base64 binary; skipped with `--no-bodies` or above `max_body_bytes`).
- Created standalone `export_har_cli.py` (`<capture_dir> -o <output.har> [--no-bodies] [--max-body-bytes N]`, exit codes `0` ok / `1` write error / `2` invalid capture dir).
- Added `recorder_tests/test_har_exporter.py` (v1/v2/v3, zero mutation, text+binary bodies, `--no-bodies`, `max_body_bytes`, CLI exit codes).

## Verification
- Passed in full suite `pytest -c pytest-recorder.ini -q`: **486 passed in 115.92s**.
