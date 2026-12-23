---
phase: 01-capture-contract-lifecycle-test-bootstrap
plan: 04
subsystem: cli-browser-gui
tags: [browser-manager, record-cli, gui, capture-state, exit-codes, pytest]

requires:
  - phase: 01-03
    provides: CaptureState lifecycle machine, weakref FrameRegistry, finalize_capture_session(), and prepare_next_session() in network_recorder.py
provides:
  - CaptureState-gated BrowserManager non-network handlers with pre-gate map_frame(), optional cfg DI, and zero DEBUG print() stdout leaks
  - Hardened record_cli.py contract with argv support, finite non-negative --duration validation (exit 2), explicit AppConfig DI mirrored to config.config, single try/finally finalize_capture_session(), exit codes 0/1/2/3, and capture_dir-only stdout
  - Minimal gui.py Stop->Start compatibility (CaptureState.SEALED -> fresh StorageManager + prepare_next_session()) and visible SessionFinalizeResult storage error reporting
  - Unit contract suite recorder_tests/test_record_cli_contract.py verifying SAF-05, SAF-07, and REC-01 without launching real browsers
affects:
  - 02-replay-truthfulness
  - 03-async-stop-gui
  - 04-config-hardening

actuals:
  tokens: 15756
  tasks: 3
  commits: 3
plan_head_before: 63226c1378d7ae5e31eba2603ee844a82eaecb6b
plan_head_after: fd04e5c16d94718732f8ba82bf3421fd28bb54f4

tech-stack:
  added: []
  patterns:
    - Pre-gate frame_registry.map_frame() followed by recorder.can_admit_new() in _handle_navigation_event so IDLE tabs retain CDP frameId mappings without emitting records
    - Both enqueue-side (_on_download/_on_mutation/_on_interaction) and handler-side (_handle_*) can_admit_new() guards to close DRAINING races
    - Explicit AppConfig construction unconditionally mirrored onto config.config until Phase 4 (REC-13) removes remaining singleton reads
    - Single try/except KeyboardInterrupt/finally block calling finalize_capture_session() exactly once with bm.is_alive() checks in both startup and duration loops

key-files:
  created:
    - recorder_tests/test_record_cli_contract.py
  modified:
    - browser_manager.py
    - record_cli.py
    - gui.py

key-decisions:
  - "Kept frame_registry.map_frame(target_page.main_frame, frame_id) strictly before can_admit_new() in BrowserManager._handle_navigation_event so pre-Start tabs stay mapped for test_navigation_maps_correct_tab_main_frame"
  - "Preserved all uncommitted main_chrome, connect_over_cdp(..., no_defaults=True, timeout=60000), recorded_hosts cookie filtering, mode combobox, and debug banner WIP hunks verbatim across browser_manager.py, record_cli.py, and gui.py"
  - "Wrapped StorageManager initialization in record_cli.py with except OSError returning exit code 3 so unwritable base directories fail cleanly without fake exit 0"
  - "Tested both --duration=<bad> (hitting math.isfinite check, return 2) and space-separated --duration -inf (argparse SystemExit(2)) since argparse rejects non-numeric negative tokens as flags"

patterns-established:
  - "record_cli.py stdout emits ONLY the capture_dir path on exit 0; all diagnostics and Chrome debug prompts go strictly to stderr"
  - "gui.py preserves FrameRegistry across Stop -> Start on a live browser by constructing a fresh StorageManager and calling recorder.prepare_next_session() when state is CaptureState.SEALED"

requirements-completed:
  - REC-01
  - SAF-05
  - SAF-07

coverage:
  - id: D1
    description: "BrowserManager optional cfg DI, zero print() calls, pre-gate map_frame() before can_admit_new(), CaptureState-gated non-network handlers, and preserved main_chrome/recorded_hosts WIP (CRLF)"
    requirement: REC-01
    verification:
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_navigation_maps_main_frame_before_gate_when_idle"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_browser_manager_drops_non_network_events_outside_recording"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_browser_manager_has_no_print_calls"
        status: pass
      - kind: unit
        ref: "test_recorder_unit.py::TestBrowserManagerFixes::test_navigation_maps_correct_tab_main_frame"
        status: pass
    human_judgment: false
  - id: D2
    description: "record_cli.py validates finite non-negative --duration (exit 2 pre-dir creation), exits 1 on startup failure with FAILED_STARTUP + 1 SESSION SUMMARY, exits 3 on required storage failure, and prints only capture_dir on exit 0"
    requirement: SAF-07
    verification:
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_invalid_duration_exits_2_without_creating_dirs"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_argparse_space_separated_neg_inf_exits_2_without_creating_dirs"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_startup_failure_exits_1_with_failed_startup_summary"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_clean_run_exits_0_with_capture_dir_only_on_stdout"
        status: pass
    human_judgment: false
  - id: D3
    description: "Required storage failure returns exit 3 in record_cli.py and surfaces visibly in gui.py via _last_error and lbl_stats"
    requirement: SAF-05
    verification:
      - kind: unit
        ref: "recorder_tests/test_record_cli_contract.py::test_storage_failure_exits_3_with_empty_stdout"
        status: pass
      - kind: other
        ref: "Static check: gui.py handles CaptureState.SEALED via prepare_next_session() and writes res.storage_errors to self._last_error and self.lbl_stats"
        status: pass
    human_judgment: false

