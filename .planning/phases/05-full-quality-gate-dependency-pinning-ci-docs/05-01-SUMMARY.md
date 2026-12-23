---
phase: 05-full-quality-gate-dependency-pinning-ci-docs
plan: 01
subsystem: testing
tags: [pytest, websockets, cdp, replay, unit-tests, integration-tests, windows]

requires:
  - phase: 04-gui-async-ux-and-resource-lifecycle
    provides: Isolated pytest-recorder.ini harness, conftest.py weakref fakes, AppConfig cfg= injection, StorageManager.close_handles()
provides:
  - Pytest-isolated port of all 6 unit tests from test_recorder_unit.py with zero ResourceWarnings
  - Pytest-isolated port of all 40 tests from test_replay_foundation.py using ephemeral 127.0.0.1:0 ports and local AppConfig
  - Live ephemeral WebSocket echo CDP integration test actively exercising websockets==15.0.1
  - Retirement of deceptive run_all.bat and 4 broken zero-assert test_reliability_*.py scripts
affects: [05-02, 05-03, ci, quality-gate]

tech-stack:
  added: []
  patterns:
    - "Ephemeral ('127.0.0.1', 0) HTTP and WebSocket servers with try/finally shutdown() + server_close()"
    - "Local AppConfig passed via cfg= into StorageManager, NetworkRecorder, and BrowserManager (zero global config mutation)"
    - "Deterministic drain_and_stop() + flush_persistence() + close_handles() teardown for zero ResourceWarnings"
    - "websockets.sync.server.serve on daemon thread with server-side threading.Event synchronization"

key-files:
  created:
    - recorder_tests/test_recorder_unit_ported.py
    - recorder_tests/test_replay_foundation_ported.py
    - recorder_tests/test_websocket_lifecycle_live.py
  modified: []
  deleted:
    - run_all.bat
    - test_reliability_page_close.py
    - test_reliability_post_bodies.py
    - test_reliability_tx_id.py
    - test_reliability_websockets.py

key-decisions:
  - "Preserved root test_recorder_unit.py and test_replay_foundation.py untouched for backwards compatibility while porting all 46 tests into recorder_tests/."
  - "Used websockets.sync.server.serve on a background daemon thread with threading.Event barriers instead of manual asyncio loops or touching Playwright Page from the test thread."
  - "Polled recorder.active_websockets emptiness (bounded 5s) after server-observed WS close so CDP Network.webSocketClosed is deterministically processed before stop_recording()."
  - "Kept all 22 untracked root scratch test_*.py scripts and all 14 other git-tracked legacy root test_*.py scripts untouched; retired only run_all.bat and the 4 broken test_reliability_*.py scripts."

patterns-established:
  - "All live WebSocket CDP integration tests call recorder.start_recording() before bm.start() to prevent dropping early inline WS handshakes/frames."
  - "Short text WS frames (<1000 bytes) are verified inline in websocket.jsonl with payload_file is None; binary WS frames are verified on disk under websocket/ matching payload_file."

requirements-completed:
  - TST-01

metrics:
  duration: ~6m
  completed: 2026-12-23
status: complete
actuals:
  tokens: 12355
  tasks: 3
  commits: 3
  plan_head_before: d25df9dca0b41b73180cf1b2a47d335e337facbc
  plan_head_after: a69347f00e86b7d594b4fc8519d0cbf1efc13267
---

# Phase 05 Plan 01: Consolidate Legacy Unit/Replay Tests, Live WS Test & Retire Broken Scripts Summary

**Ported all 6 unit tests (`test_recorder_unit.py`) and all 40 replay tests (`test_replay_foundation.py`) into `recorder_tests/` with ephemeral `127.0.0.1:0` ports and leak-free teardown, added a live CDP WebSocket echo test exercising `websockets==15.0.1`, and retired `run_all.bat` plus the 4 broken `test_reliability_*.py` scripts — bringing the full `pytest -c pytest-recorder.ini` suite to 413 passed in 55.71s.**

## Performance

- **Duration:** ~6 min
- **Completed:** 2026-12-23
- **Tasks:** 3 / 3
- **Files created:** 3
- **Files deleted:** 5

## Accomplishments

