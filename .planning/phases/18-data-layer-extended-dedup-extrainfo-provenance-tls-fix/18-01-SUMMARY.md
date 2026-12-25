---
phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix
plan: 01
subsystem: storage
tags: [deduplication, sha256, persistence-worker, websocket, request-bodies, indexeddb, cache-storage]

# Dependency graph
requires:
  - phase: 14-content-addressed-deduplication
    provides: "StorageManager._resolve_dedup_hit(), resources/ and screenshots/screencast SHA-256 dedup, AppConfig.enable_dedup"
provides:
  - "DED-04: isolated SHA-256 deduplication for indexeddb/ and cache_storage_bodies/ via _DEDUP_STREAM_SUBDIRS"
  - "DED-05: global kind-isolated SHA-256 deduplication for websocket/ payloads keyed by '{sha256}:{txt|bin}'"
  - "DED-06: SHA-256 deduplication for request_bodies/ with causal PersistenceWorker._req_body_resolved_paths manifest reconciliation"
  - "Prefix-guarded _resolve_dedup_hit(..., expected_prefix=...) blocking cross-subdir cache poisoning"
affects:
  - "Phase 20 CAP-01 (cache_storage_bodies/ dedup ready for stream_artifact writes)"
  - "Phase 18-02 (shared storage/persistence layer compatibility)"

# Actuals
actuals:
  tokens: 8003
  tasks: 3
  commits: 3
commits: 3
plan_head_before: 8f6e140626da296e3ee609042f1948ab9e55980a
plan_head_after: ee8d1daa2d8878ab027e0186c5bd8b4136066b32

# Tech tracking
tech-stack:
  added: []
  patterns:
    - "Per-store isolated dedup dicts paired with keyword-only expected_prefix validation in _resolve_dedup_hit()"
    - "Kind-tagged WebSocket dedup keys f'{digest}:{\"txt\" if is_text else \"bin\"}' preventing .txt/.bin collisions"
    - "Causal post-write path reconciliation map (_req_body_resolved_paths) updated strictly outside PersistenceWorker._cond disk I/O"

key-files:
  created: []
  modified:
    - storage.py
    - persistence_worker.py
    - recorder_tests/test_deduplication.py
    - recorder_tests/test_persistence_worker.py

key-decisions:
  - "Enforced global websocket/ deduplication via self._dedup_websocket keyed by f'{sha256}:{kind_tag}' rather than per-ws_id maps to maximize reconnect/heartbeat savings while isolating text vs binary extensions."
  - "Allowed zero-byte artifacts in indexeddb/, cache_storage_bodies/, request_bodies/, and websocket/ to deduplicate identically to resources/ (dedup_hits += 1, dedup_bytes_saved += 0)."
  - "Kept SCHEMA_VERSION = 3, AppConfig, record_cli.py, gui.py, pure_cdp_client.py, and replay/ strictly unchanged."

patterns-established:
  - "Every dedup call site passes expected_prefix matching its isolated store subdir ('resources/', 'request_bodies/', 'websocket/', or f'{safe_subdir}/')."
  - "Size-cap checks (max_request_body_size / max_ws_frame_size) run strictly before calling hashlib.sha256()."

requirements-completed:
  - DED-04
  - DED-05
  - DED-06

