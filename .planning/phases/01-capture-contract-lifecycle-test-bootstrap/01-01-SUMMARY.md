---
phase: 01-capture-contract-lifecycle-test-bootstrap
plan: 01
subsystem: testing
tags: [pytest, pytest-timeout, websockets, windows, baseline-snapshot]

requires: []
provides:
  - External BOM-free WIP baseline patch ($env:TEMP/phase01_wip_baseline.patch) covering all 6 modified tracked files
  - Per-file CRLF/LF line-ending inventory ($env:TEMP/phase01_line_endings.txt) covering 8 core files
  - Pinned dev/test manifest (requirements-dev.txt) with pytest>=8.4.2,<10, pytest-timeout==2.4.0, and websockets==15.0.1
  - Isolated Windows-safe pytest configuration (pytest-recorder.ini) targeting recorder_tests/ with timeout_method=thread
  - Reusable weakref-capable Playwright fake doubles and fixtures (recorder_tests/conftest.py)
  - Harness isolation smoke suite (recorder_tests/test_harness_smoke.py)
affects:
  - 01-02
  - 01-03
  - 01-04
  - 02-replay-truthfulness
  - 05-test-suite

actuals:
  tokens: 1888
  tasks: 2
  commits: 1
plan_head_before: 49609b63455607e5f7b8224be1feb532452e8b3e
plan_head_after: 6415a3408266ff04c50080ef82088129fd125f91

tech-stack:
  added:
    - pytest>=8.4.2,<10 (installed 9.2.0)
    - pytest-timeout==2.4.0
    - websockets==15.0.1 (verified pre-installed)
  patterns:
    - Explicit -c pytest-recorder.ini isolation with no root pytest.ini and no recorder_tests/__init__.py
    - Shared weakref-capable Playwright fakes imported via `from conftest import ...`
    - External read-only git diff snapshots written directly via `git diff --output=...` (no BOM, no EOL rewriting)

key-files:
  created:
    - requirements-dev.txt
    - pytest-recorder.ini
    - recorder_tests/conftest.py
    - recorder_tests/test_harness_smoke.py
  modified: []

key-decisions:
  - "Pinned pytest-timeout==2.4.0 (latest PyPI release) instead of non-existent 2.5.0 with timeout_method=thread for Windows safety"
  - "Left requirements-completed empty because TST-01 is bootstrapped incrementally here and remains mapped solely to Phase 5 in REQUIREMENTS.md"
  - "Used PowerShell [System.IO.File]::WriteAllText with UTF8Encoding($false) for phase01_line_endings.txt to guarantee BOM-free LF output"

patterns-established:
  - "Run Browser Recorder tests strictly via `pytest -c pytest-recorder.ini` so gcode's `tests/` directory is never collected"
  - "Preserve exact file line endings: CRLF for models.py, storage.py, network_recorder.py, browser_manager.py; LF for resource_classifier.py, record_cli.py, gui.py, test_recorder_unit.py, and all new recorder_tests/ files"

requirements-completed: []

coverage:
  - id: D1
    description: "Uncommitted 6-file WIP baseline diff and 8-file CRLF/LF inventory snapshotted BOM-free under $env:TEMP with zero repo file modifications"
    verification:
      - kind: other
        ref: "PowerShell verification of $env:TEMP\\phase01_wip_baseline.patch (44306 bytes, BOM=False, 6 diffs) and $env:TEMP\\phase01_line_endings.txt (467 bytes, BOM=False, 8 files)"
        status: pass
    human_judgment: false
  - id: D2
    description: "requirements-dev.txt pins pytest>=8.4.2,<10, pytest-timeout==2.4.0, and websockets==15.0.1 and installs cleanly"
    verification:
      - kind: other
        ref: "pip install -r requirements-dev.txt (exit 0; installed iniconfig-2.3.1 pluggy-1.7.0 pytest-9.2.0 pytest-timeout-2.4.0)"
        status: pass
    human_judgment: false
  - id: D3
    description: "Isolated pytest-recorder.ini collects strictly recorder_tests/ with timeout_method=thread, zero tests/ leakage, and passing weakref smoke tests"
    verification:
      - kind: unit
        ref: "pytest -c pytest-recorder.ini --collect-only -q && pytest -c pytest-recorder.ini -m unit -x"
        status: pass
    human_judgment: false

