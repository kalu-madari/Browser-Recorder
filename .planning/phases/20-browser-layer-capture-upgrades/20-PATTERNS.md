# Phase 20: Browser-Layer Capture Upgrades - Pattern Map

**Mapped:** 2026-12-25
**Files analyzed:** 8 modified files (0 new production files needed)
**Analogs found:** 8 / 8 (all git-tracked source)

> **Line-ending preservation (verified by byte scan):**
> - **LF (`\n`):** `config.py`, `storage_probes.py`, `timing_probes.py`, `persistence_worker.py`, `recorder_tests/*.py`
> - **CRLF (`\r\n`):** `browser_manager.py`, `storage.py`, `resource_classifier.py`
>
> **Do NOT modify:** `storage.py`, `persistence_worker.py`, `models.py`, `pure_cdp_client.py`, or any `gcode` / `gemini_code/` file. Phase 18 already implemented `_DEDUP_STREAM_SUBDIRS` (incl. `"indexeddb"` and `"cache_storage_bodies"`) and the `PersistenceWorker` `"stream_artifact"` 7-tuple contract.

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog (Git-Tracked) | Match Quality | EOL |
|-------------------|------|-----------|------------------------------|---------------|-----|
| `config.py` | config | static/schema | `config.py` (lines 138–181, existing `AppConfig` fields) | exact (self) | LF |
| `storage_probes.py` (`CACHE_STORAGE_SNAPSHOT_JS`, `INDEXEDDB_SNAPSHOT_JS`) | probe / utility | transform (async pull) | `storage_probes.py` (`INDEXEDDB_SNAPSHOT_JS` lines 259–408, `CACHE_STORAGE_SNAPSHOT_JS` lines 411–490) | exact (self) | LF |
| `storage_probes.py` (`INDEXEDDB_HOOK_JS`) | probe / utility | event-driven (prototype hook) | `storage_probes.py` (`WEB_STORAGE_HOOK_JS` lines 11–208) | exact | LF |
| `timing_probes.py` (`WEB_VITALS_OBSERVER_JS`, `TIMING_SNAPSHOT_JS`) | probe / utility | event-driven + transform (push/pull) | `storage_probes.py` (`WEB_STORAGE_HOOK_JS` lines 11–208) + `timing_probes.py` (`TIMING_SNAPSHOT_JS` lines 3–61) | exact | LF |
| `browser_manager.py` (`DOM_SERIALIZER_JS`, bindings, capture handlers) | controller / orchestrator | event-driven + file-I/O (worker queue) | `browser_manager.py` (existing screencast Base64 `2737–2799`, `_on_web_storage_event` `2367–2386`, `_capture_indexeddb` `2416–2483`, `_capture_cache_storage` `2485–2515`, `_capture_timing_snapshot` `2801–2854`) | exact (self) | CRLF |
| `recorder_tests/test_config_honesty.py` | test | verification | `recorder_tests/test_config_honesty.py` (lines 33–81, 128–137) | exact (self) | LF |
| `recorder_tests/test_indexeddb_and_cache_storage.py` | test | unit + integration | `recorder_tests/test_indexeddb_and_cache_storage.py` (lines 71–224) | exact (self) | LF |
| `recorder_tests/test_shadow_dom_and_spa_snapshots.py` | test | unit + integration | `recorder_tests/test_shadow_dom_and_spa_snapshots.py` (lines 125–286) + `recorder_tests/test_dom_and_cleanup.py` (lines 250–285) | exact (self) | LF |
| `recorder_tests/test_visual_timing_and_metadata.py` | test | unit + integration | `recorder_tests/test_visual_timing_and_metadata.py` (lines 136–268) | exact (self) | LF |

---

## Pattern Assignments

### `config.py` (config, static/schema — LF)

**Analog:** `config.py` lines 148–178 (existing v3.0 storage/media/timing flags & caps).