coverage:
  - id: D1
    description: "DED-04: indexeddb/ and cache_storage_bodies/ deduplicate inside isolated subdirs with accurate dedup_hits/dedup_bytes_saved and zero cross-subdir aliasing."
    requirement: DED-04
    verification:
      - kind: unit
        ref: "recorder_tests/test_deduplication.py#test_stream_artifact_dedup_scoped_and_manifest_schema_preserved"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_deduplication.py#test_zero_byte_extended_stores_dedup"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_deduplication.py#test_resolve_dedup_hit_rejects_wrong_prefix_and_symlink"
        status: pass
    human_judgment: false
  - id: D2
    description: "DED-05: websocket/ deduplicates globally across ws_ids keyed by f'{sha256}:{txt|bin}' with logical size preserved, zero-byte support, cap-before-hash, and offline replay path loading."
    requirement: DED-05
    verification:
      - kind: unit
        ref: "recorder_tests/test_deduplication.py#test_websocket_dedup_global_and_kind_isolated"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_deduplication.py#test_websocket_worker_roundtrip_and_metrics"
        status: pass
      - kind: unit
        ref: "recorder_tests/test_deduplication.py#test_oversize_cap_enforced_before_hashing"
        status: pass
    human_judgment: false
  - id: D3
    description: "DED-06: request_bodies/ deduplicates by SHA-256 with PersistenceWorker._req_body_resolved_paths rewriting txn.post_data_file prior to finalize_transaction, failure/oversize clearing intact, and RecordingLoader.load_request_body() compatibility."
    requirement: DED-06
    verification:
      - kind: integration
        ref: "recorder_tests/test_persistence_worker.py#test_request_body_dedup_rewrites_manifest_post_data_file"
        status: pass
      - kind: integration
        ref: "recorder_tests/test_persistence_worker.py#test_request_body_dedup_failure_still_clears_post_data_file"
        status: pass
      - kind: integration
        ref: "recorder_tests/test_deduplication.py#test_request_body_dedup_manifest_and_loader_roundtrip"
        status: pass
    human_judgment: false

# Metrics
duration: 2min
completed: 2026-12-25
status: complete
---

# Phase 18 Plan 01: Extended Deduplication Summary

**Extended SHA-256 content-addressed deduplication to `indexeddb/`, `cache_storage_bodies/`, `websocket/` (kind-isolated), and `request_bodies/` with prefix-guarded validation and causal `PersistenceWorker._req_body_resolved_paths` manifest reconciliation**

## Performance

- **Duration:** 2 min (2m 10s)
- **Started:** 2026-12-25T12:00:18Z
- **Completed:** 2026-12-25T12:02:28Z
- **Tasks:** 3
- **Files modified:** 4

## Accomplishments
- Added `expected_prefix` guard to `StorageManager._resolve_dedup_hit()` across `resources/`, `request_bodies/`, `websocket/`, and all stream artifact subdirs, rejecting traversal, symlinks, out-of-capture realpaths, missing files, and cross-subdir poisoned cache entries.
- Implemented `request_bodies/` SHA-256 deduplication in `StorageManager.save_request_body()` (size-cap enforced before hashing, 0-byte safe) paired with `PersistenceWorker._req_body_resolved_paths` causal manifest path rewriting strictly outside `_cond` disk I/O and cleared in `drain_and_stop()`.
- Extended `_DEDUP_STREAM_SUBDIRS` to include `indexeddb` and `cache_storage_bodies` (`DED-04`) and added global kind-isolated `self._dedup_websocket` keyed by `f"{digest}:{'txt' if is_text else 'bin'}"` in `save_websocket_frame()` (`DED-05`).
- Updated `recorder_tests/test_deduplication.py` and `recorder_tests/test_persistence_worker.py` covering DED-04/05/06, zero-byte dedup, oversize-cap-before-hash, prefix/symlink rejection, WebSocket worker round-trip, and `RecordingLoader.load_request_body()` while leaving `test_enable_dedup_is_config_only_no_cli_or_gui_surface` untouched.

## Task Commits

Each task was committed atomically:

1. **Task 1: End-to-end request_bodies/ deduplication with causal _req_body_resolved_paths reconciliation (DED-06)** - `a096017` (feat)
2. **Task 2: Extend stream dedup to indexeddb/ & cache_storage_bodies/ (DED-04) and add kind-isolated websocket/ dedup (DED-05)** - `b156959` (feat)
3. **Task 3: Update recorder_tests/test_deduplication.py for DED-04/05/06 and run full dedup + safety regression checks** - `ee8d1da` (test)

