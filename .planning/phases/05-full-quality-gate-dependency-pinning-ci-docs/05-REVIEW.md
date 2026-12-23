---
phase: 05-full-quality-gate-dependency-pinning-ci-docs
reviewed: 2026-12-23T12:35:00Z
commit_range: d25df9d..b39f4a1
depth: deep
files_reviewed: 17
files_reviewed_list:
  - recorder_tests/test_recorder_unit_ported.py
  - recorder_tests/test_replay_foundation_ported.py
  - recorder_tests/test_websocket_lifecycle_live.py
  - recorder_tests/test_phase5_repo_gates.py
  - run_all.bat (deleted)
  - test_reliability_page_close.py (deleted)
  - test_reliability_post_bodies.py (deleted)
  - test_reliability_tx_id.py (deleted)
  - test_reliability_websockets.py (deleted)
  - requirements.txt
  - requirements.lock
  - requirements-dev.txt
  - .github/workflows/ci.yml
  - README.md
  - SKILL.md
  - extensions/cookie-editor/LICENSE
  - extensions/cookie-editor/NOTICE
  - extensions/cookie-editor/PROVENANCE.md
findings:
  critical: 0
  high: 2
  medium: 5
  low: 4
  info: 4
  total: 15
status: issues_found
---

# Phase 05: Adversarial Code Review Report

**Reviewed:** 2026-12-23T12:35:00Z
**Commit Range:** `d25df9d..b39f4a1` (excluding `.planning/` prose)
**Depth:** deep (cross-file checks against `record_cli.py`, `replay_cli.py`, `replay/session.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `gui.py`, `config.py`, `models.py`, `pyproject.toml`, `pytest-recorder.ini`, and `recorder_tests/`)
**Status:** `issues_found`

## Summary

Phase 5 delivers clean test consolidation (`recorder_tests/test_recorder_unit_ported.py`, `recorder_tests/test_replay_foundation_ported.py`, `recorder_tests/test_websocket_lifecycle_live.py`), retires genuinely broken legacy scripts (`run_all.bat` printed `ALL TESTS PASSED!` before running unverified scripts; `test_reliability_websockets.py` contained invalid JS with a missing f-string and unquoted URL), pins a minimal runtime lockfile (`requirements.lock`), adds a least-privilege Windows CI workflow (`.github/workflows/ci.yml`), aligns `README.md`/`SKILL.md` with CLI/storage ground truth, and bundles the verbatim canonical FSF GNU GPL-3.0 text (`35,149` bytes, SHA-256 `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986`) plus `NOTICE`/`PROVENANCE.md` for Cookie-Editor `1.13.0` (70 tracked files total: 67 unmodified upstream files + 3 compliance files).

All four new/modified Phase 5 test files are Python 3.10-compatible, and all pinned dependencies declare `Requires-Python` compatible with Python 3.10 (`playwright>=1.60.0,<1.66`/`1.65.2` `>=3.10`, `PyYAML>=6.0.2,<7` `>=3.10`, `websockets==15.0.1` `>=3.9`, `pytest-timeout==2.4.0` `>=3.7`). Note: `~/.gemini/antigravity/gsd-core/references/cicd-review-patterns.md` was unreadable/absent in this environment, so CI/CD checks were performed directly against the workflow YAML and prompt checklist.

Two **HIGH** defects must be fixed before relying on Windows CI:
1. **Missing `.gitattributes`** causes `core.autocrlf=true` on Windows CI (`windows-latest`) and clean Windows clones to check out Phase 5 files with CRLF, failing **6 of 7** tests in `recorder_tests/test_phase5_repo_gates.py`.
2. **Root cause of the `05-02-SUMMARY.md` CPython 3.12 `0x80000003` GC crash** is confirmed: `NetworkRecorder.__init__()` auto-starts a `PersistenceWorker` daemon thread whenever `storage is not None`, and pre-Phase-5 tests in `recorder_tests/` routinely omit `stop_recording()`/`drain_and_stop()`, leaking dozens of live threads concurrently into GC during unit runs.

| Severity | Count |
|----------|-------|
| CRITICAL | 0 |
| HIGH | 2 |
| MEDIUM | 5 |
| LOW | 4 |
| INFO | 4 |

---

## CRITICAL

_None._

---

## HIGH

### HIGH-01: Missing `.gitattributes` breaks 6/7 Phase 5 repo gate tests on `windows-latest` CI and clean Windows clones

**Files:** `.gitattributes` (missing), `recorder_tests/test_phase5_repo_gates.py:26-30`, `.github/workflows/ci.yml:13,21-22`
**Evidence:**
- `Test-Path .gitattributes` returned `False`.
- System Git for Windows config sets `core.autocrlf=true` (`file:C:/Program Files/Git/etc/gitconfig true`), and `git ls-files --eol` shows empty `attr/` for all LF-enforced files (`requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `.github/workflows/ci.yml`, `README.md`, `SKILL.md`, `extensions/cookie-editor/LICENSE`, `NOTICE`, `PROVENANCE.md`, `recorder_tests/test_phase5_repo_gates.py`).
- `git diff -- README.md` already warns: `LF will be replaced by CRLF the next time Git touches it`.
- `_read_lf_text()` in `recorder_tests/test_phase5_repo_gates.py:26-30` enforces `assert b"\r" not in raw` on 9 files across 6 tests (`test_manifests_pinned_and_minimal`, `test_ci_workflow_schema_and_safety`, `test_docs_replay_flags_and_exit_codes`, `test_docs_storage_artifacts_and_gui_honesty`, `test_docs_script_run_only_and_policy`, `test_cookie_editor_gpl3_provenance`).
- On `windows-latest` (where Git ships with `core.autocrlf=true` and `actions/checkout` does not override it), those 6 tests will fail on checkout.

