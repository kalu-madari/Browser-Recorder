# Phase 18: Data Layer — Extended Dedup, `extraInfo`/Provenance & TLS Fix - Pattern Map

**Mapped:** 2026-12-25
**Files analyzed:** 7 (5 modified source, 1 modified test, 1 new test)
**Analogs found:** 7 / 7

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `storage.py` (modify) | service (persistence) | file-I/O | `storage.py` (`save_resource` lines 443-526, `save_stream_artifact` lines 826-925, `_resolve_dedup_hit` lines 404-441) | exact (self) |
| `persistence_worker.py` (modify) | service (async worker) | event-driven / batch file-I/O | `persistence_worker.py` (`_req_body_path_status` lines 100-101, 134-142, 322-324, 454-478) | exact (self) |
| `models.py` (modify) | model | transform / serialization | `models.py` (`TransactionState` lines 108-156) | exact (self) |
| `network_recorder.py` (modify) | service (correlation state machine) | event-driven | `network_recorder.py` (`_extract_tls_details` lines 36-52, `_finalized_pw_ids` lines 489-490 & 646-652, `_snapshot_txn` lines 234-288) | exact (self) |
| `browser_manager.py` (modify) | adapter (browser event thread) | event-driven | `browser_manager.py` (`_attach_cdp_session` lines 2110-2165, `_on_cdp_request` lines 3205-3220) | exact (self) |
| `recorder_tests/test_deduplication.py` (modify) | test | unit / file-I/O | `recorder_tests/test_deduplication.py` (lines 60-90, 245-400, 405-456) + `recorder_tests/test_persistence_worker.py` (lines 128-195) | exact (self) |
| `recorder_tests/test_network_provenance_extrainfo.py` (new) | test | unit / event-driven | `recorder_tests/test_correlation_integrity.py` (lines 1-90) + `recorder_tests/test_downloads_and_cdp_reconcile.py` (lines 740-785) | role-match |

> **Tracked-source gate:** All 7 analog/target source files confirmed git-tracked via `git ls-files`.
> **Out-of-scope / untouched:** `config.py` (`AppConfig`), `replay/`, `har_exporter.py`, `pure_cdp_client.py`, `gui.py`, `record_cli.py`, and `gcode` / `gemini_code/`.

---

## Pattern Assignments

### `storage.py` (service, file-I/O) — DED-04, DED-05, DED-06

**Analog:** `storage.py` (`_DEDUP_STREAM_SUBDIRS` line 23, `StorageManager.__init__` lines 111-114, `_resolve_dedup_hit` lines 404-441, `save_resource` lines 443-526, `save_stream_artifact` lines 884-922)

**Stream subdir constant pattern** (`storage.py:23`):
```python
_DEDUP_STREAM_SUBDIRS = frozenset({"screenshots", "screencast"})
```
Extend to include `"indexeddb"` and `"cache_storage_bodies"`. `save_stream_artifact()` (`storage.py:884-922`) already reads `_DEDUP_STREAM_SUBDIRS` and isolates per-subdir maps via `self._dedup_stream_artifacts.setdefault(safe_subdir, {})`:
```python
        dedup_enabled = bool(self.cfg.enable_dedup) and (safe_subdir in _DEDUP_STREAM_SUBDIRS)
        if dedup_enabled:
            digest = hashlib.sha256(raw_bytes).hexdigest()
            with self.lock:
                dedup_map = self._dedup_stream_artifacts.setdefault(safe_subdir, {})
                hit_rel = self._resolve_dedup_hit(dedup_map, digest, len(raw_bytes))
                if hit_rel is not None:
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=hit_rel,
                            required=required,
                            bytes_written=len(raw_bytes),
                            sha256=digest,
                        )
                    )
```

**Isolated dedup map initialization** (`storage.py:111-114`):
```python
        self._dedup_resources: Dict[str, str] = {}
        self._dedup_stream_artifacts: Dict[str, Dict[str, str]] = {}
        self.dedup_hits: int = 0
        self.dedup_bytes_saved: int = 0
```
Add `self._dedup_request_bodies: Dict[str, str] = {}` and `self._dedup_websocket: Dict[str, str] = {}` right next to `self._dedup_resources`.

