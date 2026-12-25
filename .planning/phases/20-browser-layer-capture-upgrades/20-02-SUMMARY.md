---
phase: 20-browser-layer-capture-upgrades
plan: 02
subsystem: browser-layer-cssom-and-web-vitals
tags: [cssom, adopted-stylesheets, shadow-dom, web-vitals, performance-observer, pure-cdp-exclusion]
status: complete

requires:
  - phase: 20-01
    provides: "AppConfig Phase 20 fields, CAP-01..CAP-03 storage probes, and pure-CDP exclusion pattern"
provides:
  - "Self-contained read-only adoptedStyleSheets and runtime CSSOM rule serialization inside DOM_SERIALIZER_JS with SecurityError tolerance, comment/style breakout escaping, and byte caps (CAP-04)"
  - "Buffered PerformanceObserver Web Vitals init script (paint, largest-contentful-paint, layout-shift, longtask, mark, measure) with unload flush, TIMING_SNAPSHOT_JS merge, type-aware deduplication, and main_chrome_cdp exclusion (CAP-05)"
  - "Full 11-module Phase 20 regression gate, byte-level EOL audit across all 8 Phase 20 files, SCHEMA_VERSION=3 check, and forbidden-file boundary audit"
affects: [22-cli-and-gui]

tech-stack:
  added: []
  patterns:
    - "Self-contained CSSOM serialization helpers inside DOM_SERIALIZER_JS IIFE (zero add_init_script dependency)"
    - "Comment-safe escapeComment() neutralizing HTML delimiters, repeated '--', newlines, and trailing '-' before ' -->'"
    - "Case-insensitive </style breakout escaping (<\\/style) for CSSOM strings"
    - "Per-type buffered PerformanceObserver with takeRecords() drain on unload/visibilitychange/pagehide/beforeunload"
    - "Shared _submit_timing_entries() helper with 6-tuple type-aware deduplication key"

key-files:
  created: []
  modified:
    - browser_manager.py
    - timing_probes.py
    - recorder_tests/test_shadow_dom_and_spa_snapshots.py
    - recorder_tests/test_visual_timing_and_metadata.py

decisions:
  - "Kept SCHEMA_VERSION = 3 and all existing capability flag values (shadow_dom, timing) unchanged with zero edits to storage.py, persistence_worker.py, models.py, pure_cdp_client.py, pyproject.toml, requirements.txt, requirements.lock, gcode, or gemini_code/."
  - "Rounded layout-shift value to 4 decimal places (round4) instead of 2 so small non-zero CLS values are not rounded to 0, while millisecond timings stay round2."
  - "Updated test_live_screenshots_timing_and_environment to assert non-empty timing.jsonl, zero duplicate 6-tuple entry keys across all rows, navigation+resource present, and zero overlap from repeat capture_meta rather than assuming a single row when late Web Vitals flush on Stop."
  - "Used whitespace-stripped comparison (replace(/\\s+/g, '')) for non-empty <style> elements so unchanged static stylesheets are not duplicated and refund state.remaining."

metrics:
  duration: "~7m"
  completed: "2026-12-25"

actuals:
  tokens: 13382
  tasks: 3
  commits: 2
  plan_head_before: 1f976b43617f249b3e126b2830acb960d9b3a347
  plan_head_after: 90965f4c91b9d7c3e7f3298de9f4a30ce0bd38e4
---

# Phase 20 Plan 02: CSSOM/adoptedStyleSheets & Buffered Web Vitals Summary

Self-contained read-only `adoptedStyleSheets` and runtime `<style>` CSSOM serialization inside `DOM_SERIALIZER_JS` (`CAP-04`), and buffered `PerformanceObserver` Web Vitals (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) with unload flush, type-aware deduplication, and `main_chrome_cdp` exclusion (`CAP-05`), verified by the full 11-module Phase 20 regression gate (`106 passed`).

## Tasks Completed

| Task | Name | Commit | Key Files |
|------|------|--------|-----------|
| 1 (tracer) | End-to-end read-only adoptedStyleSheets and CSSOM serialization (CAP-04) | `032c2cc` | `browser_manager.py`, `recorder_tests/test_shadow_dom_and_spa_snapshots.py` |
| 2 (TDD) | Buffered PerformanceObserver Web Vitals (CAP-05) with unload flush and type-aware dedup | `90965f4` | `timing_probes.py`, `browser_manager.py`, `recorder_tests/test_visual_timing_and_metadata.py` |
| 3 (gate) | Phase 20 full regression gate, EOL integrity, and repository boundary audit | *(verification only)* | All 8 Phase 20 files verified |

## TDD Evidence Summary

- **Task 2 RED:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_visual_timing_and_metadata.py -k "web_vitals or vitals_binding" -v` -> `2 failed, 3 deselected in 7.97s` (`AssertionError: assert False` on missing `timing_probes.WEB_VITALS_OBSERVER_JS`; `AssertionError: Missing Web Vitals entry types: {'measure', 'paint', 'largest-contentful-paint', 'layout-shift', 'mark', 'longtask'}; seen={'resource', 'navigation'}`).
- **Task 2 GREEN:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_pure_cdp_mode.py -v` -> `9 passed in 16.38s`.

