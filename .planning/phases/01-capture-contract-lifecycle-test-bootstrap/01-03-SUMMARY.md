---
phase: 01-capture-contract-lifecycle-test-bootstrap
plan: 03
subsystem: recorder-core
tags: [capture-state, weakref, correlation, body-status, failure-group, sha256, pytest]

requires:
  - phase: 01-02
    provides: Schema v2 enums/constants (CaptureState, BodyStatus, SCHEMA_VERSION), StorageWriteResult/SessionFinalizeResult contracts, and idempotent StorageManager.finalize()
provides:
  - Strict CaptureState lifecycle machine (IDLE -> RECORDING -> DRAINING -> SEALED) across all network and WebSocket entry points in network_recorder.py
  - WeakKeyDictionary/WeakSet FrameRegistry (preserving _mapping attribute and surviving Stop/Start) and weakref PW request ID tokens with zero _impl_obj/_guid/str(id( references
  - Single idempotent 5-step finalize_capture_session() teardown helper stopping/joining BrowserManager before seal_and_flush() so main_chrome cookie scoping preserves recorded_hosts
  - Safe (url, method, page_id) timing-fingerprint correlation replacing all 3 blind .pop(0) sites and emitting AMBIGUOUS_COLLISION with collision_candidates
  - Shared off-lock _finalize_response_body() across Path 1, Path 2, and Path 3 with BodyStatus semantics, _should_expect_body(), exact raw-byte post_data_sha256, and symmetric 1:1 failure_group_id pairing
  - Updated test_recorder_unit.py and new pytest suites recorder_tests/test_capture_lifecycle.py and recorder_tests/test_correlation_integrity.py
affects:
  - 01-04
  - 02-replay-truthfulness
  - 04-config-hardening

actuals:
  tokens: 25531
  tasks: 3
  commits: 3
plan_head_before: 1a6c35b1f4f27d383736cb92d014752a509c6ab9
plan_head_after: 528368911015c5e1620dcd4707e58135a135e25b

tech-stack:
  added: []
  patterns:
    - CaptureState gating on every network and WebSocket entry point (no PW ID allocation outside RECORDING)
    - weakref.WeakKeyDictionary + weakref.WeakSet identity tracking with GC-eligible detached frames/requests
    - Safe non-mutating bucket lookup returning (NONE | MATCH | AMBIGUOUS) before removing only the uniquely matched CDP candidate
    - Single off-lock _finalize_response_body() shared by Path 1, Path 2, and Path 3 with explicit BodyStatus enum values
    - Bounded deque(maxlen=256) of mutable _FailureEntry dataclasses for symmetric 1:1 opposite-source failure grouping

key-files:
  created:
    - recorder_tests/test_capture_lifecycle.py
    - recorder_tests/test_correlation_integrity.py
  modified:
    - network_recorder.py
    - test_recorder_unit.py

key-decisions:
  - "Preserved self.recorded_hosts WIP tracking and cleared it only on start_recording(), seal_and_flush(), and prepare_next_session() (never in begin_drain()) so finalize_capture_session() stops/joins BrowserManager while recorded_hosts is still intact"
  - "Used pw_id directly when it already starts with 'pw-' instead of double-prefixing 'pw-pw-000001' while preserving legacy direct-inserted PendingPWRecord keys"
  - "Guarded txn.error = 'Body unavailable' strictly by txn.body_status == BodyStatus.UNAVAILABLE.value so valid empty 200 responses and HEAD/204/304/3xx/1xx responses never record bogus errors"
  - "Marked only ready requirement IDs (REC-02, REC-03, REC-04, REC-05, REC-12, REC-14) per requirements.ready-ids; REC-01 and SAF-07 remain blocked until Plan 01-04 wires browser_manager.py, record_cli.py, and gui.py"

patterns-established:
  - "Lifecycle transitions flow IDLE -> RECORDING -> DRAINING -> SEALED; prepare_next_session(new_storage) resets per-session state back to IDLE while keeping FrameRegistry alive"
  - "All storage writer callers consume StorageWriteResult (res.path if res and res.ok else None) and check res.ok for ResourceRecord creation"
  - "Exact raw request bytes (post_data_buffer preferred, UTF-8 post_data fallback) feed post_data_sha256 across all transaction finalization paths"

requirements-completed:
  - REC-02
  - REC-03
  - REC-04
  - REC-05
  - REC-12
  - REC-14

coverage:
  - id: D1
    description: "CaptureState machine, WeakKeyDictionary/WeakSet FrameRegistry preservation, StorageWriteResult consumption, entry-point gating, and finalize_capture_session() in network_recorder.py (CRLF, WIP recorded_hosts preserved)"
    requirement: REC-12
    verification:
      - kind: unit
        ref: "recorder_tests/test_capture_lifecycle.py"
        status: pass
      - kind: other
        ref: "Select-String _impl_obj|_guid|str(id( returns 0 matches; EOL check CRLF=1601 LF_ONLY=0"
        status: pass
    human_judgment: false
  - id: D2
    description: "Safe (url, method, page_id) correlation replacing all 3 blind .pop(0) sites and emitting AMBIGUOUS_COLLISION + collision_candidates"
    requirement: REC-02
    verification:
      - kind: unit
        ref: "recorder_tests/test_correlation_integrity.py::TestFingerprintCorrelationSafety"
        status: pass
    human_judgment: false
  - id: D3
    description: "Shared off-lock _finalize_response_body() saving bodies on Path 1, Path 2 (CDP_CORRELATED), and Path 3 (PLAYWRIGHT_ONLY)"
    requirement: REC-03
    verification:
      - kind: unit
        ref: "recorder_tests/test_correlation_integrity.py::TestBodyFinalizationAndStatus::test_all_three_paths_save_response_bodies"
        status: pass
    human_judgment: false
  - id: D4
    description: "BodyStatus semantics (_should_expect_body(), EMPTY/NOT_APPLICABLE without error, UNAVAILABLE with 'Body unavailable')"
    requirement: REC-04
    verification:
      - kind: unit
        ref: "recorder_tests/test_correlation_integrity.py::TestBodyFinalizationAndStatus::test_body_status_semantics"
        status: pass
    human_judgment: false
  - id: D5
    description: "Symmetric 1:1 failure_group_id pairing and failure_ambiguity detection across CDP_ONLY_FAILED and PLAYWRIGHT_ONLY_FAILED"
    requirement: REC-05
    verification:
      - kind: unit
        ref: "recorder_tests/test_correlation_integrity.py::TestFailureGroupsAndPostDataSha256"
        status: pass
    human_judgment: false
  - id: D6
    description: "Exact raw-byte post_data_sha256 and schema_version=2 on persisted TransactionState records"
    requirement: REC-14
    verification:
      - kind: unit
        ref: "recorder_tests/test_correlation_integrity.py::TestFailureGroupsAndPostDataSha256::test_post_data_sha256_uses_exact_raw_bytes_and_schema_version_2"
        status: pass
    human_judgment: false

duration: 4min
completed: 2026-12-23
status: complete
---

# Phase 01 Plan 03: Lifecycle State Machine, Safe Correlation & Integrity Summary

**Implemented the `IDLE -> RECORDING -> DRAINING -> SEALED` `CaptureState` machine, `WeakKeyDictionary`/`WeakSet` identity (eliminating all `_impl_obj._guid` and `str(id(` sites), safe `(url, method, page_id)` correlation (eliminating all 3 blind `.pop(0)` sites), shared off-lock `_finalize_response_body()` with `BodyStatus`, exact raw-byte `post_data_sha256`, 1:1 `failure_group_id` linking, and `finalize_capture_session()` in `network_recorder.py` — verified by 132/132 pytest unit tests and 6/6 unittest tests with exact CRLF/LF preservation.**

## Performance

- **Duration:** 4 min
- **Started:** 2026-12-23T05:43:37Z
- **Completed:** 2026-12-23T05:47:30Z
- **Tasks:** 3
- **Files modified:** 4 (2 modified, 2 created)

## Accomplishments
- Added `CaptureState` gating across every network and WebSocket entry point (`IDLE`/`SEALED` drop all events; `DRAINING` rejects new initiations and accepts only already-tracked in-flight completions without allocating new PW IDs), plus `prepare_next_session(new_storage)` preserving live `FrameRegistry` across Stop -> Start while bare `start_recording()` on `SEALED` raises `RuntimeError`.
- Migrated `FrameRegistry` (`_mapping = weakref.WeakKeyDictionary()`, `_page_frames: Dict[str, weakref.WeakSet]`) and `NetworkRecorder._pw_req_ids` to weak references, removing every `_impl_obj`, `_guid`, and `str(id(` site while keeping `self.recorded_hosts` WIP tracking intact and adding `finalize_capture_session()`.
- Updated all `storage.save_request_body`, `storage.save_resource`, and `storage.save_websocket_frame` callers in `network_recorder.py` to consume `StorageWriteResult`.
- Replaced all 3 blind `cdp_timing_fps[fp].pop(0)` sites with non-mutating `_match_cdp_by_fingerprint(fp, url, method, page_id)` emitting `AMBIGUOUS_COLLISION` + `collision_candidates` on >1 match and preserving stashed ambiguity across `handle_response` -> `handle_request_finished`/`handle_request_failed`.
- Added `_should_expect_body()`, shared off-lock `_finalize_response_body()`, exact raw-byte `post_data_sha256`, `schema_version=SCHEMA_VERSION` on persisted transactions, and bounded mutable `_FailureEntry` ring buffer (`deque(maxlen=256)`) with symmetric 1:1 `_assign_failure_group()`.
- Updated `test_recorder_unit.py` (LF) and added `recorder_tests/test_capture_lifecycle.py` (LF) and `recorder_tests/test_correlation_integrity.py` (LF).

## Verification Output

```text
network_recorder.py: CRLF=1601 LF_ONLY=0
test_recorder_unit.py: CRLF=0 LF_ONLY=244
recorder_tests/test_capture_lifecycle.py: CRLF=0 LF_ONLY=302
recorder_tests/test_correlation_integrity.py: CRLF=0 LF_ONLY=300 (299 after removing unused import time)
ALL_EOL_OK

pytest -c pytest-recorder.ini -m unit -x
============================= 132 passed in 2.40s =============================

python -m unittest test_recorder_unit.py -v
Ran 6 tests in 3.703s
OK
```

Post-cleanup re-run after removing unused `import time` in `recorder_tests/test_correlation_integrity.py`:
```text
pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py -x
============================= 12 passed in 1.11s ==============================
```

Static scans on `network_recorder.py`:
- `_impl_obj|_guid|str\(id\(`: 0 matches
- `\.pop\(0\)`: 0 matches
- `recorded_hosts` WIP hunks preserved in `__init__`, `_finalize_txn`, and cleared only on `start_recording()`, `seal_and_flush()`, and `prepare_next_session()`.

## Task Commits

Each task was committed atomically:

1. **Task 1: Add CaptureState machine, WeakKeyDictionary identity, FrameRegistry preservation, and finalize_capture_session()** - `e0dbcc9` (`feat(01-03): add CaptureState machine, WeakKey IDs, and finalize helper`)
2. **Task 2: Replace blind pop(0), unify off-lock _finalize_response_body(), add BodyStatus, post_data_sha256, and 1:1 failure_group_id** - `ed5fdfc` (`feat(01-03): replace blind pop(0), unify body status, and link failures`)
3. **Task 3: Update test_recorder_unit.py and add test_capture_lifecycle.py and test_correlation_integrity.py** - `5283689` (`test(01-03): update unit tests and add lifecycle/correlation suites`)

_Plan metadata commits follow this summary._

## Files Created/Modified
- `network_recorder.py` - `CaptureState` machine, weakref `FrameRegistry` & PW IDs, `finalize_capture_session()`, `_match_cdp_by_fingerprint()`, `_should_expect_body()`, `_finalize_response_body()`, `_FailureEntry` + `_assign_failure_group()`, `post_data_sha256`, `StorageWriteResult` consumption (CRLF preserved)
- `test_recorder_unit.py` - Updated `test_handle_page_close_cleans_pending_pw_and_preserves_other_pages` and `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw` (LF preserved)
- `recorder_tests/test_capture_lifecycle.py` - 5 unit tests for `REC-01`, `REC-12`, and `finalize_capture_session()` ordering (LF)
- `recorder_tests/test_correlation_integrity.py` - 12 unit tests for `REC-02`, `REC-03`, `REC-04`, `REC-05`, and `REC-14` (`post_data_sha256`) (LF)

## Decisions Made
- Preserved `self.recorded_hosts` WIP tracking and deferred clearing to `start_recording()`, `seal_and_flush()`, and `prepare_next_session()` so `finalize_capture_session()` stops/joins `BrowserManager` while `recorded_hosts` is still populated.
- Avoided double `"pw-pw-"` prefixes in Path 3 / orphan flush transaction IDs while keeping legacy string keys working.
- Updated `self.storage.save_resource(...)` call sites in Task 1 alongside `save_request_body` and `save_websocket_frame` so Task 1 stayed compatible with Plan 01-02's `StorageWriteResult` contract prior to Task 2 unification.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Removed shadowing `import datetime` inside `attach_cdp_loading_finished` and `pw-pw-` ID double-prefixing**
- **Found during:** Task 1 (`network_recorder.py`)
- **Issue:** Legacy `attach_cdp_loading_finished` imported `datetime` locally (shadowing module `datetime`), and formatting `f"pw-{pw_id}"` on `"pw-000001"` tokens would have emitted `"pw-pw-000001"`.
- **Fix:** Switched to module-level `datetime.now().isoformat()` and used `pw_id if str(pw_id).startswith("pw-") else f"pw-{pw_id}"`.
- **Files modified:** `network_recorder.py`
- **Verification:** `pytest -c pytest-recorder.ini -m unit -x` (132 passed) and `python -m unittest test_recorder_unit.py -v` (6 passed).
- **Committed in:** `e0dbcc9` (Task 1) and `ed5fdfc` (Task 2)

---

**Total deviations:** 1 auto-fixed (1 Rule 1 bug)
**Impact on plan:** Minor correctness cleanup; no scope creep.

## Issues Encountered
- Initial Task 1 edit dropped the `txn: Optional[TransactionState] = None` header lines in `handle_request_finished`; restored immediately before running Task 1 verification and committing.
- Git emitted benign Windows CRLF autocrlf warnings for the 3 LF test files during staging; verified on-disk byte counts remain strictly LF (`CRLF=0`).

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness
- `network_recorder.py` exposes the complete `CaptureState`, `prepare_next_session()`, `stop_recording(drain_timeout=..., finalize_storage=...)`, and `finalize_capture_session()` contracts ready for Plan 01-04 (`browser_manager.py`, `record_cli.py`, `gui.py`).
- All 5 other uncommitted WIP files (`README.md`, `config.py`, `browser_manager.py`, `gui.py`, `record_cli.py`) and all off-limits `gcode` / `gemini_code/` files remain untouched.

## Self-Check: PASSED
- `network_recorder.py`: FOUND (CRLF=1601, LF_ONLY=0)
- `test_recorder_unit.py`: FOUND (CRLF=0, LF_ONLY=244)
- `recorder_tests/test_capture_lifecycle.py`: FOUND (CRLF=0, LF_ONLY=302)
- `recorder_tests/test_correlation_integrity.py`: FOUND (CRLF=0, LF_ONLY=299)
- Commit `e0dbcc9`: FOUND in HEAD history
- Commit `ed5fdfc`: FOUND in HEAD history
- Commit `5283689`: FOUND in HEAD history

---
*Phase: 01-capture-contract-lifecycle-test-bootstrap*
*Completed: 2026-12-23*
