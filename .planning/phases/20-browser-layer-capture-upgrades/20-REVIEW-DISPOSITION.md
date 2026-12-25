---
phase: 20-browser-layer-capture-upgrades
source_review: .planning/phases/20-browser-layer-capture-upgrades/20-REVIEW.md
fix_commit: 3548bc8
fixed_critical: 2
fixed_warning: 8
fixed_info_in_hunk: 2
deferred_info: 5
tests_passed: 151
tests_failed: 0
tests_skipped: 0
status: all_in_scope_fixed
---

# Phase 20: Code Review Disposition

**Source review:** `.planning/phases/20-browser-layer-capture-upgrades/20-REVIEW.md`
**Fix commit:** `3548bc8` (`fix(20): address code review CR-01..CR-02 and WR-01..WR-08`)
**Verification:** Main checkout (`C:/Users/Naveen Jajra/browser_recorder`), `151 passed in 94.04s (0:01:34)` across all 14 recorder test modules.

## Summary

| Severity | Total | Fixed | Deferred |
|----------|-------|-------|----------|
| Critical (`CR-*`) | 2 | 2 | 0 |
| Warning (`WR-*`) | 8 | 8 | 0 |
| Info (`IN-*`) | 7 | 2 (in-hunk) | 5 |

## Finding Dispositions

| ID | Severity | Status | Commit | Summary / Notes |
|----|----------|--------|--------|-----------------|
| `CR-01` | Critical | **Fixed** | `3548bc8` | Added `_hashable_timing_scalar()` and skipped non-dict / non-`str` `entryType` entries in `_submit_timing_entries()` (`browser_manager.py`). Regression test: `test_timing_unhashable_keys_and_byte_caps_unit`. |
| `CR-02` | Critical | **Fixed** | `3548bc8` | Added `_ALLOWED_IDB_MUTATION_FIELDS`, `_MAX_IDB_MUTATION_JSON_BYTES` (256 KiB w/ 512 B envelope headroom), `_sanitize_idb_mutation_payload()` (clamps oversized `value`, `key`, and metadata fields) in `_on_indexeddb_mutation()`; added `_ALLOWED_TIMING_ENTRY_FIELDS`, `_clamp_binding_str()`, `_MAX_TIMING_ORIGIN_LEN`, `_MAX_TIMING_REASON_LEN`, `_MAX_TIMING_ENTRY_JSON_BYTES` (16 KiB), and `_MAX_TIMING_BATCH_JSON_BYTES` (512 KiB) in `_submit_timing_entries()` / `_on_timing_vitals()` (`browser_manager.py`); added `MAX_KEYS` (100), `MAX_NODES` (1000), and `MAX_TOTAL_CHARS` (196608) budgets in `INDEXEDDB_HOOK_JS` `safeVal()` (`storage_probes.py`). Regression tests: `test_idb_mutation_allowlist_and_byte_cap_unit`, `test_timing_unhashable_keys_and_byte_caps_unit`, `test_idb_hook_budget_keyrange_cursor_error_and_cache_stream_remaining`. |
| `WR-01` | Warning | **Fixed** | `3548bc8` | Pre-checked Base64 length against `((max_len + 2) // 3) * 4` before calling `base64.b64decode()` in both `_capture_indexeddb()` and `_capture_cache_storage()` (`browser_manager.py`), keeping post-decode checks as defense-in-depth. Regression test: `test_base64_precheck_skips_decode_before_cap`. |
| `WR-02` | Warning | **Fixed** | `3548bc8` | Added self-contained `styleSheetMatchesStatic()` using off-DOM `new CSSStyleSheet().replaceSync(staticText)` (skipping `@import` to avoid console warnings) to avoid duplicating unchanged static `<style>` blocks via CSSOM normalization, and added `MAX_CSSOM_INLINE_BYTES` (half of `MAX_CSSOM_TOTAL_BYTES`) so inline `<style>` diffs cannot starve `adoptedStyleSheets` (`browser_manager.py`). Regression test: `test_static_style_not_duplicated_and_adopted_budget_reserved`. |
| `WR-03` | Warning | **Fixed** | `3548bc8` | Reordered `TIMING_SNAPSHOT_JS` to place `navigation` and Web Vitals entries ahead of `resource` entries when enforcing `maxEntries` (`timing_probes.py`). Regression test: `test_timing_snapshot_preserves_vitals_over_many_resources`. |
| `WR-04` | Warning | **Fixed** | `3548bc8` | Wrapped `req.onsuccess` body in `readStore()` (`INDEXEDDB_SNAPSHOT_JS`, `storage_probes.py`) in `try/catch` resolving with `error` instead of hanging indefinitely (with zero `await` before `cursor.continue()`). Regression test: `test_idb_hook_budget_keyrange_cursor_error_and_cache_stream_remaining`. |
| `WR-05` | Warning | **Fixed** | `3548bc8` | Enforced `effectiveLimit = Math.min(maxBytes, remainingTotal)` inside the streaming `getReader()` loop in `readBoundedResponseBody()` (`CACHE_STORAGE_SNAPSHOT_JS`, `storage_probes.py`), returning `max_cache_storage_body_size` or `max_cache_storage_bytes` early; also made `reader.cancel().catch(() => {})` non-blocking to avoid Chromium `tee()` deadlock on cloned `ReadableStream` `Response` objects. Regression test: `test_idb_hook_budget_keyrange_cursor_error_and_cache_stream_remaining`. |
| `WR-06` | Warning | **Fixed** | `3548bc8` | Moved `_sync_storage_session_refs()` body under `self.recorder.lock` (preserving `recorder.lock -> _screencast_lock` order), guarded session-ref counter resets on `prev_ref is not None` so first-attach never clobbers pre-set counters (preserving `test_get_stream_counters_lock_free_and_distinct_cache_storage` while resetting on every session swap), replaced inline `_cache_storage_storage_ref` reset with `_sync_storage_session_refs(storage)`, and moved `_idb_bytes_written`, `_cache_storage_bytes_written`, and `_seen_timing_keys` reads/writes under `self.recorder.lock` (`browser_manager.py`). |
| `WR-07` | Warning | **Fixed** | `3548bc8` | Handled `IDBKeyRange` explicitly inside `INDEXEDDB_HOOK_JS` `safeVal()` (`storage_probes.py`), emitting `{ __type: 'IDBKeyRange', lower, upper, lowerOpen, upperOpen }`. Regression test: `test_idb_hook_budget_keyrange_cursor_error_and_cache_stream_remaining`. |
| `WR-08` | Warning | **Fixed** | `3548bc8` | Asserted `window.__testPageErrors == []` via `TEST_PAGE_ERRORS:` console sentinel in `test_live_indexeddb_binary_export_and_ghost_db_guard` (`recorder_tests/test_indexeddb_and_cache_storage.py`), and added `inspect.getsource(bm_mod.BrowserManager._run_pure_cdp)` assertions verifying neither `WEB_VITALS_OBSERVER_JS` nor `record_timing_vitals` appears in `_run_pure_cdp` (`recorder_tests/test_visual_timing_and_metadata.py`). |
| `IN-01` | Info | Deferred | — | Duplicated JS helper functions across standalone probe strings (`timing_probes.py`, `storage_probes.py`). Deferred to keep Phase 20 fix diff minimal and probes self-contained. |
| `IN-02` | Info | Deferred | — | Pass 1 / Pass 2 budget ordering between `ArrayBuffer` and `Blob`/`File` in `INDEXEDDB_SNAPSHOT_JS`. Deferred; non-blocking. |
| `IN-03` | Info | Deferred | — | Synchronous invocation logging in `INDEXEDDB_HOOK_JS` without async `onerror` outcome. Deferred; preserves synchronous hook semantics. |
| `IN-04` | Info | Deferred | — | CSSOM byte caps use JS UTF-16 `.length` rather than UTF-8 byte length. Deferred; non-blocking. |
| `IN-05` | Info | **Fixed (in-hunk)** | `3548bc8` | Removed redundant local `import datetime` inside `_on_indexeddb_mutation()`, `_capture_indexeddb()`, and `_capture_cache_storage()` (`browser_manager.py`). |
| `IN-06` | Info | **Fixed (partial, in-hunk)** | `3548bc8` | Clamped `max_bin`, `max_total`, `max_mut`, and `max_entry` with `max(0, ...)` in Python (`browser_manager.py`). JS-side `Math.max(0, ...)` in `storage_probes.py` remains deferred. |
| `IN-07` | Info | Deferred | — | Shared non-circular DAG references marked `"[Circular]"` in `safeVal()`. Deferred; non-blocking. |