**Canonical dedup check-then-write pattern** (copy from `save_resource`, `storage.py:456-505`):
1. Validate sequence/inputs and enforce size cap **before** calling `hashlib.sha256(...)`.
2. When `self.cfg.enable_dedup` is True: compute digest (for WebSocket: `f"{hashlib.sha256(payload).hexdigest()}:{'txt' if is_text else 'bin'}"`), acquire `self.lock`, call `self._resolve_dedup_hit(dedup_map, key, len(data))`.
3. On hit: return `StorageWriteResult(ok=True, path=hit_rel, required=True, bytes_written=len(data), sha256=digest)` via `self._record_write_result(...)` without disk I/O.
4. On miss: write atomically with `_write_bytes_atomic_chunked(filepath, data)`, store `dedup_map[key] = rel_path`, return `StorageWriteResult` via `self._record_write_result(...)`.
5. Keep `self.lock` authoritative for `dedup_hits` / `dedup_bytes_saved` (already enforced inside `write_session_info`, `storage.py:1162-1164`).

**Target methods:**
- `save_request_body(self, req_id: str, body: bytes)` (`storage.py:528-561`): keep `len(body) > self.cfg.max_request_body_size` check first, apply `self._dedup_request_bodies` keyed by `sha256`.
- `save_websocket_frame(self, ws_id: str, sequence: int, payload: bytes, is_text: bool)` (`storage.py:1212-1260`): keep sequence and `max_ws_frame_size` checks first, apply `self._dedup_websocket` keyed by `f"{sha256}:{'txt' if is_text else 'bin'}"`.
- Optional defense-in-depth on `_resolve_dedup_hit` (`storage.py:404-441`): keyword-only `expected_prefix: Optional[str] = None` ensuring `cached_rel.startswith(expected_prefix)`.

**Error handling pattern** (`storage.py:495-505`, `550-560`, `1249-1259`):
```python
        except Exception as e:
            logger.error(f"Failed to save request body {filename}: {e}")
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=rel_path,
                        error=f"Failed to save request body {filename}: {e}",
                        required=True,
                    )
                )
```

---

### `persistence_worker.py` (service, event-driven / batch file-I/O) — DED-06

**Analog:** `persistence_worker.py` (`self._req_body_path_status` reconciliation pattern at lines 100-101, 134-142, 322-324, 454-478)

**Shared state initialization pattern** (`persistence_worker.py:98-101`):
```python
        # Worker-local causal cache: seq -> (ResourceRecord | None, body_status)
        self._staged_resources: Dict[int, Tuple[Optional[ResourceRecord], str]] = {}
        # Shared under self._cond: predicted rel_path -> failure/skip status string
        self._req_body_path_status: Dict[str, str] = {}
```
Add `self._req_body_resolved_paths: Dict[str, str] = {}` guarded by `self._cond`.

**Causal producer/consumer reconciliation pattern** (`persistence_worker.py:454-479`):
```python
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
Extend:
- In `"request_body"`: `elif res.path and res.path != rel_path:` store `self._req_body_resolved_paths[rel_path] = res.path` under `self._cond` (strictly after `save_request_body` returns — never hold `self._cond` during `StorageManager` calls).
- In `"finalize_transaction"`: pop both `req_status` and `resolved_path` under `self._cond`; keep `req_status in _FAILED_REQ_BODY_STATUSES` branch first, else `if resolved_path is not None: txn.post_data_file = resolved_path`.
- In `drain_and_stop()` (`persistence_worker.py:322-324`): clear `self._req_body_resolved_paths.clear()` alongside `self._req_body_path_status.clear()`.

**Already compatible (no edits needed):**
- `"ws_frame"` (`persistence_worker.py:539-548`) already assigns `frame_snap.payload_file = res.path`.
- `"stream_artifact"` (`persistence_worker.py:595-605`) already assigns `record[path_field] = res.path`.

---

### `models.py` (model, transform / serialization) — NET-02, NET-03

**Analog:** `models.py` (`SCHEMA_VERSION` line 6, `TransactionState` lines 108-156)

**Additive optional fields pattern** (`models.py:6`, `145-156`):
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

    def to_dict(self) -> dict:
        d = asdict(self)
        return d
```
Keep `SCHEMA_VERSION = 3`. Append additive optional fields with safe defaults:
- `extra_request_headers: Dict[str, str] = field(default_factory=dict)`
- `extra_response_headers: Dict[str, str] = field(default_factory=dict)`
- `extra_response_status_code: Optional[int] = None`
- `extra_response_headers_text: Optional[str] = None`
- `extra_request_metadata: Optional[Dict[str, Any]] = None`
- `extra_response_metadata: Optional[Dict[str, Any]] = None`
- `response_provenance: Optional[Dict[str, Any]] = None`

