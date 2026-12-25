---
phase: 18-data-layer-extended-dedup-extrainfo-provenance-tls-fix
depth: standard
reviewed_at: 2026-12-25T12:12:00Z
status: issues_found
files_reviewed: 8
files_reviewed_list:
  - storage.py
  - persistence_worker.py
  - models.py
  - network_recorder.py
  - browser_manager.py
  - recorder_tests/test_deduplication.py
  - recorder_tests/test_persistence_worker.py
  - recorder_tests/test_network_provenance_extrainfo.py
findings:
  critical: 0
  warning: 3
  info: 4
  total: 7
---

# Phase 18: Code Review Report

**Reviewed:** 2026-12-25T12:12:00Z
**Depth:** standard
**Files Reviewed:** 8
**Status:** issues_found

## Summary

Reviewed Phase 18 changes across `8f6e140..HEAD` covering extended content-addressed deduplication (`storage.py`, `persistence_worker.py`), TLS/provenance preservation and hop-aware CDP `extraInfo` correlation (`models.py`, `network_recorder.py`, `browser_manager.py`), and their test suites (`recorder_tests/test_deduplication.py`, `recorder_tests/test_persistence_worker.py`, `recorder_tests/test_network_provenance_extrainfo.py`).

Note on necessity review: `~/.gemini/antigravity/gsd-core/references/necessity-review.md` was not present in this environment, so `necessity:` is omitted from frontmatter and findings.

**Verified invariants (no issues found):**
- **Lock ordering (`PersistenceWorker._cond` and `NetworkRecorder.lock`):** Neither lock is held across disk I/O or `worker.submit()`. `PersistenceWorker._execute_task()` releases `self._cond` before every `StorageManager` call.
- **Dedup safety & caps:** `StorageManager.save_resource()`, `save_request_body()`, and `save_websocket_frame()` enforce size caps before calling `hashlib.sha256()`. `_resolve_dedup_hit()` enforces `expected_prefix`, rejects null bytes, backslashes, leading `/`, `..` segments, leaf symlinks, and escapes outside `capture_dir`. WebSocket dedup keys include `:txt`/`:bin` isolation. `PersistenceWorker._req_body_resolved_paths` safely rewrites `txn.post_data_file` in FIFO order before `finalize_transaction`, while preserving `FAILED_WRITE` / `SKIPPED_TOO_LARGE` / `SKIPPED_QUEUE_OVERFLOW` clearing behavior. `pure_cdp_client.py` also submits `request_body` through `PersistenceWorker`, so it inherits path reconciliation automatically.
- **Data policy & schema:** `SCHEMA_VERSION == 3` (`models.py:6`), `pending_cdp` remains keyed by `request_id`, `extra_*` fields stay separate from base `request_headers`/`response_headers`, and `Cookie` / `Authorization` / `Set-Cookie` / `headersText` / cookie metadata are preserved verbatim without redaction.
- **Redirect `requestId` reuse basics:** `attach_cdp_request()` calls `_remove_cdp_fp_locked(prev_rec)` on redirect transitions, advances cursors on `redirectHasExtraInfo is False`, and guards active hop-1 transactions via `_active_hop_index.get(request_id) == hop` so late hop-0 events cannot overwrite hop 1.
- **Repo boundary:** `gcode.py`, `gcode.cmd`, `GCODE.md`, `gemini_code/`, `pyproject.toml`, `requirements-gcode.txt`, `tests/`, `replay/`, `config.py`, and `gui.py` are all untouched in `8f6e140..HEAD` and in the working tree (only `.planning/state.json` is modified locally and was left untouched).

**Key concerns:** 0 Critical, 3 Warning, 4 Info. The primary robustness issue is unbounded growth of `_cdp_extra_req_cursor` / `_cdp_extra_resp_cursor` (plus unpurged orphan entries in `_pending_extra_*`) on late or unmatched `extraInfo` events (`WR-01`).

## Narrative Findings (AI reviewer)

## Warnings

### WR-01: Unbounded growth of `_cdp_extra_req_cursor` / `_cdp_extra_resp_cursor` and unpurged `(request_id, *)` entries in `_pending_extra_*`

**File:** `network_recorder.py:1302-1369`
**Issue:** While `_pending_extra_req` and `_pending_extra_resp` are bounded to `_MAX_PENDING_EXTRA_INFO = 4096` with FIFO eviction (`_put_pending_extra_locked`), `_cdp_extra_req_cursor` and `_cdp_extra_resp_cursor` have no bound or eviction and are only cleaned inside `_cleanup_cdp_hop_state_locked(request_id)`.