- **Task 1 (tracer):** Created [test_recorder_unit_ported.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_recorder_unit_ported.py) porting all 6 unit tests from root `test_recorder_unit.py` with `tmp_path`, local `AppConfig`, `conftest.py` weakref-capable fakes, and `drain_and_stop()` + `close_handles()` teardown. Passed `pytest -c pytest-recorder.ini recorder_tests/test_recorder_unit_ported.py -W error::ResourceWarning -v` (6 passed in 1.67s, zero `ResourceWarning`s).
- **Task 2:** Created [test_replay_foundation_ported.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_replay_foundation_ported.py) porting all 40 tests across 8 classes from root `test_replay_foundation.py` (`TestRecordingLoader` 11, `TestRequestMatcher` 10, `TestPageManager` 6, `TestSequenceCoordinator` 4, `TestNetworkInterceptor` 6, `TestReplayIntegration` 1, `TestRequestMatcherAdversarial` 1, `TestRecordingLoaderPerformance` 1). Replaced hardcoded port `9500` with ephemeral `("127.0.0.1", 0)`, replaced `tempfile.mkdtemp()` with `tmp_path`, replaced global `config` mutation with local `AppConfig(cfg=...)`, and ensured `shutdown()` + `server_close()` + `close_handles()` teardown. Passed 40/40 in 6.88s.
- **Task 3:** Created [test_websocket_lifecycle_live.py](file:///C:/Users/Naveen%20Jajra/browser_recorder/recorder_tests/test_websocket_lifecycle_live.py) exercising `websockets==15.0.1` (`websockets.sync.server.serve`) against real Chromium CDP recording (`isolated` mode, ephemeral `127.0.0.1:0` HTTP + WS servers, `recorder.start_recording()` called before `bm.start()`). Verified inline short text frames (`"hello-ws-recorder"` / `"echo:hello-ws-recorder"`, `payload_file is None`), binary frames persisted on disk under `websocket/` with exact bytes `\x01\x02\x03\x04`, and `CLOSED` connection record with non-null `closed_time`. Passed 1/1 in 2.68s. Retired `run_all.bat`, `test_reliability_page_close.py`, `test_reliability_post_bodies.py`, `test_reliability_tx_id.py`, and `test_reliability_websockets.py` via `git rm`. Full suite `pytest -c pytest-recorder.ini` exited 0 with **413 passed in 55.71s** (zero failures, zero skips, zero `tests/` collection).

## Task Commits

1. **Task 1 (tracer):** `7e5bedf` — `test(05-01): port test_recorder_unit.py (6 tests) into recorder_tests/`
2. **Task 2:** `38f4417` — `test(05-01): port test_replay_foundation.py (40 tests) with ephemeral ports`
3. **Task 3:** `a69347f` — `test(05-01): add live WS echo test and retire run_all.bat + 4 reliability scripts`

## Verification Results

- `pytest -c pytest-recorder.ini recorder_tests/test_recorder_unit_ported.py -W error::ResourceWarning -v`: **6 passed in 1.67s**
- `pytest -c pytest-recorder.ini recorder_tests/test_replay_foundation_ported.py -v`: **40 passed in 6.88s**
- `pytest -c pytest-recorder.ini recorder_tests/test_websocket_lifecycle_live.py -v`: **1 passed in 2.68s**
- `pytest -c pytest-recorder.ini`: **413 passed in 55.71s** (zero failures, zero skips, zero `gcode` `tests/` collection)
- Line endings byte scan (`b'\r' not in content`):
  - `recorder_tests/test_recorder_unit_ported.py`: LF OK (8430 bytes)
  - `recorder_tests/test_replay_foundation_ported.py`: LF OK (30714 bytes)
  - `recorder_tests/test_websocket_lifecycle_live.py`: LF OK (10274 bytes)
- Retired files check (`Test-Path` & `git ls-files`): all 5 removed from working tree and git index.
- Boundary check:
  - Root `test_recorder_unit.py` and `test_replay_foundation.py` unmodified.
  - 22 untracked root scratch `test_*.py` scripts untouched.
  - 14 other tracked legacy root `test_*.py` scripts untouched (16 total tracked root `test_*.py`).
  - Pre-existing WIP (`config.py`, `README.md`, `.planning/config.json`) and `gcode` / `gemini_code/` / `tests/` / `pyproject.toml` / `requirements-gcode.txt` untouched.

## Deviations from Plan

None - plan executed exactly as written. (Note: `attach_cdp_websocket_frame` in `browser_manager.py` emits uppercase `"SENT"` / `"RECEIVED"` directions, which the live WS test asserts accurately. In `test_websocket_lifecycle_live.py`, after the server observes client close, a bounded 5s poll on `not recorder.active_websockets` ensures CDP `Network.webSocketClosed` is delivered before `stop_recording()`.)

## Known Stubs

None.

## Self-Check: PASSED

- Created files exist and pass LF check: `recorder_tests/test_recorder_unit_ported.py`, `recorder_tests/test_replay_foundation_ported.py`, `recorder_tests/test_websocket_lifecycle_live.py`
- Retired files deleted via `git rm`: `run_all.bat`, `test_reliability_page_close.py`, `test_reliability_post_bodies.py`, `test_reliability_tx_id.py`, `test_reliability_websockets.py`
- Commits exist on `HEAD`: `7e5bedf`, `38f4417`, `a69347f`
- Full `pytest -c pytest-recorder.ini` exited 0 (`413 passed in 55.71s`)