---

### `network_recorder.py` (service, event-driven) — NET-01, NET-02, NET-03

**Analogs (all inside `network_recorder.py`):**
- Extractor helper pattern: `_extract_tls_details(resp)` (`network_recorder.py:36-52`)
- Pending record dataclass: `PendingCDPRecord` (`network_recorder.py:54-83`)
- Snapshot copy pattern: `_snapshot_txn(txn)` (`network_recorder.py:234-288`)
- Bounded FIFO dict eviction: `_max_finalized_pw_ids` / `_finalized_pw_ids` (`network_recorder.py:489-490`, `646-652`)
- Fingerprint cleanup helper: `_remove_cdp_fp_locked(cdp_rec)` (`network_recorder.py:1354-1360`)

**Extractor helper pattern** (`network_recorder.py:36-52`):
```python
def _extract_tls_details(resp: dict) -> Optional[Dict[str, Any]]:
    """Extract compact TLS security details from a CDP Network.responseReceived response."""
    if not isinstance(resp, dict):
        return None
    sec = resp.get("securityDetails")
    if not isinstance(sec, dict) or not sec:
        return None
    return {
        "protocol": sec.get("protocol"),
        "cipher": sec.get("cipher"),
        "keyExchange": sec.get("keyExchange"),
        "issuer": sec.get("issuer"),
        "subjectName": sec.get("subjectName"),
        "validFrom": sec.get("validFrom"),
        "validTo": sec.get("validTo"),
    }
```
Follow this exact `isinstance(x, dict)` defensive style for `_extract_compact_cdp_timing(timing)`, `_extract_response_provenance(resp)`, and `_extract_set_cookie_list(headers)`.

**`_snapshot_txn()` critical fix pattern** (`network_recorder.py:234-288`):
Lines 280-287 currently stop at `collision_candidates=(...)` and omit `tls_security_details`. Deep-copy all nullable dict fields using `copy.deepcopy(x) if x is not None else None` (matching `initiator` at line 264) and shallow-copy header dicts with `dict(x) if x else {}` (matching `request_headers` at line 253).

**Bounded FIFO eviction pattern** (`network_recorder.py:489-490`, `646-652`):
```python
        self._max_finalized_pw_ids: int = 4096
        self._finalized_pw_ids: Dict[str, None] = {}
```
```python
    def _mark_pw_finalized(self, pw_id: str) -> None:
        """Record a finalized pw_id (bounded FIFO) while holding self.lock."""
        if pw_id in self._finalized_pw_ids:
            return
        if len(self._finalized_pw_ids) >= self._max_finalized_pw_ids:
            del self._finalized_pw_ids[next(iter(self._finalized_pw_ids))]
        self._finalized_pw_ids[pw_id] = None
```
Mirror this for `_max_pending_extra_info = 4096` with `_pending_extra_req` and `_pending_extra_resp` keyed by `(request_id, hop_index)`.

**Keep `self.pending_cdp` keyed by `request_id`:** Tests assert `recorder.pending_cdp["cdp-1"]` directly (`recorder_tests/test_downloads_and_cdp_reconcile.py:757`). Track hop state via `_cdp_cur_hop`, `_cdp_extra_req_cursor`, `_cdp_extra_resp_cursor`, `_active_hop_index`, and `PendingCDPRecord.hop_index`.

**Complete cleanup sites** (clear new maps/pop `_active_hop_index` alongside existing map cleanup):
- `seal_and_flush()` (`network_recorder.py:734`, `820-828`)
- `prepare_next_session()` (`network_recorder.py:900-915`)
- `handle_page_close()` (`network_recorder.py:935-967`)
- `handle_request_finished()` Path 1 (`network_recorder.py:1889`)
- `handle_request_failed()` Path 1 (`network_recorder.py:2142`)