Two scenarios leak entries for the entire session until `seal()` or `prepare_next_session()`:
1. Any `Network.requestWillBeSentExtraInfo` or `Network.responseReceivedExtraInfo` event arriving **after** `request_id` is removed from `pending_cdp` and `active_transactions` (after `handle_request_finished`, `handle_request_failed`, `reconcile_cdp_only`, or `handle_page_close`) — or for a `requestId` whose `requestWillBeSent` was never admitted (e.g., empty URL) — unconditionally writes `self._cdp_extra_req_cursor[request_id] = hop + 1` (line 1320) / `self._cdp_extra_resp_cursor[request_id] = hop + 1` (line 1351) and buffers `(request_id, hop)` in `_pending_extra_*` (lines 1336, 1367). Because that `request_id` never re-enters `pending_cdp`/`active_transactions`, `_cleanup_cdp_hop_state_locked()` is never called for it.
2. When `_cleanup_cdp_hop_state_locked(request_id)` does run, it does not remove already-buffered `(request_id, *)` keys from `_pending_extra_req` / `_pending_extra_resp` (e.g., late hop-0 events created during redirect transitions). Those entries remain until pushed out by the 4096-entry FIFO eviction.

**Fix:** Bound `_cdp_extra_req_cursor` / `_cdp_extra_resp_cursor` with the same FIFO ceiling (evicting oldest orphan cursors when exceeding `self._max_pending_extra_info`) and purge `(request_id, *)` entries from `_pending_extra_req` / `_pending_extra_resp` inside `_cleanup_cdp_hop_state_locked()`:
```python
def _put_cursor_locked(self, cursors: Dict[str, int], request_id: str, value: int) -> None:
    if request_id not in cursors and self._max_pending_extra_info > 0:
        while len(cursors) >= self._max_pending_extra_info:
            evict_id = next(iter(cursors))
            if evict_id in self.pending_cdp or evict_id in self.active_transactions:
                cursors[evict_id] = cursors.pop(evict_id)
                break
            cursors.pop(evict_id, None)
    cursors[request_id] = value
```
In `_cleanup_cdp_hop_state_locked(self, request_id: str)`, also remove matching keys from `self._pending_extra_req` and `self._pending_extra_resp` (or track per-`request_id` buffered hops to avoid scanning the full dict).

### WR-02: `StorageManager.lock` is held across disk I/O when `enable_dedup=True`

**File:** `storage.py:555-593, 942-983, 1301-1340`
**Issue:** Phase 18 extends the `save_resource()` dedup locking pattern to `save_request_body()` and `save_websocket_frame()` (alongside `save_stream_artifact()`). While `hashlib.sha256()` is computed outside `self.lock`, the `with self.lock:` block holds `StorageManager.lock` across `_resolve_dedup_hit()` (`os.path.islink`, `os.path.realpath`, `os.path.isfile`), `os.makedirs()`, and `_write_bytes_atomic_chunked()` (temp file write, `fsync`, and atomic replace).

When `enable_dedup=False`, `save_request_body()` and `save_websocket_frame()` perform disk I/O *outside* `self.lock`. Holding `self.lock` across fsync latency stalls any concurrent caller (`update_runtime_metrics()`, `record_write_failure()`, `close_handles()`).
**Fix:** Because `PersistenceWorker` is already single-consumer, either document this invariant or move `_write_bytes_atomic_chunked()` outside `self.lock` using a small per-`(store, digest)` in-flight coordination set/condition so concurrent writers cannot race on the same digest without holding the global `StorageManager.lock` during disk I/O.

### WR-03: Redirect hop archiving drops `extra_request_*`, `extra_response_headers_text`, and non-`set_cookie_list` metadata

**File:** `network_recorder.py:1412-1434`
**Issue:** When archiving a redirect hop into `hop_entry` during `attach_cdp_request()`, only `hop_index`, `url`, `status`, `response_headers`, `location`, `extra_response_headers`, `extra_response_status_code`, and `set_cookie_list` are preserved. The following unredacted fields captured on `prev_rec` are dropped on redirect hops:
- `prev_rec.extra_request_headers`
- `prev_rec.extra_request_metadata` (`associated_cookies`, `client_security_state`, `site_has_cookie_in_other_partition`)
- `prev_rec.extra_response_headers_text`
- Remaining `prev_rec.extra_response_metadata` keys (`blocked_cookies`, `exempted_cookies`, `resource_ip_address_space`, `cookie_partition_key`, `cookie_partition_key_opaque`)