**Fix:** Add a repo-root `.gitattributes` enforcing `eol=lf` for all checked text files (or at minimum the LF-gated manifests, workflow, docs, compliance files, and Python files), e.g.:
```gitattributes
*.py text eol=lf
*.md text eol=lf
*.txt text eol=lf
*.lock text eol=lf
*.yml text eol=lf
*.yaml text eol=lf
*.ini text eol=lf
extensions/cookie-editor/LICENSE text eol=lf
extensions/cookie-editor/NOTICE text eol=lf
```
(Or configure `git config --global core.autocrlf input` before `actions/checkout` as well, though `.gitattributes` is the durable cross-clone fix.)

---

### HIGH-02: Intermittent CPython 3.12 `0x80000003` GC crash root-caused to leaked `PersistenceWorker` threads in pre-Phase-5 tests

**Files:** `network_recorder.py:435-437`, `recorder_tests/test_resource_bounds.py`, `recorder_tests/test_downloads_and_cdp_reconcile.py`, `recorder_tests/test_dom_and_cleanup.py`, `recorder_tests/test_capture_lifecycle.py`, `recorder_tests/test_record_cli_contract.py`, `recorder_tests/test_correlation_integrity.py` (context: `05-02-SUMMARY.md`)
**Evidence:**
- `NetworkRecorder.__init__()` (`network_recorder.py:435-437`) unconditionally creates and starts a daemon `PersistenceWorker` thread whenever `storage is not None` and no custom `persistence_worker` is passed.
- `seal_and_flush()` (`network_recorder.py:833`) is what calls `worker.drain_and_stop(timeout=30.0)`.
- Static scan across `recorder_tests/*.py` shows many pre-Phase-5 tests starting recorders/workers with zero corresponding `stop_recording()` or `drain_and_stop()` calls:
  - `test_resource_bounds.py`: `start_recording()`=20, `stop_recording()`=0, `drain_and_stop()`=0
  - `test_downloads_and_cdp_reconcile.py`: `start_recording()`=17, `stop_recording()`=0, `drain_and_stop()`=0
  - `test_dom_and_cleanup.py`: `start_recording()`=5, `stop_recording()`=0, `drain_and_stop()`=0
  - `test_capture_lifecycle.py`: `start_recording()`=9, `stop_recording()`=3, `drain_and_stop()`=0
  - `test_record_cli_contract.py`: `start_recording()`=2, `stop_recording()`=0, `drain_and_stop()`=0
  - `test_correlation_integrity.py`: `start_recording()`=1, `stop_recording()`=0, `drain_and_stop()`=0
- Phase 5's own 3 new test files (`test_recorder_unit_ported.py`, `test_replay_foundation_ported.py`, `test_websocket_lifecycle_live.py`) **do** shut down their workers properly, so the 35 lingering `persistence_worker.py` threads observed during `05-02` come from these earlier test modules. Under CPython 3.12 on Windows, GC firing alongside dozens of live worker threads calling `dataclasses.asdict()` (`models.py:153` via `persistence_worker.py:450`) triggered `Windows fatal exception: code 0x80000003` — a direct CI flakiness risk on the `windows-latest` Python 3.12 matrix job.

