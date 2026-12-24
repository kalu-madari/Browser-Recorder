---
phase: 05-full-quality-gate-dependency-pinning-ci-docs
reviewed_commit_range: d25df9d..b39f4a1
fix_commit: f70ca3e
updated: 2026-12-23T12:43:00Z
fixed: 7
open: 8
---

# Phase 05: Review Findings Disposition

Tracks resolution of all 15 findings from [`05-REVIEW.md`](05-REVIEW.md).

## Fixed Findings (7 — Commit `f70ca3e`)

| ID | Severity | Resolution | Files Changed |
|----|----------|------------|---------------|
| HIGH-01 | HIGH | Added repo-root `.gitattributes` enforcing `text eol=lf` for `*.py`, `*.md`, `*.txt`, `*.lock`, `*.yml`, `*.yaml`, `*.ini`, `extensions/cookie-editor/LICENSE`, and `extensions/cookie-editor/NOTICE` (`crlf` for `*.bat`, `*.cmd`). Verified via `git check-attr eol`. | `.gitattributes` |
| HIGH-02 | HIGH | Added autouse `_cleanup_persistence_workers` fixture in `recorder_tests/conftest.py` wrapping `PersistenceWorker.start` and draining/stopping any worker left alive after each test (plus closing storage handles). Verified `alive_persistence_threads: []` after `test_resource_bounds.py` + `test_downloads_and_cdp_reconcile.py` (`58 passed in 28.06s`). | `recorder_tests/conftest.py` |
| MEDIUM-01 | MEDIUM | Fixed teardown ordering in both live browser tests to mirror `record_cli.py`: `recorder.begin_drain()` -> `try: bm.stop(); bm.join(timeout=8.0)` -> `finally: try: recorder.seal_and_flush(); storage.finalize() finally: storage.close_handles()`. Removed redundant `flush_persistence()`. | `recorder_tests/test_websocket_lifecycle_live.py`, `recorder_tests/test_replay_foundation_ported.py` |
| MEDIUM-02 | MEDIUM | Tightened `TestReplayIntegration.test_record_and_replay` to assert `result.verdict == "PASS"` instead of only `len(result.fatal_mismatches) == 0`. Passed live in full suite. | `recorder_tests/test_replay_foundation_ported.py` |
| MEDIUM-03 | MEDIUM | Tracked `saw_ws` registration of `ws_url` in `recorder.active_websockets` before accepting absence as closed, removed `dropped_ws_frames` from wait predicate, and explicitly asserted `recorder.counters.get("dropped_ws_frames", 0) == 0`. | `recorder_tests/test_websocket_lifecycle_live.py` |
| MEDIUM-04 | MEDIUM | Added top-level `concurrency` cancellation group (`ci-${{ github.workflow }}-${{ github.ref }}`, `cancel-in-progress: true`) and included `requirements.txt` in `actions/setup-python` `cache-dependency-path`. | `.github/workflows/ci.yml` |
| MEDIUM-05 | MEDIUM | Tightened `test_phase5_repo_gates.py`: exact non-comment line equality for `requirements.txt` and `requirements-dev.txt`; 40-hex commit SHA pinning check, `shell: pwsh` check, `concurrency`, and `cache-dependency-path` checks for `ci.yml`; section-scoped exit-code checks (`0/1/2/3` for record, `0/1/2` excluding `3` for replay, handling optional blank line after `Exit codes:`); exact canonical FSF GPL-3.0 SHA-256 check (`3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986`), `manifest.json` version/author cross-check, and `SKILL.md` Cookie-Editor GPL-3.0 cross-check. | `recorder_tests/test_phase5_repo_gates.py` |

## Open Non-Blocking Findings (8)

| ID | Severity | Summary | Disposition |
|----|----------|---------|-------------|
| LOW-01 | LOW | Single-line `ReplayResult` doc example vs 8-line `__str__()` | Open — cosmetic doc polish |
| LOW-02 | LOW | Committed `HEAD` `README.md` omits GUI mode selector (present in unstaged 3-line WIP hunk) | Open — awaits user decision on committing WIP |
| LOW-03 | LOW | Startup `READY` loops ignore `ERROR`/`CLOSED`; fixed `time.sleep(2)` in `test_record_and_replay` | Open — minor test ergonomics |
| LOW-04 | LOW | Unpinned `pip install --upgrade pip` and range-pinned `pytest`/`PyYAML` in `requirements-dev.txt` | Open — acceptable for dev tooling |
| INFO-01 | INFO | `mutations.jsonl`, `websocket.jsonl`, `websocket_log.txt` are also lazily created | Open — informational |
| INFO-02 | INFO | Verbatim GPL-3.0 verified; external source URL and offline Action SHA note | Open — informational |
| INFO-03 | INFO | `ws_server` daemon thread not shut down if `_start_http_server()` raises | Open — minor/daemon |
| INFO-04 | INFO | Retirement audit & Python 3.10 compatibility confirmed | Closed/informational |

## Verification After Fixes
- `pytest -c pytest-recorder.ini -v`: `419 passed, 1 failed` (`test_docs_replay_flags_and_exit_codes` due to blank line after `Exit codes:` in `SKILL.md`); fixed via `.lstrip().split("\n\n", 1)[0]`.
- `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -v`: **`7 passed in 0.23s`**.
- `pytest` thread-leak check (`test_resource_bounds.py` + `test_downloads_and_cdp_reconcile.py`): **`58 passed in 28.06s`**, **`alive_persistence_threads: []`**.
- `python -m unittest discover -s tests -q`: **`Ran 47 tests in 0.671s — OK`**.
- LF byte scan (`b'\r' not in raw`): all 6 modified/created files strict LF; `git check-attr eol` confirmed `lf` on all Phase 5 LF-gated paths and `crlf` on `gcode.cmd`.
