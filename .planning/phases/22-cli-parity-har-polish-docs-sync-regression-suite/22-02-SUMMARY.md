---
phase: 22-cli-parity-har-polish-docs-sync-regression-suite
plan: 02
subsystem: har-export
tags: [har-1.2, response-provenance, backward-compatibility, unredacted, atomic-write, tdd, doc-07]
requires:
  - phase: 18
    provides: Authoritative snake_case response_provenance keys emitted by network_recorder._extract_response_provenance()
  - phase: 11
    provides: Standalone read-only HAR 1.2 exporter (har_exporter.py) over replay.loader.RecordingLoader
provides:
  - Backward-compatible additive HAR 1.2 response_provenance mapping in har_exporter._build_entry()
  - Edge-case, unredacted integrity, CLI round-trip, and atomic .tmp cleanup regression tests in recorder_tests/test_har_exporter.py
affects: [22-03-docs-sync, export_har_cli, record_cli, web_ui]
tech-stack:
  added: []
  patterns:
    - Additive HAR 1.2 custom extension fields prefixed with underscore (_protocol, _fromServiceWorker, cache._fromDiskCache, cache._fromPrefetchCache)
    - Strict snake_case provenance reads with bool-excluding non-empty string coercion for HAR 1.2 connection
    - Read-only RecordingLoader (SAF-06) + atomic .tmp + os.replace() writes with cleanup
key-files:
  created: []
  modified:
    - har_exporter.py
    - recorder_tests/test_har_exporter.py
key-decisions:
  - "Kept httpVersion ('HTTP/1.1') and creator.version ('2.0') unchanged as minimal additive diff"
  - "Emitted cache._fromDiskCache and cache._fromPrefetchCache only when strictly True so uncached and legacy v1/v2/v3 entries keep cache: {}, while emitting _fromServiceWorker for any bool"
  - "Did not mark DOC-07 complete in REQUIREMENTS.md because sibling Plan 22-03 also shares DOC-07"
patterns-established:
  - "Optional response_provenance fields omit cleanly when absent, empty, wrong-typed, or bool-masquerading-as-int (connection_id=True/False) so legacy captures remain byte-identical"
requirements:
  - DOC-07
status: complete
metrics:
  duration: "~3 min"
  completed: "2026-12-25"
actuals:
  tokens: 2107
  tasks: 2
  commits: 2
plan_head_before: 9f792f46eb9eac611619bf93ab97f32f25abac3c
plan_head_after: afe14e895d833bfcc386d48d200fab62f73e4162
---

# Phase 22 Plan 02: HAR Provenance Mapping Summary

**Added backward-compatible, strictly additive HAR 1.2 `response_provenance` mapping in `har_exporter._build_entry()` using authoritative `snake_case` CDP provenance keys, verified unredacted preservation, CLI round-trip, atomic `.tmp` cleanup, legacy v1/v2/v3 byte-identity, and deduplication compatibility with strict LF line endings.**

## Performance

- **Duration:** ~3 min (`2026-12-25T16:41:48Z` → `2026-12-25T16:45:13Z`)
- **Completed:** 2026-12-25
- **Tasks:** 2 / 2
- **Files modified:** 2
- **Commits:** 2 (`56ad5f6`, `afe14e8`)
- **Diff size:** 8,426 chars (~2,107 tokens over `git diff --ignore-cr-at-eol 9f792f4..HEAD`)

## Accomplishments

- **Task 1 (`56ad5f6`, tracer) — `har_exporter.py` + `recorder_tests/test_har_exporter.py` (TDD RED → GREEN):**
  - Mapped authoritative `snake_case` `txn["response_provenance"]` keys (from `network_recorder._extract_response_provenance()`) inside `har_exporter._build_entry()` directly below `_tlsSecurityDetails`:
    - `remote_ip` (non-empty `str`) → `entry["serverIPAddress"]`
    - `connection_id` (not `None`, not `bool`, non-empty `str(conn_id)`) → `entry["connection"]`
    - `from_disk_cache is True` → `entry["cache"]["_fromDiskCache"] = True`
    - `from_prefetch_cache is True` → `entry["cache"]["_fromPrefetchCache"] = True` (leaving `entry["cache"] == {}` when absent or both `False`)
    - `protocol` (non-empty `str`) → `entry["_protocol"]`
    - `from_service_worker` (`isinstance(..., bool)`) → `entry["_fromServiceWorker"]`
  - Kept `httpVersion` (`"HTTP/1.1"`), `creator.version` (`"2.0"`), `_sequence`, `_tlsSecurityDetails`, unredacted headers/cookies/`postData`/bodies, `replay.loader.RecordingLoader` (`SAF-06`), and atomic `.tmp` + `os.replace()` writes completely untouched.
  - Added `test_har_exporter_maps_response_provenance_backward_compatibly` verifying all mapped fields on a provenance-bearing v3 transaction, `str` coercion of `connection_id=42`, byte-identical omission with `cache == {}` on a transaction lacking `response_provenance`, and unchanged `_snapshot_tree` SHA-256 digest.
  - Re-ran the tracer feedback gate post-commit before expanding to Task 2 (`1 passed, 5 deselected in 0.51s`).

