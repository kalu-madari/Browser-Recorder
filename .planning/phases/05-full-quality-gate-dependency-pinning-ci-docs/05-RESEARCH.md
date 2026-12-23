# Phase 5: Full Quality Gate, Dependency Pinning, CI & Docs - Research

**Researched:** 2026-12-23
**Domain:** Python/Playwright test suite consolidation (`pytest`), reproducible dependency pinning & lockfile, GitHub Actions Windows CI, CLI/disk documentation alignment, and third-party GPL-3.0 license provenance
**Confidence:** HIGH

## Summary

Phases 1–4 remediated all 30 implementation requirements (`REC-01..14`, `SAF-01..09`, `RPL-01..07`) and built a substantial `recorder_tests/` suite (15 test modules, **366 collected tests** in 0.31 s via `pytest -c pytest-recorder.ini --collect-only -q`, exiting `0` with zero `gcode` `tests/` collection). What remains in Phase 5 (`TST-01`, `SAF-10`, `SAF-11`, `DOC-01..04`) is closing the remaining test-consolidation gaps (`test_recorder_unit.py` and `test_replay_foundation.py` still live outside `recorder_tests/`, `websockets==15.0.1` is not yet exercised inside `recorder_tests/`, and `run_all.bat` still prints `ALL TESTS PASSED!` before running four assertion-free `test_reliability_*.py` scripts), pinning `requirements.txt` and creating `requirements.lock`, adding `.github/workflows/ci.yml` (`.github/` does not exist yet), fixing factual mismatches in `README.md` and `SKILL.md` (while preserving pre-existing unstaged WIP lines), and bundling verbatim GPL-3.0 license/notices/provenance for vendored `extensions/cookie-editor/` (`1.13.0` by `Moustachauve`).

Two empirical discoveries directly shape planning:
1. **`pytest-timeout==2.5.0` does not exist on PyPI.** `python -m pip index versions pytest-timeout` confirms `2.4.0` is the latest release (and `2.4.0` is already installed and pinned in `requirements-dev.txt` and asserted by `recorder_tests/test_harness_smoke.py:39`). `REQUIREMENTS.md` and `ROADMAP.md` still mention `2.5.0`, so Phase 5 must keep `2.4.0` (consistent with Phase 1 decision) and explicitly note the discrepancy rather than breaking `pip install`.
2. **`playwright==1.65.2` depends only on `greenlet<4.0.0,>=3.1.1` (no `pyee`).** Confirmed via `importlib.metadata.distribution("playwright").requires` on Python 3.12.10; `pyee` is not installed. `playwright 1.66.1` is available on PyPI, which reinforces the `SAF-10` ceiling `playwright>=1.60.0,<1.66` to keep installs on the empirically verified `1.65.x` line (`requirements.lock` pins `playwright==1.65.2` and `greenlet==3.5.6`).

**Primary recommendation:** Split Phase 5 cleanly into 3–4 focused plans: (1) consolidate/cover `test_recorder_unit.py` & `test_replay_foundation.py` (plus a live ephemeral WS lifecycle test using `websockets==15.0.1`), retire `run_all.bat` and audit legacy `test_reliability_*.py` scripts (`TST-01`); (2) pin `requirements.txt`, add `requirements.lock`, confirm `requirements-dev.txt` stays at `pytest-timeout==2.4.0`, and create `.github/workflows/ci.yml` validated with PyYAML (`SAF-10`, `SAF-11`); (3) align `README.md` & `SKILL.md` to ground-truth CLI flags, exit codes, disk filenames, and script-run-only boundary while preserving unstaged `main_chrome` WIP edits, and add GPL-3.0 `LICENSE` + `NOTICE` + `PROVENANCE.md` under `extensions/cookie-editor/` (`DOC-01..04`).

## Project Constraints (from GEMINI.md)

