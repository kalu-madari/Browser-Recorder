---
phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix
plan: 02
subsystem: network-recorder
tags: [cdp, tls, provenance, extrainfo, redirect-hops, manifest]

requires:
  - phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix
    provides: Extended deduplication (18-01) and existing SCHEMA_VERSION=3 persistence pipeline
provides:
  - Preserved tls_security_details across _snapshot_txn() and all 7 CDP-bearing TransactionState sites (NET-01)
  - Additive optional response_provenance with compact CDP timing phases keeping SCHEMA_VERSION=3 (NET-02)
  - Hop-aware (requestId, hop_index) extraInfo correlation preserving unredacted wire headers, Set-Cookie lists, blocked/SameSite metadata, and compact redirect_hops with 4096 FIFO orphan buffers (NET-03)
  - CDPSession subscriptions for Network.requestWillBeSentExtraInfo and Network.responseReceivedExtraInfo in browser_manager.py plus redirect forwarding when initiator is absent
  - Unit test suite recorder_tests/test_network_provenance_extrainfo.py covering NET-01, NET-02, and NET-03
affects: [phase-21-request-inspector, phase-22-har-provenance]

actuals:
  tokens: 20310
  tasks: 3
  commits: 3
plan_head_before: a019aaf7c2afd4a64e7ec6a6455943a56fa51849
plan_head_after: bc53ede3081eab334310125db305a34b9ec05a40

tech-stack:
  added: []
  patterns:
    - "Hop-aware CDP extraInfo sidecar maps keeping pending_cdp keyed by request_id"
    - "Deep-copy snapshot isolation for mutable TLS, provenance, and extraInfo dicts before PersistenceWorker handoff"
    - "Bounded FIFO orphan buffers (_MAX_PENDING_EXTRA_INFO = 4096) with full lifecycle cleanup"

key-files:
  created:
    - recorder_tests/test_network_provenance_extrainfo.py
  modified:
    - models.py
    - network_recorder.py
    - browser_manager.py

key-decisions:
  - "Keep SCHEMA_VERSION = 3 and add 7 optional TransactionState fields so replay/ and v1-v3 fixtures remain backward compatible."
  - "Keep NetworkRecorder.pending_cdp keyed by request_id and track redirect hops via separate cursor/orphan dicts (_cdp_cur_hop, _cdp_extra_req_cursor, _cdp_extra_resp_cursor, _pending_extra_req, _pending_extra_resp, _active_hop_index)."
  - "Preserve all extraInfo headers and cookie metadata verbatim unredacted and strictly separate from base request_headers/response_headers."
  - "Archive compact redirect_hops inside response_provenance when hop_index > 0 while isolating hop 0 headers from hop 1."

patterns-established:
  - "Snapshot isolation: _snapshot_txn() and all 7 CDP-bearing TransactionState construction sites deep-copy tls_security_details, response_provenance, extra_request_metadata, extra_response_metadata, and initiator."
  - "Redirect hygiene: attach_cdp_request() removes stale timing fingerprints via _remove_cdp_fp_locked(prev_rec) on redirect and skips non-extraInfo hops when redirectHasExtraInfo is False."

requirements-completed: [NET-01, NET-02, NET-03]

coverage:
  - id: D1
    description: "Preserve tls_security_details across _snapshot_txn() and all 7 CDP-bearing TransactionState paths (null for HTTP)"
    requirement: NET-01
    verification:
      - kind: unit
        ref: "recorder_tests/test_network_provenance_extrainfo.py::TestTlsAndProvenanceManifestPaths"
        status: pass
    human_judgment: false
  - id: D2
    description: "Persist additive optional response_provenance (including compact CDP timing phases) while keeping SCHEMA_VERSION = 3"
    requirement: NET-02
    verification:
      - kind: unit
        ref: "recorder_tests/test_network_provenance_extrainfo.py::TestSchemaAndSnapshotIsolation"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_network_provenance_extrainfo.py::TestTlsAndProvenanceManifestPaths"
        status: pass
    human_judgment: false
  - id: D3
    description: "Hop-aware extraInfo correlation, unredacted Set-Cookie/Authorization/cookie metadata, redirect_hops archival, 4096 FIFO orphan eviction, lifecycle cleanup, and CDPSession listener wiring"
    requirement: NET-03
    verification:
      - kind: unit
        ref: "recorder_tests/test_network_provenance_extrainfo.py::TestExtraInfoCorrelationAndSecurity"
        status: pass
    human_judgment: false

