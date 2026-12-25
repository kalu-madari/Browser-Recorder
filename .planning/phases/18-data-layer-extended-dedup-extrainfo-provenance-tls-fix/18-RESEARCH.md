# Phase 18: Data Layer — Extended Dedup, `extraInfo`/Provenance & TLS Fix - Research

**Researched:** 2026-12-25
**Domain:** Python 3.12 / Playwright `1.65.2` / CDP Network Layer & Content-Addressed Deduplication
**Confidence:** HIGH

## Summary

Phase 18 completes the v4.0 data layer with zero new runtime dependencies and zero `SCHEMA_VERSION` bump (`SCHEMA_VERSION` stays `3` with strictly additive optional fields). All three deduplication targets (`indexeddb/` + `cache_storage_bodies/`, `websocket/`, and `request_bodies/`) cleanly reuse the existing `StorageManager._resolve_dedup_hit()` safety helper (`storage.py:404-441`). The only non-trivial dedup invariant is **`request_bodies/`**, because `NetworkRecorder._submit_request_body()` and `PureCDPClient._finalize_req()` pre-predict `txn.post_data_file` via `predict_request_body_path()` before disk write; `PersistenceWorker` must maintain a causal `_req_body_resolved_paths` map to rewrite `txn.post_data_file` inside `_execute_task("finalize_transaction")` before calling `storage.finalize_transaction(txn)`.

On the network fidelity side, code inspection confirmed the exact root cause of missing TLS metadata: `_snapshot_txn()` (`network_recorder.py:234-283`) silently omits `tls_security_details` even though `PendingCDPRecord` and 4 `TransactionState(...)` sites populate it. Furthermore, `network_recorder.py:1079` overwrites `self.pending_cdp[request_id] = record` on redirect hops without removing the prior timing fingerprint or tracking `(requestId, hop_index)` — which would mis-correlate `Network.requestWillBeSentExtraInfo` / `Network.responseReceivedExtraInfo` wire headers across `301`/`302`/`307`/`308` chains. Keeping `self.pending_cdp` keyed by `request_id` (required by existing tests) while tracking hop indices and bounded out-of-order orphan buffers solves redirect chains and arrival-order races without breaking any existing test contracts.

**Primary recommendation:** Implement Phase 18 as two crisp, independent workstreams — (A) Extended Dedup in `storage.py` + `persistence_worker.py` (plus intentional update to `recorder_tests/test_deduplication.py`) and (B) TLS fix + additive CDP provenance + hop-aware `extraInfo` in `models.py`, `network_recorder.py`, and `browser_manager.py` — leaving `AppConfig`, `replay/`, `har_exporter.py`, `config.py`, `gui.py`, and `gcode` / `gemini_code/` untouched.

## Project Constraints (from GEMINI.md)

- **Compatibility:** Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy:** Preserve full unredacted capture of every tab, password, token, cookie, and input value — including `extraInfo` wire headers (`Cookie`, `Authorization`, `Set-Cookie`, pseudo-headers).
- **Repo Boundary:** Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies:** Zero new runtime Python dependencies (`requirements.txt` stays `playwright>=1.60.0,<1.66`, `requirements.lock` stays `playwright==1.65.2`, `greenlet==3.5.6`).
- **Safety:** Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.
- **Concurrency & Bounds:** Guard `StorageManager` state with `threading.RLock()` and `NetworkRecorder` state with `self.lock`; never hold `PersistenceWorker._cond` while calling `StorageManager`; bound every new buffer/cache and clear it on `seal_and_flush()` / `prepare_next_session()`.
- **Schema Policy:** Keep `SCHEMA_VERSION = 3` (`models.py:6`) with strictly additive optional fields so `replay/` and existing schema tests stay green.
- **Pure-CDP Isolation:** Do not add `Runtime.enable` or JS probes to `main_chrome_cdp` (`pure_cdp_client.py`).

## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| **DED-04** | `StorageManager` deduplicates `indexeddb/` (and new `cache_storage_bodies/`) artifacts by SHA-256 within each isolated subdir when `enable_dedup=True`, updating `dedup_hits` / `dedup_bytes_saved` in `session.json["runtime_metrics"]`. | Add `"indexeddb"` and `"cache_storage_bodies"` to `_DEDUP_STREAM_SUBDIRS` in `storage.py:23`. `PersistenceWorker._execute_task("stream_artifact")` already assigns `record[path_field] = res.path` (`persistence_worker.py:560-605`). |
| **DED-05** | `StorageManager.save_websocket_frame()` deduplicates identical WebSocket payloads by SHA-256 keyed with payload kind (`txt`/`bin`) inside `websocket/`, preserving `frame.payload_file`, `size`, and replay compatibility. | Add isolated `self._dedup_websocket: Dict[str, str] = {}` in `StorageManager.__init__`, keyed `f"{digest}:{'txt' if is_text else 'bin'}"`, routed through `_resolve_dedup_hit()`. `PersistenceWorker._execute_task("ws_frame")` already assigns `frame_snap.payload_file = res.path` (`persistence_worker.py:519-548`). |
| **DED-06** | `StorageManager.save_request_body()` deduplicates identical request bodies by SHA-256, and `PersistenceWorker` maintains a `_req_body_resolved_paths` reconciliation map so `txn.post_data_file` is rewritten before `finalize_transaction` (zero dangling manifest paths). | Add isolated `self._dedup_request_bodies: Dict[str, str] = {}` in `StorageManager.__init__`, keyed by `sha256`, routed through `_resolve_dedup_hit()`. Add `self._req_body_resolved_paths: Dict[str, str] = {}` in `PersistenceWorker` populated in `"request_body"`, popped/applied in `"finalize_transaction"`, and cleared in `drain_and_stop()`. Automatically fixes `PureCDPClient` too (`pure_cdp_client.py:698-785`). |
| **NET-01** | Fix `network_recorder.py:_snapshot_txn()` so `tls_security_details` is preserved in `manifest.jsonl` for every HTTPS transaction. | `_snapshot_txn()` (`network_recorder.py:234-283`) currently omits `tls_security_details`. Deep-copy it (plus new additive fields) inside `_snapshot_txn()`. |
| **NET-02** | Persist additive optional CDP provenance fields (`remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `fromPrefetchCache`, `connectionReused`, `connectionId`, plus compact timing phase breakdown) on `TransactionState` / `manifest.jsonl` while keeping `SCHEMA_VERSION = 3`. | Add `response_provenance: Optional[Dict[str, Any]] = None` on `TransactionState` and `PendingCDPRecord`; extract via `_extract_response_provenance(resp)` and `_extract_compact_cdp_timing(resp.get("timing"))` in `attach_cdp_response()`. |
| **NET-03** | Capture `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` (wire headers, multi-value `Set-Cookie`, `headersText`, blocked/SameSite metadata) using hop-aware `(requestId, hop_index)` correlation and bounded out-of-order orphan buffers. | Subscribe page `CDPSession` in `browser_manager.py:_attach_cdp_session()` (`2115-2124`). Add hop tracking (`hop_index`, `_cdp_cur_hop`, `_cdp_extra_req_cursor`, `_cdp_extra_resp_cursor`), bounded FIFO orphan dicts keyed by `(request_id, hop_index)` (cap `4096`), and preserve raw `headers` (incl. newline-joined `Set-Cookie`), `set_cookie_list`, `headersText`, `associatedCookies`, `blockedCookies`, and `exemptedCookies`. Clear all new dicts in `seal_and_flush()` and `prepare_next_session()`. |

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Content-addressed dedup maps & safety checks (`_resolve_dedup_hit`) | Persistence (`storage.py`) | Async Worker (`persistence_worker.py`) | `StorageManager` owns disk paths, `os.realpath` containment, symlink rejection, and `dedup_hits`/`dedup_bytes_saved` metrics under `self.lock`. |
| Predicted-to-actual `post_data_file` causal reconciliation | Async Worker (`persistence_worker.py`) | Recorder (`network_recorder.py`) | FIFO single-consumer worker executes `"request_body"` before `"finalize_transaction"`, making `_req_body_resolved_paths` race-free without adding locks to `NetworkRecorder`. |
| `TransactionState` & `PendingCDPRecord` additive schema fields | Data Models (`models.py`) | Recorder (`network_recorder.py`) | Central dataclass definitions serialized via `asdict(self)` with `SCHEMA_VERSION = 3`. |
| CDP `extraInfo` listeners | Browser Adapter (`browser_manager.py`) | Correlation Engine (`network_recorder.py`) | `_attach_cdp_session()` owns Playwright `CDPSession` subscriptions; `NetworkRecorder` owns correlation state and locking. |
| Hop-aware `(requestId, hop_index)` correlation & orphan buffers | Correlation Engine (`network_recorder.py`) | — | All CDP/PW correlation maps, timing fingerprints, and lifecycle drain/reset live in `NetworkRecorder`. |
| Offline manifest loading & request matching | Replay Engine (`replay/loader.py`, `replay/matcher.py`) | — | Zero changes required: `load_request_body()` resolves canonical deduped paths via `resolve_path()`, and `_COMPACT_FIELDS` ignores additive provenance/`extraInfo` fields. |

## Standard Stack

No external packages are installed or modified in Phase 18. Everything uses Python stdlib and existing repo modules.

### Core (Existing, Verified)
| Library / Module | Version | Purpose | Why Standard |
|------------------|---------|---------|--------------|
| Python stdlib (`hashlib`, `copy`, `dataclasses`, `threading`, `os`) | `3.12.10` (`>=3.10`) [VERIFIED: `python --version`] | SHA-256 hashing, deep-copying snapshots, `RLock`, atomic `os.replace` | Zero new runtime dependencies |
| Playwright for Python | `1.65.2` (`requirements.lock`) [VERIFIED: `test_phase5_repo_gates.py:72`] | Page `CDPSession` emitting `Network.*` events | Locked runtime dependency |
| `pytest` + `pytest-timeout` | `9.2.0` [VERIFIED: `python -m pytest --version`] | Unit & integration test runner (`pytest -c pytest-recorder.ini`) | Configured project test harness |

**Installation:** None — zero new packages.

## Package Legitimacy Audit

Skipped — Phase 18 installs zero external packages (`requirements.txt`, `requirements.lock`, and `requirements-dev.txt` remain untouched).

## Architecture Patterns

### System Architecture Diagram

```text
  CDP Page Session (browser_manager.py:_attach_cdp_session)
  ├── Network.requestWillBeSent ─────────────► attach_cdp_request() [hop_index++]
  ├── Network.requestWillBeSentExtraInfo ────► attach_cdp_request_extra_info()
  ├── Network.responseReceived ──────────────► attach_cdp_response() [TLS + provenance + timing]
  └── Network.responseReceivedExtraInfo ─────► attach_cdp_response_extra_info()
                                                     │
                                                     ▼
                                     NetworkRecorder (self.lock)
                                     ├── pending_cdp[request_id]  (current hop; fp cleaned on redirect)
                                     ├── _cdp_cur_hop[request_id]
                                     ├── _cdp_extra_req_cursor / _cdp_extra_resp_cursor
                                     ├── _pending_extra_req[(request_id, hop)]   (FIFO cap 4096)
                                     ├── _pending_extra_resp[(request_id, hop)]  (FIFO cap 4096)
                                     └── active_transactions[request_id] (checks hop_index)
                                                     │
                                    _snapshot_txn()  │  [FIX: copy tls_security_details
                                                     │   + response_provenance + extra_*]
                                                     ▼
                                     PersistenceWorker (single FIFO thread)
                                     ├── "request_body" ──► save_request_body() ──► _dedup_request_bodies
                                     │                          └─► _req_body_resolved_paths[pred] = actual
                                     ├── "finalize_transaction" ──► rewrite txn.post_data_file
                                     │                          └─► StorageManager.finalize_transaction()
                                     ├── "ws_frame" ──────► save_websocket_frame() ──► _dedup_websocket[(sha, kind)]
                                     └── "stream_artifact" ► save_stream_artifact() ──► _dedup_stream_artifacts[subdir]
                                                                (indexeddb, cache_storage_bodies, screenshots, screencast)
```

### Pattern 1: Isolated Per-Subdir Dedup via Existing `_resolve_dedup_hit()`

**What:** Every deduplicated store keeps its own dict keyed safely within its subdir and always calls `self._resolve_dedup_hit(dedup_map, digest, len(raw_bytes))` under `self.lock` (`storage.py:404-441`).

Verbatim current `_DEDUP_STREAM_SUBDIRS` (`storage.py:23`):
```python
_DEDUP_STREAM_SUBDIRS = frozenset({"screenshots", "screencast"})
```
Update to:
```python
_DEDUP_STREAM_SUBDIRS = frozenset({"screenshots", "screencast", "indexeddb", "cache_storage_bodies"})
```

Verbatim current `StorageManager` dedup attributes (`storage.py:111-114`):
```python
        self._dedup_resources: Dict[str, str] = {}
        self._dedup_stream_artifacts: Dict[str, Dict[str, str]] = {}
        self.dedup_hits: int = 0
        self.dedup_bytes_saved: int = 0
```
Add:
```python
        self._dedup_request_bodies: Dict[str, str] = {}
        self._dedup_websocket: Dict[str, str] = {}
```

**Prefix / cross-subdir guard (defense-in-depth):** Optionally pass `expected_prefix` (e.g., `"resources/"`, `"request_bodies/"`, `"websocket/"`, `f"{safe_subdir}/"`) to `_resolve_dedup_hit()` so a poisoned cache entry cannot alias across subdirs. Keep `dedup_hits` / `dedup_bytes_saved` authoritative inside `write_session_info()` (`storage.py:1163-1164`), where they already overwrite any caller-supplied keys.

**WebSocket key format (`save_websocket_frame`, `storage.py:1212-1260`):**
- Perform `len(payload) > self.cfg.max_ws_frame_size` check **before** hashing.
- When `self.cfg.enable_dedup` is True:
  ```python
  kind_tag = "txt" if is_text else "bin"
  dedup_key = f"{hashlib.sha256(payload).hexdigest()}:{kind_tag}"
  ```
- Look up in `self._dedup_websocket` via `_resolve_dedup_hit(self._dedup_websocket, dedup_key, len(payload))`.
- On hit: return `StorageWriteResult(ok=True, path=hit_rel, required=True, bytes_written=len(payload), sha256=digest)` without touching disk (for 0-byte frames, `dedup_hits += 1`, `dedup_bytes_saved += 0`).
- On miss: write `websocket/{safe_ws_id}/{sequence:06d}{ext}` atomically as before, then set `self._dedup_websocket[dedup_key] = rel_path`.
- Note on global `websocket/` scope: if `ws-2` reuses `websocket/ws-1/000001.txt`, `RecordingLoader.resolve_path()` resolves it cleanly because it is inside `capture_dir` and `save_websocket_frame()` returns the exact `res.path` which `PersistenceWorker._execute_task("ws_frame")` (`persistence_worker.py:540`) assigns to `frame_snap.payload_file`.

**Request body dedup (`save_request_body`, `storage.py:528-561`):**
- Perform `len(body) > self.cfg.max_request_body_size` check **before** hashing.
- When `self.cfg.enable_dedup` is True: compute `digest = hashlib.sha256(body).hexdigest()`, check `self._dedup_request_bodies` via `_resolve_dedup_hit(..., len(body))`, return `hit_rel` on hit (skipping disk write), else write atomically to `request_bodies/{safe_req_id}_request.bin` and cache `self._dedup_request_bodies[digest] = rel_path`.

### Pattern 2: Causal `post_data_file` Path Reconciliation in `PersistenceWorker`

**What:** Because `NetworkRecorder._submit_request_body()` and `PureCDPClient._finalize_req()` (`pure_cdp_client.py:698-722`) submit `"request_body"` before `"finalize_transaction"` on the single-consumer FIFO `PersistenceWorker`, rewriting `txn.post_data_file` inside `_execute_task("finalize_transaction")` guarantees zero dangling paths in `manifest.jsonl`.

Verbatim current `finalize_transaction` and `request_body` handlers (`persistence_worker.py:446-479`):
```python
        if kind == "finalize_transaction":
            txn = payload
            staged = self._staged_resources.pop(txn.sequence, None)
            if staged is not None and txn.body_status not in _EXPLICIT_TERMINAL_BODY_STATUSES:
                rec, status = staged
                txn.resource = rec
                txn.body_status = status

            if txn.post_data_file:
                with self._cond:
                    req_status = self._req_body_path_status.pop(txn.post_data_file, None)
                if req_status in _FAILED_REQ_BODY_STATUSES:
                    txn.post_data_file = None
                    txn.post_data_truncated = True
                    txn.request_body_status = req_status

            self.storage.finalize_transaction(txn)
            return

        if kind == "request_body":
            pw_id, raw_post_bytes, rel_path = payload
            try:
                res = self.storage.save_request_body(pw_id, raw_post_bytes)
            except Exception:
                self.mark_req_body_status(rel_path, BodyStatus.FAILED_WRITE.value)
                raise
            if not res.ok:
                status = (
                    BodyStatus.SKIPPED_TOO_LARGE.value
                    if not res.required
                    else BodyStatus.FAILED_WRITE.value
                )
                self.mark_req_body_status(rel_path, status)
            return
```

**Add:**
1. In `PersistenceWorker.__init__` (`persistence_worker.py:98-100`):
   `self._req_body_resolved_paths: Dict[str, str] = {}`
2. In `_execute_task("request_body")`:
   When `res.ok and res.path and res.path != rel_path`, record `self._req_body_resolved_paths[rel_path] = res.path` under `self._cond`.
3. In `_execute_task("finalize_transaction")`:
   Pop both `req_status` and `resolved_path` under `self._cond`. If `req_status in _FAILED_REQ_BODY_STATUSES`, clear `txn.post_data_file = None` as before; `elif resolved_path is not None: txn.post_data_file = resolved_path`.
4. In `drain_and_stop()` (`persistence_worker.py:322-324`):
   `self._req_body_resolved_paths.clear()`.

**Important edge case:** `test_persistence_worker.py:139-170` and `test_resource_bounds.py:560` monkeypatch `storage.save_request_body` to return failing `StorageWriteResult(ok=False, ...)`. Checking `if res.ok and res.path and res.path != rel_path:` leaves failure paths 100% unchanged.

### Pattern 3: `TransactionState` Additive Fields & `_snapshot_txn()` Fix (Keep `SCHEMA_VERSION = 3`)

Verbatim `models.py:6` and `models.py:145-152`:
```python
SCHEMA_VERSION: int = 3
```
```python
    schema_version: int = SCHEMA_VERSION
    body_status: str = BodyStatus.PENDING.value
    failure_group_id: Optional[str] = None
    failure_ambiguity: bool = False
    post_data_sha256: Optional[str] = None
    collision_candidates: Optional[List[int]] = None
    tls_security_details: Optional[Dict[str, Any]] = None
```

Add optional additive fields (defaults preserve `v1`/`v2`/`v3` compatibility and match `.planning/research/ARCHITECTURE.md`):
```python
    extra_request_headers: Dict[str, str] = field(default_factory=dict)
    extra_response_headers: Dict[str, str] = field(default_factory=dict)
    extra_response_status_code: Optional[int] = None
    extra_response_headers_text: Optional[str] = None
    extra_request_metadata: Optional[Dict[str, Any]] = None
    extra_response_metadata: Optional[Dict[str, Any]] = None
    response_provenance: Optional[Dict[str, Any]] = None
```

**`response_provenance` shape (from CDP `Network.responseReceived.response`):**
```python
def _extract_compact_cdp_timing(timing: Optional[dict]) -> Optional[Dict[str, Any]]:
    """Extract compact relative ms timing phases for Inspector waterfall rendering."""
    if not isinstance(timing, dict) or not timing:
        return None
    keys = (
        "requestTime",
        "proxyStart", "proxyEnd",
        "dnsStart", "dnsEnd",
        "connectStart", "connectEnd",
        "sslStart", "sslEnd",
        "workerStart", "workerReady",
        "sendStart", "sendEnd",
        "pushStart", "pushEnd",
        "receiveHeadersStart", "receiveHeadersEnd",
    )
    out: Dict[str, Any] = {}
    for k in keys:
        if k in timing and timing[k] is not None:
            out[k] = timing[k]
    return out or None


def _extract_response_provenance(resp: dict) -> Optional[Dict[str, Any]]:
    if not isinstance(resp, dict) or not resp:
        return None
    prov: Dict[str, Any] = {
        "remote_ip": resp.get("remoteIPAddress"),
        "remote_port": resp.get("remotePort"),
        "protocol": resp.get("protocol"),
        "from_disk_cache": bool(resp.get("fromDiskCache", False)),
        "from_service_worker": bool(resp.get("fromServiceWorker", False)),
        "from_prefetch_cache": bool(resp.get("fromPrefetchCache", False)),
        "connection_reused": bool(resp.get("connectionReused", False)),
        "connection_id": resp.get("connectionId"),
        "encoded_data_length": resp.get("encodedDataLength"),
        "security_state": resp.get("securityState"),
        "timing": _extract_compact_cdp_timing(resp.get("timing")),
    }
    return prov
```
*(Naming note: snake_case keys match `.planning/research/ARCHITECTURE.md` and `Phase 21/22` downstream consumers (`response_provenance["remote_ip"]`, `connection_id`, `timing`). Document clearly in code that these map 1:1 from CDP's camelCase `remoteIPAddress`, `remotePort`, `protocol`, `fromDiskCache`, `fromServiceWorker`, `fromPrefetchCache`, `connectionReused`, `connectionId`.)*

**Exact `extra_*_metadata` shape (unredacted wire cookie/SameSite metadata):**
- `extra_request_metadata` (from `Network.requestWillBeSentExtraInfo`):
  - `associated_cookies`: list of `{cookie, blockedReasons, exemptionReason}` (if present)
  - `client_security_state`: dict (if present)
  - `site_has_cookie_in_other_partition`: bool (if present)
- `extra_response_metadata` (from `Network.responseReceivedExtraInfo`):
  - `set_cookie_list`: `List[str]` split cleanly on `"\n"` from `headers` key matching `k.lower() == "set-cookie"` (unredacted, preserves every multi-value `Set-Cookie`!)
  - `blocked_cookies`: list of `{blockedReasons, cookieLine, cookie}` (if present — carries SameSite/blocked reasons)
  - `exempted_cookies`: list of `{cookie, exemptionReason}` (if present)
  - `resource_ip_address_space`: str (if present)
  - `cookie_partition_key` / `cookie_partition_key_opaque`: (if present)
- Keep `extra_response_headers` as the exact raw `dict(headers)` from CDP (preserving exact casing and newline-joined multi-value `Set-Cookie`), and `extra_response_headers_text` as raw `event.get("headersText")`.

### Pattern 4: Hop-Aware `(requestId, hop_index)` Correlation & Bounded Orphan Buffers

**Why NOT re-key `self.pending_cdp`:**
Verified via grep across `recorder_tests/` — existing tests directly assert `recorder.pending_cdp["cdp-1"]`, `recorder.pending_cdp["cdp-ow"].fp`, and `len(recorder.pending_cdp) == 3` (`test_correlation_integrity.py:78,117`, `test_downloads_and_cdp_reconcile.py:757,824,906,1081`, `test_resource_bounds.py:376`). Re-keying `pending_cdp` to tuples would cause unnecessary test breakage.

**Recommended design (100% compatible with existing `pending_cdp` contract):**
1. Keep `self.pending_cdp: Dict[str, PendingCDPRecord]` keyed by `request_id` (pointing to the **current active hop**).
2. Add on `PendingCDPRecord` (`network_recorder.py:54-83`):
   - `hop_index: int = 0`
   - `response_provenance: Optional[Dict[str, Any]] = None`
   - `extra_request_headers: Dict[str, str] = field(default_factory=dict)`
   - `extra_response_headers: Dict[str, str] = field(default_factory=dict)`
   - `extra_response_status_code: Optional[int] = None`
   - `extra_response_headers_text: Optional[str] = None`
   - `extra_request_metadata: Optional[Dict[str, Any]] = None`
   - `extra_response_metadata: Optional[Dict[str, Any]] = None`
3. Add on `NetworkRecorder.__init__` (bounded FIFO cap `_MAX_PENDING_EXTRA_INFO = 4096`, matching `_max_finalized_pw_ids = 4096` at line `424`):
   - `self._max_pending_extra_info: int = 4096`
   - `self._cdp_cur_hop: Dict[str, int] = {}` — current hop index for `request_id`
   - `self._cdp_extra_req_cursor: Dict[str, int] = {}` — next hop index expected for incoming `requestWillBeSentExtraInfo(request_id)`
   - `self._cdp_extra_resp_cursor: Dict[str, int] = {}` — next hop index expected for incoming `responseReceivedExtraInfo(request_id)`
   - `self._pending_extra_req: Dict[Tuple[str, int], dict] = {}` — bounded FIFO orphan buffer
   - `self._pending_extra_resp: Dict[Tuple[str, int], dict] = {}` — bounded FIFO orphan buffer
   - `self._active_hop_index: Dict[str, int] = {}` — maps `request_id` in `active_transactions` to its `hop_index` (so a late hop `0` `responseReceivedExtraInfo` cannot overwrite hop `1` in `active_transactions[request_id]`!)
4. On `attach_cdp_request(..., event, page_id)` (`network_recorder.py:1045-1085`):
   - Detect redirect hop via `is_redirect = isinstance(event.get("redirectResponse"), dict)`.
   - If `is_redirect`:
     - Remove old `pending_cdp[request_id]`'s timing fingerprint via `self._remove_cdp_fp_locked(prev_rec)` (prevents stale `cdp_timing_fps` leak!).
     - Advance `hop = self._cdp_cur_hop.get(request_id, 0) + 1`.
     - If `event.get("redirectHasExtraInfo") is False` and `self._cdp_extra_resp_cursor.get(request_id, 0) < hop`: advance `_cdp_extra_resp_cursor[request_id] = hop` (and similarly skip non-extraInfo redirect hop for req cursor if `redirectHasExtraInfo is False` and prev hop never saw extra req — prevents hop 1's `extraInfo` from being mis-assigned to hop 0!).
     - Also if `prev_rec` exists, archive a compact dict of the redirected hop (status, url, headers, extraInfo) or preserve it cleanly on `new_rec` if needed for redirect inspection.
   - Else: `hop = self._cdp_cur_hop.get(request_id, 0)` (usually `0`).
   - Record `self._cdp_cur_hop[request_id] = hop`.
   - Create `PendingCDPRecord(..., hop_index=hop)`.
   - Drain any pre-arrived orphan from `_pending_extra_req.pop((request_id, hop), None)` and `_pending_extra_resp.pop((request_id, hop), None)` immediately onto `record`.
5. On `attach_cdp_request_extra_info(event: dict)` / `attach_cdp_response_extra_info(event: dict)`:
   - Ignore unless `self._state in (CaptureState.RECORDING, CaptureState.DRAINING)`.
   - Extract `request_id = event.get("requestId")`; return if missing.
   - Determine `hop = self._cdp_extra_req_cursor.get(request_id, 0)` (or `_cdp_extra_resp_cursor`), then increment cursor to `hop + 1`.
   - Wait: **3-way target lookup** under `self.lock`:
     1. If `request_id in self.active_transactions` AND `self._active_hop_index.get(request_id) == hop`: attach directly onto `active_transactions[request_id]`.
     2. Else if `request_id in self.pending_cdp` AND `self.pending_cdp[request_id].hop_index == hop`: attach directly onto `pending_cdp[request_id]`.
     3. Else: store in bounded FIFO `_pending_extra_req[(request_id, hop)]` (or `_pending_extra_resp[(request_id, hop)]`), evicting oldest entry if `len(...) >= self._max_pending_extra_info`.
   - *(Note on cursor tracking bounds: also cap `_cdp_cur_hop`, `_cdp_extra_req_cursor`, `_cdp_extra_resp_cursor` or pop them when `loadingFinished` / `loadingFailed` / `_finalize_txn` finishes if no orphan remains, and ALWAYS clear all 6 dicts in `seal_and_flush()` and `prepare_next_session()`!)*
   - *(Edge case: what if `responseReceivedExtraInfo` arrives with an internal cache/HSTS hop before `requestWillBeSent(redirectResponse=..., redirectHasExtraInfo=False)`? Checking `event.get("statusCode")` against `pending_cdp[request_id].response_status` when already set provides a clean tie-break sanity check, and never overwriting an already-populated hop with an older hop's late event is critical.)*
6. **Subscribing in `browser_manager.py:_attach_cdp_session()` (`browser_manager.py:2115-2124`):**
   ```python
   cdp.on("Network.requestWillBeSentExtraInfo", lambda event: self.recorder.attach_cdp_request_extra_info(event))
   cdp.on("Network.responseReceivedExtraInfo", lambda event: self.recorder.attach_cdp_response_extra_info(event))
   ```
   And in `browser_manager.py:_on_cdp_request()` (`browser_manager.py:3205-3214`):
   - Line `3211` currently checks `if url and initiator and request_id:`. Change to `if url and request_id:` passing `initiator or {}` so redirect events with missing/empty `initiator` are never dropped.
7. **Complete audit of ALL 12 `TransactionState(` construction sites in `network_recorder.py`:**
   - **Line 248** (`_snapshot_txn`) — **CRITICAL FIX**: copy `tls_security_details`, `response_provenance`, `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `extra_response_headers_text`, `extra_request_metadata`, `extra_response_metadata`.
   - **Line 746** (`seal_and_flush` pending_cdp orphan) — copy `tls_security_details`, `response_provenance`, `extra_*` from `cdp_rec`.
   - **Line 781** (`seal_and_flush` pending_pw orphan) — PW-only, defaults OK.
   - **Line 1099** (`attach_cdp_request` ephemeral GUI `STARTED`) — ephemeral UI preview, defaults OK (optional `extra_request_headers`).
   - **Line 1376** (`_build_cdp_only_txn`) — already copies `tls_security_details`; add `response_provenance` + `extra_*`.
   - **Line 1517** (`attach_cdp_loading_finished` `CDP_ONLY_FAILED`) — add `extra_request_headers` + `extra_request_metadata` + any `extra_response_*` already attached on `cdp_rec`.
   - **Line 1756** (`handle_response` `CDP_CORRELATED`) — already copies `tls_security_details`; add `response_provenance` + `extra_*`, and record `self._active_hop_index[cdp_id] = cdp_rec.hop_index`.
   - **Line 1921** (`handle_request_finished` Path 2 `CDP_CORRELATED`) — already copies `tls_security_details` *(note: currently mis-indented at col 29)*; add `response_provenance` + `extra_*`.
   - **Line 1991** (`handle_request_finished` Path 3 `PLAYWRIGHT_ONLY`) — PW-only, defaults OK.
   - **Line 2172** (`handle_request_failed` Path 2 `CDP_CORRELATED`) — already copies `tls_security_details` *(note: currently mis-indented at col 29)*; add `response_provenance` + `extra_*`.
   - **Line 2208** (`handle_request_failed` Path 3 `pw_rec` present) — PW-only, defaults OK.
   - **Line 2231** (`handle_request_failed` Path 3 fallback) — PW-only, defaults OK.
8. **Clean up `_active_hop_index` everywhere `active_transactions` is popped/cleared:** `seal_and_flush()`, `prepare_next_session()`, `handle_page_close()`, `handle_request_finished()` Path 1, `handle_request_failed()` Path 1.

### Anti-Patterns to Avoid
- **Do NOT bump `SCHEMA_VERSION` to `4`:** Breaks `test_record_cli_contract.py:442` and `test_schema_v3_foundation.py:74,90,107` and `validate_schema_version()` range checks.
- **Do NOT re-key `self.pending_cdp` to `(request_id, hop_index)`:** Breaks 15+ assertions across `test_capture_lifecycle.py`, `test_correlation_integrity.py`, `test_downloads_and_cdp_reconcile.py`, `test_recorder_unit_ported.py`, and `test_resource_bounds.py`.
- **Do NOT share a single dedup dict across subdirs:** Keep `_dedup_resources`, `_dedup_request_bodies`, `_dedup_websocket`, and `_dedup_stream_artifacts[safe_subdir]` strictly isolated.
- **Do NOT collapse `Set-Cookie` headers into a single cookie string:** Preserve raw newline-joined `extra_response_headers` AND split `set_cookie_list: List[str]` in `extra_response_metadata`.
- **Do NOT merge `extra_request_headers` / `extra_response_headers` into `request_headers` / `response_headers`:** Keep wire headers separate so existing header comparison and `replay/` stay strictly unaffected.
- **Do NOT add `Runtime.enable` or touch `pure_cdp_client.py` `extraInfo` unless strictly needed:** `test_pure_cdp_mode.py` enforces zero `Runtime.*` calls; `PureCDPClient` automatically benefits from `PersistenceWorker._req_body_resolved_paths` for `request_bodies/` dedup.
- **Do NOT hold `self.lock` while calling `PersistenceWorker` or `StorageManager` methods** and **do NOT hold `PersistenceWorker._cond` while calling `StorageManager` methods.**

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Dedup symlink / traversal / missing-file recovery | Custom `os.path.exists` check in `save_request_body` / `save_websocket_frame` | `StorageManager._resolve_dedup_hit()` (`storage.py:404-441`) | Already enforces `\x00`/`\\`/leading-`/`/`..`, `islink()`, `realpath()` + `commonpath()`, missing-file eviction, and counter updates. |
| Atomic chunked disk write + SHA-256 | Inline `open(..., "wb")` + separate `hashlib.sha256` | `_write_bytes_atomic_chunked()` (`storage.py:42-69`) | Guarantees `.tmp` + `os.replace()` atomicity and cleanup on error. |
| Path-safe filenames on Windows | Custom string replace | `sanitize_filename_component()` (`resource_classifier.py`) | Already handles reserved Windows names (`CON`, `PRN`, `NUL`, `COM1`). |
| Bounded FIFO dict eviction | Custom linked list | Python 3.10+ insertion-ordered `dict` with `del d[next(iter(d))]` | Matches existing `_finalized_pw_ids` idiom (`network_recorder.py:424,637-642`). |

## Common Pitfalls

### Pitfall 1: Dangling `post_data_file` when `request_bodies/` deduplicates
**What goes wrong:** `save_request_body("pw-2", b)` returns `request_bodies/pw-1_request.bin`, but `manifest.jsonl` still writes `post_data_file: "request_bodies/pw-2_request.bin"`, causing `replay/loader.py:456` (`load_request_body`) to raise `MissingBinaryBody`.
**How to avoid:** Reconcile via `PersistenceWorker._req_body_resolved_paths` in `"request_body"` → `"finalize_transaction"` and clear it in `drain_and_stop()`. Test with `RecordingLoader.load_request_body()` end-to-end!
**Warning signs:** `dedup_hits > 0` on request bodies while `manifest.jsonl` rows list distinct `post_data_file` paths.

### Pitfall 2: Cross-kind collision in `websocket/` dedup
**What goes wrong:** Text frame `"hello"` (`.txt`) and binary frame `b"hello"` (`.bin`) share the same SHA-256; keying by digest alone returns the `.txt` path for a binary frame (or vice versa).
**How to avoid:** Key `self._dedup_websocket` by `f"{digest}:{'txt' if is_text else 'bin'}"`. Verify both `save_websocket_frame(..., is_text=True)` and `save_websocket_frame(..., is_text=False)` produce separate files for identical bytes, while two text frames or two binary frames deduplicate.

### Pitfall 3: Locked `test_deduplication.py` asserts OLD non-dedup behavior
**What goes wrong:** `recorder_tests/test_deduplication.py:259-277` explicitly asserts:
- `idb1.path != idb2.path`
- `req1.path != req2.path`
- `ws1.path != ws2.path`
- `os.listdir(indexeddb) == ["000001.json", "000002.json"]`
**How to avoid:** Update `test_deduplication.py` atomically in the Phase 18 dedup plan to verify the new Phase 18 behavior (`DED-04`, `DED-05`, `DED-06`). **Keep** `test_enable_dedup_is_config_only_no_cli_or_gui_surface` (`test_deduplication.py:390-395`) green — Phase 18 does NOT add `enable_dedup` to `record_cli.py` or `gui.py`.

### Pitfall 4: Silent `tls_security_details` loss on live HTTPS tests
**What goes wrong:** `test_visual_timing_and_metadata.py` ran over `http://127.0.0.1` (no TLS) and unit-tested `_extract_tls_details()` instead of `_snapshot_txn()` or `manifest.jsonl`. That's why `_snapshot_txn()` silently dropping `tls_security_details` shipped unnoticed!
**How to avoid:** Add direct unit tests calling `_snapshot_txn()` + end-to-end `NetworkRecorder` → `PersistenceWorker` → `manifest.jsonl` assertions verifying `tls_security_details` survives into `manifest.jsonl` across `CDP_CORRELATED`, `CDP_ONLY_UNCORRELATED`, `handle_request_finished` Path 2, and `handle_request_failed` Path 2.

### Pitfall 5: Redirect `requestId` reuse & stale `cdp_timing_fps`
**What goes wrong:** On a `302 -> 200` redirect, Chromium reuses `requestId` across hops. Overwriting `self.pending_cdp[request_id]` without removing the old `fp` leaks the old fingerprint in `self.cdp_timing_fps`, and an out-of-order hop 0 `responseReceivedExtraInfo` overwrites hop 1's `Set-Cookie` headers.
**How to avoid:** Call `self._remove_cdp_fp_locked(prev_rec)` on redirect, track `hop_index` on `PendingCDPRecord` and `_active_hop_index` on `active_transactions`, key orphan buffers by `(request_id, hop_index)`, and advance `_cdp_extra_resp_cursor` past hops where `redirectHasExtraInfo is False`.

### Pitfall 6: `AppConfig` & `test_config_honesty.py` churn
**What goes wrong:** Adding unnecessary new fields to `AppConfig` breaks `test_config_honesty.py:124` (`assert len(field_names) in (43, 45)` and `_EXPECTED_COMMITTED_FIELDS`).
**How to avoid:** Do NOT add any `AppConfig` fields in Phase 18. Use existing `enable_dedup` and `enable_cdp`, plus module-level constant `_MAX_PENDING_EXTRA_INFO = 4096` in `network_recorder.py` (matching `_max_finalized_pw_ids = 4096` at `network_recorder.py:424`).

### Pitfall 7: Mis-indented lines in `network_recorder.py`
**What goes wrong:** `network_recorder.py:1921` (`handle_request_finished` Path 2) and `2172` (`handle_request_failed` Path 2) have `tls_security_details=cdp_rec.tls_security_details,` indented at a misaligned column from an earlier patch.
**How to avoid:** Read those exact lines before editing and fix indentation cleanly when adding `response_provenance` and `extra_*` fields.

### Pitfall 8: `pure_cdp_client.py` `request_bodies/` & `enable_dedup` interaction
**What goes wrong:** `pure_cdp_client.py:698-722` calls `storage.predict_request_body_path(...)`, submits `WriteTask("request_body", ...)`, then calls `self.recorder._finalize_txn(txn)` (lines `785`).
**How to avoid:** Because `PureCDPClient` uses the exact same `PersistenceWorker` FIFO queue (`request_body` submitted strictly before `finalize_transaction`), `_req_body_resolved_paths` handles it automatically with **zero edits needed** in `pure_cdp_client.py`. Verify with `recorder_tests/test_pure_cdp_mode.py` plus a unit test simulating two identical large (>64 KiB) `request_body` tasks.

## Code Examples

### Existing `PersistenceWorker` `ws_frame` and `stream_artifact` (already compatible with dedup!)

Verbatim `persistence_worker.py:539-548`:
```python
                if res.ok:
                    frame_snap.payload_file = res.path
                    frame_snap.payload = None
                else:
                    frame_snap.payload_file = None
                    frame_snap.payload = None
                    if not res.required:
                        frame_snap.truncated = True
            self.storage.write_websocket_frame(ws_state_snap, frame_snap)
            return
```

Verbatim `persistence_worker.py:595-605`:
```python
                if res.ok:
                    record[path_field] = res.path
                else:
                    record[path_field] = None
            else:
                record[path_field] = None
            self.storage.append_stream_jsonl(
                stream_name,
                manifest_filename,
                record,
                required=task.required,
            )
            return
```

### Extracting Multi-Value `Set-Cookie` and Blocked/SameSite Metadata (unredacted)

```python
def _extract_set_cookie_list(headers: Dict[str, Any]) -> List[str]:
    """Preserve every Set-Cookie value unredacted from CDP ExtraInfo headers."""
    out: List[str] = []
    for k, v in headers.items():
        if isinstance(k, str) and k.lower() == "set-cookie" and v is not None:
            if isinstance(v, list):
                out.extend(str(item) for item in v)
            else:
                out.extend(line for line in str(v).split("\n") if line)
    return out
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| Dedup only `resources/`, `screenshots/`, `screencast/` (Phase 14) | Extend SHA-256 dedup to `indexeddb/`, `cache_storage_bodies/`, `websocket/` `(sha256, kind)`, and `request_bodies/` with `_req_body_resolved_paths` | Phase 18 (v4.0) | Complete content-addressed dedup across all binary/artifact stores |
| `pending_cdp[request_id]` overwritten flatly without hop tracking | `pending_cdp[request_id]` remains keyed by `request_id` for test compat + `hop_index` & bounded `(request_id, hop_index)` orphan buffers | Phase 18 (v4.0) | Accurate redirect-chain `extraInfo` correlation & zero stale timing fingerprints |
| Only `tls_security_details` parsed (and silently dropped in `_snapshot_txn()`) | `_snapshot_txn()` preserves `tls_security_details`, `response_provenance` (incl. compact timing phases), and `extra_*` wire headers/metadata | Phase 18 (v4.0) | Enables Phase 21 Request Inspector `Headers \| Timing \| TLS` tabs and Phase 22 HAR provenance |

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Chromium emits `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` in hop order per `requestId` (skipping hops where `redirectHasExtraInfo` is `False`). | Pattern 4 (NET-03) | On exotic internal redirects where `ExtraInfo` arrives without a preceding `redirectResponse` flag, cursor alignment could drift for that single `requestId`; mitigate with live Chromium redirect test verifying hop 0 vs hop 1 `Set-Cookie` isolation. |

## Open Questions

1. **Redirect-hop archival on `TransactionState`?**
   - What we know: `NET-03` requires correlating multi-hop redirects and out-of-order `extraInfo` events to the correct `(requestId, hop_index)` without swapping headers.
   - What's unclear: Whether Phase 21 Request Inspector expects only the final hop's `extra_*` headers on `manifest.jsonl` or also a compact `redirect_hops` list inside `response_provenance`.
   - Recommendation: At minimum ensure hop 0's `extraInfo` never overwrites hop 1 (and attach hop `h` strictly to hop `h`). Storing a compact read-only `redirect_hops: List[Dict[str, Any]]` inside `response_provenance` when `hop_index > 0` is tiny, strictly additive, and avoids losing intermediate `302` `Set-Cookie` / `Location` wire headers if Phase 21 wants to show them.

2. **`save_websocket_frame()` dedup scope: global `websocket/` vs per-`ws_id`?**
   - What we know: `DED-05` states "stores one file per `(sha256, kind)` inside `websocket/`, preserving `frame.payload_file`, `size`, and replay compatibility."
   - Recommendation: Deduplicate globally across `websocket/` (`self._dedup_websocket` on `StorageManager`), matching the literal wording of `DED-05` and maximizing savings on reconnects/heartbeats. `RecordingLoader.resolve_path()` handles cross-`ws_id` relative paths inside `websocket/` cleanly.

3. **Zero-byte `request_bodies/` handling:**
   - What we know: `_read_bounded_request_body()` skips empty request bodies normally, though direct callers to `storage.save_request_body("r", b"")` can pass `b""`.
   - Recommendation: Allow `b""` to deduplicate identically to `save_resource()` (`dedup_hits += 1`, `dedup_bytes_saved += 0`).

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All runtime & tests | ✓ | `3.12.10` | — |
| `pytest` (`pytest-recorder.ini`) | Automated verification | ✓ | `9.2.0` | — |
| Playwright + Chromium | Optional live redirect/HTTPS checks | ✓ | `1.65.2` (per `requirements.lock`) | Unit/mock CDP tests |

**Missing dependencies with no fallback:** None.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest 9.2.0` with `pytest-timeout` (`timeout = 60`, `timeout_method = thread`) |
| Config file | `pytest-recorder.ini` (`testpaths = recorder_tests`) |
| Quick run command | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py recorder_tests/test_downloads_and_cdp_reconcile.py recorder_tests/test_visual_timing_and_metadata.py` |
| Full suite command | `python -m pytest -c pytest-recorder.ini -q` |

**Baseline run (this session):** 9-file Phase 18 subset (`test_deduplication.py`, `test_config_honesty.py`, `test_persistence_worker.py`, `test_storage_contract.py`, `test_schema_v3_foundation.py`, `test_downloads_and_cdp_reconcile.py`, `test_visual_timing_and_metadata.py`, `test_pure_cdp_mode.py`, `test_phase5_repo_gates.py`) passed **106 passed in 27.75s** [VERIFIED: terminal run].

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| DED-04 | `indexeddb/` & `cache_storage_bodies/` dedup per isolated subdir, `dedup_hits` / `dedup_bytes_saved` updated, missing-file/symlink safe | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py` | ✅ (update assertions at lines 259-277) |
| DED-05 | `websocket/` dedup keyed `(sha256, kind)` (`txt`/`bin`), zero cross-kind collision, `payload_file` & `size` preserved, 0-byte safe | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py` | ✅ (update + add cross-kind & `ws_frame` worker test) |
| DED-06 | `request_bodies/` dedup + `PersistenceWorker._req_body_resolved_paths` rewrites `txn.post_data_file`; `RecordingLoader.load_request_body()` loads canonical file; failure/overflow still clears `post_data_file` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py recorder_tests/test_persistence_worker.py` | ✅ (update + add end-to-end dedup manifest/replay test) |
| NET-01 | `_snapshot_txn()` preserves `tls_security_details` into `manifest.jsonl` for HTTPS transactions across all CDP paths | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_network_provenance_extrainfo.py` | ❌ Wave 0 |
| NET-02 | Additive `response_provenance` (`remote_ip`, `remote_port`, `protocol`, cache/SW/prefetch/connection fields, compact `timing`) persisted on `TransactionState` & `manifest.jsonl` with `SCHEMA_VERSION == 3` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_network_provenance_extrainfo.py recorder_tests/test_schema_v3_foundation.py` | ❌ Wave 0 |
| NET-03 | Hop-aware `(requestId, hop_index)` correlation, out-of-order `requestWillBeSentExtraInfo` / `responseReceivedExtraInfo`, redirect `302 -> 200` no header swap, multi-value `Set-Cookie`, `headersText`, blocked/SameSite metadata, bounded orphan buffer eviction & clear on drain/reset | unit (+ optional live integration) | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_network_provenance_extrainfo.py` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** Quick targeted `pytest -c pytest-recorder.ini -q <touched test files>`
- **Per wave merge:** Full 9-file Phase 18 subset + `test_correlation_integrity.py` + `test_resource_bounds.py` + `test_replay_loader.py` + `test_replay_matcher_network.py` + `test_har_exporter.py`
- **Phase gate:** Full suite (`python -m pytest -c pytest-recorder.ini -q`) green before `/gsd-verify-work`

### Wave 0 Gaps
- [ ] `recorder_tests/test_network_provenance_extrainfo.py` — covers **NET-01**, **NET-02**, **NET-03** (including `_snapshot_txn()` TLS preservation, `response_provenance` + compact timing phases, out-of-order `extraInfo` before/after base events and after correlation, multi-hop `302 -> 200` redirect isolation with `redirectHasExtraInfo=True/False`, multi-value `Set-Cookie` + `headersText` + `blockedCookies`/SameSite metadata, bounded orphan eviction at `4096`, and cleanup on `seal_and_flush()` / `prepare_next_session()`).
- [ ] Update `recorder_tests/test_deduplication.py` — covers **DED-04**, **DED-05**, **DED-06** (updating old assertions at lines 259-277 while preserving `test_enable_dedup_is_config_only_no_cli_or_gui_surface`).

## Security Domain

`security_enforcement` is `true` in `.planning/config.json`.

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | No auth mechanism in Phase 18 data layer |
| V3 Session Management | no | No web UI session cookies yet (Phase 21) |
| V4 Access Control | no | No network listener in Phase 18 |
| V5 Input Validation | yes | `sanitize_filename_component()`, `_resolve_dedup_hit()` (`\x00`, `\\`, `/`, `..`, `islink`, `realpath` + `commonpath`), `RecordingLoader.resolve_path()`, size caps enforced **before** `hashlib.sha256()` |
| V6 Cryptography | yes | Stdlib `hashlib.sha256` for content-addressed dedup (non-secret integrity digest) |

### Known Threat Patterns for Data Layer

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Symlink / traversal cache poisoning in dedup map | Tampering / Information Disclosure | `_resolve_dedup_hit()` rejects symlinks, `..`, backslashes, drive/absolute paths, and verifies `commonpath([capture_real, cached_real]) == capture_real`; optional `expected_prefix` prevents cross-subdir aliasing. |
| Unbounded orphan `*ExtraInfo` / cursor map memory growth | Denial of Service | Cap `_pending_extra_req` and `_pending_extra_resp` at `_max_pending_extra_info = 4096` (FIFO eviction) and clear all maps in `seal_and_flush()` / `prepare_next_session()`. |
| Accidental redaction of `Set-Cookie` / `Authorization` / `Cookie` | Policy violation | Preserve all wire headers and cookie metadata verbatim unredacted per project data policy. |
| Oversized payload hashing DoS | Denial of Service | Check `max_request_body_size` / `max_ws_frame_size` / `max_resource_size` **before** calling `hashlib.sha256()`. |

## Sources

### Primary (HIGH confidence)
- Direct codebase inspection (this session):
  - `storage.py` (lines 1-1474)
  - `persistence_worker.py` (lines 1-613)
  - `models.py` (lines 1-267)
  - `network_recorder.py` (lines 1-2696)
  - `browser_manager.py` (lines 2100-2200, 2435-2465, 3170-3250, plus CDP grep)
  - `pure_cdp_client.py` (lines 335-385, 670-790)
  - `replay/loader.py` (lines 1-482), `replay/matcher.py` (lines 1-492)
  - `har_exporter.py` (lines 1-120, plus field grep)
  - `config.py` (lines 1-183)
  - `pytest-recorder.ini`
  - `recorder_tests/test_deduplication.py`, `test_config_honesty.py`, `test_phase5_repo_gates.py`, `test_pure_cdp_mode.py`, `test_visual_timing_and_metadata.py`, `test_persistence_worker.py`, `test_storage_contract.py`, `test_schema_v3_foundation.py`, `test_downloads_and_cdp_reconcile.py`, `test_resource_bounds.py`
- `.planning/REQUIREMENTS.md`, `.planning/ROADMAP.md`, `.planning/STATE.md`, `.planning/PROJECT.md`, `.planning/config.json`
- `.planning/research/SUMMARY.md`, `.planning/research/ARCHITECTURE.md`, `.planning/research/PITFALLS.md`
- Verified baseline run: `python -m pytest -c pytest-recorder.ini -q ...` → `106 passed in 27.75s`

### Tertiary (LOW confidence)
- Assumption A1: CDP hop-order emission of `Network.*ExtraInfo` across unusual internal redirects (mitigated by testing a live/mock multi-hop redirect chain).

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — zero new packages, verified Python `3.12.10` / `pytest 9.2.0` / `requirements.lock`
- Architecture: HIGH — every target file, line number, test contract, and lock invariant read directly this session
- Pitfalls: HIGH — root cause of missing TLS (`_snapshot_txn`), `pending_cdp` test coupling, `request_bodies/` causal remap, and locked `test_deduplication.py` assertions all directly verified

**Research date:** 2026-12-25
**Valid until:** 2027-01-24 (stable internal codebase & stdlib/Playwright `1.65.2`)
