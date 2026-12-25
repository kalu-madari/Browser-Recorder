---
phase: 22-cli-parity-har-polish-docs-sync-regression-suite
plan: 01
subsystem: cli-and-config
tags: [cli, argparse, appconfig, pure-cdp, lf-normalization, tdd, cli-04]
requires:
  - phase: 20
    provides: Phase 20 AppConfig fields for IndexedDB mutations/binary caps and Cache Storage body/byte caps
  - phase: 21
    provides: Web UI settings validator locking exact 51 AppConfig fields
provides:
  - Full v4.0 CLI flag parity for all 6 Phase 20 options in record_cli.py
  - Exit-code-2 negative-bound validation prior to storage directory creation
  - Pure-CDP boolean guards and 120s startup timeout for --pure-cdp
  - Strict LF line endings on record_cli.py, config.py, and modified tests
  - Truthful config.AppConfig.__doc__ with regression guard in test_config_honesty.py
affects: [22-03-docs-sync, operators, automated-agents]
tech-stack:
  added: []
  patterns:
    - Isolated AppConfig construction per CLI invocation (zero global config.config mutation)
    - Config-only enable_dedup boundary preserved (zero substring leakage in record_cli.py)
key-files:
  created: []
  modified:
    - record_cli.py
    - config.py
    - recorder_tests/test_config_honesty.py
    - recorder_tests/test_stop_snapshots_and_cli.py
key-decisions:
  - "Kept AppConfig at exactly 51 dataclass fields (no enable_web_vitals field added; enable_timing_capture gates Web Vitals)"
  - "Extended startup_timeout from 30s to 120s for --pure-cdp alongside --main-chrome to accommodate Chrome remote-debugging approval prompts"
  - "Kept enable_dedup strictly config-only with zero mentions anywhere in record_cli.py"
patterns-established:
  - "All numeric --max-* CLI flags validate >= 0 in _validate_args() and exit 2 with empty stdout before StorageManager creates directories"
requirements:
  - CLI-04
status: complete
metrics:
  duration: "~5 min"
  completed: "2026-12-25"
actuals:
  tokens: 4379
  tasks: 2
  commits: 2
plan_head_before: 0e4bd9cde16fecf18cc61bd1117d7e7e430b3ce9
plan_head_after: 2a4898e8742f6a57a775d1fa680031e08fd1c570
---

# Phase 22 Plan 01: CLI Parity & AppConfig Honesty Summary

**Wired all 6 Phase 20 v4.0 IndexedDB/Cache Storage flags, exit-2 negative-bound validation, pure-CDP guards, and 120s pure-CDP startup timeout in LF-normalized `record_cli.py`, and refreshed `config.AppConfig.__doc__` while locking exactly 51 fields.**

## Performance

- **Duration:** ~5 min
- **Completed:** 2026-12-25
- **Tasks:** 2 / 2
- **Files modified:** 4
- **Commits:** 2 (`197be6c`, `2a4898e`)
- **Diff size:** 17,516 chars (~4,379 tokens over `git diff --ignore-cr-at-eol 0e4bd9c..HEAD`)

## Accomplishments

- **Task 1 (`197be6c`) — `record_cli.py` + `recorder_tests/test_stop_snapshots_and_cli.py` (TDD RED → GREEN):**
  - Added 6 missing Phase 20 CLI flags matching exact `config.py` defaults: `--no-indexeddb-mutations`, `--no-cache-storage-bodies`, `--max-idb-binary-bytes` (`2097152`), `--max-idb-mutations` (`1000`), `--max-cache-storage-body-size` (`2097152`), and `--max-cache-storage-bytes` (`26214400`).
  - Clarified `--no-workers` (`Web/Service/Shared Worker CDP capture`) and `--no-timing` (`Navigation/Resource Timing and Web Vitals capture`) help text.
  - Updated module docstring to summarize `--pure-cdp`, v2/v3/v4 stream toggles, Phase 20 caps, screenshot/screencast flags, `--dialog-policy`, and `--export-har` while preserving the `Exit codes:` (`0`, `1`, `2`, `3`) block verbatim.
  - Added `< 0` validation checks in `_validate_args()` for all 4 new numeric caps so invalid inputs exit `2` with empty stdout before `StorageManager` allocates any directory (`T-22-01`).
  - Forced `enable_indexeddb_mutations=False` and `enable_cache_storage_bodies=False` under `--pure-cdp` inside `_build_config()` while passing numeric caps through and returning fresh isolated `AppConfig` instances without mutating global `config.config` (`T-22-02`).
  - Updated `startup_timeout = 120 if (args.main_chrome or args.pure_cdp) else 30`.
  - Normalized `record_cli.py` cleanly from CRLF to strict LF (`b"\r"` absent) with zero references to `enable_dedup` or `--no-dedup`.
  - Extended `test_record_cli_flags_validation_and_pure_cdp` (defaults, propagation, `--pure-cdp` overrides, `-1` exit-2 bounds with no dir creation, `_build_config` idempotency and zero global mutation) and added `test_record_cli_startup_timeout_pure_cdp_vs_isolated` (stderr `120 s` vs `30 s` on fake non-READY exit `1`).