duration: 6min
completed: 2026-12-25
status: complete
---

# Phase 18 Plan 02: TLS Fix, CDP `response_provenance` & Hop-Aware `extraInfo` Summary

**Fixed dropped `tls_security_details` in `_snapshot_txn()`, persisted additive CDP `response_provenance` with compact timing phases under `SCHEMA_VERSION = 3`, and wired hop-aware unredacted `Network.*ExtraInfo` correlation with 4096 FIFO orphan bounds and redirect isolation.**

## Performance

- **Duration:** 6min
- **Started:** 2026-12-25T12:03:35Z
- **Completed:** 2026-12-25T12:09:34Z
- **Tasks:** 3
- **Files modified:** 4

## Accomplishments
- Preserved `tls_security_details` end-to-end across `_snapshot_txn()`, `seal_and_flush()` orphan path, `_build_cdp_only_txn()`, `attach_cdp_loading_finished()` (`CDP_ONLY_FAILED`), `handle_response()` (`CDP_CORRELATED`), `handle_request_finished()` Path 2, and `handle_request_failed()` Path 2 (fixing misaligned indentation on both Path 2 sites), while emitting `null` for plain HTTP (`NET-01`).
- Added 7 backward-compatible optional fields to `TransactionState` keeping `SCHEMA_VERSION = 3`, plus `_extract_compact_cdp_timing()`, `_extract_response_provenance()`, and `_merge_redirect_hops()` with deep-copy isolation and idempotent repeated `attach_cdp_response()` updates (`NET-02`).
- Implemented hop-aware `(requestId, hop_index)` correlation for `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` without re-keying `NetworkRecorder.pending_cdp`, preserving verbatim unredacted `Cookie`, `Authorization`, newline-joined `Set-Cookie`, `set_cookie_list`, `headersText`, `associatedCookies`, `blockedCookies`, `exemptedCookies`, `resourceIPAddressSpace`, `clientSecurityState`, and partition keys (`NET-03`).
- Handled out-of-order arrivals (before `attach_cdp_request`, between request and correlation, and after correlation into `active_transactions`), `302 -> 200` redirect hop isolation, stale `cdp_timing_fps` cleanup on redirect, `redirectHasExtraInfo=False` cursor skipping, late hop-0 overwrite protection, compact `response_provenance["redirect_hops"]` archival, `4096` FIFO orphan eviction, and cleanup across all 6 lifecycle sites (`seal_and_flush`, `prepare_next_session`, `handle_page_close`, `reconcile_cdp_only`, `attach_cdp_loading_finished` error branch, and `handle_request_finished`/`handle_request_failed` Path 1 & Path 2).
- Subscribed both `Network.*ExtraInfo` events in `browser_manager._attach_cdp_session()` and relaxed `_on_cdp_request()` to forward redirect events lacking `initiator` using `initiator or {}`.

## Task Commits

Each task was committed atomically:

1. **Task 1: End-to-end TLS preservation (NET-01) and additive CDP response_provenance (NET-02) with Wave 0 test file** - `2962647` (feat)
2. **Task 2: Implement hop-aware (requestId, hop_index) extraInfo correlation, bounded orphan buffers & CDP listeners (NET-03)** - `3394de3` (feat)
3. **Task 3: Complete NET-03 test coverage in test_network_provenance_extrainfo.py and run full Phase 18-02 regression suite** - `bc53ede` (test)

