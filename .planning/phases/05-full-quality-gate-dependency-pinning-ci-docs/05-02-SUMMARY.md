---
phase: 05-full-quality-gate-dependency-pinning-ci-docs
plan: 02
subsystem: ci-and-deps
tags: [dependencies, lockfile, github-actions, ci, windows, yaml, quality-gate]

requires:
  - phase: 05-full-quality-gate-dependency-pinning-ci-docs
    plan: 01
    provides: Retired run_all.bat and 4 broken reliability scripts; isolated pytest-recorder.ini suite at 413 tests
provides:
  - Bounded runtime Playwright floor in requirements.txt (>=1.60.0,<1.66)
  - Minimal runtime-only requirements.lock (playwright==1.65.2, greenlet==3.5.6)
  - Annotated requirements-dev.txt with pytest-timeout==2.4.0 PyPI reality note and PyYAML>=6.0.2,<7 for CI YAML gates
  - Least-privilege Windows GitHub Actions CI workflow (.github/workflows/ci.yml) pinned to verified official Action commit SHAs
  - Automated repository gate tests (recorder_tests/test_phase5_repo_gates.py) protecting TST-01, SAF-10, and SAF-11
affects: [05-03, ci, release, quality-gate]

tech-stack:
  added:
    - "PyYAML>=6.0.2,<7 (dev/test only; installed locally at 6.0.4)"
  patterns:
    - "Minimal runtime lockfile excluding transitive/global bloat (no pyee, typing_extensions, or PyYAML)"
    - "GitHub Actions pinned to full verified commit SHAs with top-level permissions: contents: read and shell: pwsh"
    - "Windows-safe Playwright install (playwright install chromium without Linux-only flags)"

key-files:
  created:
    - requirements.lock
    - .github/workflows/ci.yml
    - recorder_tests/test_phase5_repo_gates.py
  modified:
    - requirements.txt
    - requirements-dev.txt

key-decisions:
  - "Verified official major GitHub Action tags live via git ls-remote --tags and pinned to exact commit SHAs: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 (# v7.0.1) and actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 (# v7.1.0)."
  - "Kept requirements.lock strictly runtime-only (playwright==1.65.2 and greenlet==3.5.6); verified via importlib.metadata.requires('playwright') that pyee and typing_extensions are not required."
  - "Declared PyYAML>=6.0.2,<7 strictly in requirements-dev.txt so clean CI runners can run yaml.safe_load() in test_ci_workflow_schema_and_safety without contaminating requirements.lock."
  - "Structured recorder_tests/test_phase5_repo_gates.py with Wave 1/2 gates only (TST-01, SAF-10, SAF-11) so Plan 05-03 can cleanly append Wave 3 DOC-01..04 and cookie-editor tests."

patterns-established:
  - "All new/updated manifests, CI workflows, and gate tests enforce strict LF line endings via _read_lf_text() byte scan."
  - "CI workflows validate strictly via yaml.safe_load(), never interpolate github.event.* into run blocks, and use shell: pwsh on windows-latest."

requirements-completed:
  - SAF-10
  - SAF-11

metrics:
  duration: ~3m
  completed: 2026-12-23
status: complete
actuals:
  tokens: 1423
  tasks: 3
  commits: 3
  plan_head_before: a4e361a9a072a2b419b5753ff6e914c71b2cb8e1
  plan_head_after: f1f675b2b14bf848625ee03c7220b51fc2bbbb66
---

# Phase 05 Plan 02: Pin Manifests, Windows CI Workflow & Repo Gate Tests Summary

**Pinned minimal runtime/dev manifests (`requirements.txt`, `requirements.lock`, `requirements-dev.txt`), added least-privilege Windows GitHub Actions CI (`.github/workflows/ci.yml`) pinned to verified `actions/checkout@v7.0.1` and `actions/setup-python@v7.1.0` commit SHAs, and added 3 automated repo gate tests in `recorder_tests/test_phase5_repo_gates.py` — bringing the unit suite to 402 passed, 14 deselected (416 total collected).**

## Performance

- **Duration:** ~3 min
- **Completed:** 2026-12-23
- **Tasks:** 3 / 3
- **Files created:** 3
- **Files modified:** 2

## Accomplishments

