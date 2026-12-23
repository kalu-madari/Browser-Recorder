---
phase: 01-capture-contract-lifecycle-test-bootstrap
plan: 02
subsystem: storage
tags: [schema-v2, windows-safety, storage, sanitization, pytest]

requires:
  - phase: 01-01
    provides: Isolated pytest-recorder.ini harness, conftest.py fakes, and baseline CRLF/LF inventory
provides:
  - Schema v2 contract constants, CaptureState and BodyStatus enums, validate_schema_version(), StorageWriteResult, SessionFinalizeResult, and TransactionState v2 fields (models.py)
  - Strict ^\.[a-z0-9]{1,9}$ extension allowlist without trimming and Windows-safe filename component sanitization (resource_classifier.py)
  - Collision-proof exclusive StorageManager with optional cfg injection, atomic binary/session writes, sticky required-write error tracking, schema_version=2 session.json, total_seconds() duration, and idempotent finalize() (storage.py)
  - Unit tests covering SAF-09, REC-14 (validate_schema_version + v2 outputs), SAF-01, SAF-05, and SAF-07 (recorder_tests/test_resource_classifier.py, recorder_tests/test_storage_contract.py)
affects:
  - 01-03
  - 01-04
  - 02-replay-truthfulness
  - 04-config-hardening

actuals:
  tokens: 13719
  tasks: 3
  commits: 3
plan_head_before: a09fcda099d76ad6d065a0eac603e3c23832dc26
plan_head_after: b3e2116ef0ed4189fc33e01e12dc044eef0f64cd

tech-stack:
  added: []
  patterns:
    - Structured StorageWriteResult / SessionFinalizeResult returns replacing bool/None/str returns for storage writers
    - Sticky required-write failure tracking (has_required_write_failure, required_failure_count) separate from non-required *_log.txt mirrors and policy skips
    - Strict allowlist regex (^\.[a-z0-9]{1,9}$) with no .strip() for extensions and pre/post-substitution dot/space stripping for Windows filename components

key-files:
  created:
    - recorder_tests/test_resource_classifier.py
    - recorder_tests/test_storage_contract.py
  modified:
    - models.py
    - resource_classifier.py
    - storage.py

key-decisions:
  - "Stripped leading/trailing spaces and dots both before and after regex substitution in sanitize_filename_component() so inputs like 'foo... ' and 'CON. ' neutralize cleanly instead of turning spaces into underscores"
  - "Kept max_resource_size policy skips out of _record_write_result() so oversized payloads return StorageWriteResult(ok=False, required=False, error='exceeded max_resource_size') without polluting storage_errors or flipping has_required_write_failure"
  - "Returned fresh SessionFinalizeResult copies on both initial and repeat finalize() calls so callers cannot mutate cached idempotent state"

patterns-established:
  - "Every JSONL manifest file stays free of header/metadata lines; TransactionState records carry schema_version: 2 directly"
  - "Windows-safe path components pass through sanitize_filename_component() and extensions through _sanitize_extension() before os.path.join()"
  - "Optional cfg: Optional[AppConfig] = None injection preserves backward compatibility with the global config singleton"

requirements-completed:
  - SAF-01
  - SAF-09

coverage:
  - id: D1
    description: "Schema v2 constants, CaptureState/BodyStatus enums, validate_schema_version(), StorageWriteResult, SessionFinalizeResult, and TransactionState v2 fields in models.py (CRLF)"
    requirement: REC-14
    verification:
      - kind: unit
        ref: "recorder_tests/test_resource_classifier.py::TestValidateSchemaVersion"
        status: pass
      - kind: other
        ref: "python inline contract + JSON + CRLF check on models.py (MODELS_EOL crlf=247 lf_only=0, MODELS_OK)"
        status: pass
    human_judgment: false
  - id: D2
    description: "Allowlisted extension sanitization (no trimming) and Windows reserved-name/ADS/separator filename sanitization in resource_classifier.py (LF)"
    requirement: SAF-09
    verification:
      - kind: unit
        ref: "recorder_tests/test_resource_classifier.py"
        status: pass
    human_judgment: false
  - id: D3
    description: "Exclusive microsecond+UUID session dirs, exist_ok=False, and exclusive 'x' init_files() in storage.py (CRLF)"
    requirement: SAF-01
    verification:
      - kind: unit
        ref: "recorder_tests/test_storage_contract.py::TestSessionExclusivity"
        status: pass
    human_judgment: false
  - id: D4
    description: "Sticky required-write failure tracking, policy-skip isolation, schema_version=2 session.json, total_seconds() >24h duration, and idempotent finalize() in storage.py"
    requirement: SAF-05
    verification:
      - kind: unit
        ref: "recorder_tests/test_storage_contract.py::TestStickyErrorsAndFinalize"
        status: pass
    human_judgment: false