**All `TransactionState(` construction sites requiring propagation:**
- `_snapshot_txn()` (`network_recorder.py:248`) — **critical NET-01 fix**
- `seal_and_flush()` pending_cdp orphan (`network_recorder.py:746`)
- `_build_cdp_only_txn()` (`network_recorder.py:1376`)
- `attach_cdp_loading_finished()` `CDP_ONLY_FAILED` (`network_recorder.py:1517`)
- `handle_response()` `CDP_CORRELATED` (`network_recorder.py:1756`) — also set `self._active_hop_index[cdp_id] = cdp_rec.hop_index`
- `handle_request_finished()` Path 2 `CDP_CORRELATED` (`network_recorder.py:1921`) — note misaligned `tls_security_details` at line **1933**; fix indentation while adding fields
- `handle_request_failed()` Path 2 `CDP_CORRELATED` (`network_recorder.py:2172`) — note misaligned `tls_security_details` at line **2183**; fix indentation while adding fields
*(PW-only sites at lines 781, 1099, 1991, 2208, 2231 keep dataclass defaults.)*

**Redirect `fp` cleanup** (`network_recorder.py:1079`, `1354-1360`): Call `self._remove_cdp_fp_locked(prev_rec)` before replacing `self.pending_cdp[request_id] = record` on a redirect hop.

---

### `browser_manager.py` (adapter, event-driven) — NET-03

**Analog:** `browser_manager.py` (`_attach_cdp_session` lines 2110-2165, `_on_cdp_request` lines 3205-3220)

**CDP subscription pattern** (`browser_manager.py:2115-2124`):
```python
            cdp = self.context.new_cdp_session(page)
            self.cdp_sessions[page_id] = cdp
            cdp.on("Network.requestWillBeSent", lambda event: self._on_cdp_request(event, page_id))
            cdp.on("Network.responseReceived", lambda event: self.recorder.attach_cdp_response(event))
            cdp.on(
                "Network.loadingFinished",
                lambda event: self.recorder.attach_cdp_loading_finished(
                    event.get("requestId"),
                    encoded_data_length=event.get("encodedDataLength"),
                ),
            )
```
Add `Network.requestWillBeSentExtraInfo` and `Network.responseReceivedExtraInfo` lambdas forwarding directly to `self.recorder.attach_cdp_request_extra_info(event)` and `self.recorder.attach_cdp_response_extra_info(event)`.

**Redirect guard fix** (`browser_manager.py:3205-3214`):
```python
    def _on_cdp_request(self, event, page_id):
        req = event.get("request", {})
        url = req.get("url")
        method = req.get("method")
        initiator = event.get("initiator")
        request_id = event.get("requestId")
        if url and initiator and request_id:
            self.recorder.attach_cdp_request(url, method, request_id, initiator, event, page_id)
```
Change line `3211` to `if url and request_id:` and pass `initiator or {}` so redirect events lacking `initiator` are not dropped.

---

### `recorder_tests/test_deduplication.py` (test, unit / file-I/O) — DED-04, DED-05, DED-06

**Analog:** `recorder_tests/test_deduplication.py` (lines 60-90, 245-400, 405-456) and `recorder_tests/test_persistence_worker.py` (`test_request_body_failure_clears_dangling_post_data_file` lines 128-195)

**Spy zero-disk-write pattern** (`recorder_tests/test_deduplication.py:70-76`):
```python
        with mock.patch.object(
            storage_mod,
            "_write_bytes_atomic_chunked",
            wraps=storage_mod._write_bytes_atomic_chunked,
        ) as spy_write:
            r2 = storage.save_resource(2, payload, ".css")
            assert spy_write.call_count == 0
```
**Update required:** Lines `259-277` explicitly assert OLD non-dedup behavior (`idb1.path != idb2.path`, `req1.path != req2.path`, `ws1.path != ws2.path`). Update to verify DED-04 (`indexeddb/` + `cache_storage_bodies/`), DED-05 (`websocket/` keyed by `(sha256, kind)` with cross-kind non-collision & 0-byte handling), and DED-06 (`request_bodies/` dedup + `PersistenceWorker._req_body_resolved_paths` + `RecordingLoader.load_request_body()`). **Keep** `test_enable_dedup_is_config_only_no_cli_or_gui_surface` (`test_deduplication.py:390-395`) passing untouched.