duration: 1min
completed: 2026-12-23
status: complete
---

# Phase 01 Plan 01: WIP Snapshot & Isolated Pytest Harness Summary

**Snapshotted the 6-file uncommitted WIP baseline and 8-file CRLF/LF inventory outside git, and bootstrapped an isolated Windows-safe pytest harness (`pytest-recorder.ini`, `pytest-timeout==2.4.0` thread mode, weakref-capable fakes) with 3/3 passing smoke tests and zero `tests/` leakage.**

## Performance

- **Duration:** 1 min
- **Started:** 2026-12-23T05:36:40Z
- **Completed:** 2026-12-23T05:37:50Z
- **Tasks:** 2
- **Files modified:** 4 created (0 existing repo files modified)

## Accomplishments
- Captured the 6 uncommitted WIP diffs (`README.md`, `config.py`, `browser_manager.py`, `gui.py`, `network_recorder.py`, `record_cli.py`) BOM-free to `$env:TEMP\phase01_wip_baseline.patch` (`44,306` bytes, `PATCH_BOM=False`, `SNAPSHOT_FILES=6`).
- Recorded raw byte CRLF/LF counts for 8 target files to `$env:TEMP\phase01_line_endings.txt` (`467` bytes, `EOL_BOM=False`, `EOL_OK=8`):
  - `models.py`: CRLF (`crlf=183`, `lf_only=0`, `bytes=4990`)
  - `resource_classifier.py`: LF (`crlf=0`, `lf_only=70`, `bytes=2463`)
  - `storage.py`: CRLF (`crlf=480`, `lf_only=0`, `bytes=22771`)
  - `network_recorder.py`: CRLF (`crlf=1137`, `lf_only=0`, `bytes=50138`)
  - `browser_manager.py`: CRLF (`crlf=1018`, `lf_only=0`, `bytes=45544`)
  - `record_cli.py`: LF (`crlf=0`, `lf_only=130`, `bytes=5307`)
  - `gui.py`: LF (`crlf=0`, `lf_only=355`, `bytes=16373`)
  - `test_recorder_unit.py`: LF (`crlf=0`, `lf_only=241`, `bytes=9067`)
- Created LF-only `requirements-dev.txt`, `pytest-recorder.ini`, `recorder_tests/conftest.py`, and `recorder_tests/test_harness_smoke.py` without creating any root `pytest.ini` or `recorder_tests/__init__.py`.
- Installed dev dependencies cleanly via `pip install -r requirements-dev.txt` (`pytest-9.2.0`, `pytest-timeout-2.4.0`, `pluggy-1.7.0`, `iniconfig-2.3.1`; `playwright-1.65.2` and `websockets-15.0.1` already satisfied).
- Verified isolated collection and unit smoke run with zero leakage into `gcode`'s `tests/` directory.

## Verification Output

### Task 1 Verification
```text
models.py: ending=CRLF crlf=183 lf_only=0 bytes=4990
resource_classifier.py: ending=LF crlf=0 lf_only=70 bytes=2463
storage.py: ending=CRLF crlf=480 lf_only=0 bytes=22771
network_recorder.py: ending=CRLF crlf=1137 lf_only=0 bytes=50138
browser_manager.py: ending=CRLF crlf=1018 lf_only=0 bytes=45544
record_cli.py: ending=LF crlf=0 lf_only=130 bytes=5307
gui.py: ending=LF crlf=0 lf_only=355 bytes=16373
test_recorder_unit.py: ending=LF crlf=0 lf_only=241 bytes=9067
PATCH_BYTES=44306 PATCH_BOM=False EOL_BYTES=467 EOL_BOM=False SNAPSHOT_FILES=6 EOL_OK=8
```