duration: 3min
completed: 2026-12-23
status: complete
---

# Phase 01 Plan 02: Schema v2 Contract, Sanitization & Storage Safety Summary

**Locked the `schema_version=2` contract and result dataclasses in `models.py`, hardened extension allowlisting and Windows reserved-name sanitization in `resource_classifier.py`, and upgraded `StorageManager` with exclusive session/manifest creation, sticky required-write error tracking, `total_seconds()` duration formatting, and idempotent `finalize()` — verified by 112/112 passing unit tests with exact CRLF/LF preservation.**

## Performance

- **Duration:** 3 min
- **Started:** 2026-12-23T05:39:11Z
- **Completed:** 2026-12-23T05:42:16Z
- **Tasks:** 3
- **Files modified:** 5 (3 modified, 2 created)

## Accomplishments
- Added `SCHEMA_VERSION = 2`, `CaptureState` (`IDLE`, `RECORDING`, `DRAINING`, `SEALED`), `BodyStatus` (8 states), `validate_schema_version()` (explicitly rejecting `bool`, non-`int`, `<1`, `>2`), `StorageWriteResult`, `SessionFinalizeResult`, and defaulted v2 fields on `TransactionState` (`schema_version`, `body_status`, `failure_group_id`, `failure_ambiguity`, `post_data_sha256`, `collision_candidates`) in `models.py` (CRLF preserved).
- Hardened `resource_classifier.py` (LF preserved) with strict `_SAFE_EXT_RE = r"^\.[a-z0-9]{1,9}$"` enforced without `.strip()` on both `mimetypes.guess_extension()` (preserving `.jpe` → `.jpg`) and URL suffixes, plus `sanitize_filename_component()` neutralizing Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), ADS colons, separators, trailing dots/spaces, empty/`.`/`..` fallbacks, and length limits.
- Hardened `storage.py` (CRLF preserved) with optional `cfg: Optional[AppConfig] = None`, microsecond+UUID `session_id`, `os.makedirs(..., exist_ok=False)`, exclusive `"x"` `init_files()`, atomic temp+`os.replace` writes for resources/request bodies/DOM HTML/WS frames/`session.json`, sanitized paths, `StorageWriteResult` returns across all writers, sticky `has_required_write_failure`/`required_failure_count` tracking (keeping `*_log.txt` failures non-required and `max_resource_size` skips out of `storage_errors`), `schema_version=2` in `session.json` with zero JSONL header lines, `duration.total_seconds()` (>24h safe), and idempotent `finalize()` returning copies with `already_finalized=True` on repeat calls.
- Added 112 passing unit tests across `recorder_tests/test_resource_classifier.py` (100 tests) and `recorder_tests/test_storage_contract.py` (12 tests).

## Verification Output

```text
pytest -c pytest-recorder.ini recorder_tests/test_resource_classifier.py recorder_tests/test_storage_contract.py -x
============================= 112 passed in 0.65s =============================

models.py: CRLF=247 LF_ONLY=0
storage.py: CRLF=821 LF_ONLY=0
resource_classifier.py: CRLF=0 LF_ONLY=104
recorder_tests/test_resource_classifier.py: CRLF=0 LF_ONLY=178
recorder_tests/test_storage_contract.py: CRLF=0 LF_ONLY=374
ALL_EOL_OK
```

## Task Commits

Each task was committed atomically:

1. **Task 1: Add schema v2 contract, enums, validation helper, and result dataclasses to models.py** - `9072b48` (`feat(01-02): add schema v2 contract and result dataclasses`)
2. **Task 2: Harden resource_classifier.py extension allowlist and Windows filename sanitization + tests** - `2de5c91` (`feat(01-02): harden extension allowlist and filename sanitization`)
3. **Task 3: Harden storage.py with exclusive session dirs, schema_version=2, sticky StorageWriteResult tracking, total_seconds(), and idempotent finalize() + tests** - `b3e2116` (`feat(01-02): harden storage with exclusive dirs and sticky errors`)

_Plan metadata commit is recorded after this summary is written._