- **Task 2 (`2a4898e`) — `config.py` + `recorder_tests/test_config_honesty.py` (TDD RED → GREEN):**
  - Replaced stale `"HAR export and screenshot capture are not implemented."` bullet in `AppConfig.__doc__` with accurate documentation of shipped HAR 1.2 export (`har_exporter.py`, `export_har_cli.py`, `record_cli.py --export-har`, Web UI `/api/session/export-har`), `screenshot_mode`, `enable_screencast` + `export_screencast_cli.py`, `enable_timing_capture` gating buffered `PerformanceObserver` Web Vitals (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`), and `main_chrome_cdp` exclusions (`Runtime.enable` strictly disabled).
  - Kept all 51 `AppConfig` dataclass fields and defaults untouched, preserved all locked honesty tokens (`unredacted`, `passwords`, `tokens`, `cookies`, `post_data_sha256`, `save_request_bodies=False`, `L-02`) and all 8 `_DEAD_FLAGS` identifiers verbatim.
  - Added negative regression assertion in `test_config_honesty.py::test_appconfig_documents_unredacted_and_l02` rejecting `"har export and screenshot capture are not implemented"`.

## Task Commits

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Wire v4.0 Phase 20 flags, bounds, pure-CDP guards, and LF endings in `record_cli.py` | `197be6c` | `record_cli.py`, `recorder_tests/test_stop_snapshots_and_cli.py` |
| 2 | Refresh `config.AppConfig` docstring and guard against stale unimplemented claims | `2a4898e` | `config.py`, `recorder_tests/test_config_honesty.py` |

## Verification Results

- **TDD RED checks:**
  - Task 1: `2 failed, 3 deselected in 0.73s` (unrecognized Phase 20 flags; `--pure-cdp` stderr reported `30 s` instead of `120 s`).
  - Task 2: `1 failed, 5 passed in 0.55s` (stale sentence present in `config.py:148`).
- **Task 1 targeted GREEN:** `2 passed, 3 deselected in 0.37s`.
- **Plan 22-01 verification suite:**
  - `python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_stop_snapshots_and_cli.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_record_cli_contract.py recorder_tests/test_web_ui_api.py -q` → **`40 passed in 13.36s`**.
  - `python -m pytest -c pytest-recorder.ini recorder_tests/test_deduplication.py -k test_enable_dedup_is_config_only_no_cli_or_gui_surface -q` → **`1 passed, 13 deselected in 0.15s`**.
- **Invariants & line endings:**
  - `APPCONFIG_FIELDS = 51`
  - `DEDUP_IN_RECORD_CLI = False` (neither `enable_dedup` nor `--no-dedup` appears in `record_cli.py`)
  - Strict LF check (`b"\r"` absent) across `record_cli.py`, `config.py`, `recorder_tests/test_config_honesty.py`, and `recorder_tests/test_stop_snapshots_and_cli.py`: **`ALL 4 FILES STRICT LF OK`** (`CR_CHECK = []`).
- **Scope boundary:** `git diff --name-only 0e4bd9cde16fecf18cc61bd1117d7e7e430b3ce9..HEAD` lists only the 4 declared files (`config.py`, `record_cli.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_stop_snapshots_and_cli.py`).

*(Note: full `test_deduplication.py` and full 675-test regression suite are intentionally deferred to Plans `22-02` / `22-03` per plan instructions to avoid colliding with parallel `har_exporter.py` work.)*

## Deviations from Plan

None - plan executed exactly as written. (Note: `write_file` on Windows initially preserved CRLF on `record_cli.py`, caught immediately by the pre-commit LF byte check and normalized to LF before committing `197be6c`.)

## Known Stubs

None.

## Self-Check: PASSED
- Modified files exist: `record_cli.py`, `config.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_stop_snapshots_and_cli.py`
- Commits exist as ancestors of `HEAD`: `197be6c`, `2a4898e`
- Strict LF check passed on all 4 modified files (`CR_CHECK = []`)
- `AppConfig` field count verified: `51`
- Config-only dedup substring absence verified: `DEDUP_IN_RECORD_CLI = False`