**`RecordingLoader` round-trip verification pattern** (`recorder_tests/test_deduplication.py:428-438`):
```python
    loader = RecordingLoader(str(cap_dir))
    txns = list(loader.iter_transactions())
    assert len(txns) == 2
    assert txns[0]["resource"]["file_path"] == txns[1]["resource"]["file_path"] == "resources/000001.js"
    assert loader.load_response_body(txns[0]) == shared_body
```
Mirror with `loader.load_request_body(txn)` for DED-06.

---

### `recorder_tests/test_network_provenance_extrainfo.py` (new test, unit / event-driven) — NET-01, NET-02, NET-03

**Analog:** `recorder_tests/test_correlation_integrity.py` (lines 1-90) and `recorder_tests/test_downloads_and_cdp_reconcile.py` (lines 740-785)

**Imports & fixture pattern** (`recorder_tests/test_correlation_integrity.py:1-37`):
```python
from conftest import FakeFrame, FakePage, FakeRequest, FakeResponse
from config import AppConfig
from models import BodyStatus, SCHEMA_VERSION
from network_recorder import NetworkRecorder
from storage import StorageManager


def _make_recorder(capture_dir: str, gui_queue, *, failure_window: float = 2.0):
    cfg = AppConfig()
    storage = StorageManager(capture_dir, cfg=cfg)
    recorder = NetworkRecorder(
        storage,
        gui_queue,
        cfg=cfg,
        drain_timeout=0.05,
        failure_group_window_sec=failure_window,
    )
    recorder.start_recording()
    return recorder, storage, cfg
```
Mark tests `@pytest.mark.unit`. Reuse `_read_manifest()` (`flush_persistence()` + JSONL parse) and `FakePage`/`FakeFrame`/`FakeRequest`/`FakeResponse` from `conftest.py`.

---

## Shared Patterns

### Lock Ordering (Cross-cutting: `storage.py`, `persistence_worker.py`, `network_recorder.py`)
- `StorageManager`: guard dedup maps and counters with `self.lock` (`threading.RLock`).
- `PersistenceWorker`: guard `_queue`, `_req_body_path_status`, and `_req_body_resolved_paths` with `self._cond`; **never** hold `self._cond` while calling any `StorageManager` method (`persistence_worker.py:7-8`).
- `NetworkRecorder`: guard all CDP/PW correlation maps and hop/orphan dicts with `self.lock`; submit `WriteTask`s strictly outside `self.lock`.

### Size Cap Before Hashing (Cross-cutting: `storage.py`)
- Check `max_resource_size`, `max_request_body_size`, and `max_ws_frame_size` **before** calling `hashlib.sha256(...)`.

### Unredacted Data Policy (Cross-cutting: `models.py`, `network_recorder.py`)
- Preserve raw `extra_request_headers`, `extra_response_headers` (including newline-joined `Set-Cookie`), `set_cookie_list`, `headersText`, `associatedCookies`, `blockedCookies`, and `exemptedCookies` verbatim without masking or redacting.

### `SCHEMA_VERSION = 3` Compatibility (Cross-cutting: `models.py`, `network_recorder.py`, tests)
- All new `TransactionState` fields are optional with backward-compatible defaults (`dict` / `None`). Do not bump `SCHEMA_VERSION`.

### Bounded Buffers & Lifecycle Reset (Cross-cutting: `network_recorder.py`, `persistence_worker.py`)
- Mirror `_max_finalized_pw_ids = 4096` FIFO eviction idiom for `_pending_extra_req` and `_pending_extra_resp`.
- Clear all new per-session maps in `seal_and_flush()` and `prepare_next_session()` (`network_recorder.py`) and `drain_and_stop()` (`persistence_worker.py`).

---

## No Analog Found

None — every new helper, field, dedup path, and test follows an existing verified pattern in the same module or sibling test file.

## Metadata

**Analog search scope:** `storage.py`, `persistence_worker.py`, `models.py`, `network_recorder.py`, `browser_manager.py`, `recorder_tests/`
**Files scanned:** 10
**Pattern extraction date:** 2026-12-25
