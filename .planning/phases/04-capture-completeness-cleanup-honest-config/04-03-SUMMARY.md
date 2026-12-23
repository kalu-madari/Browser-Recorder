---
phase: 04-capture-completeness-cleanup-honest-config
plan: 03
subsystem: config-and-injection
tags: [appconfig, honesty, unredacted-capture, l-02, cfg-injection, rec-13, i-06]
requires:
  - phase: 04-capture-completeness-cleanup-honest-config
    provides: Honest download persistence, CDP-only reconciliation, DOM serializer, and leak-free cleanup from 04-01 and 04-02
provides:
  - Cleaned AppConfig removing 8 dead/misleading flags while preserving all 19 wired fields (including unstaged main_chrome WIP fields)
  - Explicit AppConfig docstring documenting full unredacted capture, always-on headers/initiators/resource types, unimplemented HAR/screenshots, removed dead flags, and L-02 post_data_sha256 hashing when save_request_bodies=False
  - Complete self.cfg dependency injection across browser_manager.py, gui.py, and record_cli.py with zero runtime global config reads or singleton mutations (I-06)
  - AST and behavioral honesty regression tests in recorder_tests/test_config_honesty.py
affects: [phase-05-docs-packaging]
tech-stack:
  added: []
  patterns: [dependency-injection-via-self-cfg, dataclass-replace-gui-copy, ast-config-isolation-guard, index-only-hunk-staging]
key-files:
  created:
    - recorder_tests/test_config_honesty.py
  modified:
    - config.py
    - browser_manager.py
    - gui.py
    - record_cli.py
    - recorder_tests/test_record_cli_contract.py
    - recorder_tests/test_resource_bounds.py
key-decisions:
  - "Staged ONLY the 04-03 hunks of config.py (AppConfig docstring + removal of 8 dead flags) into the git index via git hash-object/update-index so pre-existing unstaged main_chrome WIP hunks remain verbatim in the working tree and were neither reverted nor committed."
  - "AppGUI.__init__(self, root, cfg=None) uses dataclasses.replace(..., headless=False) instead of mutating global config.headless, and injects cfg=self.cfg into StorageManager, NetworkRecorder, and BrowserManager."
  - "Preserved actual on-disk CRLF line endings on recorder_tests/test_record_cli_contract.py (matching 04-03-PLAN.md and 04-RESEARCH.md section 3) rather than converting it to LF."
  - "Bumped _BurstServer.request_queue_size = 64 in recorder_tests/test_resource_bounds.py to fix a reproducible Windows loopback ERR_CONNECTION_REFUSED flake under the 40-fetch burst."
status: complete
commits: 3
plan_head_before: f2f9884620b239814b08e89f33570d721aebaddc
plan_head_after: c0662a1a5833ae72149881ce6c1f88cdf7150b92
actuals:
  tokens: 7793
  tasks: 3
  commits: 3
metrics:
  duration: "~5 min"
  completed: "2026-12-23"
---

# Phase 04 Plan 03: Honest AppConfig & Complete `self.cfg` Injection Summary

Removed the 8 dead/misleading `AppConfig` flags (`save_headers`, `save_initiators`, `save_images`, `save_fonts`, `save_media`, `enable_har`, `enable_screenshots`, `record_text_input_values`), documented full unredacted capture and `L-02` `post_data_sha256` hashing directly on `AppConfig`, and migrated all remaining runtime global `config` reads and singleton mutations in `browser_manager.py`, `gui.py`, and `record_cli.py` to injected `self.cfg` (`REC-13`, `I-06`).

## Tasks Completed

| Task | Name | Commit | Key Changes |
|------|------|--------|-------------|
| 1 | Remove 8 dead `AppConfig` flags and document full unredacted capture (`REC-13`) | `fec0e0a` | Removed the 8 dead flags and added an explicit `AppConfig` docstring covering full unredacted capture, always-on behavior, unimplemented HAR/screenshots, `L-02` `post_data_sha256` hashing when `save_request_bodies=False`, and the removed flags list. Staged only these `04-03` hunks so pre-existing unstaged `main_chrome` WIP hunks stayed untouched in the working tree. |
| 2 | Migrate all remaining global `config` reads & mirroring to injected `self.cfg` (`I-06`, `REC-13`) | `e11dd67` | Replaced all remaining runtime `config` reads in `browser_manager.py` with `self.cfg`; added `cfg: Optional[AppConfig] = None` with `dataclasses.replace(..., headless=False)` in `AppGUI.__init__`, migrated `output_dir` to `self.cfg.output_dir`, and passed `cfg=self.cfg` to `StorageManager`/`NetworkRecorder`/`BrowserManager`; removed the 8-line `config.config.<field> = ...` mirroring block in `record_cli.py`; updated `test_record_cli_contract.py` to verify injected `cfg` and unchanged global `config.config`; removed obsolete global config workaround in `test_resource_bounds.py`. |
| 3 | Add `test_config_honesty.py` & run full Phase 4 verification gate | `c0662a1` | Added 6 unit/AST regression tests in `recorder_tests/test_config_honesty.py` covering exact 19-field accounting, dead-flag absence, docstring honesty (`unredacted` + `L-02`), preserved `main_chrome` helpers/fields, zero global `config` reads/mutations via AST, and `BrowserManager`/`record_cli` isolation. Stabilized `ThreadingHTTPServer` listen backlog in `test_resource_bounds.py` (`request_queue_size = 64`). |