**Core field pattern** (`config.py` lines 152–175):
```python
    enable_web_storage_capture: bool = True
    enable_indexeddb_capture: bool = True
    enable_cache_storage_capture: bool = True
    enable_live_cookies: bool = True
    max_indexeddb_size: int = 25 * 1024 * 1024  # 25 MB
    enable_sse_capture: bool = True
    enable_worker_capture: bool = True
    enable_messaging_capture: bool = True
    enable_webrtc_capture: bool = True
    screenshot_mode: str = "off"  # off | navigation | interaction | interval
    screenshot_format: str = "jpeg"  # jpeg | png
    screenshot_interval_ms: int = 2000
    max_screenshots: int = 100
    max_screenshot_bytes: int = 50 * 1024 * 1024  # 50 MB
    enable_screencast: bool = False
    screencast_format: str = "jpeg"  # jpeg | png
    screencast_quality: int = 70
    screencast_every_nth_frame: int = 2
    max_screencast_frames: int = 500
    max_screencast_bytes: int = 100 * 1024 * 1024  # 100 MB
    enable_timing_capture: bool = True
```

**Apply for Phase 20 (6 additive fields):**
- `enable_cache_storage_bodies: bool = True`
- `max_cache_storage_body_size: int = 2 * 1024 * 1024`
- `max_cache_storage_bytes: int = 25 * 1024 * 1024`
- `enable_indexeddb_mutations: bool = True`
- `max_idb_binary_bytes: int = 2 * 1024 * 1024`
- `max_idb_mutations: int = 1000`

**Constraint:** Do NOT remove or alter `AppConfig.__doc__` tokens checked by `test_appconfig_documents_unredacted_and_l02()` (`unredacted`, `passwords`, `tokens`, `cookies`, `post_data_sha256`, `save_request_bodies=False`, `L-02`, and all 8 `_DEAD_FLAGS` names). Do NOT introduce any redaction/masking flag. Update `recorder_tests/test_config_honesty.py` atomically in the same plan.

---

### `storage_probes.py` (probe / utility, transform + event-driven — LF)

**Analog 1 (CAP-03 `INDEXEDDB_HOOK_JS`):** `storage_probes.py` `WEB_STORAGE_HOOK_JS` (lines 11–208).

**Idempotent install guard + safe `emit` pattern** (`storage_probes.py` lines 11–63):
```javascript
WEB_STORAGE_HOOK_JS = """(() => {
    if (window.__recorder_webStorageHookInstalled) return;
    try {
        Object.defineProperty(window, '__recorder_webStorageHookInstalled', {
            value: true,
            writable: false,
            configurable: false,
            enumerable: false
        });
    } catch (e) {
        return;
    }

    const MAX_VAL_LEN = 65536;
    const MAX_SNAP_LEN = 2097152;

    function truncVal(v) {
        if (v === null || v === undefined) return { value: null, truncated: false };
        const s = String(v);
        if (s.length > MAX_VAL_LEN) {
            return { value: s.slice(0, MAX_VAL_LEN), truncated: true };
        }
        return { value: s, truncated: false };
    }
    ...
    function emit(payload) {
        if (typeof window.record_web_storage === 'function') {
            try {
                window.record_web_storage(payload).catch(() => {});
            } catch (e) {}
        }
    }
```

