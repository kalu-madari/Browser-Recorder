---
phase: 19-worker-service-worker-cdp-capture
plan: 01
subsystem: worker-cdp
tags: [cdp, worker, service-worker, shared-worker, non-flat-routing, unit-tests]
requires:
  - "Playwright 1.65.2 CDPSession non-flattened Target.sendMessageToTarget / Target.receivedMessageFromTarget"
  - "Browser mode isolation contract (main_chrome_cdp forbids Runtime.enable)"
provides:
  - "worker_cdp.py: WorkerSession dataclass, bounds constants, helpers, and single-threaded WorkerCDPRouter"
  - "recorder_tests/test_worker_cdp.py: Wave 0 unit test suite covering WRK-01 and WRK-02"
affects:
  - "browser_manager.py (Wave 2 integration in Plan 19-02)"
  - "workers.jsonl output schema (via injected emit_event callback in Plan 19-02)"
key-files:
  created:
    - worker_cdp.py
    - recorder_tests/test_worker_cdp.py
  modified: []
key-decisions:
  - "Enforce filter-only error tolerance on filtered Target.setAutoAttach and Target.setDiscoverTargets via _is_explicit_flatten_rejection so 'Invalid parameters: filter' retries cleanly without filter before degrading to lifecycle_only."
  - "Hard-block Runtime.* commands in main_chrome_cdp mode and Network.getResponseBody unconditionally in _send_child_command, with waitForDebuggerOnStart hardcoded False."
  - "Emit request_extra and response_extra only for request_ids tracked inside bounded session.pending_requests (FIFO cap 256) to prevent unbounded orphan maps while keeping headers/cookies unredacted."
  - "Reject new attaches at max_worker_sessions=64 instead of evicting live workers; use FIFO eviction for max_worker_inflight_per_session=256 and max_pending_rpc=512, purging session RPCs on detach."
metrics:
  completed: "2026-12-25"
  tasks_completed: 2
  tasks_total: 2
actuals:
  tokens: 20676
  tasks: 2
  commits: 2
plan_head_before: 805c96f7c5ed846ec4597a5a98a1509becbac024
plan_head_after: 2ffc034592f19db492f61d4774b65f62509c8224
commits:
  - 6ec6dac
  - 2ffc034
status: complete
---

# Phase 19 Plan 01: WorkerCDPRouter & Wave 0 Unit Tests Summary

Isolated non-flattened `WorkerCDPRouter` (`worker_cdp.py`, Python stdlib only) for dedicated Workers, Service Workers, and Shared Workers, plus a 9-test `@pytest.mark.unit` matrix in `recorder_tests/test_worker_cdp.py` verifying WRK-01 and WRK-02.

## What Was Built

### Task 1: End-to-end tracer (`6ec6dac`)
- Added `worker_cdp.py` (LF endings, stdlib imports only: `json`, `logging`, `dataclasses`, `typing`) with:
  - Module constants (`WORKER_TARGET_TYPES`, `BROWSER_WORKER_TARGET_TYPES`, `_PAGE_AUTO_ATTACH_FILTER`, `_BROWSER_DISCOVER_FILTER`, `DEFAULT_MAX_WORKER_SESSIONS=64`, `DEFAULT_MAX_INFLIGHT_PER_SESSION=256`, `DEFAULT_MAX_PENDING_RPC=512`, `DEFAULT_MAX_CONSOLE_ARGS=20`, `DEFAULT_MAX_CONSOLE_ARG_LEN=4096`, `DEFAULT_MAX_CONSOLE_TEXT_LEN=16384`, `DEFAULT_MAX_CONSOLE_STACK_LEN=16384`, `WORKER_SOURCE="cdp_worker_router"`).
  - Pure helpers (`_truncate_str`, `_format_remote_object`, `_format_stack_trace`, `_is_non_flat_rejection`, `_remove_listener_safe`, `_safe_dict`).
  - `WorkerSession` dataclass and single-threaded `WorkerCDPRouter` routing dedicated Workers via page-level `Target.setAutoAttach(autoAttach=True, waitForDebuggerOnStart=False, flatten=False, filter=...)` and Service/Shared Workers via a dedicated browser CDP session (`Target.setDiscoverTargets` + `Target.getTargets` + `Target.attachToTarget(flatten=False)`).
  - Child domain enablement (`Network.enable`, `Runtime.enable`) over `Target.sendMessageToTarget`, decoding `Target.receivedMessageFromTarget` envelopes into unredacted bounded `lifecycle`, `network` (`request`, `request_extra`, `response`, `response_extra`, `loading_finished`, `loading_failed`), `console`, and `exception` records carrying `worker_id`, `target_type`, `target_id`, `session_id`, and `source="cdp_worker_router"`.
  - Clean pause/resume/teardown: `detach_page`, `detach_all` (sets `_paused=True`, sends `setAutoAttach(False)` and `setDiscoverTargets(False)`), `re_enable`, and idempotent `close`.
