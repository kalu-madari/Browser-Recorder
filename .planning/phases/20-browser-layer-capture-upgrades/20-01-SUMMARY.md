---
phase: 20-browser-layer-capture-upgrades
plan: 01
subsystem: browser-layer-storage-capture
tags: [cache-storage, indexeddb, binary-export, mutation-hooks, config-honesty, pure-cdp-exclusion]
status: complete

requires:
  - phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix
    provides: "_DEDUP_STREAM_SUBDIRS (indexeddb, cache_storage_bodies) and PersistenceWorker stream_artifact 7-tuple contract"
  - phase: 19-worker-service-worker-cdp-capture
    provides: "main_chrome_cdp early return and pure-CDP exclusion boundary"
provides:
  - "6 additive AppConfig fields for Cache Storage bodies, IDB binary caps, and IDB mutation tracking"
  - "Bounded non-opaque Cache Storage body extraction into deduplicated cache_storage_bodies/ (CAP-01)"
  - "Two-pass IndexedDB binary payload export with chunked 0x4000 Base64, subarray offset safety, and ghost-DB/versionchange guards (CAP-02)"
  - "Live synchronous IndexedDB mutation hooks (add, put, delete, clear, createObjectStore, deleteObjectStore) with single max_idb_mutations truncation marker and main_chrome_cdp exclusion (CAP-03)"
affects: [20-02, 22-cli-and-gui]

tech-stack:
  added: []
  patterns:
    - "Chunked 0x4000 uint8ToBase64 helper avoiding V8 spread stack overflow"
    - "Streaming getReader() byte-capped Cache Storage body reader with opaque no-cors skip"
    - "Two-pass synchronous IDB cursor + post-cursor Blob.slice().arrayBuffer() extraction"
    - "Defense-in-depth self.browser_mode != 'main_chrome_cdp' guard on bindings and init scripts"
    - "Cache-storage-only storage ref check inside _capture_cache_storage to avoid clobbering unrelated stream counters"

key-files:
  created: []
  modified:
    - config.py
    - storage_probes.py
    - browser_manager.py
    - recorder_tests/test_config_honesty.py
    - recorder_tests/test_indexeddb_and_cache_storage.py

decisions:
  - "Kept SCHEMA_VERSION = 3 and all existing capability flag values untouched; reused Phase 18 PersistenceWorker stream_artifact 7-tuple with zero edits to storage.py, persistence_worker.py, models.py, or pure_cdp_client.py."
  - "Scoped _cache_storage_storage_ref sync directly inside _capture_cache_storage() rather than calling _sync_storage_session_refs() so isolated unit tests calling _capture_cache_storage() do not clobber unrelated counters (e.g., _ss_counter)."
  - "Filtered snapshot rows by excluding kind in ('mutation', 'binary_artifact') in test_live_indexeddb_and_cache_storage_capture so the test continues running with default enable_indexeddb_mutations=True while preserving rec_val['raw'] and cs_rows[0]['entries'][0] assertions verbatim."

metrics:
  duration: "~8m"
  completed: "2026-12-25"

actuals:
  tokens: 22223
  tasks: 3
  commits: 3
  plan_head_before: ebf43743ce9f5bd96f83ec3bedf9f183bcd4ec8a
  plan_head_after: 1549d241442b792f3a8775e61ab8ec8235421855
---

# Phase 20 Plan 01: Browser-Layer Storage Capture Upgrades Summary

Bounded non-opaque Cache Storage body capture (`CAP-01`), two-pass IndexedDB binary payload export with ghost-DB/versionchange guards (`CAP-02`), and live synchronous IndexedDB mutation hooks with `max_idb_mutations` capping and `main_chrome_cdp` exclusion (`CAP-03`), implemented with zero edits to `storage.py`, `persistence_worker.py`, `models.py`, or `pure_cdp_client.py`.

## Tasks Completed

| Task | Name | Commit | Key Files |
|------|------|--------|-----------|
| 1 (tracer) | End-to-end Cache Storage non-opaque body capture (CAP-01) and AppConfig honesty sync | `d8c981b` | `config.py`, `storage_probes.py`, `browser_manager.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_indexeddb_and_cache_storage.py` |
| 2 (TDD) | Two-pass IndexedDB binary payload export (CAP-02) with safe open/versionchange guards | `3480bf6` | `storage_probes.py`, `browser_manager.py`, `recorder_tests/test_indexeddb_and_cache_storage.py` |
| 3 (TDD) | Live IndexedDB mutation hook (CAP-03) with bounded caps and pure-CDP exclusion | `1549d24` | `storage_probes.py`, `browser_manager.py`, `recorder_tests/test_indexeddb_and_cache_storage.py` |

## TDD Evidence Summary