**Fix:** Ensure every test in `recorder_tests/` that instantiates `NetworkRecorder(storage, ...)` drains and stops `persistence_worker` (and calls `storage.close_handles()`) in teardown, ideally via a shared `conftest.py` factory fixture or an autouse thread-leak check asserting no new `PersistenceWorker` threads remain alive after each test.

---

## MEDIUM

### MEDIUM-01: Inverted shutdown order and unguarded `finally` teardown in both Phase 5 live browser tests

**Files:** `recorder_tests/test_websocket_lifecycle_live.py:199-205`, `recorder_tests/test_replay_foundation_ported.py:727-732`
**Evidence:**
```python
finally:
    recorder.stop_recording()
    bm.stop()
    bm.join(timeout=8.0)
    recorder.flush_persistence()
    storage.close_handles()
```
1. `recorder.stop_recording()` calls `seal_and_flush()` and `storage.finalize()` **before** `bm.stop()`/`bm.join()`. While the browser thread is still alive, late CDP/PW callbacks can race against sealing/finalization (compare with `record_cli.py:181-206`, which drains, stops/joins `bm`, and only then seals/finalizes).
2. If `recorder.stop_recording()` raises, `bm.stop()`, `bm.join()`, and `storage.close_handles()` are skipped entirely.
3. The trailing `recorder.flush_persistence()` is redundant after `stop_recording()` already called `worker.drain_and_stop(timeout=30.0)`, and its return value is ignored.

**Fix:** Mirror `record_cli.py`'s teardown sequence with separate `try/finally` guards:
```python
finally:
    recorder.begin_drain()
    try:
        bm.stop()
        bm.join(timeout=8.0)
    finally:
        try:
            recorder.seal_and_flush()
            storage.finalize()
        finally:
            storage.close_handles()
```

---

### MEDIUM-02: `TestReplayIntegration.test_record_and_replay` ignores `result.verdict`

**Files:** `recorder_tests/test_replay_foundation_ported.py:749-755`
**Evidence:**
```python
assert result.fulfilled_count + result.aborted_count >= 1
fatal_details = [str(f) for f in result.fatal_mismatches]
assert len(result.fatal_mismatches) == 0
```
In `replay/session.py:442-453`, `ReplayResult.verdict` with `strict=True` returns `"FAIL"` if *any* of `pending_transactions`, `unsupported_features`, or `truncated_files` are non-empty — even when `fatal_mismatches` is empty. A replay that left transactions unplayed or encountered truncated files would falsely pass this integration test.

**Fix:** Assert `assert result.verdict == "PASS", str(result)` (or explicitly document and justify any expected pending transaction if the test navigation does not consume every recorded request).

---

### MEDIUM-03: `test_websocket_lifecycle_live.py` close-wait loop can exit before WS creation and silently swallows `dropped_ws_frames`

**Files:** `recorder_tests/test_websocket_lifecycle_live.py:192-198`
**Evidence:**
```python
close_deadline = time.time() + 5.0
while time.time() < close_deadline:
    with recorder.lock:
        if not recorder.active_websockets and recorder.counters.get("dropped_ws_frames", 0) == 0:
            break
    time.sleep(0.05)
```
1. Checking `not recorder.active_websockets` without first confirming the WebSocket was registered can exit immediately if CDP `Network.webSocketCreated` lags slightly behind the server-side `echoed_text`/`echoed_binary`/`closed_event` events.
2. Including `recorder.counters.get("dropped_ws_frames", 0) == 0` inside the wait predicate causes a real drop (`> 0`) to spin for 5 seconds and then fall through silently instead of asserting `== 0`.

**Fix:** Track whether the target `ws_url` was observed in `recorder.active_websockets` (or `websocket.jsonl`) before accepting emptiness as closed, remove `dropped_ws_frames` from the loop condition, and add an explicit assertion:
```python
assert recorder.counters.get("dropped_ws_frames", 0) == 0
```

---

### MEDIUM-04: CI pip cache key omits `requirements.txt` and workflow lacks `concurrency` cancellation