- **Compatibility:** Windows path and filename safety required; keep cross-platform Chrome detection working (`config.py`).
- **Data Policy:** Preserve full unredacted capture of every tab, password, token, cookie, and input value.
- **Hard Repo Boundary (DO NOT EDIT OR DELETE):** `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `captures/`, `user_data/`.
- **Dependencies:** Keep runtime dependencies minimal and pinned (Playwright + explicit dev/test group for `websockets` / test runner).
- **Safety:** Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.
- **Pre-existing uncommitted WIP edits (PRESERVE VERBATIM):**
  - `config.py` (`git diff --stat`: `1 file changed, 93 insertions(+)`, unstaged `main_chrome` helpers/fields — `browser_mode`, `chrome_channel`, `chrome_user_data_dir`, `find_chrome_executable`).
  - `README.md` (unstaged `main_chrome` / `isolated` Launch Browser instructions at lines 40–42).
  - `.planning/config.json` (unstaged `"api_coverage_gate": false`).
- **Shell & Test Runner:** Windows PowerShell 5.1 (use `;` and check `$LASTEXITCODE`; never `&&`/`||`). Always invoke `pytest -c pytest-recorder.ini` (never bare `pytest`).
- **Line Endings:** Preserve existing CRLF/LF endings on every modified file (see Line-Ending Inventory below).

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| TST-01 | Complete `recorder_tests/` regression suite (with `requirements-dev.txt`, `pytest-recorder.ini`, `timeout_method = thread`, ephemeral `127.0.0.1:0` ports, isolated temp dirs), cover `test_recorder_unit.py` and `test_replay_foundation.py`, retire deceptive `run_all.bat`. | Full inventory of 15 `recorder_tests/` modules (366 collected items), 20 git-tracked root `test_*.py` scripts, 22 untracked scratch scripts, exact `run_all.bat` defects, `test_recorder_unit.py` / `test_replay_foundation.py` / `test_reliability_*.py` gap analysis, and Windows harness pitfalls. |
| SAF-10 | Raise `requirements.txt` floor to `playwright>=1.60.0,<1.66` and lock `playwright==1.65.2` + `greenlet==3.5.6` in `requirements.lock`. | Verified `pip show`, `importlib.metadata`, and `pip index versions` output; Python 3.10–3.14 classifiers verified on `playwright 1.65.2` and `greenlet 3.5.6`; `pytest-timeout==2.4.0` discrepancy documented. |
| SAF-11 | Add `.github/workflows/ci.yml` running `recorder_tests/` via `pytest -c pytest-recorder.ini` on `windows-latest` (Python `3.10` and `3.12`, `playwright install chromium` without `--with-deps` on Windows, `timeout-minutes: 20`). | Confirmed `.github/` absent; exact workflow spec, `permissions: contents: read`, PyYAML local validation (installed), `actionlint` absent, Windows CI runtime risks (transient Tcl/Tk skip, Chromium cleanup, spaces in paths). |
| DOC-01 | Fix replay flag in `README.md` (`--no-strict` -> `--non-strict`). | Ground truth from `replay_cli.py:5-20, 49-54` and `replay/session.py:443-459` verified; both `README.md` AND `SKILL.md` currently contain `--no-strict` and inaccurately claim live pass-through as the sole effect (also change `PASS`/`PARTIAL`/`FAIL` verdict description). |
| DOC-02 | Align capture directory filenames in `README.md` and `SKILL.md` (`manifest.jsonl`, `resources/`, `interaction.jsonl`). | Ground truth from `storage.py:72-104, 150-173, 326, 380, 404, 507-513, 833-853, 904` verified verbatim; complete mismatch table covers `manifest.json`, `bodies/`, `dom_snapshots/`, `interactions.jsonl`, WebSockets, downloads, mutations, `*_log.txt`, and session ID format. |
| DOC-03 | Bundle verbatim GPL-3.0 `LICENSE`, notices, and `PROVENANCE.md` for vendored `extensions/cookie-editor/` (`1.13.0` by `Moustachauve`). | Inventoried all 67 git-tracked files under `extensions/cookie-editor/`; verified `manifest.json` verbatim (`"version": "1.13.0"`, `"author": "Moustachauve"`); confirmed top-level `LICENSE` is MIT; confirmed zero existing GPL-3.0 files on disk. |
| DOC-04 | Document Browser Recorder as script-run-only, clearly separate from `gcode`'s `pyproject.toml`. | Read `pyproject.toml:1-20` verbatim (read-only); packages only `gemini_code` as `gcode`. Must document in `README.md` (and note in `SKILL.md`) that Browser Recorder is not pip-installable via `pyproject.toml`. |
</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| `recorder_tests/` regression suite & `pytest-recorder.ini` | Test Harness (Local / CI) | — | Verifies recorder, storage, worker, replay, and GUI modules deterministically without colliding with `gcode`'s `tests/` |
| `requirements.txt`, `requirements.lock`, `requirements-dev.txt` | Packaging / Dependency Manifest | CI Runner | Pins Playwright/greenlet runtime and dev/test tools reproducibly without modifying `gcode`'s `pyproject.toml` or `requirements-gcode.txt` |
| `.github/workflows/ci.yml` | CI Infrastructure (GitHub Actions) | Test Harness | Executes `pytest -c pytest-recorder.ini` on `windows-latest` Python `3.10` and `3.12` on push/PR |
| `README.md` & `SKILL.md` | Documentation | Operator / Agent Contract | Keeps human and AI-agent CLI instructions aligned with `record_cli.py`, `replay_cli.py`, and `storage.py` |
| `extensions/cookie-editor/{LICENSE,NOTICE,PROVENANCE.md}` | Licensing / Third-Party Provenance | — | Documents GPL-3.0-only terms separately from top-level MIT `LICENSE` without modifying vendored extension source |

## Standard Stack

### Core (Runtime — Browser Recorder)
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `playwright` | `>=1.60.0,<1.66` (`requirements.txt`), locked `==1.65.2` (`requirements.lock`) | Browser automation, CDP attach (`no_defaults=True`), route interception | Verified installed `1.65.2`; PyPI latest is `1.66.1` `[VERIFIED: pip index versions playwright]` |
| `greenlet` | locked `==3.5.6` (`requirements.lock`) | Transitive Sync API coroutine driver for `playwright` | Verified installed `3.5.6`; `playwright 1.65.2` declares `greenlet<4.0.0,>=3.1.1` `[VERIFIED: importlib.metadata]` |

*Note on `pyee`:* `pyee` is **not** installed and **not** required by `playwright 1.65.2` `[VERIFIED: pip show pyee; importlib.metadata.distribution("playwright").requires]`. Do not add `pyee` to `requirements.lock`.

### Supporting (Dev / Test — `requirements-dev.txt`)
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `pytest` | `>=8.4.2,<10` (installed `9.2.0`) | Isolated test runner via `pytest -c pytest-recorder.ini` | Local and CI test execution `[VERIFIED: requirements-dev.txt:2; pip show pytest]` |
| `pytest-timeout` | `==2.4.0` (installed `2.4.0`) | Aborts hanging browser/thread tests using `timeout_method = thread` | Windows-safe timeout enforcement `[VERIFIED: pip index versions pytest-timeout; test_harness_smoke.py:39]` |
| `websockets` | `==15.0.1` (installed `15.0.1`) | Ephemeral local WebSocket server for live WS recording tests | Required by `test_reliability_websockets.py` / `test_websocket.py` and recommended migrated live WS test `[VERIFIED: pip show websockets]` |

*Note on `pytest-timeout` version discrepancy:* `REQUIREMENTS.md:53` and `ROADMAP.md:102` write `pytest-timeout==2.5.0`, whereas `pip index versions pytest-timeout` confirms `2.4.0` is the **latest** PyPI release (`2.5.0` does not exist) `[VERIFIED: pip index versions pytest-timeout]`. Phase 1 already pinned `pytest-timeout==2.4.0` in `requirements-dev.txt:3` and asserted it in `recorder_tests/test_harness_smoke.py:39` `[VERIFIED: .planning/STATE.md:67]`. Keep `2.4.0` in `requirements-dev.txt` and document the discrepancy in the plan/summary (do NOT edit `requirements-dev.txt` to `2.5.0`).

### Exact `pip` / Metadata Verification Summary
All checked packages `[VERIFIED: python -m pip show / importlib.metadata]`:
- `Python`: `3.12.10`
- `playwright==1.65.2` — `Requires-Python: >=3.10`, `Requires: ['greenlet<4.0.0,>=3.1.1']`, `License: Apache-2.0`, classifiers `3.10..3.14` (PyPI latest: `1.66.1`)
- `greenlet==3.5.6` — `Requires-Python: >=3.10`, `Requires: []` (runtime), `License: MIT AND PSF-2.0`, classifiers `3.10..3.15`
- `pytest==9.2.0` — `Requires-Python: >=3.10`, `Requires: colorama>=0.4 (win32), exceptiongroup>=1 (<3.11), iniconfig>=2, packaging>=24, pluggy<2,>=1.6, pygments>=2.15, tomli>=2 (<3.11)`, `License: MIT`
- `pytest-timeout==2.4.0` — `Requires-Python: >=3.7`, `Requires: ['pytest>=7.0.0']`, `License: MIT` (PyPI latest: `2.4.0`)
- `websockets==15.0.1` — `Requires-Python: >=3.9`, `Requires: None`, `License: BSD-3-Clause`

Note on `typing_extensions==4.16.0`: installed in the global Python environment for unrelated packages (`anthropic`, `fastapi`, `pydantic`, etc.) — **not** required by `playwright==1.65.2` or any Browser Recorder module. Do not put it in `requirements.lock`.

**Installation commands:**
```powershell
pip install -r requirements.txt
pip install -r requirements.lock
pip install -r requirements-dev.txt
playwright install chromium
```

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| `requirements.lock` (minimal exact pins) | Full `pip freeze` or `pip-compile --generate-hashes` | Full `pip freeze` in this environment would sweep in unrelated global packages (`fastapi`, `gemini-webapi`, `google-genai`, etc.). Minimal `requirements.lock` containing only `playwright==1.65.2` and `greenlet==3.5.6` matches `SAF-10` and keeps CI clean. |
| `pytest-timeout==2.4.0` with `timeout_method = thread` | `signal` (default on Unix) | `signal.SIGALRM` does not exist on Windows; `thread` works cross-platform and is already asserted in `test_harness_smoke.py:28,40`. |
| Keeping `test_replay_foundation.py` / `test_recorder_unit.py` at root only | Migrating/wrapping into `recorder_tests/` | Running them only outside `pytest` misses them in CI. Moving/copying/wrapping them into `recorder_tests/` (with ephemeral `127.0.0.1:0` for `TestReplayIntegration`) ensures `pytest -c pytest-recorder.ini` runs them automatically in CI. |
| Retiring `run_all.bat` by deletion or replacement stub | Keeping `run_all.bat` unchanged | Keeping it leaves a deceptive script that prints `ALL TESTS PASSED!` before running 4 unverified scripts. Best option: delete `run_all.bat` (or replace with a 2-line deprecation shim invoking `pytest -c pytest-recorder.ini` — planner choice; see Open Questions). |

## Package Legitimacy Audit

No **new** external packages are installed by Phase 5. Every package referenced (`playwright`, `greenlet`, `pytest`, `pytest-timeout`, `websockets`) is already installed in this environment and already declared in existing manifests (`requirements.txt`, `requirements-dev.txt`).

| Package | Registry | Status in Repo | Version | Disposition |
|---------|----------|----------------|---------|-------------|
| `playwright` | PyPI | Already in `requirements.txt` | `1.65.2` (floor `>=1.60.0,<1.66`) | Approved (no new install) |
| `greenlet` | PyPI | Transitive dep of `playwright` | `3.5.6` | Approved (locked in `requirements.lock`) |
| `pytest` | PyPI | Already in `requirements-dev.txt` | `9.2.0` (`>=8.4.2,<10`) | Approved (already installed) |
| `pytest-timeout` | PyPI | Already in `requirements-dev.txt` | `2.4.0` (`==2.4.0`, latest on PyPI) | Approved (already installed) |
| `websockets` | PyPI | Already in `requirements-dev.txt` | `15.0.1` (`==15.0.1`) | Approved (already installed) |

`gsd_run query package-legitimacy check` was not needed for new packages since zero new external dependencies are added.

## Detailed Investigation Findings

### 1. `TST-01` — Regression Suite, Legacy Scripts & 37-Finding Coverage Map

#### Existing `recorder_tests/` Inventory
`pytest -c pytest-recorder.ini --collect-only -q` collects **366 tests in 0.31s** (exit `0`), zero collection from `tests/` (`gcode`). `[VERIFIED: command output]`
Files in `recorder_tests/` (all git-tracked):
- `conftest.py` (3,719 B) — `FakeImpl`, `FakePage`, `FakeFrame`, `FakeRequest`, `FakeResponse`, `gui_queue`, `isolated_capture_dir`
- `test_capture_lifecycle.py` (15,592 B) — `REC-01`, `REC-12`
- `test_config_honesty.py` (9,396 B) — `REC-13`, `I-06`
- `test_correlation_integrity.py` (31,515 B) — `REC-02`, `REC-03`, `REC-04`, `REC-05`, `REC-14`
- `test_dom_and_cleanup.py` (25,071 B) — `REC-07`, `REC-09`, `REC-10`, `DevToolsActivePort`
- `test_downloads_and_cdp_reconcile.py` (41,653 B) — `REC-08`, `REC-11`
- `test_gui_async_ux.py` (23,438 B) — `SAF-04`, `SAF-08`
- `test_harness_smoke.py` (2,288 B) — `pytest-recorder.ini` isolation, `pytest-timeout==2.4.0`, `timeout_method=thread`, weakref fakes
- `test_persistence_worker.py` (20,843 B) — `REC-06`, worker atomic writes/budgets/crash handling
- `test_record_cli_contract.py` (19,327 B) — `SAF-05`, `SAF-07`, no `print(` in `browser_manager.py`
- `test_replay_isolation.py` (27,417 B) — `RPL-01`, `RPL-03`, live HTTP+WS+SW isolation
- `test_replay_loader.py` (13,279 B) — `SAF-06`, `RPL-06`, `RPL-07`, `REC-14` v1/v2 validation
- `test_replay_matcher_network.py` (20,884 B) — `RPL-02`, `RPL-04`, `RPL-05`
- `test_resource_bounds.py` (50,238 B) — `REC-06`, `SAF-02`, `SAF-03`, `SAF-04`, live 40-request burst
- `test_resource_classifier.py` (7,139 B) — `SAF-09`, `REC-14` `validate_schema_version`
- `test_storage_contract.py` (16,847 B) — `SAF-01`, `SAF-05`, `REC-14`, `cfg` injection, sanitization

*Baseline health:* Phase 4 verification (`04-VERIFICATION.md:117`) recorded `357 passed, 1 skipped in 47.02s` (exit 0; transient multi-root Tcl/Tk `init.tcl` skip in `test_gui_async_ux.py`, passed `14/14` standalone in `2.18s`), `test_recorder_unit.py` `6 OK in 0.446s`, and read-only `gcode` `tests/` `47 OK in 0.666s` (re-verified this session). After Phase 4 review fixes, 366 items are now collected.

#### Exact `run_all.bat` Defects (`[VERIFIED: run_all.bat:1-21]`)
- Lines 2–15 run 7 scripts (`test_integration.py`, `test_duplicate_concurrent.py`, `test_advanced_features.py`, `test_websocket.py`, `test_dom_snapshots.py`, `test_navigation_history.py`, `test_interactions.py`) with `if %errorlevel% neq 0 exit /b %errorlevel%`.
- Line 16 prints `echo ALL TESTS PASSED!` **before** lines 17–20 run `test_reliability_post_bodies.py`, `test_reliability_tx_id.py`, `test_reliability_page_close.py`, and `test_reliability_websockets.py`.
- Lines 17–20 have **zero** `%errorlevel%` checks, and all 4 reliability scripts have **zero** `assert` statements.

#### Git-Tracked Root `test_*.py` Inventory (20 files)
Verified via `git ls-files "test*.py"` and Python AST/regex audit:

| Script | Asserts | unittest | `websockets` | Hardcoded Ports | Notes / Disposition |
|--------|---------|----------|--------------|-----------------|---------------------|
| `test_recorder_unit.py` | 15 | Yes (6 tests) | No | none | **PASSES** (`6 OK`, emits `ResourceWarning` for unclosed handles). **Not collected** by `pytest-recorder.ini` — migrate/port into `recorder_tests/`. |
| `test_replay_foundation.py` | 77 | Yes (40 tests) | No | `9500` | **PASSES** (`40 OK` in 6.315s; Phase 2 already updated `test_truncated_final_line_tolerated` and `test_candidates_interchangeable_helper`). **Not collected** by `pytest-recorder.ini` — migrate/port into `recorder_tests/` with ephemeral `127.0.0.1:0` port for `TestReplayIntegration`. |
| `test_reliability_page_close.py` | 0 | No | No | `8203` | Broken hardcoded page ID math (`<= 5` then `<= 6`), writes `test_page_close_isolation/` in root. **Retire** (covered by `test_correlation_integrity.py`, `test_dom_and_cleanup.py`, `test_resource_bounds.py`). |
| `test_reliability_post_bodies.py` | 0 | No | No | `8201` | Prints `Cross-wired: 0` unconditionally, sets dead `config.max_post_data_size = 1`, writes `test_post_body_output_final/`. **Retire** (covered by `test_correlation_integrity.py`, `test_resource_bounds.py`). |
| `test_reliability_tx_id.py` | 0 | No | No | `8202` | Sleeps 60s, writes `test_tx_id_output_final/`. **Retire** (covered by `test_storage_contract.py`, `test_resource_bounds.py`). |
| `test_reliability_websockets.py` | 0 | No | Yes | `8204` | **Literal JS SyntaxError** on line 55: `js = "... new WebSocket(ws://127.0.0.1:{PORT}); ..."` (missing `f` prefix and quotes!). Writes `test_ws_lifecycle/`. **Retire**; add a real live ephemeral `127.0.0.1:0` WS recording test using `websockets==15.0.1` in `recorder_tests/`. |
| `test_advanced_features.py` | 8 | No | No | `8082` | Legacy `run_all.bat` script; hardcoded port. Do not include in `pytest`. |
| `test_chardata_child_index.py` | 1 | No | No | `9401` | Legacy tracked script; hardcoded port. |
| `test_chardata_verify.py` | 1 | No | No | none | Legacy tracked script. |
| `test_cross_origin.py` | 0 | No | No | `9201` | Legacy `0`-assert script. |
| `test_dom_interaction.py` | 0 | No | No | `9106` | Legacy `0`-assert script. |
| `test_dom_snapshots.py` | 18 | Yes | No | `8086` | Legacy `run_all.bat` script; superseded by `test_dom_and_cleanup.py`. |
| `test_duplicate_concurrent.py` | 6 | No | No | `8081` | Legacy `run_all.bat` script; superseded by `test_correlation_integrity.py`. |
| `test_failed_requests5.py` | 1 | No | No | `9105, 54321` | Legacy tracked script. |
| `test_frame_chain.py` | 11 | No | No | `9300, 9301, 9302` | Legacy tracked script. |
| `test_integration.py` | 7 | No | No | `8080` | Legacy `run_all.bat` script. |
| `test_interactions.py` | 16 | No | No | `8085` | Legacy `run_all.bat` script. |
| `test_navigation_history.py` | 10 | No | No | `8095, 9999` | Legacy `run_all.bat` script. |
| `test_registry_stress.py` | 0 | No | No | `9200` | Legacy `0`-assert script. |
| `test_websocket.py` | 0 | No | Yes | `8093, 8768` | Legacy `run_all.bat` script (`0` asserts). |

**Untracked root scratch scripts (22 files — DO NOT delete or commit without user ask):** `test_adversarial_correlation.py`, `test_adversarial_frames.py`, `test_completeness_audit.py`, `test_correlation_state_machine.py`, `test_dl.py`, `test_failed_requests.py`, `test_failed_requests2.py`, `test_failed_requests3.py`, `test_failed_requests4.py`, `test_frame_id.py`, `test_frame_mapping.py`, `test_frame_mapping_deep.py`, `test_frame_mapping_no_id.py`, `test_iframe_leak.py`, `test_large_scale_stress.py`, `test_main_chrome_cdp.py`, `test_page_close_isolation2.py`, `test_page_close_isolation_api.py`, `test_page_close_leak.py`, `test_post_body_integrity.py`, `test_timing_failed.py`, `test_transaction_id_uniqueness.py`. `[VERIFIED: git status -s]`

#### Key Gaps Identified for `TST-01`
1. **`test_recorder_unit.py` (6 tests):** Zero name overlap with `recorder_tests/` `[VERIFIED: grep returned 0 matches]`. Port those 6 tests into `recorder_tests/` (and call `storage.close_handles()` in teardown to eliminate `ResourceWarning`).
2. **`test_replay_foundation.py` (40 tests):** Not collected by `pytest-recorder.ini`. Either port into `recorder_tests/test_replay_foundation_pytest.py` (replacing hardcoded port `9500` in `TestReplayIntegration` with `127.0.0.1:0` and using `tmp_path`) or add a clean pytest wrapper module — **migrating `TestReplayIntegration` off port `9500` is mandatory** to satisfy ephemeral-port rule.
3. **`websockets==15.0.1` unused in `recorder_tests/`:** Zero `import websockets` exists in `recorder_tests/` today `[VERIFIED: Select-String returned only active_websockets attribute refs]`. Adding a fast, deterministic live ephemeral `127.0.0.1:0` WebSocket echo lifecycle test in `recorder_tests/` verifies real CDP `Network.webSocket*` recording end-to-end AND exercises `websockets==15.0.1`.
4. **37-Finding Coverage Map (`REC-01..14`, `SAF-01..11`, `RPL-01..07`, `TST-01`, `DOC-01..04`):**
   - `REC-01..05, 12, 14` → `test_capture_lifecycle.py`, `test_correlation_integrity.py`, `test_storage_contract.py`, `test_resource_classifier.py`, `test_record_cli_contract.py`
   - `REC-06` → `test_persistence_worker.py`, `test_resource_bounds.py`
   - `REC-07, 09, 10` → `test_dom_and_cleanup.py`
   - `REC-08, 11` → `test_downloads_and_cdp_reconcile.py`
   - `REC-13` → `test_config_honesty.py`
   - `SAF-01, 05, 07, 09` → `test_storage_contract.py`, `test_record_cli_contract.py`, `test_resource_classifier.py`
   - `SAF-02, 03, 04` → `test_resource_bounds.py`, `test_gui_async_ux.py`
   - `SAF-06` → `test_replay_loader.py`
   - `SAF-08` → `test_gui_async_ux.py`
   - `RPL-01, 03` → `test_replay_isolation.py`
   - `RPL-02, 04, 05` → `test_replay_matcher_network.py`
   - `RPL-06, 07` → `test_replay_loader.py`
   - `TST-01` → `test_harness_smoke.py` + Phase 5 ported `test_recorder_unit` / `test_replay_foundation` / live WS lifecycle tests
   - `SAF-10, SAF-11, DOC-01..04` → Add static/structural checks in `recorder_tests/` (e.g., manifest pin check, CI YAML parse check, `README.md`/`SKILL.md` `--non-strict` & filename check, Cookie-Editor GPL-3.0 file presence check) — or verify cleanly in plan `<verify>` commands.

#### Windows Test-Harness Pitfalls (Verified in Codebase)
1. **Spaces in Windows temp/user paths (`chrome.exe` popup):** `test_downloads_and_cdp_reconcile.py:590-602` explicitly uses `p.chromium.launch_persistent_context(...)` instead of launching raw `chrome.exe --user-data-dir=<path with spaces>` to avoid native GUI error popups.
2. **Burst HTTP server backlog:** `test_resource_bounds.py:871` sets `request_queue_size = 64` on `_BurstServer` so Windows loopback doesn't drop/reset concurrent connections (Python's `TCPServer` default is `5`).
3. **Timeout method:** `pytest-recorder.ini:8` sets `timeout_method = thread` (`timeout = 60`). Never switch to `signal`.
4. **Transient multi-root Tcl/Tk `init.tcl` skip:** Observed in `04-VERIFICATION.md:117` — creating/destroying many `tk.Tk()` roots in a single pytest process occasionally raises `tk.TclError` and triggers `pytest.skip` in `test_gui_async_ux.py:89-90` (passes 14/14 standalone). Keep an eye on this on Windows CI runners (`windows-latest` Python 3.10/3.12 include Tkinter).

### 2. `SAF-10` — Dependency Manifests & `requirements.lock`

Current state `[VERIFIED: read_file]`:
- `requirements.txt` (LF, 3 lines):
  ```
  playwright>=1.40.0
  # Optional stealth support:
  # playwright-stealth>=1.0.6
  ```
- `requirements-dev.txt` (LF, 4 lines):
  ```
  -r requirements.txt
  pytest>=8.4.2,<10
  pytest-timeout==2.4.0
  websockets==15.0.1
  ```
- `requirements.lock`: **does not exist** (`Test-Path requirements.lock` → `False`).

Target state for `SAF-10`:
- `requirements.txt` (LF): raise floor to `playwright>=1.60.0,<1.66` (retaining commented optional `playwright-stealth>=1.0.6`).
- `requirements.lock` (LF): exact runtime lock:
  ```
  playwright==1.65.2
  greenlet==3.5.6
  ```
- `requirements-dev.txt` (LF): keep `-r requirements.txt`, `pytest>=8.4.2,<10`, `pytest-timeout==2.4.0`, `websockets==15.0.1`. (Optionally note in a comment why `2.4.0` is pinned instead of non-existent `2.5.0`.)
- Python 3.10 compatibility: both `playwright==1.65.2` and `greenlet==3.5.6` declare `Requires-Python: >=3.10` and classify Python `3.10` through `3.14` (`3.15` for greenlet). `[VERIFIED: importlib.metadata]`

### 3. `SAF-11` — GitHub Actions CI (`.github/workflows/ci.yml`)

- `.github/` does **not** exist (`Test-Path .github` → `False`).
- Local validation tooling: `yaml` (PyYAML) **is installed**; `ruamel.yaml` and `actionlint` are **not installed**. Validate `.github/workflows/ci.yml` syntax via `python -c "import yaml, pathlib; yaml.safe_load(pathlib.Path('.github/workflows/ci.yml').read_text(encoding='utf-8'))"` plus schema assertions (keys, matrix, permissions, `timeout-minutes`, no `--with-deps` on Windows).
- GitHub Actions major versions `[CITED: github.com/actions/checkout/releases, github.com/actions/setup-python/releases]`:
  - `actions/checkout@v4` (widely deployed stable) — note web search also surfaced newer major releases (`v7` on `setup-python` / `checkout`). Because we cannot query the GitHub API directly from this shell to confirm exact tag/SHA immutability, **tag the specific version choice as `[ASSUMED]` for user confirmation if full commit-SHA pinning is desired**; `actions/checkout@v4` and `actions/setup-python@v5` vs latest `@v7` should be double-checked before merging if the runner enforces Node 24/SHA pinning.
- Required workflow properties (`SAF-11` & ROADMAP SC 3):
  - `on: [push, pull_request]` (plus optional `workflow_dispatch`)
  - `permissions: contents: read`
  - `jobs.test`:
    - `runs-on: windows-latest`
    - `timeout-minutes: 20`
    - `strategy.fail-fast: false`
    - `strategy.matrix.python-version: ["3.10", "3.12"]`
    - Steps: checkout -> setup-python (`cache: pip`) -> `python -m pip install --upgrade pip` -> `pip install -r requirements.lock -r requirements-dev.txt` -> `playwright install chromium` (**NO `--with-deps` on Windows!**) -> `pytest -c pytest-recorder.ini`
- Windows CI runtime risks:
  - Always use `shell: pwsh` or simple cross-platform commands (no bash `&&`/`||`).
  - Do **not** pass `--with-deps` to `playwright install chromium` on `windows-latest` (`--with-deps` is Linux-only).
  - Runner usernames may contain spaces; all `recorder_tests/` live browser tests already use `launch_persistent_context` and `tmp_path` (`pathlib.Path`).
  - `windows-latest` Python 3.10 and 3.12 ship with Tkinter, so `test_gui_async_ux.py` runs natively (keep `-ra` in `pytest-recorder.ini` so any unexpected skip is visible in CI logs).
  - Optional: consider `if: always()` cleanup or no upload-artifact needed (tests use `tmp_path`).

### 4. `DOC-01`, `DOC-02`, `DOC-04` — `README.md` and `SKILL.md` vs Ground Truth

#### Ground Truth: `replay_cli.py` & `replay/session.py` (`DOC-01`)
Verbatim from `replay_cli.py:49-54, 82`:
- Flag: `"--non-strict"` (NOT `--no-strict`!).
- Help: `"Allow unexpected requests (debug only — weakens isolation guarantee)"`.
- Exit codes (`replay_cli.py:16-19`):
  - `0` — Replay verdict is `PASS` (zero fatals, pending, unsupported, or truncated files).
  - `1` — Replay verdict is `FAIL` or `PARTIAL`.
  - `2` — Command-line argument or capture directory error.
- Also note: `--log-level` (`DEBUG|INFO|WARNING|ERROR`, default `INFO`) is implemented at `replay_cli.py:56-61` and undocumented in both `README.md` and `SKILL.md`.
- Note on `--non-strict` behavior (`replay/session.py:443-454`): In non-strict mode, `fatal_mismatches` still yields `FAIL`, while gaps (`pending_transactions`, `unsupported_features`, `truncated_files`) yield `PARTIAL` (exit `1`, NOT `0`!).

#### Ground Truth: `record_cli.py`
Verbatim from `record_cli.py:43-50`:
- `--url` (required), `--output-dir` (default `"captures"`), `--duration` (float, default `10.0`, finite `>= 0`), `--headed`, `--main-chrome` (missing in both `README.md` and `SKILL.md`!), `--no-cdp`, `--no-dom`, `--no-interactions`.
- Exit codes (`record_cli.py:18-22`): `0` (success, prints capture dir path to stdout), `1` (browser/startup/runtime failure), `2` (bad CLI args), `3` (storage or finalization failure).
- Session directory ID format (`storage.py:72`): `f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S_%f')}_{uuid.uuid4().hex[:8]}"` (e.g., `captures/2026-12-23_14-05-22_123456_a1b2c3d4`).

#### Ground Truth: Disk Artifacts (`storage.py`) (`DOC-02`)
Verbatim paths from `storage.py:73-104, 150-173, 326, 380, 404, 507-513, 904`:

| Artifact | Actual Path / Name (`storage.py`) | Creation | Old/Wrong Name in `README.md` | Old/Wrong Name in `SKILL.md` |
|----------|-----------------------------------|----------|-------------------------------|------------------------------|
| Network manifest | `manifest.jsonl` (`storage.py:92`) | Eager (`init_files`) | `manifest.json` ❌ | `manifest.jsonl` ✓ |
| Network human log | `network_log.txt` (`storage.py:91`) | Eager | `network_log.txt` ✓ | *(omitted)* |
| Session metadata | `session.json` (`storage.py:93`, `schema_version: 2`) | Eager (atomic replace) | `session.json` ✓ | *(omitted)* |
| Response bodies | `resources/` (`000001.<ext>`, `storage.py:74, 404`) | Eager dir | `resources/` ✓ | `bodies/` ❌ |
| Request bodies | `request_bodies/` (`<safe_req_id>_request.bin`, `storage.py:75, 380`) | Eager dir | `request_bodies/` ✓ | *(omitted)* |
| DOM manifest | `dom.jsonl` (`storage.py:96`) | Eager | *(omitted)* | *(omitted)* |
| DOM snapshots | `dom/` (`dom/<page_id>/<frame_id>/<seq>.html`, `storage.py:83, 507-513`) | Eager dir | *(omitted)* | `dom_snapshots/` ❌ |
| Navigation manifest | `navigation.jsonl` (`storage.py:98`) | Eager | *(omitted)* | `navigation.jsonl` ✓ |
| Navigation human log | `navigation_log.txt` (`storage.py:99`) | Eager | *(omitted)* | *(omitted)* |
| Interaction manifest | `interaction.jsonl` (`storage.py:101`) | Eager | *(omitted)* | `interactions.jsonl` ❌ (plural!) |
| Interaction human log | `interaction_log.txt` (`storage.py:102`) | Eager | *(omitted)* | *(omitted)* |
| Mutations manifest | `mutations.jsonl` (`storage.py:103`) | Lazy | *(omitted)* | *(omitted)* |
| WebSocket manifest | `websocket.jsonl` (`storage.py:95`) | Lazy | *(omitted)* | "inside `manifest.jsonl`" ❌ |
| WebSocket human log | `websocket_log.txt` (`storage.py:94`) | Lazy | *(omitted)* | *(omitted)* |
| WebSocket payloads | `websocket/` (`websocket/<safe_ws_id>/<seq>.{txt,bin}`, `storage.py:76, 904`) | Eager dir | *(omitted)* | *(omitted)* |
| Downloads manifest | `downloads.jsonl` (`storage.py:104`) | Lazy | *(omitted)* | *(omitted)* |
| Download files | `downloads/` (`downloads/<safe_id><safe_ext>`, `storage.py:87, 326`) | Eager dir | *(omitted)* | *(omitted)* |

Additional stale statements to fix in `README.md` / `SKILL.md`:
- `SKILL.md:99-100`: Claims `python main.py` "Opens the full Tkinter GUI with live stats, start/stop controls **and a replay launcher**." Verified via `Select-String -Path gui.py -Pattern 'replay|Replay'` → **zero matches**. Remove "and a replay launcher".
- `README.md:40-42`: Contains unstaged WIP `main_chrome` instructions — **PRESERVE verbatim** while updating the rest of `README.md`.
- `README.md` / `SKILL.md` should also mention:
  - `requirements.lock` and `requirements-dev.txt` + `pytest -c pytest-recorder.ini` (instead of `run_all.bat`).
  - Phase 4 facts: open shadow roots captured (`closed` unavailable), downloads supported in `isolated` mode (`unsupported_main_chrome_no_defaults` in `main_chrome` mode), full unredacted capture policy.
  - **`DOC-04`:** Read-only `pyproject.toml:5-19` defines `[project] name = "gcode"` and `[tool.setuptools] packages = ["gemini_code"]` with script `gcode = "gemini_code.cli:main"`. State explicitly in `README.md` (and briefly in `SKILL.md`) that Browser Recorder is **script-run-only** (`python main.py`, `python record_cli.py`, `python replay_cli.py`) and is **not** packaged by `pyproject.toml`.

### 5. `DOC-03` — Vendored `extensions/cookie-editor/` GPL-3.0 Provenance

- Git-tracked files under `extensions/cookie-editor/`: **67 files** (including `manifest.json`, `cookie-editor.js`, `icons/`, `interface/`). Zero `LICENSE`, `NOTICE`, or `PROVENANCE.md` files exist inside `extensions/cookie-editor/` `[VERIFIED: git ls-files extensions/cookie-editor/]`.
- Verbatim from `extensions/cookie-editor/manifest.json:2-5`:
  ```json
  "manifest_version": 3,
  "name": "Cookie-Editor",
  "version": "1.13.0",
  "author": "Moustachauve",
  ```
- Top-level repo `LICENSE:1-21` is **MIT License** (`Copyright (c) 2026 Naveen Jajra`) — it does NOT cover `extensions/cookie-editor/`.
- Upstream source `[CITED: github.com/Moustachauve/cookie-editor]`:
  - Repository: `https://github.com/Moustachauve/cookie-editor`
  - Release tag: `v1.13.0` (released 2024-02-24)
  - License: **GNU General Public License v3.0 (`GPL-3.0-only`)**
  - Short commit hash returned by web search: `0d88685` `[ASSUMED — verify full 40-char SHA against upstream tag v1.13.0 before committing, or record as short hash/unverified note if offline]`
- Required new files inside `extensions/cookie-editor/` (DO NOT edit any vendored `.js`, `.html`, `.css`, `.svg`, `.png`, or `manifest.json`!):
  1. `LICENSE` — full **verbatim** GNU General Public License Version 3 (29 June 2007) text (obtain from official `gnu.org/licenses/gpl-3.0.txt` or `github.com/Moustachauve/cookie-editor/blob/v1.13.0/LICENSE` — never summarize or paraphrase!).
  2. `NOTICE` — clear third-party notice stating Cookie-Editor `1.13.0` by `Moustachauve` is distributed under GPL-3.0-only, separate from the repository's MIT License, noting whether files were modified (check unmodified vs stripped; state honestly as "vendored runtime build files copied from Cookie-Editor 1.13.0; original source available at upstream URL").
  3. `PROVENANCE.md` — structured metadata (component, author, version `1.13.0`, release tag `v1.13.0`, upstream URL, commit hash status, license `GPL-3.0-only`, corresponding-source link, date documented, pointer to `../..` MIT license boundary, and list/summary of vendored path `extensions/cookie-editor/`).
- Also update `README.md` License section (currently vague: "remains subject to its own license terms") to explicitly cite **GPL-3.0-only** and link to `extensions/cookie-editor/LICENSE` and `extensions/cookie-editor/PROVENANCE.md`.

### 6. Line-Ending Inventory (Verified via Python Byte Scan)

| File | CRLF | LF-only | CR-only | Action |
|------|------|---------|---------|--------|
| `requirements.txt` | 0 | 3 | 0 | Preserve **LF** |
| `requirements-dev.txt` | 0 | 4 | 0 | Preserve **LF** |
| `pytest-recorder.ini` | 0 | 12 | 0 | Preserve **LF** |
| `run_all.bat` | 1 | 20 | 0 | Mixed (being retired/replaced) |
| `README.md` | 0 | 96 | 0 | Preserve **LF** |
| `SKILL.md` | 0 | 107 | 0 | Preserve **LF** |
| `LICENSE` | 0 | 21 | 0 | Read-only (**LF**) |
| `config.py` | 0 | 157 | 0 | Read-only WIP (**LF**) |
| `record_cli.py` | 236 | 0 | 0 | Read-only (**CRLF**) |
| `replay_cli.py` | 0 | 87 | 0 | Read-only (**LF**) |
| `test_recorder_unit.py` | 0 | 247 | 0 | Preserve **LF** |
| `test_replay_foundation.py` | 0 | 825 | 0 | Preserve **LF** |
| `test_reliability_page_close.py` | 1 | 90 | 0 | Mixed (legacy) |
| `test_reliability_post_bodies.py` | 1 | 126 | 0 | Mixed (legacy) |
| `test_reliability_tx_id.py` | 1 | 86 | 0 | Mixed (legacy) |
| `test_reliability_websockets.py` | 1 | 75 | 0 | Mixed (legacy) |
| `extensions/cookie-editor/manifest.json` | 0 | 46 | 0 | Read-only (**LF**) |

New files (`requirements.lock`, `.github/workflows/ci.yml`, `extensions/cookie-editor/{LICENSE,NOTICE,PROVENANCE.md}`, new `recorder_tests/*.py`) should use **LF**.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| YAML workflow syntax check | Regex/string matching | `yaml.safe_load()` (PyYAML is installed) | Catches indentation, quoting, and duplicate key bugs accurately |
| GPL-3.0 license text | Summarized/paraphrased GPL text | Verbatim official GPL-3.0 text (`gnu.org/licenses/gpl-3.0.txt`) | Summarizing invalidates copyleft compliance (`DOC-03`) |
| Custom test runner batch file | `run_all.bat` | `pytest -c pytest-recorder.ini` | Real exit codes, per-test timeouts (`timeout_method = thread`), fixture isolation |
| Ephemeral port allocation | Hardcoded ports `8201..8204`, `9500` | `("127.0.0.1", 0)` + `server.server_address[1]` | Prevents CI port collisions and flaky parallel runs |
| Global pip freeze lockfile | `pip freeze > requirements.lock` | Minimal explicit `requirements.lock` (`playwright==1.65.2`, `greenlet==3.5.6`) | Avoids leaking unrelated global packages (`fastapi`, `gemini-webapi`, etc.) |

## Common Pitfalls

### Pitfall 1: Breaking `test_harness_smoke.py` with `pytest-timeout==2.5.0`
**What goes wrong:** Writing `pytest-timeout==2.5.0` (copied from stale `REQUIREMENTS.md`/`ROADMAP.md`) breaks `pip install -r requirements-dev.txt` because `2.5.0` does not exist on PyPI, and fails `test_harness_smoke.py:39`.
**How to avoid:** Keep `pytest-timeout==2.4.0` in `requirements-dev.txt` and document the discrepancy.

### Pitfall 2: Passing `--with-deps` on `windows-latest`
**What goes wrong:** `playwright install --with-deps chromium` is intended for Linux system libs and fails or behaves unexpectedly on Windows CI runners.
**How to avoid:** Run `playwright install chromium` without `--with-deps` in `.github/workflows/ci.yml`.

### Pitfall 3: Running bare `pytest`
**What goes wrong:** Bare `pytest` ignores `pytest-recorder.ini`, lacks `timeout_method = thread`, and may attempt to collect `tests/` (`gcode`) or root `test_*.py` scratch scripts with hardcoded ports and missing assertions.
**How to avoid:** Always invoke `pytest -c pytest-recorder.ini` locally and in CI. Never add a root `pytest.ini` (`test_harness_smoke.py:19` asserts it does not exist).

### Pitfall 4: Losing pre-existing unstaged WIP in `README.md` or `config.py`
**What goes wrong:** Overwriting `README.md` from `HEAD` or running `git checkout -- README.md` wipes the user's unstaged `main_chrome` launch docs; editing `config.py` risks touching its 93 unstaged WIP lines.
**How to avoid:** Edit `README.md` surgically around lines 40–42; leave `config.py` and `.planning/config.json` completely untouched in Phase 5.

### Pitfall 5: Leaving `websockets==15.0.1` unexercised or keeping port `9500`
**What goes wrong:** Retiring `test_reliability_websockets.py` without migrating a live WS test leaves `websockets==15.0.1` dead; blindly copying `test_replay_foundation.py` keeps hardcoded port `9500`.
**How to avoid:** Bind live WS echo and replay integration tests to `("127.0.0.1", 0)` and `tmp_path`.

### Pitfall 6: Summarizing GPL-3.0 or modifying vendored Cookie-Editor files
**What goes wrong:** Writing a shortened GPL summary fails legal/DOC-03 compliance; editing `.js`/`.html` breaks upstream provenance integrity.
**How to avoid:** Add only `LICENSE` (verbatim GPL-3.0), `NOTICE`, and `PROVENANCE.md`; leave all 67 existing files untouched.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `actions/checkout` and `actions/setup-python` major release tags (`v4`/`v5` vs `v7` surfaced by web search) were not queried via GitHub API / `git ls-remote` in this session | SAF-11 | CI workflow might emit a Node deprecation warning or fail to resolve a tag if mistyped; planner should verify tag/SHA via `git ls-remote` or GitHub releases before locking `.github/workflows/ci.yml`. |
| A2 | Cookie-Editor `v1.13.0` upstream commit hash `0d88685` came from web search summary (not directly fetched from GitHub API) | DOC-03 | Minor provenance inaccuracy if search snippet truncated/mismatched commit; verify against `https://github.com/Moustachauve/cookie-editor/releases/tag/v1.13.0` when writing `PROVENANCE.md`, or explicitly state if full 40-char SHA could not be fetched. |
| A3 | Official GPL-3.0 text (`gnu.org/licenses/gpl-3.0.txt`) is not present locally and must be fetched verbatim at execution time (with zero paraphrasing) | DOC-03 | If execution environment has no outbound network, executor must flag a checkpoint rather than writing GPL-3.0 from memory. |

## Open Questions (RESOLVED)

1. **Retire `run_all.bat` — delete or replace with deprecation stub?** — **RESOLVED (05-01):** Retire via `git rm run_all.bat` alongside the 4 broken `test_reliability_*.py` scripts; `README.md`/`SKILL.md` point users to `pytest -c pytest-recorder.ini`.
   - What we know: `run_all.bat` is git-tracked and deceptive (`ALL TESTS PASSED!` printed before 4 unchecked, 0-assert scripts).
   - Decision implemented in `05-01-PLAN.md`: `git rm run_all.bat` removes the deceptive script cleanly from both working tree and git index (reversible from git history).

2. **Git-tracked legacy `test_reliability_*.py` (4 files) — delete or leave with notice?** — **RESOLVED (05-01):** Retire all 4 broken zero-assert tracked files via `git rm`; leave the 22 untracked scratch scripts and 14 other tracked legacy scripts untouched.
   - What we know: All 4 have 0 assertions, hardcoded ports (`8201–8204`), and `test_reliability_websockets.py:55` has a JS SyntaxError. Their scenarios are covered by `recorder_tests/` (once the live ephemeral WS test is added).
   - Decision implemented in `05-01-PLAN.md`: `git rm test_reliability_page_close.py test_reliability_post_bodies.py test_reliability_tx_id.py test_reliability_websockets.py` after `recorder_tests/test_websocket_lifecycle_live.py` passes; hard boundary protects all 22 untracked scratch scripts and 14 other tracked legacy scripts.

3. **Full `test_replay_foundation.py` / `test_recorder_unit.py` disposition:** — **RESOLVED (05-01):** Keep root `test_recorder_unit.py` and `test_replay_foundation.py` intact for backwards compatibility AND port all 46 tests into `recorder_tests/` (`test_recorder_unit_ported.py`, `test_replay_foundation_ported.py`) using `tmp_path`, local `AppConfig(...)` via `cfg=`, `127.0.0.1:0`, and `storage.close_handles()`.
   - Decision implemented in `05-01-PLAN.md`: All 6 unit tests and all 40 replay foundation tests run automatically inside CI via `pytest -c pytest-recorder.ini` with zero `ResourceWarning`s and zero global `config` mutation.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All tasks | ✓ | `3.12.10` | — |
| `playwright` | `SAF-10`, tests | ✓ | `1.65.2` | — |
| `greenlet` | `SAF-10` | ✓ | `3.5.6` | — |
| `pytest` | `TST-01` | ✓ | `9.2.0` | — |
| `pytest-timeout` | `TST-01` | ✓ | `2.4.0` | — |
| `websockets` | `TST-01` | ✓ | `15.0.1` | — |
| PyYAML (`yaml`) | `SAF-11` validation | ✓ | installed | — |
| `actionlint` | `SAF-11` lint | ✗ | — | Validate with `yaml.safe_load()` + structural assertions |
| `git` | status / diff / rm | ✓ | available | — |
| Tkinter | `test_gui_async_ux.py` | ✓ | stdlib | Skips cleanly on headless `TclError` |

**Missing dependencies with no fallback:** None.

## Validation Architecture

`workflow.nyquist_validation` is `true` in `.planning/config.json:27`.

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest 9.2.0` + `pytest-timeout 2.4.0` (`timeout_method = thread`, `timeout = 60`) |
| Config file | `pytest-recorder.ini` (never root `pytest.ini`) |
| Quick run command | `pytest -c pytest-recorder.ini -m unit -q` |
| Full suite command | `pytest -c pytest-recorder.ini` |
| Read-only `gcode` regression | `python -m unittest discover -s tests -q` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| TST-01 | Isolated collection (zero `gcode` `tests/`), `pytest-timeout==2.4.0`, `thread` method, weakref fakes | unit | `pytest -c pytest-recorder.ini recorder_tests/test_harness_smoke.py -q` | ✅ |
| TST-01 | Migrated `test_recorder_unit.py` (6 tests, zero `ResourceWarning`) | unit | `pytest -c pytest-recorder.ini recorder_tests/test_recorder_unit_ported.py -q` | ❌ Wave 0 |
| TST-01 | Migrated `test_replay_foundation.py` (40 tests, ephemeral `127.0.0.1:0` port) | unit + integration | `pytest -c pytest-recorder.ini recorder_tests/test_replay_foundation_ported.py -q` | ❌ Wave 0 |
| TST-01 | Live ephemeral `127.0.0.1:0` WS echo lifecycle recording (`websockets==15.0.1`) | integration | `pytest -c pytest-recorder.ini recorder_tests/test_websocket_lifecycle_live.py -q` | ❌ Wave 0 |
| TST-01 | `run_all.bat` retired; full suite passes | smoke + full | `pytest -c pytest-recorder.ini` | ✅ (retire check new) |
| SAF-10 | `requirements.txt` (`>=1.60.0,<1.66`), `requirements.lock` (`playwright==1.65.2`, `greenlet==3.5.6`), `requirements-dev.txt` (`pytest-timeout==2.4.0`, `websockets==15.0.1`) | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 |
| SAF-11 | `.github/workflows/ci.yml` valid YAML, `windows-latest`, Python `["3.10", "3.12"]`, `timeout-minutes: 20`, `permissions: contents: read`, no `--with-deps`, runs `pytest -c pytest-recorder.ini` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 |
| DOC-01 | `README.md` & `SKILL.md` use `--non-strict` (zero `--no-strict`), document exit codes `0/1/2` and `--log-level` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 |
| DOC-02 | `README.md` & `SKILL.md` match `storage.py` filenames (`manifest.jsonl`, `resources/`, `interaction.jsonl`, `dom/`, `downloads/`, `websocket.jsonl`, etc.) | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 |
| DOC-03 | `extensions/cookie-editor/{LICENSE,NOTICE,PROVENANCE.md}` exist, `LICENSE` contains verbatim GPL-3.0 header/terms, `PROVENANCE.md` names `Moustachauve` & `1.13.0` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 |
| DOC-04 | `README.md` & `SKILL.md` state Browser Recorder is script-run-only and separate from `gcode`'s `pyproject.toml` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** `pytest -c pytest-recorder.ini -m unit -q` (plus touched integration test module)
- **Per wave merge:** `pytest -c pytest-recorder.ini`
- **Phase gate:** Full `pytest -c pytest-recorder.ini` green + read-only `python -m unittest discover -s tests -q` (47 OK) + `git diff` boundary check confirming zero edits to `gcode`/WIP-only files.

### Wave 0 Gaps
- [ ] Port `test_recorder_unit.py` into `recorder_tests/` (closing handles in teardown)
- [ ] Port `test_replay_foundation.py` into `recorder_tests/` (ephemeral `127.0.0.1:0`, `tmp_path`)
- [ ] Add live ephemeral `127.0.0.1:0` WebSocket lifecycle integration test exercising `websockets==15.0.1`
- [ ] Add `recorder_tests/test_phase5_repo_gates.py` (or static verification tests) covering `SAF-10`, `SAF-11`, `DOC-01..04`, and `run_all.bat` retirement

## Security Domain

`security_enforcement` is `true` in `.planning/config.json:52` (ASVS Level 1).

### Applicable ASVS Categories
| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V1 Architecture / Threat Modeling | yes | CI least-privilege `permissions: contents: read`; explicit MIT vs GPL-3.0 license boundary |
| V5 Input Validation | yes | Static `yaml.safe_load()` (never `yaml.load()`); no user-controlled interpolation in GitHub Actions `run:` blocks |
| V14 Configuration / Supply Chain | yes | Exact version pins in `requirements.lock` (`playwright==1.65.2`, `greenlet==3.5.6`), `requirements.txt` upper bound `<1.66`, `requirements-dev.txt` pins; no `--with-deps` on Windows; avoid pulling unvetted third-party GitHub Actions |

### Known Threat Patterns for GitHub Actions CI & Dependency Pinning
| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Over-privileged `GITHUB_TOKEN` | Elevation of Privilege | Set top-level `permissions: contents: read` in `.github/workflows/ci.yml` |
| Unbounded dependency drift / compromised release | Tampering | Pin `playwright==1.65.2` + `greenlet==3.5.6` in `requirements.lock`, cap `<1.66` in `requirements.txt` |
| Unverified third-party license contamination | Legal / Compliance | Bundle verbatim GPL-3.0 `LICENSE`, `NOTICE`, and `PROVENANCE.md` inside `extensions/cookie-editor/` |
| False-green CI / test suite masking regressions | Repudiation | Retire `run_all.bat`, enforce `pytest -c pytest-recorder.ini` with `timeout_method = thread` and real assertions |
| Accidental mutation of `user_data/` or `captures/` in CI | Tampering / Info Disclosure | Keep all tests on `tmp_path` and ephemeral `127.0.0.1:0` servers |

## Sources

### Primary (HIGH confidence)
- In-repo files read verbatim this session: `requirements.txt`, `requirements-dev.txt`, `pytest-recorder.ini`, `run_all.bat`, `README.md`, `SKILL.md`, `LICENSE`, `pyproject.toml`, `config.py`, `record_cli.py`, `replay_cli.py`, `storage.py`, `replay/session.py`, `replay/network.py`, `extensions/cookie-editor/manifest.json`, `extensions/cookie-editor/cookie-editor.js`, `test_recorder_unit.py`, `test_replay_foundation.py`, `test_reliability_*.py`, `recorder_tests/conftest.py`, `recorder_tests/test_harness_smoke.py`, `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `.planning/STATE.md`, `.planning/config.json`, `.planning/phases/04-capture-completeness-cleanup-honest-config/04-VERIFICATION.md`
- Empirical CLI outputs: `pytest -c pytest-recorder.ini --collect-only -q` (`366 tests collected in 0.31s`), `python -m pip show ...`, `python -m pip index versions pytest-timeout` (`LATEST: 2.4.0`), `python -m pip index versions playwright` (`INSTALLED: 1.65.2, LATEST: 1.66.1`), `importlib.metadata`, `python -m unittest test_recorder_unit.py -v` (`6 OK`), `python test_replay_foundation.py` (`40 OK`), `python -m unittest discover -s tests -q` (`47 OK`)

### Secondary (MEDIUM confidence)
- `[CITED: github.com/Moustachauve/cookie-editor]` — GPL-3.0-only license, `v1.13.0` release tag
- `[CITED: github.com/actions/checkout/releases]` & `[CITED: github.com/actions/setup-python/releases]` — official GitHub Actions repositories

### Tertiary (LOW confidence — flagged in Assumptions Log)
- Specific commit SHA `0d88685` for Cookie-Editor `v1.13.0` (`A2`)
- Exact latest major version tag choice for `actions/checkout` / `actions/setup-python` (`A1`)

## Metadata

**Confidence breakdown:**
- Standard stack & dependency pins: **HIGH** — verified directly via `pip show`, `pip index versions`, and `importlib.metadata`
- Test consolidation & coverage map: **HIGH** — every tracked file inventoried, `pytest --collect-only` and legacy unittest runners executed live
- Docs & disk artifact alignment: **HIGH** — read `storage.py`, `record_cli.py`, `replay_cli.py`, `README.md`, `SKILL.md`, `pyproject.toml` verbatim
- CI action tag/SHA & Cookie-Editor commit SHA: **MEDIUM** — web-search sourced; verify at execution time

**Research date:** 2026-12-23
**Valid until:** 2027-01-22 (30 days for stable tooling; re-check PyPI/GitHub tags if pinning exact SHAs later)