## `config.py` Pre-existing WIP Handling

- `config.py` carried unstaged `main_chrome` WIP hunks (`import sys`, `_default_browser_mode()`, `_default_chrome_channel()`, `chrome_user_data_dir()`, `find_chrome_executable()`, `browser_mode`, `chrome_channel`).
- Task 1 edited the working tree copy in place (keeping all 19 wired fields and every `main_chrome` helper verbatim, pure LF).
- Before committing Task 1, a `04-03`-only blob (derived by stripping only the pre-existing `main_chrome` WIP hunks, leaving 17 committed fields on `HEAD`) was written to the git object store with `git hash-object -w --no-filters` and staged via `git update-index --cacheinfo 100644 e09f1072d26c0f86a92563fdbe3915cf26885e33 config.py`.
- Confirmed via `git diff --cached config.py` (only docstring + 8 dead-flag removals) and post-commit `git diff config.py` (exact original unstaged `main_chrome` WIP hunks preserved intact).

## Verification

- **Line endings verified (byte scan):**
  - `config.py`: `crlf=0 lf_only=153` (LF preserved)
  - `browser_manager.py`: `crlf=1645 lf_only=0` (CRLF preserved)
  - `gui.py`: `crlf=876 lf_only=0` (CRLF preserved)
  - `record_cli.py`: `crlf=236 lf_only=0` (CRLF preserved)
  - `recorder_tests/test_record_cli_contract.py`: `crlf=558 lf_only=0` (CRLF preserved — matches actual on-disk file, `04-03-PLAN.md`, and `04-RESEARCH.md` §3)
  - `recorder_tests/test_resource_bounds.py`: `crlf=0 lf_only=1209` (LF preserved)
  - `recorder_tests/test_config_honesty.py`: `crlf=0 lf_only=272` (LF)
- **Test runs:**
  - Task 1 inline `AppConfig` verification -> `OK 19 lf_only= 153`
  - Task 2 targeted run (`test_record_cli_contract.py`, `test_resource_bounds.py`, `test_gui_async_ux.py`) -> `61 passed in 13.62s`
  - Full Phase 4 gate:
    - `pytest -c pytest-recorder.ini -x` -> **`358 passed, 0 failed, 0 skipped` in 45.95s**
    - `python -m unittest discover -s tests -v` -> **`Ran 47 tests in 0.765s — OK`**
    - `python -m unittest test_recorder_unit.py -v` -> **`Ran 6 tests in 0.422s — OK`**
- **Repo / WIP boundaries:** `README.md`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `replay/`, `captures/`, and `user_data/` were not modified.

## Deviations from Plan

1. **[Rule 1 - Test Fixture Flake] `test_live_playwright_burst_40_requests_async_persistence` listen backlog overflow**
   - **Found during:** Task 3 full verification gate (`pytest -c pytest-recorder.ini -x`).
   - **Issue:** On Windows loopback, `ThreadingHTTPServer`'s default `request_queue_size = 5` overflowed during the 40 concurrent `fetch()` burst, causing TCP RST (`net::ERR_CONNECTION_REFUSED`) on `/item/22`, `/item/36`, and `/upload`. The recorder truthfully logged both `PLAYWRIGHT_ONLY_FAILED` (with `post_data_sha256='40aff2e9...'`) and `CDP_ONLY_FAILED` (with `post_data_sha256=None`), causing the test's unconditional `/upload` hash assertion to fail (reproduced twice).
   - **Fix:** Subclassed `ThreadingHTTPServer` as `_BurstServer` with `request_queue_size = 64` in `recorder_tests/test_resource_bounds.py` (a file already in `04-03` scope).
   - **Commit:** `c0662a1`

## Known Stubs

None.

## Self-Check: PASSED

- All created/modified files exist on disk (`config.py`, `browser_manager.py`, `gui.py`, `record_cli.py`, `recorder_tests/test_record_cli_contract.py`, `recorder_tests/test_resource_bounds.py`, `recorder_tests/test_config_honesty.py`).
- All 3 commits (`fec0e0a`, `e11dd67`, `c0662a1`) are ancestors of `HEAD` (`c0662a1a5833ae72149881ce6c1f88cdf7150b92`).
- `git diff config.py` shows only pre-existing unstaged `main_chrome` WIP hunks.
- Full `pytest -c pytest-recorder.ini -x` (`358 passed`), `tests/` unittest (`47 OK`), and `test_recorder_unit.py` (`6 OK`) all passed with exit code `0`.