**Files:** `.github/workflows/ci.yml:28-31` (and missing top-level `concurrency:`)
**Evidence:**
- `requirements-dev.txt:1` pulls in `-r requirements.txt`, but `cache-dependency-path` only lists `requirements.lock` and `requirements-dev.txt`. Modifying `requirements.txt` alone will reuse a stale pip cache.
- There is no `concurrency:` group, so rapid pushes to a branch or PR run duplicate 20-minute `windows-latest` matrix jobs in parallel.

**Fix:** Add `requirements.txt` to `cache-dependency-path` and add a PR/branch concurrency guard:
```yaml
concurrency:
  group: ci-${{ github.workflow }}-${{ github.ref }}
  cancel-in-progress: true
```
and under `setup-python`:
```yaml
cache-dependency-path: |
  requirements.txt
  requirements.lock
  requirements-dev.txt
```

---

### MEDIUM-05: Gaps (false negatives) in `recorder_tests/test_phase5_repo_gates.py`

**Files:** `recorder_tests/test_phase5_repo_gates.py:51-75,78-112,135-150,187-223`
**Evidence:**
1. **CI SHA pinning not enforced** (`lines 78-112`): `test_ci_workflow_schema_and_safety` never verifies that `uses:` entries are pinned to 40-hex commit SHAs (`@[0-9a-f]{40}`), never checks `shell: pwsh`, and never checks `requirements.txt` in `cache-dependency-path`. Replacing a SHA with `@main` or `@v7` passes.
2. **GPL-3.0 `LICENSE` integrity not hash-checked** (`lines 187-223`): `test_cookie_editor_gpl3_provenance` checks only `len >= 30_000` and 3 substrings. GPL-3.0 prohibits altering the license text itself; an accidental edit would pass. It also does not cross-check `extensions/cookie-editor/manifest.json` `"version": "1.13.0"` against `NOTICE`/`PROVENANCE.md`, nor verify `SKILL.md` mentions Cookie-Editor's GPL-3.0 boundary.
3. **Extra manifest deps allowed** (`lines 51-75`): `requirements.lock` checks exact list equality, but `requirements.txt` and `requirements-dev.txt` check only subset membership, allowing unapproved extra packages to slip in silently.
4. **Exit codes not section-scoped** (`lines 135-150`): `for code in ("`0`", "`1`", "`2`", "`3`"): assert code in text` matches anywhere in `README.md`/`SKILL.md` without verifying exit codes belong to the right CLI.

**Fix:** Tighten assertions to check full 40-hex SHA pins in `ci.yml`, assert the exact SHA-256 of `extensions/cookie-editor/LICENSE` (`3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986`), cross-check `manifest.json` version == `1.13.0`, and enforce exact non-comment line sets on `requirements.txt` and `requirements-dev.txt`.

---

## LOW

### LOW-01: `README.md` and `SKILL.md` `ReplayResult` example does not match `ReplayResult.__str__()`

**Files:** `README.md:82`, `SKILL.md:101` vs `replay/session.py:459-475`
**Evidence:** Both docs show a single-line output:
```text
ReplayResult: PASS  Fulfilled: 42  Pending: 0  Fatals: 0
```
Actual `ReplayResult.__str__()` prints 8 lines including `Aborted`, `Unsupported`, `Truncated`, and `Warnings`.

**Fix:** Update the example block in both docs to reflect the real multi-line `ReplayResult.__str__()` format.

---

### LOW-02: Committed `HEAD` `README.md` omits GUI mode selector and `Main Chrome` default (exists only as unstaged WIP)

**Files:** `README.md:48` (committed `HEAD`), working tree `README.md:48-50` (unstaged), `gui.py:191`, `config.py:21-24`
**Evidence:**
- In committed `HEAD`, `README.md:48` reads only `Click "Launch Browser". This opens a visible Chromium window.` — omitting the mode selector and default `"Main Chrome (Your Logins & Cookies)"` (`gui.py:191`).
- The working tree holds an unstaged 3-line WIP hunk accurately documenting both modes (`Main Chrome` default vs `Isolated Chromium`). Because it is unstaged, clean clones will still get the outdated `HEAD` wording.
- Note also the intentional/subtle difference: `gui.py:191` defaults to `"main_chrome"`, while `config.py:21-24` (`_default_browser_mode()`) and `record_cli.py:86` default to `"isolated"`.

**Fix:** Commit the unstaged `README.md` Launch Browser hunk separately (or in the next doc commit), and consider explicitly noting that the GUI defaults to `main_chrome` whereas `record_cli.py` defaults to `isolated`.

---

### LOW-03: Startup loops ignore `ERROR`/`CLOSED` states; `test_record_and_replay` uses fixed `time.sleep(2)`

