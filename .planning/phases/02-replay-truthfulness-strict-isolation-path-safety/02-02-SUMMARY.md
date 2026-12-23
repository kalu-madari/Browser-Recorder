---
phase: 02-replay-truthfulness-strict-isolation-path-safety
plan: 02
subsystem: replay-matcher-network
tags: [replay, matcher, network-interceptor, two-phase-commit, failure-groups, coordinator]
requires:
  - phase: 02-replay-truthfulness-strict-isolation-path-safety
    plan: 01
    provides: "Hardened RecordingLoader with resolve_path() containment and post_data_sha256 verification"
provides:
  - "Compact RequestMatcher with separate _pool/_failure_pool, binary post_data_sha256 matching, header-aware _candidates_interchangeable(), failure_group_id deduplication, and peek/peek_failure/commit API (RPL-04, RPL-05)"
  - "Two-phase NetworkInterceptor (peek -> dispatch -> commit) with strict HTTP status 100..599 validation, 204/304 no-body enforcement, fatal dispatch error propagation, and post-dispatch SequenceCoordinator.notify() (RPL-02, RPL-05)"
  - "Unit test coverage in recorder_tests/test_replay_matcher_network.py and extended test_candidates_interchangeable_helper"
affects:
  - 02-03 (Wave 3 ReplaySession wires loader into RequestMatcher(loader=...) and coordinator into NetworkInterceptor(..., coordinator=self.coordinator) alongside strict browser isolation and PASS/PARTIAL verdicts)
tech-stack:
  added: []
  patterns:
    - "Two-phase route handling: peek/peek_failure -> route.fulfill/abort -> commit + SequenceCoordinator.notify"
    - "Header normalization stripping hop-by-hop and volatile Date headers while preserving all semantic headers"
    - "Compact matcher entries retaining only _COMPACT_FIELDS"
key-files:
  created:
    - recorder_tests/test_replay_matcher_network.py
  modified:
    - replay/matcher.py
    - replay/network.py
    - test_replay_foundation.py
decisions:
  - "Fail closed with RequestMismatch when post_data_file is present without post_data_sha256 and loader is None"
  - "Compare failure_group_id only when non-empty so ungrouped failures (None/'') never collapse distinct retries"
  - "Validate HTTP status as non-bool int in 100..599 with zero 200 coercion; omit body kwarg on 204/304 and reject non-empty 204/304 bodies as ResponseMismatch"
  - "Keep match(), match_failure(), and coordinator=None backwards-compatible for existing tests and Wave 3 wiring"
metrics:
  completed: "2026-12-23"
  tasks: 3
  files: 4
actuals:
  tokens: 14008
  tasks: 3
  commits: 3
  plan_head_before: "624407fb064beb8f90af063dedc32eed3a7b6b66"
  plan_head_after: "f4ae5c394ef6b9ff7808929aa36db097f0a62e60"
status: complete
---

# Phase 2 Plan 2: Hardened RequestMatcher & Two-Phase NetworkInterceptor Summary

Hardened `replay/matcher.py` with compact pools, exact binary request-body SHA-256 verification (with `post_data_file` fallback and fail-closed behavior), header-aware interchangeability, `failure_group_id` deduplication, and `peek`/`peek_failure`/`commit` (`RPL-04`, `RPL-05`). Updated `replay/network.py` to execute strict two-phase `peek -> dispatch -> commit`, reject invalid HTTP statuses without `200` coercion, enforce no-body semantics for `204`/`304`, surface `route.fulfill()`/`route.abort()` exceptions as `ReplayFatal`, and call `SequenceCoordinator.notify(seq)` strictly after confirmed dispatch (`RPL-02`, `RPL-05`).

## Task Commits

| Task | Description | Commit | Files |
| ---- | ----------- | ------ | ----- |
| 1 | Harden `RequestMatcher` with binary SHA, header checks, failure groups, compaction, and `peek`/`commit` | `d80d680` | `replay/matcher.py` |
| 2 | Update `NetworkInterceptor` for two-phase dispatch, strict status/`204`/`304` handling, fatal dispatch errors, and coordinator notify | `cda44a1` | `replay/network.py` |
| 3 | Extend `test_candidates_interchangeable_helper` and add `recorder_tests/test_replay_matcher_network.py` | `f4ae5c3` | `test_replay_foundation.py`, `recorder_tests/test_replay_matcher_network.py` |

## What Was Built