## Files Created/Modified
- `models.py` - Schema v2 constants, enums, validation helper, result dataclasses, and defaulted `TransactionState` v2 fields (CRLF)
- `resource_classifier.py` - Strict extension allowlist `_sanitize_extension()` and Windows-safe `sanitize_filename_component()` (LF)
- `storage.py` - Exclusive collision-proof `StorageManager` with sticky errors, atomic writes, `schema_version=2`, `total_seconds()` duration, and idempotent `finalize()` (CRLF)
- `recorder_tests/test_resource_classifier.py` - 100 unit tests for `SAF-09` sanitization and `REC-14` `validate_schema_version()` (LF)
- `recorder_tests/test_storage_contract.py` - 12 unit tests for `REC-14`, `SAF-01`, `SAF-05`, and `SAF-07` (LF)

## Decisions Made
- Stripped leading/trailing spaces and dots before and after regex replacement in `sanitize_filename_component()` so trailing spaces do not turn into underscores and shield trailing dots.
- Left `network_recorder.py` untouched per plan; its callers of `storage.save_resource` / `save_request_body` / `save_websocket_frame` will be updated to consume `StorageWriteResult` in Plan 01-03.
- Marked only `SAF-01` and `SAF-09` in `requirements-completed` (confirmed via `requirements.ready-ids`); `REC-14`, `SAF-05`, and `SAF-07` remain blocked until sibling plans finish.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Strip leading/trailing spaces and dots before regex substitution in `sanitize_filename_component()`**
- **Found during:** Task 2 (TDD GREEN check for `recorder_tests/test_resource_classifier.py`)
- **Issue:** Running `re.sub(r"[^A-Za-z0-9._-]", "_", value)` before `.strip(" .")` converted spaces into `_`, causing `"foo... "` to return `"foo..._"`, `"   ...   "` to return `"___...___"`, and `"CON. "` to return `"_CON._"`.
- **Fix:** Applied `value.strip(" .")` before `re.sub(...)` and kept `.strip(" .")` after `re.sub(...)` so trailing/leading spaces and dots are cleanly stripped in all cases.
- **Files modified:** `resource_classifier.py`
- **Verification:** `pytest -c pytest-recorder.ini recorder_tests/test_resource_classifier.py -x` passed 100/100.
- **Committed in:** `2de5c91` (Task 2 commit)

---

**Total deviations:** 1 auto-fixed (1 Rule 1 bug)
**Impact on plan:** Essential correctness fix for Windows filename sanitization. No scope creep.

## Issues Encountered
- Initial test expectations in `test_resource_classifier.py` assumed `urlparse("http://example.com/file.bad;x")` retained `;x` in `path` (stdlib treats `;x` as URL params) and `urlparse("http://example.com/file.bad\r\n")` retained `\r\n` (Python 3.12 strips `\r\n` per RFC/WHATWG); updated those assertions and added `http://example.com/file.bad%0d%0a` coverage.
- Initial test expectation in `test_storage_contract.py` expected `"NUL:stream"` to become `"_NUL_stream"` rather than `"NUL_stream"` (safe stem after `:`→`_`); kept that assertion and added `"NUL.stream"` → `"_NUL.stream"` and `"COM1.ads"` → `"_COM1.ads"` checks.

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness
- `models.py`, `resource_classifier.py`, and `storage.py` expose the complete v2 contract, sanitization helpers, and `StorageWriteResult` / `SessionFinalizeResult` APIs required by Plan 01-03 (`network_recorder.py`) and Plan 01-04 (`browser_manager.py`, `record_cli.py`, `gui.py`).
- All 6 uncommitted WIP files and all off-limits `gcode` / `gemini_code/` files remain untouched.

## Self-Check: PASSED
- `models.py`: FOUND (CRLF=247, LF_ONLY=0)
- `resource_classifier.py`: FOUND (CRLF=0, LF_ONLY=104)
- `storage.py`: FOUND (CRLF=821, LF_ONLY=0)
- `recorder_tests/test_resource_classifier.py`: FOUND (CRLF=0, LF_ONLY=178)
- `recorder_tests/test_storage_contract.py`: FOUND (CRLF=0, LF_ONLY=374)
- Commit `9072b48`: FOUND in HEAD history
- Commit `2de5c91`: FOUND in HEAD history
- Commit `b3e2116`: FOUND in HEAD history

---
*Phase: 01-capture-contract-lifecycle-test-bootstrap*
*Completed: 2026-12-23*