duration: 2min
completed: 2026-12-23
status: complete
---

# Phase 01 Plan 04: BrowserManager Gating, record_cli Contract & GUI Compatibility Summary

**Gated all non-network `BrowserManager` handlers after pre-gate `frame_registry.map_frame()` with zero `print()` stdout leaks, hardened `record_cli.py` to enforce exit codes `0`/`1`/`2`/`3` via finite `--duration` validation and a single `try/finally` `finalize_capture_session()`, added `CaptureState.SEALED` Stop→Start and storage error surfacing in `gui.py`, and verified the full Phase 1 suite (146/146 pytest + 6/6 unittest) with exact CRLF/LF and repo-boundary preservation.**

## Performance

- **Duration:** 2 min
- **Started:** 2026-12-23T05:49:14Z
- **Completed:** 2026-12-23T05:51:15Z
- **Tasks:** 3
- **Files modified:** 4 (3 modified, 1 created)

## Accomplishments
- Updated `browser_manager.py` (CRLF preserved) to accept optional `cfg: Optional[AppConfig] = None`, replace all 3 `print("DEBUG: ...")` calls with `logger.debug(...)`, gate shutdown DOM snapshots and `capture_frame_dom`/`capture_all_frames`/`_handle_download`/`_handle_mutation`/`_handle_interaction` plus `_on_download`/`_on_mutation`/`_on_interaction` enqueue hooks on `self.recorder.can_admit_new()`, and keep `frame_registry.map_frame()` strictly before the gate in `_handle_navigation_event`.
- Hardened `record_cli.py` (LF preserved) with exit codes `0`/`1`/`2`/`3`, `main(argv=None) -> int`, `math.isfinite` non-negative `--duration` check before creating `StorageManager` or directories, explicit `AppConfig` mirrored unconditionally onto `config.config` and passed via `cfg=cfg`, `bm.is_alive()` checks during startup/duration loops, single `try/except KeyboardInterrupt/finally` calling `finalize_capture_session()` once, and `capture_dir`-only stdout on exit `0` while preserving `--main-chrome` and Chrome debug stderr prompts.
- Updated `gui.py` (LF preserved) minimally to handle `CaptureState.SEALED` in `start_recording()` with a fresh `StorageManager` + `self.recorder.prepare_next_session(new_storage)` and to surface `SessionFinalizeResult` storage errors in `self._last_error` and `self.lbl_stats`.
- Created `recorder_tests/test_record_cli_contract.py` (LF) covering invalid durations, startup failure (`FAILED_STARTUP` + 1 `SESSION SUMMARY`), storage failure (exit `3`), clean stdout purity + `config.config` mirroring (exit `0`), `BrowserManager` pre-gate `map_frame`, non-network gating across `IDLE`/`DRAINING`/`SEALED`, and zero `print()` calls.

## Verification Output

```text
browser_manager.py: want=CRLF CRLF=1040 LF_ONLY=0 OK=True
record_cli.py: want=LF CRLF=0 LF_ONLY=200 OK=True
gui.py: want=LF CRLF=0 LF_ONLY=362 OK=True
recorder_tests/test_record_cli_contract.py: want=LF CRLF=0 LF_ONLY=384 OK=True
COLLECT_COUNT=148 NO_TESTS_DIR=True

pytest -c pytest-recorder.ini -x
============================= 146 passed in 3.33s =============================

python -m unittest test_recorder_unit.py -v
Ran 6 tests in 0.450s
OK

Boundary check vs $env:TEMP\phase01_wip_baseline.patch (exact byte-normalized Python diff):
README.md EXACT_MATCH= True len_orig= 1241 len_cur= 1241
config.py EXACT_MATCH= True len_orig= 5170 len_cur= 5170
```

## Task Commits

Each task was committed atomically:

1. **Task 1: Gate BrowserManager non-network entry points, keep map_frame pre-gate, add optional cfg DI, and remove DEBUG prints** - `83df185` (`feat(01-04): gate BrowserManager handlers and remove DEBUG prints`)
2. **Task 2: Harden record_cli.py contract (exit 0/1/2/3, --duration validation, single try/finally finalize) and surface Stop errors in gui.py** - `9f8347a` (`feat(01-04): harden record_cli contract and surface GUI stop errors`)
3. **Task 3: Create test_record_cli_contract.py and run full Phase 1 verification + boundary audit** - `fd04e5c` (`test(01-04): add record_cli and BrowserManager gating contract tests`)