**Synchronous prototype wrap pattern** (`storage_probes.py` lines 119–144):
```javascript
    if (typeof Storage === 'function' && Storage.prototype) {
        const origSetItem = Storage.prototype.setItem;
        if (typeof origSetItem === 'function') {
            Storage.prototype.setItem = function(key, value) {
                const name = storageName(this);
                let oldRaw = null;
                if (name) {
                    try { oldRaw = this.getItem(key); } catch (e) {}
                }
                const res = origSetItem.call(this, key, value);
                if (name) {
                    const ov = truncVal(oldRaw);
                    const nv = truncVal(value);
                    emit({
                        kind: 'mutation',
                        operation: 'setItem',
                        storage_type: name,
                        origin: getOrigin(),
                        key: String(key),
                        old_value: ov.value,
                        new_value: nv.value,
                        truncated: ov.truncated || nv.truncated
                    });
                }
                return res;
            };
        }
```
Copy this exact structure for `INDEXEDDB_HOOK_JS`:
- Guard property: `window.__recorder_indexedDbHookInstalled` (`writable: false, configurable: false, enumerable: false`)
- Binding call: `window.record_indexeddb_mutation(payload).catch(() => {})` strictly **after** `orig.apply(this, arguments)` returns synchronously (never `await` before calling `orig`, never swallow exceptions thrown by the page's IDB call)
- Wrap: `IDBObjectStore.prototype.{add,put,delete,clear}` and `IDBDatabase.prototype.{createObjectStore,deleteObjectStore}`
- Reuse bounded `safeVal()` with binary summaries only inside hooks (no async `Blob` reads inside hooks)

**Analog 2 (CAP-02 `INDEXEDDB_SNAPSHOT_JS`):** `storage_probes.py` lines 259–408.

**Preserve exact `safeVal` binary summary stubs** (`storage_probes.py` lines 279–294) — required by `test_indexeddb_and_cache_storage.py:211` (`assert rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}`):
```javascript
        if (typeof ArrayBuffer !== 'undefined' && v instanceof ArrayBuffer) {
            return { __type: 'ArrayBuffer', byteLength: v.byteLength };
        }
        if (typeof ArrayBuffer !== 'undefined' && ArrayBuffer.isView(v)) {
            return {
                __type: (v.constructor && v.constructor.name) ? v.constructor.name : 'TypedArray',
                byteLength: v.byteLength
            };
        }
        if (typeof File !== 'undefined' && v instanceof File) {
            return { __type: 'File', name: v.name, byteLength: v.size, type: v.type };
        }
        if (typeof Blob !== 'undefined' && v instanceof Blob) {
            return { __type: 'Blob', byteLength: v.size, type: v.type };
        }
```

**Extend `openReq` / `readStore` in `INDEXEDDB_SNAPSHOT_JS`** (existing lines 346–365):
- Add `openReq.onupgradeneeded = () => { try { openReq.transaction.abort(); } catch (e) {} resolve(null); };` (prevents ghost DB creation)
- Inside `openReq.onsuccess`, immediately attach `db.onversionchange = () => { try { db.close(); } catch (e) {} };`
- Pass 1 (inside `openCursor().onsuccess`): emit the exact summary stub above AND push descriptor into `pendingBinaries` (for `ArrayBuffer`/TypedArray/`DataView`, copy `new Uint8Array(v.buffer, v.byteOffset, v.byteLength).slice()` respecting byte offset/length; for `Blob`/`File`, hold ref for Pass 2). Keep `cursor.continue()` 100% synchronous.
- Pass 2 (after `!cursor` resolves): read `blob.slice(0, maxBinaryBytes).arrayBuffer()`, encode with `0x4000` chunked Base64 (`String.fromCharCode.apply(null, bytes.subarray(i, i + 0x4000))`), and return `binary_artifacts` separately from `databases`.

**Analog 3 (CAP-01 `CACHE_STORAGE_SNAPSHOT_JS`):** `storage_probes.py` lines 411–490.

**Existing entry metadata shape to preserve** (`storage_probes.py` lines 468–476) — required by `test_indexeddb_and_cache_storage.py:217–223`:
```javascript
                entries.push({
                    cache_name: cacheName,
                    url: req.url,
                    method: req.method,
                    status: status,
                    status_text: statusText,
                    headers: headers,
                    content_length: contentLength
                });
```
Add `opaque`, `body_status`, `body_b64` (stripped in Python before persisting manifest JSON!), `body_size`, `body_truncated`, `truncation_reason` using stream-bounded `resp.clone().body.getReader()` + `0x4000` chunked Base64, skipping `resp.type === 'opaque' || resp.type === 'opaqueredirect'`.

---

### `timing_probes.py` (probe / utility, event-driven + transform — LF)

**Analog 1 (`WEB_VITALS_OBSERVER_JS`):** `storage_probes.py` `WEB_STORAGE_HOOK_JS` (lines 11–208) for:
- Non-writable/non-configurable `window.__recorder_webVitalsInstalled` guard
- `emit(payload)` calling `window.record_timing_vitals(payload).catch(() => {})`
- Unload listener pattern (`storage_probes.py` lines 205–206):
```javascript
    window.addEventListener('pagehide', sendUnloadSnapshot, { capture: true, passive: true });
    window.addEventListener('beforeunload', sendUnloadSnapshot, { capture: true, passive: true });
```
Add `document.addEventListener('visibilitychange', ...)` when `document.visibilityState === 'hidden'` as well, with `{ capture: true, passive: true }`.

**Analog 2 (`TIMING_SNAPSHOT_JS`):** `timing_probes.py` lines 3–61.
```javascript
    const raw = [];
    try {
        for (const e of performance.getEntriesByType('navigation')) raw.push(e);
    } catch (e) {}
    try {
        for (const e of performance.getEntriesByType('resource')) raw.push(e);
    } catch (e) {}
```
Expand `TIMING_SNAPSHOT_JS` to also pull buffered/observed entries for `'paint'`, `'largest-contentful-paint'`, `'layout-shift'`, `'longtask'`, `'mark'`, `'measure'` (preferring `window.__recorder_getWebVitals()` when installed, with per-type `try/catch` `performance.getEntriesByType(t)` fallback for pre-existing tabs).

---

### `browser_manager.py` (controller / orchestrator, event-driven + file-I/O via worker queue — CRLF)

**Critical test constraint:** `recorder_tests/test_config_honesty.py:165–167` forbids ANY global `config.<attr>` read inside `BrowserManager` methods. Always read `getattr(self.cfg, ...)`.

#### Imports (`browser_manager.py` lines 16–28)
```python
from network_recorder import NetworkRecorder
from persistence_worker import SubmitResult, WriteTask
from resource_classifier import sanitize_filename_component
from config import AppConfig, config, chrome_user_data_dir, find_chrome_executable
from storage_probes import (
    CACHE_STORAGE_SNAPSHOT_JS,
    INDEXEDDB_SNAPSHOT_JS,
    WEB_STORAGE_HOOK_JS,
    WEB_STORAGE_SNAPSHOT_JS,
)
from stream_probes import MESSAGING_HOOK_JS, WEBRTC_HOOK_JS
from timing_probes import ENV_METADATA_JS, TIMING_SNAPSHOT_JS
from worker_cdp import WorkerCDPRouter
```
Extend with `_sanitize_extension, determine_extension` from `resource_classifier`, `INDEXEDDB_HOOK_JS` from `storage_probes`, and `WEB_VITALS_OBSERVER_JS` from `timing_probes`.

#### `DOM_SERIALIZER_JS` (`browser_manager.py` lines 298–425 — CAP-04)
- **Self-contained invariant:** `recorder_tests/test_dom_and_cleanup.py:262–267` calls `frame.evaluate(DOM_SERIALIZER_JS)` without calling `add_init_script`. All new CSSOM helpers MUST live inside the `DOM_SERIALIZER_JS` IIFE.
- **Shadow root insertion point** (`browser_manager.py` lines 377–385):
```javascript
        // Open shadow roots and newly attached closed shadow roots tracked via WeakMap.
        const sr = node.shadowRoot || (window.__recorder_getShadowRoot ? window.__recorder_getShadowRoot(node) : null);
        if (sr) {
            const mode = node.shadowRoot ? 'open' : 'closed';
            html += '<template shadowrootmode="' + mode + '">';
            for (const child of sr.childNodes) {
                html += serializeNode(child, false);
            }
            html += '</template>';
        }
```
Append serialized `sr.adoptedStyleSheets` inside `<template shadowrootmode="...">` and `document.adoptedStyleSheets` inside `<head>` (or immediately after `<html>` if no `<head>`), plus runtime `<style>` `sheet.cssRules` when live rules exist and static text is empty/differs. Guard every `sheet.cssRules` access with its own `try/catch` (`SecurityError` on cross-origin `<link>`), escape `</style` case-insensitively, enforce per-sheet/total CSSOM byte caps, and never mutate the live DOM or live stylesheets.

#### Session state init & reset (`browser_manager.py` lines 478–485, 657–681)
```python
        self._storage_event_counter = 0
        self._cache_storage_counter = 0
        self._idb_counter = 0
        self._idb_bytes_written = 0
        self._idb_storage_ref = None
```
```python
    def _sync_storage_session_refs(self, storage) -> None:
        if storage is not self._cookie_storage_ref:
            self._cookie_storage_ref = storage
            self._last_cookie_state = {}
        if storage is not self._idb_storage_ref:
            self._idb_storage_ref = storage
            self._idb_bytes_written = 0
```
Add matching state + reset blocks for:
- `_cache_storage_bytes_written = 0`, `_cache_storage_storage_ref = None`
- `_idb_mutation_counter = 0`, `_idb_mutation_truncated_logged = False` (reset when `storage is not self._idb_storage_ref`)

#### Binding & init script registration (`browser_manager.py` lines 1156–1177)
```python
                if getattr(self.cfg, "enable_web_storage_capture", True):
                    self.context.expose_binding("record_web_storage", self._on_web_storage_event)
                    self.context.add_init_script(WEB_STORAGE_HOOK_JS)
```
Copy this exact pattern inside the non-`main_chrome_cdp` branch (line 1100 already returns early for `main_chrome_cdp`; add explicit `self.browser_mode != "main_chrome_cdp"` defense-in-depth checks):
- `enable_indexeddb_capture` AND `enable_indexeddb_mutations` -> `expose_binding("record_indexeddb_mutation", self._on_indexeddb_mutation)` + `add_init_script(INDEXEDDB_HOOK_JS)`
- `enable_timing_capture` -> `expose_binding("record_timing_vitals", self._on_timing_vitals)` + `add_init_script(WEB_VITALS_OBSERVER_JS)`

#### `apply_capabilities()` (`browser_manager.py` lines 1020–1065)
Do NOT alter existing capability key values (`indexeddb`, `cache_storage`, `shadow_dom`, `timing`) — asserted verbatim in `test_web_storage_and_cookies.py:82–111`, `test_shadow_dom_and_spa_snapshots.py:107–123`, `test_visual_timing_and_metadata.py:96–118`, and `test_pure_cdp_mode.py:44–65`.

#### Base64 decode + byte-cap + `"stream_artifact"` pattern (CAP-01 & CAP-02)
**Exact analog:** `browser_manager.py` lines 2737–2799 (screencast handler):
```python
        b64_data = event.get("data")
        if not isinstance(b64_data, str) or not b64_data:
            logger.debug("Empty/non-string screencast frame data for %s", page_id)
            return
        try:
            raw_bytes = base64.b64decode(b64_data, validate=True)
        except (binascii.Error, ValueError) as exc:
            logger.debug("Invalid base64 screencast frame for %s: %s", page_id, exc)
            return
        if not raw_bytes:
            return
        ...
        self.recorder.submit_storage_task(
            WriteTask(
                kind="stream_artifact",
                payload=(
                    "screencast",
                    "screencast",
                    artifact_name,
                    raw_bytes,
                    "screencast.jsonl",
                    record,
                    "file_path",
                ),
                estimated_bytes=len(raw_bytes) + 256,
                required=False,
            )
        )
```
Note:
- `binascii` and `base64` are already imported at `browser_manager.py:6–7`.
- For **Cache Storage (CAP-01)**:
  1. Increment `self._cache_storage_counter` **once per snapshot** (locked by `test_gui_v3_controls.py:194–196`).
  2. Strip `body_b64` from every entry dict before emitting the summary row first via `self._submit_stream_event("cache_storage", "cache_storage.jsonl", record, required=False)` (preserves `cs_rows[0]["entries"][0]`).
  3. For each non-opaque decoded body within `max_cache_storage_bytes` (checked against `self._cache_storage_bytes_written`), derive `ext = _sanitize_extension(determine_extension(url, content_type, "")) or ".bin"`, build synthetic name `f"{eid}_{idx:04d}{ext}"`, and submit `WriteTask(kind="stream_artifact", payload=("cache_storage", "cache_storage_bodies", artifact_name, raw_bytes, "cache_storage.jsonl", body_rec, "body_path"), estimated_bytes=len(raw_bytes) + 256, required=False)`.
- For **IndexedDB (CAP-02)**:
  1. Strip `binary_artifacts` before `json.dumps(snap)` so snapshot JSON never embeds Base64.
  2. Submit `f"{idb_id}.json"` FIRST via `"stream_artifact"` (`subdir="indexeddb"`, `manifest_filename="indexeddb.jsonl"`, `path_field="artifact_path"`), preserving `idb_rows[0]["artifact_path"]`.
  3. For each binary artifact within `max_indexeddb_size` (combined counter `self._idb_bytes_written`), submit synthetic name `f"{idb_id}_bin_{idx:04d}.bin"` via `"stream_artifact"` (`subdir="indexeddb"`, `manifest_filename="indexeddb.jsonl"`, `path_field="artifact_path"`).

#### Binding event handler pattern (CAP-03 `_on_indexeddb_mutation` & CAP-05 `_on_timing_vitals`)
**Exact analog:** `browser_manager.py` `_on_web_storage_event` (lines 2367–2386):
```python
    def _on_web_storage_event(self, source, payload) -> None:
        if not self.running or not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_web_storage_capture", True):
            return
        if not isinstance(payload, dict):
            return
        page = source.get("page") if isinstance(source, dict) else None
        page_id = getattr(page, "_page_id", "unknown") if page is not None else "unknown"
        import datetime
        with self.recorder.lock:
            self._storage_event_counter += 1
            eid = f"wst-{self._storage_event_counter:06d}"
        record = dict(payload)
        record["event_id"] = eid
        record["page_id"] = page_id
        record["timestamp"] = datetime.datetime.now().isoformat()
        self._submit_stream_event("web_storage", "web_storage.jsonl", record, required=False)
```
Copy for `_on_indexeddb_mutation` (adding `_sync_storage_session_refs(storage)` + `max_idb_mutations` single-marker cap) and `_on_timing_vitals` (routing entries through the shared timing dedup logic from `_capture_timing_snapshot()` at lines 2824–2854).

#### Timing deduplication (`browser_manager.py` lines 2824–2835)
```python
        seen = self._seen_timing_keys.setdefault(page_id, set())
        new_entries = []
        for entry in snap["entries"]:
            if not isinstance(entry, dict):
                continue
            key = (entry.get("entryType"), entry.get("name"), entry.get("startTime"))
            if key in seen:
                continue
            seen.add(key)
            new_entries.append(entry)
```
Expand `key` with type-specific discriminators (e.g., `(entry.get("entryType"), entry.get("name"), entry.get("startTime"), entry.get("duration"), entry.get("value"), entry.get("hadRecentInput"))`) so distinct `layout-shift` entries (`name == ""`) or concurrent `mark`/`measure` events are not collapsed. Extract a small helper `_submit_timing_entries(page_id, origin, reason, entries, truncated)` reused by both `_capture_timing_snapshot()` and `_on_timing_vitals()`.

---

### Locked Test Contract Updates (`recorder_tests/*.py` — LF)

1. **`recorder_tests/test_config_honesty.py`** (lines 33–81, 128–137):
   - Add the 6 new `AppConfig` field names to `_EXPECTED_COMMITTED_FIELDS` and update `assert len(field_names) in (43, 45)` to `(49, 51)`.
2. **`recorder_tests/test_indexeddb_and_cache_storage.py`** (lines 71–224):
   - Keep existing `test_indexeddb_max_size_cap_enforced_without_dangling_artifact` and `test_live_indexeddb_and_cache_storage_capture` assertions passing verbatim (incl. line 211 exact `rec_val["raw"]` dict and lines 217–223 `cs_rows[0]["entries"][0]`).
   - Add tests for CAP-01 (non-opaque body saved to `cache_storage_bodies/`, dedup, opaque `no-cors` skipped, per-entry & total caps), CAP-02 (`ArrayBuffer`, TypedArray subarray offset, `Blob`/`File` > 64 KiB via post-cursor second pass, chunked Base64, caps), and CAP-03 (`INDEXEDDB_HOOK_JS` mutations, `onversionchange`/`onupgradeneeded` guards, `max_idb_mutations` single marker).
   - Follow local helper pattern: `_ThreadingHTTPServer(("127.0.0.1", 0), ...)`, `_wait_ready(ctrl_q)`, `_read_jsonl()`, `finalize_capture_session(...)`, `tmp_path` isolation (never touch real profiles or `captures/`).
3. **`recorder_tests/test_shadow_dom_and_spa_snapshots.py`** (lines 125–286):
   - Preserve existing DOM-05/DOM-06 tests. Add CAP-04 unit/integration tests for `document.adoptedStyleSheets`, open & closed `shadowRoot.adoptedStyleSheets`, dynamic `<style>` `sheet.insertRule()`, `</style` breakout escaping, byte cap, cross-origin `SecurityError` caught cleanly, and zero live DOM mutation.
   - Verify direct `frame.evaluate(DOM_SERIALIZER_JS)` without `add_init_script` (matching `test_dom_and_cleanup.py:262–267`).
4. **`recorder_tests/test_visual_timing_and_metadata.py`** (lines 136–268):
   - Watch line 263: `assert len(tm_rows) == 1`. Late Web Vitals (`largest-contentful-paint`, `paint`, `layout-shift`) may legitimately flush on `stop` after the `load` snapshot; verify live and update the assertion to check zero duplicate entry keys across all rows + repeat `capture_meta` adding 0 duplicates if needed.
   - Add CAP-05 tests triggering and verifying all 6 entry types (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) flushed before Stop/unload.

---

## Shared Patterns

### `PersistenceWorker` `"stream_artifact"` 7-Tuple Contract
**Source:** `persistence_worker.py` lines 554–605 (DO NOT MODIFY)
**Apply to:** CAP-01 (`cache_storage_bodies`), CAP-02 (`indexeddb`)
```python
        if kind == "stream_artifact":
            (
                stream_name,
                subdir,
                artifact_name,
                raw_bytes,
                manifest_filename,
                record_dict,
                path_field,
            ) = payload
```
- `subdir` MUST be in `_DEDUP_STREAM_SUBDIRS` (`storage.py:23–25`: `frozenset({"screenshots", "screencast", "indexeddb", "cache_storage_bodies"})`).
- `StorageManager.save_stream_artifact()` does **NOT** enforce per-stream byte caps internally — callers MUST enforce per-entry and session-total caps before calling `submit_storage_task()`.

### Windows-Safe Artifact Naming & Extension Sanitization
**Source:** `resource_classifier.py` lines 16–107 (DO NOT MODIFY)
**Apply to:** CAP-01 (`cache_storage_bodies`), CAP-02 (`indexeddb`)
- Never embed raw URLs, cache names, DB names, or store names in filenames.
- Use sequential synthetic names: `f"{eid}_{idx:04d}{ext}"` (with `ext = _sanitize_extension(determine_extension(url, content_type, "")) or ".bin"`) and `f"{idb_id}_bin_{idx:04d}.bin"`.

### Stream Event JSONL Submission
**Source:** `browser_manager.py` lines 2895–2910
**Apply to:** CAP-01 summary row, CAP-03 mutation rows, CAP-05 timing rows
- Call `self._submit_stream_event(stream_name, filename, record, required=False)` — handles byte estimation and `WriteTask(kind="stream_jsonl", ...)` submission.

### Pure-CDP Exclusion Gate (`main_chrome_cdp`)
**Source:** `browser_manager.py` lines 1024–1033, 1100–1102; verified by `recorder_tests/test_pure_cdp_mode.py` lines 27–65
**Apply to:** All new init scripts & bindings (`INDEXEDDB_HOOK_JS`, `WEB_VITALS_OBSERVER_JS`, `record_indexeddb_mutation`, `record_timing_vitals`)
- Gate strictly behind `self.browser_mode != "main_chrome_cdp"`.

### Lock-Free Counter Snapshot (`get_stream_counters`)
**Source:** `browser_manager.py` lines 524–539; verified by `recorder_tests/test_gui_v3_controls.py:194–205`
**Apply to:** Any counter touched in CAP-01/CAP-03/CAP-05
- Never acquire `recorder.lock` in `get_stream_counters()`. Keep `_cache_storage_counter` incrementing exactly once per Cache Storage snapshot.

### Non-Global Config Access (`self.cfg`)
**Source:** `recorder_tests/test_config_honesty.py` lines 165–170
**Apply to:** All new `BrowserManager` methods
- Read `getattr(self.cfg, "<field>", <default>)` — never reference module-global `config.<field>`.

---

## No Analog Found

| File / Piece | Role | Data Flow | Reason |
|--------------|------|-----------|--------|
| None | — | — | All 8 modified files and every JS/Python sub-pattern have direct exact analogs in the repository. For Web API nuances (opaque `no-cors`, post-cursor `Blob.arrayBuffer()`, `0x4000` chunked Base64, `SecurityError` on cross-origin `cssRules`, buffered `PerformanceObserver`), use the empirically verified code examples in `20-RESEARCH.md`. |

## Metadata

**Analog search scope:** repo root (`config.py`, `storage_probes.py`, `timing_probes.py`, `browser_manager.py`, `persistence_worker.py`, `storage.py`, `resource_classifier.py`) and `recorder_tests/` (`test_config_honesty.py`, `test_indexeddb_and_cache_storage.py`, `test_shadow_dom_and_spa_snapshots.py`, `test_visual_timing_and_metadata.py`, `test_dom_and_cleanup.py`, `test_gui_v3_controls.py`, `test_pure_cdp_mode.py`, `test_web_storage_and_cookies.py`).
**Files scanned:** 15 (all verified git-tracked via `git ls-files`).
**Pattern extraction date:** 2026-12-25