- **Task 2 (`afe14e8`) — `recorder_tests/test_har_exporter.py`:**
  - Added `test_har_exporter_provenance_edge_cases_and_unredacted` covering:
    - `connection_id=True`, `connection_id=False`, and `connection_id=""` omitted (never `"True"`, `"False"`, or `""`), while `connection_id=0` emits `"0"`.
    - `remote_ip=""` and `protocol=""` omitted; non-dict `response_provenance="bad"` gracefully ignored.
    - `from_disk_cache=False` and `from_prefetch_cache=False` keep `cache == {}`; `from_service_worker=False` emits `False`; `from_disk_cache=True` with `from_prefetch_cache=False` emits `{"_fromDiskCache": True}`.
    - Unredacted `authorization: "Bearer secret-tok"`, `request_cookies[0]["value"] == "raw-session-secret"`, and `set-cookie: "sid=raw-val; HttpOnly"` preserved verbatim (`T-22-04`).
    - `export_har_cli.py` subprocess round-trip exiting `0` with valid JSON containing `serverIPAddress` and `connection`.
    - Simulated `os.replace` `OSError` cleaning up `.tmp` with zero leftover `*.tmp` files, unchanged existing output file, and unchanged source capture tree SHA-256 (`T-22-03`).
  - Confirmed `recorder_tests/test_deduplication.py` stays green alongside `recorder_tests/test_har_exporter.py`.

## Task Commits

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Map `snake_case` `response_provenance` fields in `har_exporter._build_entry()` | `56ad5f6` | `har_exporter.py`, `recorder_tests/test_har_exporter.py` |
| 2 | Cover provenance edge cases, unredacted integrity, CLI round-trip, and `.tmp` cleanup | `afe14e8` | `recorder_tests/test_har_exporter.py` |

## Verification Results

- **TDD RED (Task 1):** `1 failed, 5 deselected in 0.33s` (`KeyError: 'serverIPAddress'`).
- **Task 1 targeted GREEN:** `1 passed, 5 deselected in 0.20s`.
- **Task 1 tracer feedback gate (post-commit):** `1 passed, 5 deselected in 0.51s`.
- **Plan 22-02 verification suite:**
  - `python -m pytest -c pytest-recorder.ini recorder_tests/test_har_exporter.py recorder_tests/test_deduplication.py -q` → **`21 passed in 2.96s`** (7 tests in `test_har_exporter.py`, 14 tests in `test_deduplication.py`).
- **LF byte check:**
  - `har_exporter.py` and `recorder_tests/test_har_exporter.py`: **`CR_CHECK= []`** (0 CR bytes in both files).
- **Scope boundary:** `git diff --name-only 9f792f46eb9eac611619bf93ab97f32f25abac3c..HEAD` lists only `har_exporter.py` and `recorder_tests/test_har_exporter.py`.

*(Note: `DOC-07` is shared with Plan `22-03`, so `REQUIREMENTS.md` was intentionally not marked complete here per ready-ids gating.)*

## Deviations from Plan

None - plan executed exactly as written.

## Known Stubs

None.

## Self-Check: PASSED
- Modified files exist: `har_exporter.py`, `recorder_tests/test_har_exporter.py`
- Commits exist as ancestors of `HEAD`: `56ad5f6`, `afe14e8`
- Strict LF check passed on both modified files (`CR_CHECK= []`)
- Scope boundary clean (`har_exporter.py`, `recorder_tests/test_har_exporter.py` only)
- Full `21 passed in 2.96s` across `test_har_exporter.py` and `test_deduplication.py`