_Note: `browser_manager.py`, `record_cli.py`, and `gui.py` carried the pre-existing uncommitted `main_chrome`, `no_defaults=True`, `recorded_hosts`, mode-selector, and debug-banner WIP hunks; all were preserved intact in those file commits._

## Files Created/Modified
- `browser_manager.py` - Optional `cfg` DI, zero `print()` calls, pre-gate `map_frame()`, `can_admit_new()` gating on DOM/shutdown/download/mutation/interaction handlers (CRLF preserved, WIP preserved)
- `record_cli.py` - Exit codes `0`/`1`/`2`/`3`, `main(argv=None)`, `--duration` validation, explicit `AppConfig` mirrored onto `config.config`, single `try/finally` `finalize_capture_session()`, `bm.is_alive()` checks (LF preserved, WIP preserved)
- `gui.py` - `CaptureState.SEALED` Stop→Start with fresh `StorageManager` + `prepare_next_session()`, `stop_recording()` error surfacing via `_last_error` and `lbl_stats` (LF preserved, WIP preserved)
- `recorder_tests/test_record_cli_contract.py` - 14 unit tests covering `SAF-05`, `SAF-07`, and `REC-01` (LF)

## Decisions Made
- Preserved `frame_registry.map_frame()` ahead of `can_admit_new()` in `_handle_navigation_event` so pre-Start tabs stay mapped.
- Added `except OSError` around `StorageManager(args.output_dir, cfg=cfg)` in `record_cli.py` returning exit `3` on unwritable output paths.
- Tested `--duration=-inf` (reaching `math.isfinite`) and space-separated `--duration -inf` (`argparse` `SystemExit(2)`) separately.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Updated invalid-duration test for argparse negative non-numeric token handling**
- **Found during:** Task 3 (`recorder_tests/test_record_cli_contract.py`)
- **Issue:** Python's `argparse` treats space-separated `["--duration", "-inf"]` as an unknown flag option and raises `SystemExit(2)` before reaching `math.isfinite` validation.
- **Fix:** Parametrized `test_invalid_duration_exits_2_without_creating_dirs` with `f"--duration={bad_duration}"` to directly exercise the `math.isfinite`/`< 0` guard (return `2`), and added `test_argparse_space_separated_neg_inf_exits_2_without_creating_dirs` asserting `SystemExit(2)` with empty stdout and no created directories.
- **Files modified:** `recorder_tests/test_record_cli_contract.py`
- **Verification:** `pytest -c pytest-recorder.ini -x` (146 passed).
- **Committed in:** `fd04e5c` (Task 3 commit)

---

**Total deviations:** 1 auto-fixed (1 Rule 1 test invocation fix)
**Impact on plan:** Strengthened coverage of both CLI invocation forms; zero scope creep.

## Issues Encountered
- Initial PowerShell `Get-Content` comparison of `config.py` against `$env:TEMP\phase01_wip_baseline.patch` flagged a false mismatch due to default CP1252 decoding of UTF-8 characters; byte-normalized Python comparison confirmed exact match for both `README.md` (1241 chars) and `config.py` (5170 chars).
- Git emitted benign Windows CRLF autocrlf warnings for LF files during staging; byte checks confirmed on-disk endings remain strictly LF for `record_cli.py`, `gui.py`, and `recorder_tests/test_record_cli_contract.py`, and strictly CRLF for `browser_manager.py`.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness
- Phase 1 (Capture Contract, Lifecycle & Test Bootstrap) is complete with all 4 plans executed and all 146 pytest unit tests + 6 legacy unittest tests passing.
- `README.md`, `config.py`, and all off-limits `gcode` / `gemini_code/` / `tests/` / `network_recorder_old.py` / `captures/` / `user_data/` paths remain untouched.
- Ready to proceed to Phase 2 (`02-replay-truthfulness`).

## Self-Check: PASSED
- `browser_manager.py`: FOUND (CRLF=1040, LF_ONLY=0)
- `record_cli.py`: FOUND (CRLF=0, LF_ONLY=200)
- `gui.py`: FOUND (CRLF=0, LF_ONLY=362)
- `recorder_tests/test_record_cli_contract.py`: FOUND (CRLF=0, LF_ONLY=384)
- Commit `83df185`: FOUND in HEAD history
- Commit `9f8347a`: FOUND in HEAD history
- Commit `fd04e5c`: FOUND in HEAD history

---
*Phase: 01-capture-contract-lifecycle-test-bootstrap*
*Completed: 2026-12-23*