## Files Created/Modified
- `models.py` - Added 7 additive optional `TransactionState` fields (`extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `extra_response_headers_text`, `extra_request_metadata`, `extra_response_metadata`, `response_provenance`) keeping `SCHEMA_VERSION = 3`.
- `network_recorder.py` - Added `_MAX_PENDING_EXTRA_INFO = 4096`, timing/provenance/extraInfo helpers, `PendingCDPRecord` additive fields, `_snapshot_txn()` deep-copy fixes, all 7 CDP-bearing `TransactionState(...)` propagation sites, `attach_cdp_request_extra_info()`, `attach_cdp_response_extra_info()`, redirect `fp` cleanup and `redirect_hops` archival, and full 6-site lifecycle cleanup.
- `browser_manager.py` - Subscribed `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` in `_attach_cdp_session()` and relaxed `_on_cdp_request()` guard to `if url and request_id:` passing `initiator or {}`.
- `recorder_tests/test_network_provenance_extrainfo.py` - Comprehensive unit test suite covering NET-01, NET-02, and NET-03 invariants.

## Decisions Made
- Kept `SCHEMA_VERSION = 3` and added strictly optional fields with safe defaults so `replay/` and legacy fixtures remain unaffected.
- Kept `NetworkRecorder.pending_cdp` keyed by `request_id` while adding dedicated sidecar hop/cursor/orphan dicts.
- Preserved `extra_*` wire headers and cookie metadata verbatim unredacted and distinct from base `request_headers`/`response_headers`.
- Archived intermediate redirect hops inside `response_provenance["redirect_hops"]` when `hop_index > 0` to support Phase 21 Request Inspector without mixing hop headers.

## Deviations from Plan

None - plan executed exactly as written. (Minor test-authoring fixes inside `recorder_tests/test_network_provenance_extrainfo.py` to match existing `handle_request_failed(req)` / `FAILED_CORRELATED` / `prepare_next_session(new_storage)` signatures and `redirectHasExtraInfo=False` setup.)

## Issues Encountered
- None in production code; initial test calls for `handle_request_failed(req, error)`, `prepare_next_session(storage, None)`, and a bare redirect without `redirectHasExtraInfo=False` were corrected in `recorder_tests/test_network_provenance_extrainfo.py` before final green run.

## Verification
- Task 1 suite (`test_network_provenance_extrainfo.py`, `test_schema_v3_foundation.py`, `test_visual_timing_and_metadata.py`): **25 passed in 8.97s** (exit 0).
- Task 2 suite (`test_network_provenance_extrainfo.py`, `test_correlation_integrity.py`, `test_downloads_and_cdp_reconcile.py`, `test_resource_bounds.py`): **87 passed in 27.09s** (exit 0).
- Task 3 full 12-module regression suite (`test_network_provenance_extrainfo.py`, `test_schema_v3_foundation.py`, `test_visual_timing_and_metadata.py`, `test_correlation_integrity.py`, `test_downloads_and_cdp_reconcile.py`, `test_resource_bounds.py`, `test_replay_loader.py`, `test_replay_matcher_network.py`, `test_har_exporter.py`, `test_pure_cdp_mode.py`, `test_config_honesty.py`, `test_phase5_repo_gates.py`): **188 passed in 40.27s** (exit 0).

## User Setup Required

None - no external service configuration required.

## Next Phase Readiness
- Phase 18 (`18-01` and `18-02`) data layer deliverables are complete and verified.
- Phase 21 Request Inspector and Phase 22 HAR provenance can consume `tls_security_details`, `response_provenance` (including `timing` and `redirect_hops`), and unredacted `extra_*` wire header/cookie fields directly from `manifest.jsonl`.

## Self-Check: PASSED
- Verified files exist: `models.py`, `network_recorder.py`, `browser_manager.py`, `recorder_tests/test_network_provenance_extrainfo.py`.
- Verified commits are ancestors of `HEAD`: `2962647`, `3394de3`, `bc53ede`.

---
*Phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix*
*Completed: 2026-12-25*