- **Task 2 RED:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k "indexeddb_binary" -v` -> `2 failed, 4 deselected in 4.97s` (`test_indexeddb_binary_two_pass_and_caps_unit`, `test_live_indexeddb_binary_export_and_ghost_db_guard` failed on missing `binary_artifacts` stripping and ghost-DB guard).
- **Task 2 GREEN:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k "indexeddb and not mutation" -v` -> `6 passed in 13.19s`.
- **Task 3 RED:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k "mutation" -v` -> `2 failed, 6 deselected in 4.25s` (`AttributeError: 'BrowserManager' object has no attribute '_on_indexeddb_mutation'` and `Missing IDB mutation op 'createObjectStore' in set()`).
- **Task 3 GREEN / Final Suite:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_config_honesty.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_web_storage_and_cookies.py -q` -> `40 passed in 25.15s`.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Avoided clobbering unrelated stream counters in `_capture_cache_storage()`**
- **Found during:** Task 1 verification (`test_get_stream_counters_lock_free_and_distinct_cache_storage`)
- **Issue:** Calling `self._sync_storage_session_refs(storage)` inside `_capture_cache_storage()` triggered reset of `self._ss_counter` (from `11` to `0`) when a test called `_capture_cache_storage()` directly without having synced `_ss_storage_ref` first.
- **Fix:** Updated `_capture_cache_storage()` to update only `self._cache_storage_storage_ref` / reset `self._cache_storage_bytes_written` directly (while keeping `_cache_storage_bytes_written` reset inside `_sync_storage_session_refs()` for full session resets). Also verified the other 3 `_sync_storage_session_refs()` call sites remained untouched.
- **Files modified:** `browser_manager.py`
- **Commit:** `d8c981b`

**2. [Rule 1 - Bug] Filtered `indexeddb.jsonl` snapshot rows in `test_live_indexeddb_and_cache_storage_capture`**
- **Found during:** Task 3 full regression run
- **Issue:** With `enable_indexeddb_mutations=True` by default, live `createObjectStore` and `put` mutation rows were written to `indexeddb.jsonl` before the manual `capture_storage` snapshot, so `idb_rows[0]["artifact_path"]` raised `KeyError: 'artifact_path'`.
- **Fix:** Filtered `idb_snaps = [r for r in idb_rows if r.get("kind") not in ("mutation", "binary_artifact")]` in `test_live_indexeddb_and_cache_storage_capture` so the test exercises default `enable_indexeddb_mutations=True` while keeping `rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}` and `cs_rows[0]["entries"][0]` intact.
- **Files modified:** `recorder_tests/test_indexeddb_and_cache_storage.py`
- **Commit:** `1549d24`

## Verification

### Byte-Level Line Ending Check
- `config.py`: `CRLF=0 LF=189` (LF preserved)
- `storage_probes.py`: `CRLF=0 LF=1076` (LF preserved)
- `browser_manager.py`: `CRLF=4655 LF=0` (CRLF preserved)
- `recorder_tests/test_config_honesty.py`: `CRLF=0 LF=308` (LF preserved)
- `recorder_tests/test_indexeddb_and_cache_storage.py`: `CRLF=0 LF=1094` (LF preserved)

### Forbidden-File Check (`git diff --name-only ebf43743ce9f5bd96f83ec3bedf9f183bcd4ec8a..HEAD`)
Modified files ONLY:
- `browser_manager.py`
- `config.py`
- `recorder_tests/test_config_honesty.py`
- `recorder_tests/test_indexeddb_and_cache_storage.py`
- `storage_probes.py`

Untouched: `storage.py`, `persistence_worker.py`, `models.py`, `pure_cdp_client.py`, `gcode`, `gemini_code/`, `pyproject.toml`, `captures/`, `user_data/`.

### Task 1 Verification Output
`python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_indexeddb_and_cache_storage.py -k "config or gui_v3 or cache_storage" -v` -> `16 passed in 9.66s`.

### Task 3 / Full Plan Verification Output
`python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_config_honesty.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_web_storage_and_cookies.py -q` -> `40 passed in 25.15s`.

## Known Stubs

None.

## Threat Surface Audit

All STRIDE mitigations from `20-01-PLAN.md` are implemented:
- **T-20-01 (DoS):** `Content-Length` pre-check + streaming `getReader().cancel()`, `blob.slice(0, maxBinaryBytes)`, `0x4000` chunked Base64, cumulative `max_cache_storage_bytes` / `max_indexeddb_size`, and single-marker `max_idb_mutations`.
- **T-20-02 (Tampering):** Synthetic `{eid}_{idx:04d}{ext}` (using `_sanitize_extension(determine_extension(...))`) and `{idb_id}_bin_{idx:04d}.bin` paths, strict `base64.b64decode(..., validate=True)`, `isinstance(payload, dict)` binding validation, and server-side `emit_record["kind"] = "mutation"` override.
- **T-20-03 (EoP):** `INDEXEDDB_HOOK_JS` and `record_indexeddb_mutation` gated off `main_chrome_cdp` with defense-in-depth checks; full unredacted capture preserved.

## Self-Check: PASSED

- All 5 modified files verified present and EOL-clean.
- Commits `d8c981b`, `3480bf6`, `1549d24` verified on `HEAD`.
- All 40 regression and new CAP-01/CAP-02/CAP-03 tests passed.