### Task 2 Verification
```text
EOL requirements-dev.txt: crlf=0 lf_only=4
EOL pytest-recorder.ini: crlf=0 lf_only=12
EOL recorder_tests/conftest.py: crlf=0 lf_only=128
EOL recorder_tests/test_harness_smoke.py: crlf=0 lf_only=60

Successfully installed iniconfig-2.3.1 pluggy-1.7.0 pytest-9.2.0 pytest-timeout-2.4.0

--- COLLECTED ---
recorder_tests/test_harness_smoke.py::test_isolated_recorder_collection
recorder_tests/test_harness_smoke.py::test_pytest_timeout_version_and_thread_method
recorder_tests/test_harness_smoke.py::test_fakes_support_weakrefs

3 tests collected in 0.11s

--- PYTEST UNIT ---
platform win32 -- Python 3.12.10, pytest-9.2.0, pluggy-1.7.0
rootdir: C:\Users\Naveen Jajra\browser_recorder
configfile: pytest-recorder.ini
testpaths: recorder_tests
plugins: platformdirs-4.14.8, anyio-4.16.0, timeout-2.4.0
timeout: 60.0s
timeout method: thread
timeout func_only: False
collected 3 items

recorder_tests\test_harness_smoke.py ...                                 [100%]

============================== 3 passed in 0.12s ==============================
```

## Task Commits

1. **Task 1: Snapshot uncommitted 6-file WIP baseline and record line endings** - read-only external snapshot in `$env:TEMP` (no repo commit)
2. **Task 2: End-to-end isolated pytest harness bootstrap** - `6415a34` (`feat(01-01): bootstrap isolated pytest harness`)

_Plan metadata commit is recorded after this summary is written._

## Files Created/Modified
- `requirements-dev.txt` - Dev/test manifest including `-r requirements.txt` and pinning `pytest>=8.4.2,<10`, `pytest-timeout==2.4.0`, and `websockets==15.0.1` (LF)
- `pytest-recorder.ini` - Isolated pytest config (`testpaths = recorder_tests`, `pythonpath = .`, `timeout = 60`, `timeout_method = thread`, `addopts = -ra --strict-markers`, `unit`/`integration` markers) (LF)
- `recorder_tests/conftest.py` - Reusable weakref-capable `FakeImpl`, `FakePage`, `FakeFrame`, `FakeRequest`, `FakeResponse` doubles plus `gui_queue` and `isolated_capture_dir` fixtures (LF)
- `recorder_tests/test_harness_smoke.py` - Unit smoke tests asserting no root `pytest.ini`, no `recorder_tests/__init__.py`, `pytest-timeout==2.4.0` with `timeout_method = thread`, and `WeakKeyDictionary` compatibility (LF)
- `$env:TEMP\phase01_wip_baseline.patch` - External uncommitted WIP diff backup (not committed)
- `$env:TEMP\phase01_line_endings.txt` - External CRLF/LF baseline inventory (not committed)

## Decisions Made
- Pinned `pytest-timeout==2.4.0` (verified latest on PyPI) with `timeout_method = thread` for Windows compatibility.
- Left `requirements-completed: []` because `TST-01` is bootstrapped incrementally here and remains mapped solely to Phase 5 in `REQUIREMENTS.md`.
- Note: git printed autocrlf warnings (`LF will be replaced by CRLF the next time Git touches it`) for LF files on Windows when running `git diff`/`git add`; working-copy bytes on disk remain strictly LF (`crlf=0`).

## Deviations from Plan

None - plan executed exactly as written.

## Issues Encountered
- Initial `python -c` one-liner for the Task 1 line-ending scan failed due to PowerShell nested quote escaping; switched cleanly to pure PowerShell byte scanning using `[System.IO.File]::ReadAllBytes` and `[System.IO.File]::WriteAllText` with `UTF8Encoding($false)` (zero repo impact).

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness
- External rollback snapshot and line-ending baseline are ready before Wave 2 edits to `models.py`, `resource_classifier.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `record_cli.py`, and `gui.py`.
- `pytest -c pytest-recorder.ini` is operational with `pytest-timeout==2.4.0` (`timeout_method = thread`) and `conftest.py` fakes ready for all subsequent Phase 1 plans.
- All 6 uncommitted WIP files and all off-limits `gcode` / `gemini_code/` files remain untouched.

## Self-Check: PASSED
- `requirements-dev.txt`: FOUND
- `pytest-recorder.ini`: FOUND
- `recorder_tests/conftest.py`: FOUND
- `recorder_tests/test_harness_smoke.py`: FOUND
- `$env:TEMP\phase01_wip_baseline.patch`: FOUND (44306 bytes, BOM=False, 6 diffs)
- `$env:TEMP\phase01_line_endings.txt`: FOUND (467 bytes, BOM=False, 8 files)
- Commit `6415a34`: FOUND in HEAD history

---
*Phase: 01-capture-contract-lifecycle-test-bootstrap*
*Completed: 2026-12-23*
