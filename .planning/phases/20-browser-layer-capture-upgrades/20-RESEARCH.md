# Phase 20: Browser-Layer Capture Upgrades - Research

**Researched:** 2026-12-25
**Domain:** Chromium/Playwright browser-layer JS probes (`Cache Storage` bodies, `IndexedDB` binary payloads & live mutations, read-only `adoptedStyleSheets`/CSSOM serialization, buffered Web Vitals)
**Confidence:** HIGH

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| CAP-01 | Upgrade `CACHE_STORAGE_SNAPSHOT_JS` to capture bounded non-opaque response bodies into `cache_storage_bodies/` via `PersistenceWorker` `"stream_artifact"` (skipping opaque `no-cors` responses and enforcing configurable per-entry/total caps with `truncated` flags). | `storage.py:23-25` already includes `"cache_storage_bodies"` in `_DEDUP_STREAM_SUBDIRS` (Phase 18-01). Chromium `159.0.8154.6` empirical probe confirmed opaque `no-cors` entries return `{type: 'opaque', status: 0, bodyNull: true}`. Stream-capped `resp.clone().body.getReader()` + chunked `0x4000` Base64 + `PersistenceWorker` `"stream_artifact"` fits existing architecture with zero `storage.py` or `persistence_worker.py` edits. |
| CAP-02 | Upgrade `IndexedDB` capture to export bounded binary record values (`ArrayBuffer`, TypedArray, `Blob`, `File`) via a second post-cursor read pass (avoiding `TransactionInactiveError`) and chunked Base64 encoding to `PersistenceWorker` `"stream_artifact"`. | `storage.py:23-25` already deduplicates `"indexeddb"`. Chromium `159.0.8154.6` empirical probe verified post-cursor `Blob.arrayBuffer()` + `0x4000` chunked Base64 on 70,000 bytes (exact byte match, zero `TransactionInactiveError`, zero `RangeError`). Flagged existing exact-equality test `test_indexeddb_and_cache_storage.py:211` so planner keeps `rec_val["raw"]` unchanged or updates the test atomically. |
| CAP-03 | Add bounded `INDEXEDDB_HOOK_JS` mutation tracking (`add`, `put`, `delete`, `clear`, `objectStore` ops) flushed to `indexeddb.jsonl` with safe `onversionchange`/transaction handling and configurable caps. | Mirrors existing `WEB_STORAGE_HOOK_JS` + `context.expose_binding("record_web_storage", ...)` pattern (`browser_manager.py:1162-1164`, `2370-2386`). Wrap `IDBObjectStore.prototype.{add,put,delete,clear}` and `IDBDatabase.prototype.{createObjectStore,deleteObjectStore}` synchronously (never `await` before `orig.apply`). Attach `db.onversionchange` -> `db.close()` and `openReq.onupgradeneeded` abort guard in `INDEXEDDB_SNAPSHOT_JS`. |
| CAP-04 | Extend `DOM_SERIALIZER_JS` to serialize `document.adoptedStyleSheets` and runtime CSSOM rules read-only (guarding cross-origin `sheet.cssRules` `SecurityError` cleanly) without mutating the live page. | `DOM_SERIALIZER_JS` lives in `browser_manager.py:298-425` (both injected via `add_init_script` at line `1158` and called directly at line `3152` for pre-existing tabs). Chromium `159.0.8154.6` probe confirmed `document.adoptedStyleSheets` `cssRules` serialization and `SecurityError` on cross-origin `<link>` without CORS. Emit `<style data-recorder-adopted="true">` / `<style data-recorder-cssom="true">` strictly inside output HTML string with `</style` breakout escaping and byte caps. |
| CAP-05 | Expand `timing_probes.py` with buffered `PerformanceObserver` capture for `paint` (FP/FCP), `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, and `measure`, flushed before Stop/unload into `timing.jsonl`. | Empirical probe on Chromium `159.0.8154.6` confirmed all 6 types accept `observe({ type, buffered: true })`. Combine `WEB_VITALS_OBSERVER_JS` init script (`pagehide`/`visibilitychange`/`beforeunload` push via `record_timing_vitals` binding) with `TIMING_SNAPSHOT_JS` pull on `load` and Stop (`_collect_final_state_now()` at `browser_manager.py:806`). Flagged `test_visual_timing_and_metadata.py:263` (`len(tm_rows) == 1`) for planner awareness. |
</phase_requirements>

## Project Constraints (from GEMINI.md)

- **Compatibility:** Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working. [VERIFIED: GEMINI.md]
- **Data Policy:** Preserve **full unredacted capture** of every tab, password, token, cookie, and input value. No masking or redaction flags may exist. [VERIFIED: GEMINI.md; config.py:113-116]
- **Repo Boundary:** Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`). [VERIFIED: GEMINI.md]
- **Dependencies:** Zero new required runtime Python dependencies (only `playwright>=1.60.0,<1.66` / locked `playwright==1.65.2` + `greenlet==3.5.6`). [VERIFIED: recorder_tests/test_phase5_repo_gates.py:66-76]
- **Schema:** Keep `SCHEMA_VERSION = 3` (strictly additive optional fields only; `validate_schema_version()` rejects `4`). [VERIFIED: models.py:6; recorder_tests/test_schema_v3_foundation.py:72-81]
- **Pure-CDP Exclusion:** Keep `main_chrome_cdp` completely free of `Runtime.enable` and JS probes. [VERIFIED: recorder_tests/test_pure_cdp_mode.py:27-65; browser_manager.py:1024-1033, 1100-1102]
- **Safety:** Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`. [VERIFIED: GEMINI.md]
- **Line Endings:** Preserve existing file line endings verbatim:
  - LF: `storage_probes.py`, `timing_probes.py`, `config.py`, `persistence_worker.py`, `recorder_tests/*.py`
  - CRLF: `browser_manager.py`, `storage.py`, `models.py`
  [VERIFIED: direct byte scan this session]

## Summary

Phase 20 upgrades the four existing browser-layer capture probes (`storage_probes.py`, `timing_probes.py`, `DOM_SERIALIZER_JS` inside `browser_manager.py`, and their `BrowserManager` orchestration) to close the final browser-side blind spots: non-opaque `Cache Storage` response bodies (`CAP-01`), `IndexedDB` binary payloads (`CAP-02`) and live mutations (`CAP-03`), read-only `adoptedStyleSheets` and runtime CSSOM rules (`CAP-04`), and buffered Web Vitals (`CAP-05`).

**Critical finding — Phase 18 already built the storage & dedup foundation:** `storage.py:23-25` already defines `_DEDUP_STREAM_SUBDIRS = frozenset({"screenshots", "screencast", "indexeddb", "cache_storage_bodies"})`, and `persistence_worker.py:554-605` already implements `WriteTask(kind="stream_artifact", ...)` writing artifacts atomically with SHA-256 deduplication and setting `record[path_field] = res.path`. **Neither `storage.py`, `persistence_worker.py`, nor `models.py` needs modification for Phase 20.**

**Primary recommendation:** Implement all five capabilities inside `config.py` (new additive caps/toggles + atomic `test_config_honesty.py` update), `storage_probes.py`, `timing_probes.py`, and `browser_manager.py`, reusing Phase 18's `PersistenceWorker` `"stream_artifact"` / `"stream_jsonl"` contract and `StorageManager` dedup stores without touching `storage.py`, `persistence_worker.py`, `models.py`, or `pure_cdp_client.py`.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| `Cache Storage` body extraction & opaque detection (CAP-01) | Browser / Client (`storage_probes.py` JS) | API / Backend (`browser_manager.py` -> `PersistenceWorker` -> `storage.py`) | `caches` API exists only in the browser origin; Python validates caps, decodes Base64, sanitizes filenames, and persists via `"stream_artifact"` into `cache_storage_bodies/`. |
| `IndexedDB` binary second-pass extraction & chunked Base64 (CAP-02) | Browser / Client (`storage_probes.py` JS) | API / Backend (`browser_manager.py` -> `PersistenceWorker` -> `storage.py`) | `indexedDB` & `Blob.arrayBuffer()` run in-page; post-cursor second pass prevents `TransactionInactiveError`; Python enforces session byte caps and persists via `"stream_artifact"` into `indexeddb/`. |
| Live `IndexedDB` mutation hooks (CAP-03) | Browser / Client (`storage_probes.py` `INDEXEDDB_HOOK_JS`) | API / Backend (`browser_manager.py` binding -> `stream_jsonl`) | Prototype wrapping captures synchronous `add`/`put`/`delete`/`clear`/`createObjectStore`/`deleteObjectStore` events with zero transaction disruption and forwards via `context.expose_binding`. |
| Read-only `adoptedStyleSheets` & CSSOM serialization (CAP-04) | Browser / Client (`browser_manager.py` `DOM_SERIALIZER_JS`) | — | CSSOM (`CSSStyleSheet.cssRules`) and `adoptedStyleSheets` (on `document` and open/closed `ShadowRoot`) are live browser-DOM objects serialized directly into HTML string output without mutating the page. |
| Buffered Web Vitals capture & unload flush (CAP-05) | Browser / Client (`timing_probes.py` `WEB_VITALS_OBSERVER_JS` + `TIMING_SNAPSHOT_JS`) | API / Backend (`browser_manager.py` binding + Stop/load pull -> `timing.jsonl`) | `PerformanceObserver({type, buffered: true})` runs in-page from `add_init_script`, flushes via `pagehide`/`visibilitychange`/`beforeunload` push and `load`/Stop pull, with Python-side dedup into `timing.jsonl`. |

## Standard Stack

Zero new Python or JS packages are added. Phase 20 uses only Python stdlib + Playwright `1.65.2` + native Chromium `159.0.8154.6` Web APIs.

### Core (All Already Present — Zero Installs)
| Technology / Module | Version | Purpose | Why Standard |
|---------------------|---------|---------|--------------|
| Python stdlib (`base64`, `hashlib`, `json`, `datetime`, `threading`) | CPython `3.12.10` (target `>=3.10`) | Strict Base64 decode (`validate=True`), size accounting, JSON serialization | Zero new runtime dependencies (`test_phase5_repo_gates.py`) [VERIFIED: recorder_tests/test_phase5_repo_gates.py:66-85] |
| `playwright` | `1.65.2` (bundled Chromium `159.0.8154.6`) | `context.add_init_script`, `context.expose_binding`, `page.evaluate`, `frame.evaluate` | Already pinned in `requirements.lock` [VERIFIED: live probe this session] |
| `storage.py` (`StorageManager`) | In-repo (Phase 18-01) | SHA-256 deduplicated `save_stream_artifact` for `indexeddb/` and `cache_storage_bodies/` | Already built and tested [VERIFIED: storage.py:23-25, 880-990] |
| `persistence_worker.py` (`PersistenceWorker`) | In-repo (Phase 6 / 18-01) | Single-consumer FIFO `"stream_artifact"` and `"stream_jsonl"` tasks | Already built and tested [VERIFIED: persistence_worker.py:54-60, 548-605] |
| `resource_classifier.py` | In-repo | `determine_extension()`, `_sanitize_extension()`, `sanitize_filename_component()` | Windows-safe artifact filenames (`CON`/`PRN`/traversal) [VERIFIED: resource_classifier.py:16-107] |

### Existing Phase 20 Touchpoints Verified Directly
- `storage_probes.py` (490 lines, LF) — holds `WEB_STORAGE_HOOK_JS`, `WEB_STORAGE_SNAPSHOT_JS`, `INDEXEDDB_SNAPSHOT_JS`, `CACHE_STORAGE_SNAPSHOT_JS` [VERIFIED: storage_probes.py:1-490]
- `timing_probes.py` (87 lines, LF) — holds `TIMING_SNAPSHOT_JS`, `ENV_METADATA_JS` [VERIFIED: timing_probes.py:1-87]
- `browser_manager.py` (4,395 lines, CRLF) — holds `SHADOW_TRACKER_JS` (`159`), `SPA_DOM_SNAPSHOT_JS` (`205`), `DOM_SERIALIZER_JS` (`298-425`), `_sync_storage_session_refs` (`657-681`), `_collect_final_state_now` (`796-812`), `apply_capabilities` (`1020-1097`), `run()` init script/binding registration (`1156-1177`), `capture_storage`/`capture_meta` commands (`2132-2146`), `_capture_indexeddb` (`2416-2483`), `_capture_cache_storage` (`2485-2515`), `_capture_timing_snapshot` (`2801-2854`), `capture_frame_dom` (`3129-3170`) [VERIFIED: browser_manager.py]
- `config.py` (183 lines, LF) — 45 `AppConfig` fields currently [VERIFIED: config.py:1-183; recorder_tests/test_config_honesty.py:130-136]

## Package Legitimacy Audit

No external packages are installed or added in Phase 20. (Skipped — zero-new-runtime-dependency policy verified by `recorder_tests/test_phase5_repo_gates.py`.)

## Existing Infrastructure — What NOT to Duplicate (Already Done in Phase 18)

From reading `storage.py`, `persistence_worker.py`, and `18-01-SUMMARY.md`:

1. **`_DEDUP_STREAM_SUBDIRS`** already contains both target subdirs verbatim [VERIFIED: storage.py:23-25]:
   ```python
   _DEDUP_STREAM_SUBDIRS = frozenset(
       {"screenshots", "screencast", "indexeddb", "cache_storage_bodies"}
   )
   ```
2. **`PersistenceWorker` `"stream_artifact"`** already accepts this exact 7-tuple payload verbatim [VERIFIED: persistence_worker.py:554-564]:
   ```python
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
   It calls `self.storage.save_stream_artifact(subdir, artifact_name, raw_bytes, required=task.required)`, assigns `record[path_field] = res.path` (or `None` on error/oversize), and appends `record` to `manifest_filename`.
3. **Important limitation:** `StorageManager.save_stream_artifact()` does **NOT** enforce `max_indexeddb_size` or `max_cache_storage_bytes` internally [VERIFIED: storage.py:880-990]. Callers (`browser_manager.py` and JS probes) MUST enforce per-entry and session-total caps *before* calling `submit_storage_task()` (and before buffering full payloads in renderer RAM).
4. **`PersistenceWorker._is_large_binary_task()`** already classifies `"stream_artifact"` as a large binary task [VERIFIED: persistence_worker.py:157-163], so exceeding `max_persist_queue_bytes` returns `SubmitResult(accepted=False, reason="TOO_LARGE")` and increments `dropped_stream_events[stream_name]`.
5. **Phase 19 `main_chrome_cdp` gating** already returns early in `BrowserManager.run()` (`browser_manager.py:1100-1102`), `apply_capabilities()` (`1024-1033`), and `snapshot_final_state()` (`815-816`). Any new init scripts/bindings must stay inside the non-`main_chrome_cdp` branch (with explicit `self.browser_mode != "main_chrome_cdp"` defense-in-depth guards).

## Architecture Patterns

### System Architecture Diagram

```text
  [Page Origin (isolated / main_chrome only; SKIPPED in main_chrome_cdp)]
    │
    ├── add_init_script: INDEXEDDB_HOOK_JS ──────────► window.record_indexeddb_mutation()
    ├── add_init_script: WEB_VITALS_OBSERVER_JS ─────► window.record_timing_vitals()
    ├── add_init_script: DOM_SERIALIZER_JS ──────────► (adoptedStyleSheets + CSSOM read-only)
    │
    ├── on load / Stop / manual capture_storage:
    │     ├── CACHE_STORAGE_SNAPSHOT_JS
    │     │     ├── resp.type === 'opaque'|'opaqueredirect' ─► metadata + opaque:true (skip body)
    │     │     └── non-opaque ─► resp.clone().body.getReader() (per-entry & total byte caps)
    │     │                       ─► chunked Base64 (0x4000) ─► Python base64.b64decode(validate=True)
    │     │                       ─► WriteTask("stream_artifact", subdir="cache_storage_bodies")
    │     │
    │     └── INDEXEDDB_SNAPSHOT_JS
    │           ├── Pass 1 (inside cursor): collect JSON summaries + defer binary refs
    │           ├── Pass 2 (AFTER cursor completes): read ArrayBuffer/TypedArray/Blob/File
    │           │           ─► capped chunked Base64 (0x4000) ─► Python decode
    │           │           ─► WriteTask("stream_artifact", subdir="indexeddb")
    │           └── db.onversionchange -> db.close(); openReq.onupgradeneeded -> abort()
    │
    ├── on load / Stop / manual capture_meta:
    │     └── TIMING_SNAPSHOT_JS (merges window.__recorder_getWebVitals() + getEntriesByType)
    │           ─► BrowserManager dedup ─► WriteTask("stream_jsonl", "timing.jsonl")
    │
    └── on DOM snapshot (init/nav/spa/manual):
          └── frame.evaluate(DOM_SERIALIZER_JS) (self-contained, cross-origin try/catch)
                ─► WriteTask("dom_snapshot", dom/<page>/<frame>/<seq>.html)
```

### Recommended Config Fields (`config.py`)

Add minimal, clearly bounded, additive `AppConfig` fields (with conservative defaults):

| Field | Default | Purpose |
|-------|---------|---------|
| `enable_cache_storage_bodies` | `True` | Toggle CAP-01 Cache Storage response body capture (still gated by `enable_cache_storage_capture`) |
| `max_cache_storage_body_size` | `2 * 1024 * 1024` (2 MiB) | Per-entry Cache Storage body byte cap |
| `max_cache_storage_bytes` | `25 * 1024 * 1024` (25 MiB) | Per-session cumulative Cache Storage body byte cap |
| `enable_indexeddb_mutations` | `True` | Toggle CAP-03 live `INDEXEDDB_HOOK_JS` mutation tracking (still gated by `enable_indexeddb_capture`) |
| `max_idb_binary_bytes` | `2 * 1024 * 1024` (2 MiB) | Per-value binary artifact cap for CAP-02 (`ArrayBuffer`, TypedArray, `Blob`, `File`) |
| `max_idb_mutations` | `1000` | Per-session cap on live IDB mutation events (avoids flooding `indexeddb.jsonl`) |

*Note:* `max_indexeddb_size` (`25 * 1024 * 1024`) already exists (`config.py:157`) and should bound **combined** IDB snapshot JSON + binary artifact bytes per session (`self._idb_bytes_written`).

**CRITICAL locked test impact:** `recorder_tests/test_config_honesty.py:130-136` asserts:
```python
assert _EXPECTED_COMMITTED_FIELDS <= field_names
extra = field_names - _EXPECTED_COMMITTED_FIELDS
assert extra <= _OPTIONAL_MAIN_CHROME_WIP_FIELDS, f"Unexpected AppConfig fields: {extra}"
assert len(field_names) in (43, 45)
```
Any plan adding fields to `AppConfig` **MUST** update `_EXPECTED_COMMITTED_FIELDS` and the field count assertion in `recorder_tests/test_config_honesty.py` in the same commit/plan!

**Do NOT change existing capability key values:** `test_web_storage_and_cookies.py:82-111` asserts `capabilities["indexeddb"]` and `capabilities["cache_storage"]` are `"supported"`, `"disabled"`, or `"not_implemented"`; `test_shadow_dom_and_spa_snapshots.py:107-123` asserts `capabilities["shadow_dom"]` is `"open_and_new_closed"`, `"disabled"`, or `"disabled_pure_cdp"`; `test_visual_timing_and_metadata.py:96-118` asserts `capabilities["timing"]` is `"supported"`, `"disabled"`, or `"not_implemented"`. Keep all existing keys untouched; optionally add additive capability keys (e.g., `"cache_storage_bodies"`, `"indexeddb_mutations"`, `"cssom"`, `"web_vitals"`) only if desired.

### Pattern 1: Cache Storage Non-Opaque Body Extraction (CAP-01)
- **Skip opaque responses:** Verified empirically on Chromium `159.0.8154.6` — cross-origin `no-cors` responses in Cache Storage report `type === "opaque"`, `status === 0`, `body === null`. Check `resp.type === 'opaque' || resp.type === 'opaqueredirect'`; emit `opaque: true`, `body_status: 'UNAVAILABLE'`, `body_path: null` without attempting to read bytes.
- **Stream-bounded read (avoid RAM double-allocation):** Check `Content-Length` upfront when present; always call `const clone = resp.clone();` so the page's cached response stream is never disturbed. Prefer `clone.body.getReader()` reading chunks until `total > maxEntryBytes` (calling `reader.cancel()` immediately and setting `truncated: true`, `truncation_reason: 'max_cache_storage_body_size'`), falling back to `clone.arrayBuffer()` only if `clone.body` is null/unavailable. Also enforce remaining session budget (`maxTotalBytes - usedBytes`) before returning Base64 bytes across CDP IPC.
- **Base64 encoding:** Encode `Uint8Array` in `0x4000` (16,384-byte) slices via `String.fromCharCode.apply(null, bytes.subarray(i, i + 0x4000))` followed by `btoa(bin)`.
- **Persistence order (preserves existing tests!):**
  1. Increment `self._cache_storage_counter` **once per snapshot** (required by `test_gui_v3_controls.py:194-196`!).
  2. Submit the summary row (`kind: "snapshot"` or existing fields + `entries`) FIRST via `self._submit_stream_event("cache_storage", "cache_storage.jsonl", record, required=False)` — this preserves `test_indexeddb_and_cache_storage.py:217-223` (`cs_rows[0]["entries"][0]`)!
  3. For each entry with captured `body_b64`, decode in Python (`base64.b64decode(b64, validate=True)`), derive safe extension using `determine_extension(url, content_type, "")` + `_sanitize_extension()`, verify `self._cache_storage_bytes_written + len(raw) <= max_total`, and submit `WriteTask(kind="stream_artifact", payload=("cache_storage", "cache_storage_bodies", f"{eid}_{idx:04d}{ext}", raw, "cache_storage.jsonl", body_rec, "body_path"), estimated_bytes=len(raw) + 256, required=False)`.
  4. Reset `self._cache_storage_bytes_written = 0` inside `_sync_storage_session_refs()` when `storage is not self._cache_storage_storage_ref` (mirroring `_idb_storage_ref` at `browser_manager.py:661-663`).
  5. Note: Never pass `body_b64` inside the summary `entries` JSON written to `cache_storage.jsonl` — strip it after decoding!

### Pattern 2: IndexedDB Two-Pass Binary Extraction (CAP-02)
- **Why two passes:** Awaiting `blob.arrayBuffer()` or `FileReader` inside `openCursor().onsuccess` surrenders the microtask turn and causes Chromium to auto-commit the `IDBTransaction`, throwing `TransactionInactiveError` on `cursor.continue()`.
- **Exact structure (verified empirically on Chromium `159.0.8154.6` with 70,000-byte `Blob`):**
  - **Pass 1 (sync inside `openCursor()`):** For each `ArrayBuffer`, TypedArray/`DataView` (`ArrayBuffer.isView(v)` — remember to slice `(v.buffer, v.byteOffset, v.byteLength)` so subarray views don't leak surrounding bytes!), `Blob`, or `File`:
    - Return the **existing** lightweight summary stub verbatim inside `safeVal()` so `test_indexeddb_and_cache_storage.py:211` (`assert rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}`) **remains 100% green**:
      - `ArrayBuffer`: `{ __type: 'ArrayBuffer', byteLength: v.byteLength }`
      - TypedArray/`DataView`: `{ __type: v.constructor.name || 'TypedArray', byteLength: v.byteLength }`
      - `File`: `{ __type: 'File', name: v.name, byteLength: v.size, type: v.type }`
      - `Blob`: `{ __type: 'Blob', byteLength: v.size, type: v.type }`
    - Push a pending descriptor `{ binary_id, database, store, key_preview, type, byte_length, mime_type, file_name, ref, truncated }` onto a `pendingBinaries` array (copying `ArrayBuffer`/TypedArray bytes via `new Uint8Array(v.buffer, v.byteOffset, v.byteLength).slice()` only if `byte_length <= maxBinaryBytes` and remaining budget allows — or keeping the live `Blob`/`File` reference for Pass 2).
    - Call `cursor.continue()` synchronously with ZERO `await`s inside the cursor handler.
  - **Pass 2 (after `!cursor` resolves, before `db.close()` or even after `db.close()` for copied bytes & `Blob`s):**
    - Iterate `pendingBinaries`, enforce per-value (`max_idb_binary_bytes`) and remaining total (`max_indexeddb_size` minus running budget) caps, await `blob.slice(0, maxBinaryBytes).arrayBuffer()` for `Blob`/`File` (avoiding loading a 500 MB blob into RAM!), and encode with `0x4000` chunked Base64.
    - Return `binary_artifacts: [...]` alongside `databases: [...]` from `INDEXEDDB_SNAPSHOT_JS` (do NOT embed Base64 inside the snapshot JSON written to `indexeddb/idb-XXXXXX.json` — strip `binary_artifacts` before `json.dumps(snap)`!).
  - **Python persistence:**
    - Submit snapshot JSON (`idb-XXXXXX.json`) FIRST via `WriteTask("stream_artifact", ...)` (preserving `idb_rows[0]["artifact_path"]` and `test_indexeddb_and_cache_storage.py:205-215`!).
    - For each entry in `binary_artifacts`, validate Base64 (`validate=True`), enforce `self._idb_bytes_written + len(raw) <= max_total`, and submit `WriteTask("stream_artifact", ("indexeddb", "indexeddb", f"{idb_id}_bin_{idx:04d}.bin", raw, "indexeddb.jsonl", bin_rec, "artifact_path"), ...)` — note `indexeddb/` dedup from Phase 18-01 applies automatically!
    - Also guard `openReq.onupgradeneeded` (abort transaction & resolve `null` so snapshotting never creates a ghost DB!) and `db.onversionchange` (`try { db.close(); } catch (e) {}`).
    - Handle `truncated` / oversized binaries honestly with `truncated: True, truncation_reason: "max_idb_binary_bytes" | "max_indexeddb_size", artifact_path: None` and do not leave dangling files (matching `test_indexeddb_and_cache_storage.py:108-113`).

### Pattern 3: Live `IndexedDB` Mutation Hook (CAP-03)
- Mirror `WEB_STORAGE_HOOK_JS` (`storage_probes.py:11-208`) exactly:
  - Idempotent install guard via non-writable/non-configurable `window.__recorder_indexedDbHookInstalled`.
  - Check `typeof window.record_indexeddb_mutation === 'function'` before emitting; call `window.record_indexeddb_mutation(payload).catch(() => {})` strictly **after** `orig.apply(this, arguments)` returns (never `await` before calling `orig`, never swallow exceptions thrown by the app's IDB call, never touch `this.transaction`).
  - Wrap:
    - `IDBObjectStore.prototype.add`
    - `IDBObjectStore.prototype.put`
    - `IDBObjectStore.prototype.delete`
    - `IDBObjectStore.prototype.clear`
    - `IDBDatabase.prototype.createObjectStore`
    - `IDBDatabase.prototype.deleteObjectStore`
  - Payload metadata (bounded, unredacted per policy):
    `{ kind: "mutation", operation, origin, database, store, key, value, truncated }` using a bounded `safeVal()` helper (max depth, max string length e.g. 64 KiB, binary summaries `{ __type, byteLength }` — no async `Blob` reads inside hooks!).
  - Emit a bounded per-session counter (`self._idb_mutation_counter`, reset in `_sync_storage_session_refs()` when storage changes) in `BrowserManager._on_indexeddb_mutation(source, payload)`. Once `max_idb_mutations` is reached, emit a single truncation marker row (`truncated: True, truncation_reason: "max_idb_mutations"`) and drop further mutation events.
  - Gate strictly behind `self.browser_mode != "main_chrome_cdp"`, `enable_indexeddb_capture`, and `enable_indexeddb_mutations`.
  - Note on `self._idb_counter`: decide whether mutations increment `self._idb_counter` (which feeds KPI chip `IDB:` in GUI) — yes, or keep `_idb_counter` tracking all `indexeddb.jsonl` snapshot/mutation events while preserving `_idb_mutation_counter` for the cap.

### Pattern 4: Read-Only `adoptedStyleSheets` & CSSOM Serialization (CAP-04)
- **Live DOM invariant:** Never append, remove, or modify any node or stylesheet on the live page or inside any shadow root!
- **Cross-origin `SecurityError`:** Verified empirically on Chromium `159.0.8154.6` — accessing `sheet.cssRules` on a cross-origin `<link>` without CORS throws `DOMException: SecurityError`. Wrap **every** individual `sheet.cssRules` read in its own `try { ... } catch (e) { ... }`.
- **Safe serialization rules inside `DOM_SERIALIZER_JS` (`browser_manager.py:298-425`):**
  - Helper `serializeStyleSheetList(sheets, attrName, budget)`:
    - Track remaining CSSOM byte budget across the whole snapshot (e.g., `MAX_CSSOM_SHEET_BYTES = 512 * 1024`, `MAX_CSSOM_TOTAL_BYTES = 2 * 1024 * 1024`, keeping well below `max_dom_snapshot_size` of 50 MiB).
    - Read `Array.from(sheet.cssRules || []).map(r => r.cssText).join('\n')` inside `try/catch`.
    - Escape closing `</style` tags case-insensitively (`css.replace(/<\/style/gi, '<\\/style')`) so CSS strings like `content: "</style>"` cannot break out of `<style>`.
    - Emit `<style data-recorder-adopted="true">...</style>` for `document.adoptedStyleSheets` (inside serialized `<head>`, or right after `<html...>` if no `<head>`) and for `sr.adoptedStyleSheets` (inside `<template shadowrootmode="open|closed">`).
    - For `<style>` elements where `node.childNodes` yields empty/whitespace text (runtime `sheet.insertRule()` mutations), emit live `node.sheet.cssRules` inside the serialized `<style>` body (or emit `<style data-recorder-cssom="true">` if non-empty rules differ from static text).
    - Note: Avoid duplicating full CSSOM text for same-origin `<link rel="stylesheet">` elements whose linked `.css` files are already captured in `resources/`, while emitting an honest HTML comment for cross-origin inaccessible sheets (e.g., `<!-- recorder:cssom-inaccessible href="..." -->` — escaped via `escapeAttr`/comment-safe `--` neutralization).
    - If budget is exceeded, stop appending CSSOM and emit `<!-- recorder:cssom-truncated -->`.
  - Keep `DOM_SERIALIZER_JS` 100% self-contained (remember `test_dom_and_cleanup.py:262` calls `frame.evaluate(DOM_SERIALIZER_JS)` without `add_init_script`).
  - Keep `<template shadowrootmode="open|closed">` and existing element/input/password unredacted output verbatim so `test_shadow_dom_and_spa_snapshots.py` and `test_dom_and_cleanup.py` stay green.

### Pattern 5: Buffered `PerformanceObserver` Web Vitals (CAP-05)
- **Empirical verification on Chromium `159.0.8154.6`:**
  `['paint', 'largest-contentful-paint', 'layout-shift', 'longtask', 'mark', 'measure']` ALL returned `buffered_ok` with `po.observe({ type: t, buffered: true })`. Still wrap each type in its own `try/catch` for older Chromium compatibility.
- **Dual capture (push + pull) for zero lost entries across navigation and Stop:**
  - Add `WEB_VITALS_OBSERVER_JS` in `timing_probes.py`, injected via `self.context.add_init_script(WEB_VITALS_OBSERVER_JS)` when `enable_timing_capture` is true and `browser_mode != "main_chrome_cdp"`:
    - Idempotent guard via non-writable/non-configurable `window.__recorder_webVitalsInstalled`.
    - Creates per-type `PerformanceObserver`s with `{ type: t, buffered: true }` into a bounded ring buffer (e.g., `MAX_VITALS = 500`, tracking `truncated: true` if exceeded).
    - Maps each entry cleanly:
      - `paint`: `{ entryType: 'paint', name, startTime, duration }` (`first-paint`, `first-contentful-paint`)
      - `largest-contentful-paint`: `{ entryType: 'largest-contentful-paint', name, startTime, renderTime, loadTime, size, id, url, element_tag }` (tag string only, never DOM node reference!)
      - `layout-shift`: `{ entryType: 'layout-shift', name, startTime, value, hadRecentInput, lastInputTime }`
      - `longtask`: `{ entryType: 'longtask', name, startTime, duration }`
      - `mark`: `{ entryType: 'mark', name, startTime, duration, detail }` (bounded safe JSON `detail` if present)
      - `measure`: `{ entryType: 'measure', name, startTime, duration, detail }`
    - Exposes read-only helper `window.__recorder_getWebVitals()` that calls `po.takeRecords()` on all active observers and returns `{ entries, truncated }`.
    - Listens on `visibilitychange` (when `document.visibilityState === 'hidden'`), `pagehide`, and `beforeunload` (`{ capture: true, passive: true }`) to flush buffered vitals via `window.record_timing_vitals(payload).catch(() => {})` before the page unloads!
  - Expand `TIMING_SNAPSHOT_JS` in `timing_probes.py` to also include buffered/getEntriesByType entries for `paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, and `measure` (preferring `window.__recorder_getWebVitals()` when installed, with `performance.getEntriesByType(t)` fallback for pre-existing tabs!).
  - **Dedup key fix in `BrowserManager._capture_timing_snapshot()` (`browser_manager.py:2829`):**
    Current dedup key is `(entry.get("entryType"), entry.get("name"), entry.get("startTime"))`. For `layout-shift` (where `name` is `""`) or repeated `mark`/`measure` at the same timestamp, include a type-specific discriminator: e.g., `(entryType, name, startTime, duration, value, hadRecentInput)` so distinct entries aren't accidentally collapsed while exact repeats from `load` + `pagehide` + `stop` are still deduplicated cleanly!
  - **Existing test awareness (`recorder_tests/test_visual_timing_and_metadata.py:263`):**
    That test asserts `assert len(tm_rows) == 1, f"Expected deduplicated single timing snapshot, got {len(tm_rows)}"`. With Web Vitals enabled, `largest-contentful-paint` or `paint` may finalize *after* the `load` snapshot and flush during `stop`, producing 2 rows in `timing.jsonl` even with perfect per-entry deduplication! Check this explicitly during implementation — either assert no duplicate entry keys across all `timing.jsonl` rows (preferred) or verify behavior carefully in live Chromium.

### Anti-Patterns to Avoid
- **Never** do `btoa(String.fromCharCode(...uint8Array))` — overflows V8 call stack on arrays > ~65–125 KiB. Always chunk at `0x4000` (16,384 bytes).
- **Never** `await` inside an `IDBObjectStore.prototype` hook or `openCursor().onsuccess` loop — causes `TransactionInactiveError`.
- **Never** call `indexedDB.open(name)` without an `onupgradeneeded` abort guard — creates ghost databases if deleted between `databases()` and `open()`.
- **Never** save opaque `Cache Storage` responses (`resp.type === 'opaque'`) as 0-byte files — mark `opaque: true, body_status: 'UNAVAILABLE'`.
- **Never** embed inline Base64 blobs in `cache_storage.jsonl` or `indexeddb/idb-XXXXXX.json` — strip Base64 in Python after decoding and persist strictly via `PersistenceWorker` `"stream_artifact"`.
- **Never** mutate the live DOM or `sheet.cssRules` in `DOM_SERIALIZER_JS`.
- **Never** pass user/URL-derived unescaped strings into `artifact_name` — always use `f"{eid}_{idx:04d}{safe_ext}"` / `sanitize_filename_component()`.
- **Never** touch `storage.py`, `persistence_worker.py`, `models.py`, `pure_cdp_client.py`, or `gcode` / `gemini_code/`.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Content-addressed artifact dedup | Custom SHA-256 map in `browser_manager.py` | `PersistenceWorker` `"stream_artifact"` -> `StorageManager.save_stream_artifact()` | Already deduplicates `indexeddb/` and `cache_storage_bodies/` with symlink/traversal checks and `dedup_hits`/`dedup_bytes_saved` metrics (Phase 18-01). |
| Windows-safe filenames & extensions | Regex strip in `browser_manager.py` | `resource_classifier.determine_extension()`, `_sanitize_extension()`, `sanitize_filename_component()` | Already handles `CON`/`PRN`/`COM1..9`/`LPT1..9`, trailing dots/spaces, max length, and safe MIME mapping. |
| Async backpressure & atomic writes | Direct `open(..., "wb")` in Playwright callbacks | `self.recorder.submit_storage_task(WriteTask(...))` | Single-consumer FIFO worker prevents blocking Playwright thread and tracks `dropped_stream_events`. |
| Unredacted JSON/value truncation | Custom ad-hoc string slicers per probe | Reuse `safeVal()` / `truncVal()` / `_truncate_str()` patterns from `storage_probes.py` and `browser_manager.py` | Consistent bounds (`MAX_DEPTH`, circular guards, `truncated: true` flags). |

## Common Pitfalls

### Pitfall 1: `TransactionInactiveError` During `IndexedDB` Snapshot or Live Hook
**What goes wrong:** App transactions or recorder cursor reads abort with `DOMException: TransactionInactiveError`.
**Why it happens:** Calling `await blob.arrayBuffer()` / `FileReader` inside `openCursor().onsuccess` or awaiting a Playwright binding before calling `orig.apply()` in `IDBObjectStore.prototype.{add,put,delete,clear}` lets the IndexedDB microtask auto-commit.
**How to avoid:** Finish the entire cursor synchronously collecting references (and copying `ArrayBuffer`/TypedArray bytes via `.slice()`), then run Pass 2 async `Blob.arrayBuffer()` reads strictly after `!cursor`. In mutation hooks, call `orig.apply()` synchronously and emit afterward.
**Warning signs:** `TransactionInactiveError` in page console or silently truncated `records` array.

### Pitfall 2: Ghost Database Creation & Upgrade Blocking in `INDEXEDDB_SNAPSHOT_JS`
**What goes wrong:** App hangs on `indexedDB.open(name, newVersion)` (`onblocked`) or empty ghost DBs appear.
**Why it happens:** Snapshot keeps a readonly `db` connection open without `db.onversionchange`, or opens a recently deleted DB name without aborting `onupgradeneeded`.
**How to avoid:** Set `openReq.onupgradeneeded = () => { try { openReq.transaction.abort(); } catch (e) {} resolve(null); }` and inside `onsuccess` immediately set `db.onversionchange = () => { try { db.close(); } catch (e) {} };` plus `db.close()` in `finally`.

### Pitfall 3: `RangeError: Maximum call stack size exceeded` in Base64 Encoding
**What goes wrong:** Encoding a > ~65–125 KiB `Uint8Array` with `String.fromCharCode(...bytes)` crashes `page.evaluate()`.
**Why it happens:** Spread syntax pushes every byte as a separate JS function argument on the V8 stack.
**How to avoid:** Loop in `0x4000` (16,384-byte) chunks with `String.fromCharCode.apply(null, bytes.subarray(i, i + 0x4000))` (verified on 70,000 bytes in Chromium `159.0.8154.6`!).

### Pitfall 4: Opaque `Cache Storage` Responses Recorded as 0-Byte Bodies
**What goes wrong:** Cross-origin `no-cors` responses get saved as misleading empty files.
**Why it happens:** Fetch API opaque responses report `type: "opaque"`, `status: 0`, `body: null` (verified empirically on Chromium `159.0.8154.6`).
**How to avoid:** Explicitly skip body reading for `resp.type === "opaque" || resp.type === "opaqueredirect"` and emit `opaque: true, body_status: "UNAVAILABLE", body_path: None`.

### Pitfall 5: `CSSStyleSheet.cssRules` `SecurityError` Aborts Entire DOM Snapshot
**What goes wrong:** `DOM_SERIALIZER_JS` returns `""` or throws on any page with Google Fonts / CDN stylesheets / extension CSS.
**Why it happens:** Cross-origin stylesheets without CORS throw `SecurityError` on `.cssRules` access (verified empirically on Chromium `159.0.8154.6`).
**How to avoid:** Wrap every single `sheet.cssRules` access in its own `try/catch`, emit a safe HTML comment marker on failure, and neutralize `</style` inside serialized CSS text.

### Pitfall 6: `AppConfig` Field Count & Existing Exact-Assertion Tests
**What goes wrong:** Existing tests break immediately even when Phase 20 works correctly.
**Exact verified assertions to check:**
- `recorder_tests/test_config_honesty.py:130-136` — exact `AppConfig` field set and `len(field_names) in (43, 45)`.
- `recorder_tests/test_indexeddb_and_cache_storage.py:211` — exact dict equality `rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}`.
- `recorder_tests/test_indexeddb_and_cache_storage.py:217-223` — `cs_rows[0]["entries"][0]`.
- `recorder_tests/test_gui_v3_controls.py:194-196` — `bm._cache_storage_counter == 6` (one increment per snapshot).
- `recorder_tests/test_visual_timing_and_metadata.py:263` — `len(tm_rows) == 1`.
- `recorder_tests/test_dom_and_cleanup.py:262-279` — `DOM_SERIALIZER_JS` called directly without `add_init_script`.

### Pitfall 7: `CRLF` vs `LF` Line Endings
**What goes wrong:** Editing `browser_manager.py` with LF tools rewrites all 4,395 lines in `git diff`.
**How to avoid:** Preserve CRLF on `browser_manager.py` and LF on `storage_probes.py`, `timing_probes.py`, `config.py`, and `recorder_tests/*.py`. Verify with a byte check after editing.

## Code Examples

### Chunked Base64 Encoding (Verified on Chromium `159.0.8154.6`, 70,000 bytes)
```javascript
function uint8ToBase64(bytes) {
    const CHUNK = 0x4000; // 16,384 bytes — safe below V8 argument limit
    let bin = '';
    for (let i = 0; i < bytes.length; i += CHUNK) {
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
    }
    return btoa(bin);
}
```

### Bounded Cache Storage Body Reader (Stream-Capped, Opaque-Safe)
```javascript
async function readBoundedResponseBody(resp, maxBytes) {
    if (!resp || resp.type === 'opaque' || resp.type === 'opaqueredirect') {
        return { opaque: true, body_b64: null, size: 0, truncated: false, reason: 'opaque' };
    }
    const clHeader = resp.headers ? resp.headers.get('content-length') : null;
    const cl = (clHeader !== null && clHeader !== '') ? parseInt(clHeader, 10) : NaN;
    if (!Number.isNaN(cl) && cl > maxBytes) {
        return { opaque: false, body_b64: null, size: cl, truncated: true, reason: 'max_cache_storage_body_size' };
    }
    const clone = resp.clone();
    if (clone.body && typeof clone.body.getReader === 'function') {
        const reader = clone.body.getReader();
        const chunks = [];
        let total = 0;
        let truncated = false;
        try {
            while (true) {
                const { done, value } = await reader.read();
                if (done) break;
                total += value.byteLength;
                if (total > maxBytes) {
                    truncated = true;
                    try { await reader.cancel(); } catch (e) {}
                    return { opaque: false, body_b64: null, size: total, truncated: true, reason: 'max_cache_storage_body_size' };
                }
                chunks.push(value);
            }
        } catch (e) {
            return { opaque: false, body_b64: null, size: total, truncated: false, reason: 'read_error' };
        }
        const merged = new Uint8Array(total);
        let offset = 0;
        for (const c of chunks) {
            merged.set(c, offset);
            offset += c.byteLength;
        }
        return { opaque: false, body_b64: uint8ToBase64(merged), size: total, truncated: false, reason: null };
    }
    const buf = new Uint8Array(await clone.arrayBuffer());
    if (buf.byteLength > maxBytes) {
        return { opaque: false, body_b64: null, size: buf.byteLength, truncated: true, reason: 'max_cache_storage_body_size' };
    }
    return { opaque: false, body_b64: uint8ToBase64(buf), size: buf.byteLength, truncated: false, reason: null };
}
```
*(Source: adapted from verified Chromium `159.0.8154.6` probe + Fetch API spec; note: `byte_size` check happens BEFORE Base64 IPC transfer.)*

### Safe IndexedDB Open & Second-Pass Binary Extraction
```javascript
const openReq = indexedDB.open(info.name);
openReq.onupgradeneeded = () => {
    try { openReq.transaction.abort(); } catch (e) {}
    resolve(null);
};
openReq.onsuccess = async () => {
    const db = openReq.result;
    db.onversionchange = () => { try { db.close(); } catch (e) {} };
    // Pass 1: cursor reads synchronously into records + pendingBinaries
    // Pass 2: after cursor finishes, await blob.slice(0, maxBinaryBytes).arrayBuffer()
    //         and uint8ToBase64(...) strictly outside the cursor callback
};
```

### Safe CSSOM Rule Serialization
```javascript
function serializeSheetRules(sheet, remainingBytes) {
    let rules;
    try {
        rules = sheet.cssRules;
    } catch (e) {
        return { css: null, inaccessible: true, truncated: false };
    }
    if (!rules || rules.length === 0) {
        return { css: '', inaccessible: false, truncated: false };
    }
    let out = '';
    let truncated = false;
    for (let i = 0; i < rules.length; i++) {
        const text = rules[i].cssText + '\n';
        if (out.length + text.length > remainingBytes) {
            truncated = true;
            break;
        }
        out += text;
    }
    return { css: out.replace(/<\/style/gi, '<\\/style'), inaccessible: false, truncated: truncated };
}
```

### `PersistenceWorker` `"stream_artifact"` Call (Verbatim Contract)
```python
# Source: persistence_worker.py:54-60, 554-564 and browser_manager.py:2468-2483
self.recorder.submit_storage_task(
    WriteTask(
        kind="stream_artifact",
        payload=(
            "cache_storage",              # stream_name
            "cache_storage_bodies",       # subdir (already in _DEDUP_STREAM_SUBDIRS)
            artifact_name,                # e.g. "cs-000001_0000.json"
            raw_bytes,                    # decoded bytes
            "cache_storage.jsonl",        # manifest_filename
            entry_record,                 # dict with snapshot_id, url, opaque, size, truncated, ...
            "body_path",                  # path_field set to res.path or None
        ),
        estimated_bytes=len(raw_bytes) + 256,
        required=False,
    )
)
```

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `Cache Storage` body cap defaults (`2 MiB` per entry, `25 MiB` total) and `max_idb_binary_bytes` (`2 MiB`), `max_idb_mutations` (`1000`) are appropriate defaults. | Architecture Patterns | Low — configurable via `AppConfig`; CLI exposure follows in Phase 22 (`CLI-04`). |
| A2 | Older Chromium versions may reject `buffered: true` on `longtask` even though Chromium `159.0.8154.6` accepts it. | Pattern 5 | Low — per-type `try/catch` handles both cleanly. |

## Open Questions (RESOLVED)

1. **`test_visual_timing_and_metadata.py:263` (`len(tm_rows) == 1`)** — **RESOLVED** in `20-02-PLAN.md` Task 2 (assert unique entry keys across all rows + both `navigation` and `resource` present + repeat `capture_meta` adding 0 duplicate rows, relaxing `== 1` only when late Web Vitals flush on Stop).
   - What we know: Current test expects a single `timing.jsonl` row after `load` + repeat `capture_meta` + `stop`. With Web Vitals (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`), a late LCP/paint entry can appear between `load` and `stop`.
   - Recommendation: Keep per-entry deduplication intact and update the test assertion only if a late Web Vital legitimately flushes on `stop` (verify live during execution — asserting unique entry keys across all rows + both `navigation` and `resource` present + repeat `capture_meta` adding 0 duplicate rows).
2. **`indexeddb.jsonl` binary artifact link shape** — **RESOLVED** in `20-01-PLAN.md` Task 2 (keep `rec_val["raw"]` stub untouched in `idb-XXXXXX.json` and emit linked `kind: "binary_artifact"` rows in `indexeddb.jsonl`).
   - What we know: `test_indexeddb_and_cache_storage.py:211` asserts exact dict equality `rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}`.
   - Recommendation: Keep `rec_val["raw"]` untouched in `idb-XXXXXX.json` and emit each binary artifact as a linked `kind: "binary_artifact"` row in `indexeddb.jsonl` (referencing `snapshot_id`, `database`, `store`, `type`, `byte_length`, `artifact_path`, `truncated`) — zero breakage to existing test contracts while fully fulfilling `CAP-02`!
3. **`CSSOM` serialization scope for `<style>` vs `<link rel="stylesheet">`** — **RESOLVED** in `20-02-PLAN.md` Task 1 (serialize `document.adoptedStyleSheets`, `shadowRoot.adoptedStyleSheets`, and runtime `<style>` CSSOM rules; emit only a comment marker for cross-origin `<link>` sheets throwing `SecurityError`).
   - What we know: Same-origin `<link>` stylesheets are already captured in `resources/`. Dynamic `<style>` rules (`sheet.insertRule()`) and `document.adoptedStyleSheets` / `shadowRoot.adoptedStyleSheets` are NOT in `resources/` or static DOM HTML.
   - Recommendation: Serialize `document.adoptedStyleSheets`, `shadowRoot.adoptedStyleSheets`, and `<style>` elements whose live `sheet.cssRules` exist while static text is empty/differs; for cross-origin `<link>` stylesheets throwing `SecurityError`, emit only a harmless `<!-- recorder:cssom-inaccessible ... -->` comment (or ignore silently) without duplicating same-origin external `<link>` bodies.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All modules & tests | ✓ | `3.12.10` | — |
| Playwright + Chromium | Live integration tests (`CAP-01..05`) | ✓ | Playwright `1.65.2` / Chromium `159.0.8154.6` | — |
| pytest + pytest-timeout | Validation suite | ✓ | configured via `pytest-recorder.ini` | — |

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest` with `pytest-timeout` (`timeout = 60`, `timeout_method = thread`) |
| Config file | `pytest-recorder.ini` |
| Markers | `unit` (fast, no live browser), `integration` (Playwright Chromium + ephemeral `127.0.0.1:0` servers) |
| Quick run command | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_config_honesty.py -v` |
| Full Phase 20 regression command | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_dom_and_cleanup.py recorder_tests/test_web_storage_and_cookies.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py -q` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| CAP-01 | Non-opaque `Cache Storage` body saved to `cache_storage_bodies/` via `"stream_artifact"`; dedup works; opaque `no-cors` skipped (`opaque: true`, no 0-byte body); per-entry & total caps set `truncated: true` | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k cache_storage -v` | ✅ extend existing file |
| CAP-02 | `IndexedDB` exports bounded `ArrayBuffer`, TypedArray (incl. subarray offset), `Blob`, `File` (> 64 KiB chunked Base64) via second post-cursor read pass into `indexeddb/` without `TransactionInactiveError`; caps enforced | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k indexeddb -v` | ✅ extend existing file |
| CAP-03 | `INDEXEDDB_HOOK_JS` emits bounded live `add`, `put`, `delete`, `clear`, `createObjectStore`, `deleteObjectStore` events to `indexeddb.jsonl`; `onversionchange` & `onupgradeneeded` safe; `max_idb_mutations` cap emits single marker | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k mutation -v` | ✅ extend existing file |
| CAP-04 | `DOM_SERIALIZER_JS` serializes `document.adoptedStyleSheets`, `shadowRoot.adoptedStyleSheets` (open & closed), runtime `<style>` CSSOM rules, `</style` escaping, byte cap, cross-origin `SecurityError` caught cleanly, zero live DOM mutation | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_shadow_dom_and_spa_snapshots.py -k cssom -v` | ✅ extend existing file |
| CAP-05 | `WEB_VITALS_OBSERVER_JS` + `TIMING_SNAPSHOT_JS` capture `paint` (FP/FCP), `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure` with `buffered: true`, flush on `pagehide`/Stop into `timing.jsonl` without duplicating entries | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_visual_timing_and_metadata.py -v` | ✅ extend existing file |
| Safety | `main_chrome_cdp` excludes all JS probes & bindings; `AppConfig` fields accounted for; `SCHEMA_VERSION == 3` unchanged | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_pure_cdp_mode.py recorder_tests/test_config_honesty.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py -q` | ✅ existing |

### Sampling Rate
- **Per task commit:** Targeted test module(s) for touched area (`-v`)
- **Phase gate:** Full Phase 20 regression command green + line-ending check (CRLF on `browser_manager.py`, LF on `storage_probes.py` / `timing_probes.py` / `config.py` / tests) + `git status` confirming `gcode`/`gemini_code/`/`storage.py`/`persistence_worker.py`/`models.py` untouched

### Wave 0 Gaps
None — existing `pytest-recorder.ini`, fixtures, and test modules cover all 5 requirements; new unit + integration test functions extend `test_indexeddb_and_cache_storage.py`, `test_shadow_dom_and_spa_snapshots.py`, and `test_visual_timing_and_metadata.py` directly.

## Security Domain

### Applicable ASVS Categories
| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V5 Input Validation | yes | Strict Base64 decode (`base64.b64decode(..., validate=True)`), payload type checks (`isinstance(payload, dict)`), `sanitize_filename_component()` + `_sanitize_extension()`, `determine_extension()` |
| V12 Files and Resources | yes | Synthetic artifact names (`{eid}_{idx:04d}{ext}` / `{idb_id}_bin_{idx:04d}.bin`) routed exclusively through `StorageManager.save_stream_artifact()` (traversal/symlink/Windows-reserved safe); strict per-entry and per-session byte caps |
| V14 Configuration | yes | Defense-in-depth `self.browser_mode != "main_chrome_cdp"` guards on all new JS init scripts and bindings |

### Known Threat Patterns for Phase 20 Probes
| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Renderer/IPC memory exhaustion via massive cached bundle or IDB blob | Denial of Service | Streaming `getReader()` byte cap, `blob.slice(0, max)` before `arrayBuffer()`, per-entry and per-session cumulative byte caps, `PersistenceWorker` bounded queue |
| `</style>` breakout inside serialized CSSOM strings | Tampering / XSS (in offline HTML viewer) | Case-insensitive `css.replace(/<\/style/gi, '<\\/style')` and `escapeAttr` for comments |
| Path traversal via hostile Cache Storage URL or IDB store name | Tampering / Information Disclosure | Never embed raw URL/store names in filenames; use sequential synthetic artifact names and `save_stream_artifact()` guards |
| Unredacted data loss | Policy Violation | Full unredacted capture preserved in all storage/mutation/CSSOM outputs (per GEMINI.md) |

## Sources

### Primary (HIGH confidence)
- Direct repository inspection this session: `storage_probes.py`, `timing_probes.py`, `config.py`, `storage.py`, `persistence_worker.py`, `browser_manager.py`, `models.py`, `resource_classifier.py`, `pytest-recorder.ini`
- Phase 18/19 summaries: `.planning/phases/18-data-layer-extended-dedup-extrainfo-provenance-tls-fix/18-01-SUMMARY.md`, `.planning/phases/19-worker-service-worker-cdp-capture/19-02-SUMMARY.md`
- Locked test contracts inspected this session: `recorder_tests/test_indexeddb_and_cache_storage.py`, `test_shadow_dom_and_spa_snapshots.py`, `test_visual_timing_and_metadata.py`, `test_dom_and_cleanup.py`, `test_config_honesty.py`, `test_pure_cdp_mode.py`, `test_schema_v3_foundation.py`, `test_phase5_repo_gates.py`
- Empirical Chromium `159.0.8154.6` (Playwright `1.65.2`, Python `3.12.10`) probes this session:
  - `PerformanceObserver.supportedEntryTypes` + `observe({type, buffered: true})` verified `buffered_ok` for all 6 types (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`)
  - Cross-origin `no-cors` Cache Storage entry verified `{type: 'opaque', status: 0, bodyNull: True}`
  - Cross-origin `<link rel="stylesheet">` without CORS verified `cssErr: 'SecurityError'`
  - `IndexedDB` post-cursor `Blob.arrayBuffer()` + `0x4000` chunked Base64 on 70,000 bytes verified exact match (`b64Len: 93336`, zero `TransactionInactiveError`, zero `RangeError`)
  - `document.adoptedStyleSheets` `cssRules` read verified (`['.a { color: green; }']`)

### Secondary (MEDIUM confidence)
- Prior milestone research notes (cross-checked against live code): `.planning/research/FEATURES.md`, `.planning/research/PITFALLS.md`, `.planning/research/SUMMARY.md`

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — verified against `storage.py`, `persistence_worker.py`, `pytest-recorder.ini`, and Chromium `159.0.8154.6`
- Architecture: HIGH — zero duplication of Phase 18 work; all exact touchpoints & line numbers read this session
- Pitfalls: HIGH — empirically reproduced opaque/SecurityError/post-cursor Blob/buffered PO behaviors and caught all 6 locked test-contract traps

**Research date:** 2026-12-25
**Valid until:** 2027-01-25 (stable browser APIs & in-repo contracts)