1. **`replay/matcher.py`** (`d80d680`):
   - Added `_IGNORED_COMPARE_HEADERS` (`transfer-encoding`, `connection`, `keep-alive`, `upgrade`, `content-encoding`, `content-length`, `date`) and `_normalise_headers()` preserving all semantic headers as lowercase string pairs.
   - Added `_COMPACT_FIELDS` and `_compact_txn()` stripping heavy unneeded fields (`request_headers`, `initiator`, `request_cookies`, etc.) during `load_transactions()`.
   - Split normal and failure transactions into separate `self._pool` and `self._failure_pool` dicts keyed by `(normalised_url, METHOD, page_id)` sorted by `sequence`; updated `pending_count()` and `all_pending()` to cover both pools.
   - Added optional `loader=None` parameter to `RequestMatcher.__init__`.
   - Upgraded `_recorded_body_sha256(txn, loader=None)` to prefer `post_data_sha256` (case-folded), fall back to `loader.load_request_body(txn)` for binary `post_data_file` (failing closed with `RequestMismatch` when `loader is None`), and fall back to inline `post_data` for v1 compatibility.
   - Enforced exact `incoming_sha == recorded_sha` matching (rejecting present-vs-absent body mismatches) and rejected `AMBIGUOUS_COLLISION` selections with `RequestMismatch`.
   - Updated `_candidates_interchangeable()` to compare `status`, `(resource or {}).get("sha256")`, `error`, and `_normalise_headers(response_headers)`.
   - Implemented `peek()`, `peek_failure()`, and `commit()` (identity-first removal with fallback equality, plus sibling deduplication for non-empty `failure_group_id` while preserving distinct retries); kept `match()` and `match_failure()` as thin wrappers.

2. **`replay/network.py`** (`cda44a1`):
   - Added optional `coordinator: Optional[SequenceCoordinator] = None` parameter to `NetworkInterceptor.__init__` and `_notify_coordinator(seq)` catching `ReplaySequenceMismatch` via `self.on_mismatch`.
   - Added `_validate_status()` enforcing non-bool `int` in `100..599` (removed `txn.get("status") or 200` coercion).
   - Updated `handle_route()`, `_try_match_failure()`, `_fulfill_route()`, and `_abort_route()` to execute strict two-phase `peek -> dispatch -> commit`.
   - Omitted `"body"` kwarg for `204`/`304` responses and emitted `ResponseMismatch` without committing or notifying if a non-empty body was recorded for `204`/`304` or if status validation fails.
   - Converted `route.fulfill()` and `route.abort()` exceptions into `ReplayFatal` via `self.on_mismatch`, leaving the transaction uncommitted, counters unchanged, and coordinator un-notified.
   - Committed matched transactions, incremented `_fulfilled`/`_aborted`, and notified `SequenceCoordinator` strictly after confirmed route dispatch.

3. **Tests** (`f4ae5c3`):
   - Extended `test_replay_foundation.py::TestRequestMatcher::test_candidates_interchangeable_helper` to assert volatile/hop-by-hop/casing differences stay interchangeable while differing `cache-control`, `set-cookie`, and `x-custom` headers return `False`.
   - Created `recorder_tests/test_replay_matcher_network.py` (25 unit tests covering `RPL-02`, `RPL-04`, `RPL-05`, `failure_group_id` deduplication, ungrouped failures, compaction, `AMBIGUOUS_COLLISION`, invalid statuses, `204`/`304`, dispatch errors, and duplicate coordinator notifications).

## Verification Results

- `python -c "from replay.matcher import ..."` → `MATCHER_CONTRACT_OK`
- `python -c "import inspect; from replay.network import NetworkInterceptor; ..."` → `NETWORK_CONTRACT_OK`
- `pytest -c pytest-recorder.ini -m unit -x` → **224 passed in 5.47s** (0 failures, including 25 new tests in `recorder_tests/test_replay_matcher_network.py`).
- `python -m unittest test_replay_foundation.TestRequestMatcher test_replay_foundation.TestRequestMatcherAdversarial test_replay_foundation.TestSequenceCoordinator test_replay_foundation.TestNetworkInterceptor -v` → **Ran 21 tests in 0.066s — OK**.
- Line endings verified pure LF on all 4 touched files (`replay/matcher.py`, `replay/network.py`, `test_replay_foundation.py`, `recorder_tests/test_replay_matcher_network.py`).
- Stub scan across created/modified files returned zero stubs.
- Verified no `gcode` files, `captures/`, `user_data/`, `network_recorder_old.py`, or unrelated WIP files were modified or staged.

## Deviations from Plan

None - plan executed exactly as written.

## Known Stubs

None.

## Self-Check: PASSED

- All 4 created/modified files exist on disk with pure LF endings.
- All 3 task commits (`d80d680`, `cda44a1`, `f4ae5c3`) are ancestors of `HEAD` (`f4ae5c394ef6b9ff7808929aa36db097f0a62e60`).
- All `<verify>` commands exited 0 with zero failures.