## Deviations from Plan

None — plan executed as written.

*(Minor test-authoring fix during Task 1: stripped inline `<script>...</script>` tags before asserting `.closed-sr-adopted` absence in `test_cssom_adopted_stylesheets_and_security_error_unit_live`, since the test page's own inline `<script>` source literal contained that selector string. Re-ran `test_shadow_dom_and_spa_snapshots.py` + `test_dom_and_cleanup.py`: `41 passed in 27.41s`.)*

## Verification

### Task 1 Verification Output (CAP-04)
`python -m pytest -c pytest-recorder.ini recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_dom_and_cleanup.py -v` -> `41 passed in 27.41s`.

### Task 2 Verification Output (CAP-05)
`python -m pytest -c pytest-recorder.ini recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_pure_cdp_mode.py -v` -> `9 passed in 16.38s`.

### Task 3 Full 11-Module Regression Gate
`python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_dom_and_cleanup.py recorder_tests/test_web_storage_and_cookies.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py -q` -> `106 passed in 66.75s (0:01:06)`.

### Byte-Level Line Ending Check (All 8 Phase 20 Files)
- `browser_manager.py`: `CRLF` (`CRLF=4883 LF=0`, expected `CRLF`) — OK
- `config.py`: `LF` (`CRLF=0 LF=189`, expected `LF`) — OK
- `storage_probes.py`: `LF` (`CRLF=0 LF=1076`, expected `LF`) — OK
- `timing_probes.py`: `LF` (`CRLF=0 LF=361`, expected `LF`) — OK
- `recorder_tests/test_config_honesty.py`: `LF` (`CRLF=0 LF=308`, expected `LF`) — OK
- `recorder_tests/test_indexeddb_and_cache_storage.py`: `LF` (`CRLF=0 LF=1094`, expected `LF`) — OK
- `recorder_tests/test_shadow_dom_and_spa_snapshots.py`: `LF` (`CRLF=0 LF=530`, expected `LF`) — OK
- `recorder_tests/test_visual_timing_and_metadata.py`: `LF` (`CRLF=0 LF=550`, expected `LF`) — OK

### Schema & Boundary Audit (`ebf43743ce9f5bd96f83ec3bedf9f183bcd4ec8a..HEAD`)
- `SCHEMA_VERSION=3`
- Changed non-`.planning/` files (exact match with Phase 20's 8 allowed files):
  - `browser_manager.py`
  - `config.py`
  - `recorder_tests/test_config_honesty.py`
  - `recorder_tests/test_indexeddb_and_cache_storage.py`
  - `recorder_tests/test_shadow_dom_and_spa_snapshots.py`
  - `recorder_tests/test_visual_timing_and_metadata.py`
  - `storage_probes.py`
  - `timing_probes.py`
- Forbidden files (`storage.py`, `persistence_worker.py`, `models.py`, `pure_cdp_client.py`, `pyproject.toml`, `requirements.txt`, `requirements.lock`, `gcode`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `captures/`, `user_data/`): **ZERO EDITS**.

## Known Stubs

None.

## Threat Surface Audit

All STRIDE mitigations from `20-02-PLAN.md` are implemented:
- **T-20-04 (Tampering):** `escapeStyleText()` escapes `</style` case-insensitively (`<\/style`), `escapeComment()` neutralizes `"`, `<`, `>`, `&`, repeated `--`, newlines, and trailing `-`, every `sheet.cssRules` read is wrapped in its own `try/catch`, per-sheet (`512 KiB`) and total (`2 MiB`) CSSOM caps emit `<!-- recorder:cssom-truncated -->` immediately (including on partial non-empty CSS) and skip subsequent sheets when `state.remaining <= 0`, and zero mutations touch the live DOM.
- **T-20-05 (EoP):** `WEB_VITALS_OBSERVER_JS` and `record_timing_vitals` are strictly excluded from `main_chrome_cdp` with defense-in-depth `self.browser_mode != "main_chrome_cdp"` guards; `_on_timing_vitals` validates `isinstance(payload, dict)` and `isinstance(payload.get("entries"), list)`.
- **T-20-06 (DoS):** `MAX_VITALS = 500` ring buffer with `truncated: true`, `MAX_DETAIL_LEN = 4096` for `mark`/`measure` `detail` (circular-safe), `_MAX_TIMING_ENTRIES = 500` Python ingestion cap, and full EOL + forbidden-file boundary audit passed.
- **T-20-SC (Tampering):** Zero new runtime dependencies added; verified by `test_phase5_repo_gates.py`.

## Self-Check: PASSED

- All 4 modified Plan 20-02 files verified present and EOL-clean.
- Commits `032c2cc` and `90965f4` verified on `HEAD`.
- All 106 tests in the 11-module Phase 20 regression suite passed.