## Files Created/Modified
- `storage.py` - Added `_dedup_request_bodies` and `_dedup_websocket` isolated maps, keyword-only `expected_prefix` check in `_resolve_dedup_hit()`, `indexeddb` & `cache_storage_bodies` in `_DEDUP_STREAM_SUBDIRS`, and dedup branches in `save_request_body()` and `save_websocket_frame()`.
- `persistence_worker.py` - Added `_req_body_resolved_paths` populated post-I/O in `request_body`, popped and applied before `storage.finalize_transaction(txn)` in `finalize_transaction`, and cleared in `drain_and_stop()`.
- `recorder_tests/test_persistence_worker.py` - Added `test_request_body_dedup_rewrites_manifest_post_data_file` and `test_request_body_dedup_failure_still_clears_post_data_file`.
- `recorder_tests/test_deduplication.py` - Updated extended-store assertions for DED-04/05/06 and added tests for global kind-isolated WS dedup, WS worker round-trip/metrics, zero-byte extended stores, cap-before-hash, prefix/symlink eviction, and `RecordingLoader.load_request_body()` round-trip.

## Verification Output
- Task 1 (`pytest` on `test_persistence_worker.py`, `test_storage_contract.py`, `test_pure_cdp_mode.py`): `42 passed in 2.68s` (exit 0)
- Task 2 (inline verification script checking `indexeddb`, `cache_storage_bodies`, kind-isolated `websocket`, and zero-byte dedup metrics): `OK` (exit 0)
- Task 3 (`pytest` on `test_deduplication.py`, `test_persistence_worker.py`, `test_storage_contract.py`, `test_config_honesty.py`, `test_pure_cdp_mode.py`, `test_schema_v3_foundation.py`, `test_phase5_repo_gates.py`): `82 passed in 3.61s` (exit 0)

## Decisions Made
- Adopted global `self._dedup_websocket` keyed by `f"{sha256}:{'txt' if is_text else 'bin'}"` so identical WebSocket payloads deduplicate across `ws_id`s without collapsing `.txt` and `.bin` frames.
- Kept `deduplicated` absent from all manifest rows and kept `write_session_info()` overwriting `dedup_hits` / `dedup_bytes_saved` authoritatively under `self.lock`.
- Preserved `SCHEMA_VERSION = 3`, `AppConfig`, `record_cli.py`, `gui.py`, `pure_cdp_client.py`, `replay/`, and all `gcode` / `gemini_code/` files untouched.

## Deviations from Plan

### Auto-fixed Issues

None in production code. Minor test-ordering fix during Task 1 RED verification: in `test_request_body_dedup_failure_still_clears_post_data_file`, added `worker.flush(timeout=5.0)` before mutating `cfg.max_request_body_size = 4` and calling `monkeypatch.undo()` so the first mocked failure task executed before the config override took effect.

**Total deviations:** 1 minor test-isolation adjustment
**Impact on plan:** Necessary for deterministic test execution; no production scope change.

## Issues Encountered
None.

## User Setup Required
None - no external service configuration required.

## Next Phase Readiness
- `cache_storage_bodies/` deduplication is active in `StorageManager`, ready for Phase 20 `CAP-01` `"stream_artifact"` writes.
- Ready for Plan `18-02` (`extraInfo`/provenance & TLS fix) and Phase 18 verification.

## Self-Check: PASSED
- Verified files exist: `storage.py`, `persistence_worker.py`, `recorder_tests/test_deduplication.py`, `recorder_tests/test_persistence_worker.py`, `.planning/phases/18-data-layer-extended-dedup-extrainfo-provenance-tls-fix/18-01-SUMMARY.md`
- Verified commits exist in `HEAD` history: `a096017`, `b156959`, `ee8d1da`
- Verified `git diff --name-only 8f6e140626da296e3ee609042f1948ab9e55980a` contains only the 4 declared source/test files (plus pre-existing `.planning/STATE.md` and `.planning/state.json`)

---
*Phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix*
*Completed: 2026-12-25*