**Files:** `recorder_tests/test_websocket_lifecycle_live.py:181-188`, `recorder_tests/test_replay_foundation_ported.py:717-725`
**Evidence:** Both tests poll `gui_q` for `state == "READY"` without breaking on `state == "ERROR"` or `"CLOSED"`, turning instant launch failures into 12-second timeouts with generic assertion messages. `test_record_and_replay` also uses `time.sleep(2)` instead of waiting for a deterministic signal (e.g., navigation/document request completion).

**Fix:** Fail immediately via `pytest.fail(f"Browser failed to start: {msg}")` when `state in ("ERROR", "CLOSED")`, and replace `time.sleep(2)` with a bounded poll on `manifest.jsonl` or `active_transactions` completion.

---

### LOW-04: Unpinned `pip install --upgrade pip` and range-pinned dev dependencies in CI

**Files:** `.github/workflows/ci.yml:34-35`, `requirements-dev.txt:2,6`
**Evidence:** `python -m pip install --upgrade pip` runs unpinned on every CI job, and `pytest>=8.4.2,<10` / `PyYAML>=6.0.2,<7` allow floating versions between runs (contrast with `pytest-timeout==2.4.0` and `websockets==15.0.1`).

**Fix:** Drop the unpinned `--upgrade pip` (or pin `pip==...`), and consider pinning exact versions for `pytest` and `PyYAML` in `requirements-dev.txt` if deterministic CI runs are desired.

---

## INFO

### INFO-01: Lazy manifest creation applies to more than `downloads.jsonl`

**Files:** `README.md:104-122`, `SKILL.md:116-127`, `storage.py:151-175`
**Evidence:** Docs note `downloads.jsonl` is created lazily on first download, which is accurate (`storage.py:86`). In `storage.py:151-175`, `mutations.jsonl`, `websocket.jsonl`, and `websocket_log.txt` are likewise not created in `init_files()` and appear only on first write.

### INFO-02: Cookie-Editor GPL-3.0 compliance verified verbatim; external source URL & offline Action SHA verification notes

**Files:** `extensions/cookie-editor/LICENSE`, `extensions/cookie-editor/NOTICE`, `extensions/cookie-editor/PROVENANCE.md`, `.github/workflows/ci.yml:22,25`
**Evidence:**
- `extensions/cookie-editor/LICENSE`: 35,149 bytes, 674 lines, 0 CR bytes, SHA-256 `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986` (exact canonical FSF GNU GPL-3.0).
- `extensions/cookie-editor/` has 70 tracked files (67 unmodified upstream files + 3 new compliance files). `manifest.json` matches version `1.13.0` and author `Moustachauve`.
- Corresponding source relies on an external GitHub tag URL (`https://github.com/Moustachauve/cookie-editor/tree/v1.13.0`, commit `0d88685ac6fac0768205772023191136cf295caf`). For long-term external redistribution under GPL-3.0 §6(d), verify the upstream tag remains available or archive a corresponding source copy.
- GitHub Action SHAs (`actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1` and `actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 # v7.1.0`) were **not** re-verified over the network in this offline review (`05-02-SUMMARY.md` records prior live `git ls-remote` verification).

### INFO-03: `ws_server` startup leak if `_start_http_server()` raises

**Files:** `recorder_tests/test_websocket_lifecycle_live.py:139-141`
**Evidence:** `_start_ws_echo_server()` starts a daemon thread before `_start_http_server()`, outside the `try/finally` that calls `ws_server.shutdown()`. Minor because the thread is a daemon thread.

### INFO-04: Retirement audit & Python 3.10 compatibility confirmed

- All 5 retired scripts (`run_all.bat`, `test_reliability_page_close.py`, `test_reliability_post_bodies.py`, `test_reliability_tx_id.py`, `test_reliability_websockets.py`) were confirmed broken/zero-assert (e.g., `run_all.bat` echoed `ALL TESTS PASSED!` before running the 4 reliability scripts; `test_reliability_websockets.py:53` had a missing f-string and unquoted `ws://` URL).
- All 4 new/modified Phase 5 test files contain no Python 3.11+/3.12+-only syntax or stdlib APIs.

---

## REVIEW COMPLETE

- **CRITICAL:** 0
- **HIGH:** 2
- **MEDIUM:** 5
- **LOW:** 4
- **INFO:** 4
- **Total:** 15