## Verification Evidence

- **Command:**
  `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_dom_and_cleanup.py recorder_tests/test_web_storage_and_cookies.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py recorder_tests/test_main_chrome_cdp_downloads.py -q`
- **Result:** `151 passed in 94.04s (0:01:34)`
- **Byte-level EOL check:**
  - `browser_manager.py`: `CRLF` (pure)
  - `storage_probes.py`: `LF` (pure)
  - `timing_probes.py`: `LF` (pure)
  - `recorder_tests/test_indexeddb_and_cache_storage.py`: `LF` (pure)
  - `recorder_tests/test_shadow_dom_and_spa_snapshots.py`: `LF` (pure)
  - `recorder_tests/test_visual_timing_and_metadata.py`: `LF` (pure)
- **Forbidden files untouched:** `storage.py`, `persistence_worker.py`, `models.py`, `pure_cdp_client.py`, `config.py`, `gcode`, `gemini_code/`, `pyproject.toml`, `captures/`, `user_data/`.
- **Locked invariants preserved:** `SCHEMA_VERSION == 3`, capability flags unchanged, full unredacted capture preserved, `AppConfig` field set unchanged, `rec_val["raw"]` stub, `cs_rows[0]["entries"][0]`, single `_cache_storage_counter` increment, and self-contained `DOM_SERIALIZER_JS`.