- **Task 1 (tracer):** Updated [requirements.txt](file:///C:/Users/Naveen%20Jajra/browser_recorder/requirements.txt) to `playwright>=1.60.0,<1.66` (keeping `# Optional stealth support:` and `# playwright-stealth>=1.0.6`), created minimal runtime-only [requirements.lock](file:///C:/Users/Naveen%20Jajra/browser_recorder/requirements.lock) containing only `playwright==1.65.2` and `greenlet==3.5.6`, and updated [requirements-dev.txt](file:///C:/Users/Naveen%20Jajra/browser_recorder/requirements-dev.txt) with the `pytest-timeout==2.4.0` PyPI note (`2.5.0` does not exist) and `PyYAML>=6.0.2,<7`. Confirmed via `importlib.metadata.requires("playwright")` that only `greenlet<4.0.0,>=3.1.1` is required. Verified LF line endings (`manifests OK`).
- **Task 2:** Verified live official GitHub Action refs via `git ls-remote --tags`:
  - `actions/checkout` → `refs/tags/v7` / `refs/tags/v7.0.1` → `3d3c42e5aac5ba805825da76410c181273ba90b1` (lightweight tag, no peeled `^{}`)
  - `actions/setup-python` → `refs/tags/v7` / `refs/tags/v7.1.0` → `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` (lightweight tag, no peeled `^{}`)
  Created [ci.yml](file:///C:/Users/Naveen%20Jajra/browser_recorder/.github/workflows/ci.yml) with `on: [push, pull_request, workflow_dispatch]`, top-level `permissions: contents: read`, `runs-on: windows-latest`, `timeout-minutes: 20`, `strategy.fail-fast: false`, `matrix.python-version: ["3.10", "3.12"]`, pip caching on `requirements.lock` + `requirements-dev.txt`, `shell: pwsh`, `playwright install chromium` (no Linux-only `--with-deps` flag), and `pytest -c pytest-recorder.ini`. Verified with `yaml.safe_load()` (`ci.yml OK`).
- **Task 3:** Created [test_phase5_repo_gates.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_phase5_repo_gates.py) with 3 `@pytest.mark.unit` gate tests covering Wave 1/2 requirements only (`TST-01` retirement, `SAF-10` manifest pinning, `SAF-11` CI schema and safety, strict LF endings). Deferred Wave 3 `DOC-01..04` assertions to Plan 05-03 as specified.

## Task Commits

1. **Task 1 (tracer):** `2b32b55` — `feat(05-02): pin minimal runtime/dev manifests and add requirements.lock`
2. **Task 2:** `67f4a57` — `ci(05-02): add least-privilege Windows CI workflow for Python 3.10/3.12`
3. **Task 3:** `f1f675b` — `test(05-02): add repo gate tests for TST-01, SAF-10, and SAF-11`

## Verification Results

- Manifest verification script (`requirements.txt`, `requirements.lock`, `requirements-dev.txt`): **manifests OK**
- CI workflow verification script (`.github/workflows/ci.yml` via `yaml.safe_load()`): **ci.yml OK**
- Targeted gate & smoke tests (`pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py recorder_tests/test_harness_smoke.py -v`): **6 passed in 0.23s**
- Unit suite (`pytest -c pytest-recorder.ini -m unit -q`): **402 passed, 14 deselected in 26.10s** (re-run passed cleanly; see Deferred Issues below regarding first-attempt transient GC crash in unrelated `test_persistence_worker.py`)
- Strict LF line-ending byte scan (`b'\r' not in raw`):
  - `requirements.txt`: LF OK (81 bytes)
  - `requirements.lock`: LF OK (100 bytes)
  - `requirements-dev.txt`: LF OK (157 bytes)
  - `.github/workflows/ci.yml`: LF OK (1162 bytes)
  - `recorder_tests/test_phase5_repo_gates.py`: LF OK (4191 bytes)
- Boundary check: `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `config.py`, `README.md`, `.planning/config.json`, `captures/`, and `user_data/` remain untouched.

## Deviations from Plan

None - plan executed exactly as written. (Official `actions/checkout` and `actions/setup-python` major versions were live-verified as `v7.0.1` and `v7.1.0` respectively and pinned to full commit SHAs rather than offline `v4`/`v5` fallbacks.)

## Deferred Issues

- **Intermittent CPython 3.12 GC crash (`0x80000003`) in unrelated `test_persistence_worker.py`:** On the first run of `pytest -c pytest-recorder.ini -m unit -q`, Python aborted with `Windows fatal exception: code 0x80000003` inside `Garbage-collecting` -> `dataclasses.asdict` (`models.py:153` via `persistence_worker.py:450`) while **35** live `persistence_worker.py` threads remained alive during `test_stage_resource_preserves_explicit_terminal_body_status`. Immediate re-run of the identical command passed (`402 passed, 14 deselected in 26.10s`). Out of scope for Plan 05-02 (no runtime source or `test_persistence_worker.py` files were touched); worth investigating leaked worker threads in `recorder_tests/` if CI exhibits flakiness.

## Known Stubs

None.

## Self-Check: PASSED

- All 5 target files exist and pass strict LF byte scan (`b'\r' not in raw`)
- Commits exist on `HEAD`: `2b32b55`, `67f4a57`, `f1f675b`
- `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py recorder_tests/test_harness_smoke.py -v`: 6 passed in 0.23s
- `pytest -c pytest-recorder.ini -m unit -q`: 402 passed, 14 deselected in 26.10s