- Added Wave 0 tracer test in `recorder_tests/test_worker_cdp.py` with `_FakeCDPSession`, `_FakeBrowser`, and `_FakeContext`. Verified TDD RED (`ModuleNotFoundError: worker_cdp`) before implementing `worker_cdp.py`, then GREEN (`1 passed in 0.14s`).

### Task 2: Hardening & full unit test matrix (`2ffc034`)
- Expanded `recorder_tests/test_worker_cdp.py` to 9 `@pytest.mark.unit` tests covering:
  1. `test_worker_router_tracer_dedicated_and_service_worker_end_to_end`
  2. `test_worker_router_greenlet_race_single_attach` (re-entrant `Target.targetInfoChanged` inside `Target.attachToTarget`)
  3. `test_worker_router_filter_fallback_and_cross_tier_dedup`
  4. `test_worker_router_shared_worker_and_target_destroyed_single_detach` (including `ctx.browser` persistent fallback and missing `new_browser_cdp_session`)
  5. `test_worker_router_pure_cdp_mode_strictly_disabled`
  6. `test_worker_router_lifecycle_only_degradation_vs_closed_session_race`
  7. `test_worker_router_bounds_malformed_json_and_unredacted_values`
  8. `test_worker_router_detach_all_and_re_enable_idempotent`
  9. `test_worker_router_rejects_wait_for_debugger_and_get_response_body`
- TDD caught a bug on `test_worker_router_filter_fallback_and_cross_tier_dedup` where `"Invalid parameters: filter"` on filtered `Target.setAutoAttach` triggered `_is_non_flat_rejection` and prematurely degraded to `lifecycle_only`. Fixed by adding `_is_explicit_flatten_rejection` for filtered `setAutoAttach`/`setDiscoverTargets` first attempts while preserving full `_is_non_flat_rejection` classification on unfiltered retries and child RPC/attach calls.

## Verification

- `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -v` -> **`9 passed in 0.28s`** (zero warnings, zero errors).
- Verified LF line endings (`cr: 0`, `crlf: 0`) on `worker_cdp.py` (1,177 lines, 45,845 bytes) and `recorder_tests/test_worker_cdp.py` (1,019 lines, 36,859 bytes).
- Verified via AST scan that `worker_cdp.py` imports Python stdlib modules only.
- Verified boundaries: `browser_manager.py`, `config.py`, `models.py`, `network_recorder.py`, `pure_cdp_client.py`, `storage.py`, `requirements*.txt/lock`, and `gcode`/`gemini_code/` files remain untouched.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Prevented filter-only CDP errors from prematurely triggering `lifecycle_only` degradation**
- **Found during:** Task 2 (`test_worker_router_filter_fallback_and_cross_tier_dedup` TDD RED run)
- **Issue:** `_is_non_flat_rejection` matched `"invalid parameters"` / `"failed to deserialize"` / `"unsupported"` on the filtered first call to `Target.setAutoAttach` and `Target.setDiscoverTargets`, causing immediate downgrade to `lifecycle_only` instead of retrying without `filter`.
- **Fix:** Added `_is_explicit_flatten_rejection` and used it on the filtered first attempts in `_enable_page_auto_attach` and `_enable_browser_discover`; the unfiltered retry and all `attachToTarget`/`sendMessageToTarget` calls still use `_is_non_flat_rejection`.
- **Files modified:** `worker_cdp.py`
- **Commit:** `2ffc034`

## Known Stubs

None.

## Self-Check: PASSED

- `worker_cdp.py`: FOUND (LF endings, stdlib-only imports)
- `recorder_tests/test_worker_cdp.py`: FOUND (LF endings, 9/9 unit tests passing)
- Commit `6ec6dac`: FOUND (`feat(19-01): add WorkerCDPRouter non-flat routing tracer and unit test`)
- Commit `2ffc034`: FOUND (`test(19-01): harden filter fallback and expand worker_cdp unit matrix`)
- Unrelated `.planning/STATE.md` and `.planning/state.json` edits from `state.begin-phase` left undisturbed.