Additionally, if hop 0's `extraInfo` arrives *after* hop 1's `requestWillBeSent` (`redirectHasExtraInfo=True`), it is safely prevented from overwriting hop 1, but it is buffered in `_pending_extra_*` and never backfilled into `redirect_hops[0]`.
**Fix:** Copy the remaining unredacted fields from `prev_rec` into `hop_entry` when non-empty:
```python
if prev_rec.extra_request_headers:
    hop_entry["extra_request_headers"] = dict(prev_rec.extra_request_headers)
if prev_rec.extra_request_metadata is not None:
    hop_entry["extra_request_metadata"] = copy.deepcopy(prev_rec.extra_request_metadata)
if prev_rec.extra_response_headers_text is not None:
    hop_entry["extra_response_headers_text"] = prev_rec.extra_response_headers_text
if prev_rec.extra_response_metadata is not None:
    hop_entry["extra_response_metadata"] = copy.deepcopy(prev_rec.extra_response_metadata)
```

## Info

### IN-01: `_resolve_dedup_hit()` checks `os.path.islink()` only on the leaf path

**File:** `storage.py:433-441`
**Issue:** `os.path.islink(cached_abs)` catches a symlinked leaf file, and `os.path.commonpath([capture_real, cached_real]) != capture_real` prevents escaping `capture_dir`. However, if an intermediate directory (e.g., `capture_dir/resources`) were replaced with a symlink pointing to another directory *inside* `capture_dir` (e.g., `capture_dir/websocket`), `realpath` containment inside `capture_dir` would still pass even though `cached_real` left `expected_prefix`.
**Fix:** When `expected_prefix` is supplied, verify `cached_real` also shares `os.path.commonpath` with `os.path.realpath(os.path.join(self.capture_dir, expected_prefix.rstrip("/")))`.

### IN-02: `save_stream_artifact()` relies on callers to cap byte size before hashing

**File:** `storage.py:939-941`
**Issue:** Unlike `save_resource()`, `save_request_body()`, and `save_websocket_frame()`, `save_stream_artifact()` calls `hashlib.sha256(raw_bytes)` without enforcing a size cap internally. Current Phase 18 caller `_capture_indexeddb()` (`browser_manager.py:2440`) enforces `max_indexeddb_size` before submitting, so there is no active bug today, but future/direct callers could hash arbitrarily large payloads.
**Fix:** Add an optional `max_bytes: Optional[int] = None` check (or store-specific cap lookup) before hashing when `dedup_enabled` is True.

### IN-03: Provenance and `extraInfo` copy block is duplicated 7 times in `network_recorder.py`

**File:** `network_recorder.py:429-456, 936-965, 1790-1819, 1961-1990, 2233-2262, 2431-2460, 2714-2743`
**Issue:** The same ~28 lines deep-copying `tls_security_details`, `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `extra_response_headers_text`, `extra_request_metadata`, `extra_response_metadata`, and `response_provenance` are repeated in `_snapshot_txn()`, `seal()`, `_build_cdp_only_txn()`, `attach_cdp_loading_finished()`, `handle_response()`, `handle_request_finished()` (Path 2), and `handle_request_failed()` (Path 2). Any future field addition risks drifting out of sync on one of the 7 paths.
**Fix:** Extract a shared `_copy_cdp_provenance_kwargs(src)` helper returning the copied dict of kwargs and unpack it (`**_copy_cdp_provenance_kwargs(cdp_rec)`) at all 7 call sites.

### IN-04: Non-redirect overwrite in `attach_cdp_request()` does not evict prior timing fingerprint; `_on_cdp_request()` reads `pending_cdp` off-lock

**File:** `network_recorder.py:1469`, `browser_manager.py:3216`
**Issue:** On a non-redirect `Network.requestWillBeSent` reusing an existing `request_id` in `pending_cdp`, `_remove_cdp_fp_locked(prev_rec)` is only called in the `if is_redirect:` branch, leaving any previous fingerprint entry stale in `cdp_timing_fps`. Separately, `browser_manager.py:3216` reads `self.recorder.pending_cdp.get(request_id)` outside `self.recorder.lock` (atomic single-dict lookup in CPython, pre-existing pattern).
**Fix:** Call `_remove_cdp_fp_locked(prev_rec)` whenever `prev_rec is not None` before overwriting `self.pending_cdp[request_id]`, and optionally return `seq` from `attach_cdp_request()` so `_on_cdp_request()` avoids reading `pending_cdp` directly.

---

_Reviewed: 2026-12-25T12:12:00Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: standard_
