---
phase: 20-browser-layer-capture-upgrades
reviewed: 2026-12-25T13:45:00Z
depth: standard
files_reviewed: 8
files_reviewed_list:
  - config.py
  - storage_probes.py
  - timing_probes.py
  - browser_manager.py
  - recorder_tests/test_config_honesty.py
  - recorder_tests/test_indexeddb_and_cache_storage.py
  - recorder_tests/test_shadow_dom_and_spa_snapshots.py
  - recorder_tests/test_visual_timing_and_metadata.py
findings:
  critical: 2
  warning: 8
  info: 7
  total: 17
status: issues_found
---

# Phase 20: Code Review Report

**Reviewed:** 2026-12-25T13:45:00Z
**Depth:** standard
**Files Reviewed:** 8
**Status:** issues_found

## Summary

Reviewed the full Phase 20 diff (`ebf4374..HEAD`; commits `d8c981b`, `3480bf6`, `1549d24`, `032c2cc`, `90965f4`) across `config.py`, `storage_probes.py`, `timing_probes.py`, `browser_manager.py`, and the four modified test modules under `recorder_tests/`. Line endings were verified byte-for-byte (`browser_manager.py` pure CRLF; all other 7 files pure LF), all 6 new `AppConfig` fields are read exclusively through `self.cfg`, `main_chrome_cdp` excludes both new bindings and init scripts with defense-in-depth guards, and synthetic artifact filenames (`{eid}_{idx:04d}{ext}` with `_sanitize_extension()` and `{idb_id}_bin_{idx:04d}.bin`) properly prevent path traversal. `escapeComment()` and `escapeStyleText()` in `DOM_SERIALIZER_JS` block HTML comment and `</style>` breakout attacks.

However, adversarial review uncovered **2 Critical issues** (unhashable-key `TypeError` crash and missing Python-side payload byte caps / field allowlists on the new untrusted JS bindings `record_indexeddb_mutation` and `record_timing_vitals`), **8 Warnings** (unbounded Base64 decoding before cap checks, static `<style>` CSSOM duplication starving the `adoptedStyleSheets` budget, `TIMING_SNAPSHOT_JS` slicing Web Vitals behind `resource` entries, potential hanging promise in `readStore()`, stream buffering past `remainingTotal`, inconsistent lock discipline, `IDBKeyRange` serialized as `{}`, and two missing/vacuous test assertions), and **7 Info items**.

Note: `~/.gemini/antigravity/gsd-core/references/necessity-review.md` does not exist in this environment, so `necessity:` assessment is omitted from frontmatter.

## Narrative Findings (AI reviewer)

## Critical Issues

### CR-01: Unhashable Key `TypeError` Crash in `_submit_timing_entries()`

**File:** `browser_manager.py:3244-3259`
**Issue:** `_submit_timing_entries()` constructs a set-lookup deduplication key directly from untrusted entry fields without validating that those values are hashable scalars:
```python
key = (
    entry.get("entryType"),
    entry.get("name"),
    entry.get("startTime"),
    entry.get("duration"),
    entry.get("value"),
    entry.get("hadRecentInput"),
)
if key in seen:
    continue
```
Because `record_timing_vitals` is exposed to page JS via `context.expose_binding()`, an untrusted or hostile page can invoke `window.record_timing_vitals({ origin: location.origin, reason: 'pagehide', entries: [{ entryType: ['bad'], name: 'x', startTime: 0 }] })` (or pass a `dict`/`list` for any of the 6 fields). `key in seen` immediately raises an unhandled `TypeError: unhashable type: 'list'` (or `'dict'`), crashing the binding callback and rejecting valid trailing entries in the same batch.
**Fix:** Validate/normalize key components to hashable scalar primitives (or skip malformed entries) before constructing the tuple:
```python
def _scalar(val):
    return val if (val is None or isinstance(val, (str, int, float, bool))) else None

for entry in entries:
    if not isinstance(entry, dict):
        continue
    et = entry.get("entryType")
    if not isinstance(et, str):
        continue
    key = (
        et,
        _scalar(entry.get("name")),
        _scalar(entry.get("startTime")),
        _scalar(entry.get("duration")),
        _scalar(entry.get("value")),
        _scalar(entry.get("hadRecentInput")),
    )
    if key in seen:
        continue
    seen.add(key)
    new_entries.append(entry)
```

### CR-02: Missing Python-Side Payload Byte Caps and Field Allowlists on Untrusted JS Bindings

**File:** `browser_manager.py:2647-2653`, `browser_manager.py:3295-3311`, `storage_probes.py:661-714`
**Issue:** Both new `expose_binding` handlers trust JS-side bounds instead of enforcing byte/size caps and schema allowlists in Python:
1. `_on_indexeddb_mutation()` (`browser_manager.py:2647-2652`) performs `emit_record = dict(payload)` with **zero** serialized byte cap and **zero** field allowlist. Untrusted page JS can call `window.record_indexeddb_mutation(...)` directly (bypassing `INDEXEDDB_HOOK_JS`'s `MAX_STR_LEN = 65536`) to inject multi-megabyte payloads into `indexeddb.jsonl` and overwrite/spoof schema fields such as `truncated`, `truncation_reason`, `snapshot_id`, `artifact_path`, or `byte_length`. Even when routed through `INDEXEDDB_HOOK_JS`, `safeVal()` (`storage_probes.py:661-714`) caps individual string length and recursion depth, **not** total key count or total serialized bytes (e.g., an object with 200 keys × 64 KiB strings produces ~12.8 MiB in a single mutation event).
2. `_on_timing_vitals()` (`browser_manager.py:3295-3311`) caps only `len(entries) <= _MAX_TIMING_ENTRIES`, not per-entry or total serialized byte size, and forwards untrusted `origin`, `reason`, and arbitrary `entry` keys directly into `timing.jsonl`. A page can call `window.record_timing_vitals({ entries: [{ entryType: 'mark', name: 'x', startTime: 1, detail: 'A'.repeat(10_000_000) }] })` to bypass `MAX_DETAIL_LEN = 4096`.
**Fix:**
1. Allowlist expected fields in `_on_indexeddb_mutation()` (`operation`, `origin`, `database`, `store`, `key`, `value`, `truncated`) and clamp `origin`/`reason` string lengths in `_on_timing_vitals()`.
2. Enforce a Python-side serialized JSON byte cap (e.g., via `len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8"))`) in both `_on_indexeddb_mutation()` and `_on_timing_vitals()`, emitting a bounded truncated marker or dropping oversized entries cleanly before submitting to `PersistenceWorker`.
3. Add a total node/key/char budget inside `INDEXEDDB_HOOK_JS`'s `safeVal()` so benign large IDB records cannot freeze IPC before reaching Python.
```python
_ALLOWED_IDB_MUTATION_FIELDS = ("operation", "origin", "database", "store", "key", "value", "truncated")
_MAX_IDB_MUTATION_JSON_BYTES = 256 * 1024

emit_record = {k: payload[k] for k in _ALLOWED_IDB_MUTATION_FIELDS if k in payload}
emit_record["kind"] = "mutation"
emit_record["truncated"] = bool(emit_record.get("truncated", False))
# Verify serialized byte size before emitting; replace oversized value with truncated stub.
if len(json.dumps(emit_record, ensure_ascii=False, default=str).encode("utf-8")) > _MAX_IDB_MUTATION_JSON_BYTES:
    emit_record["value"] = None
    emit_record["truncated"] = True
    emit_record["truncation_reason"] = "max_mutation_payload_bytes"
```

## Warnings

### WR-01: Unbounded `base64.b64decode()` Allocates Full Payload Before Byte-Cap Check

**File:** `browser_manager.py:2769-2785`, `browser_manager.py:2915-2934`
**Issue:** Both `_capture_indexeddb()` and `_capture_cache_storage()` call `base64.b64decode(b64_data, validate=True)` *before* checking `max_bin` / `max_entry` (or remaining session budget). If a hostile or buggy page returns a 100 MiB `data_b64` / `body_b64` string, Python allocates ~75 MiB of decoded bytes in memory only to immediately discard it with `truncation_reason = "max_idb_binary_bytes"` / `"max_cache_storage_body_size"`.
**Fix:** Pre-check the Base64 string length against the maximum encoded length `((limit + 2) // 3) * 4` (with optional `+ 4` margin if accounting for padding) before calling `base64.b64decode()`:
```python
max_b64_len = ((max(0, max_entry) + 2) // 3) * 4
if len(b64_data) > max_b64_len:
    body_rec["truncated"] = True
    body_rec["truncation_reason"] = "max_cache_storage_body_size"
    self._submit_stream_event("cache_storage", "cache_storage.jsonl", body_rec, required=False)
    continue
```
(Apply the same pre-check against `max_bin` in `_capture_indexeddb()`, keeping the post-decode `len(raw_bin) > max_bin` check as defense-in-depth.)

### WR-02: Static `<style>` CSSOM Comparison Causes Duplicate Output and Starves `adoptedStyleSheets` Budget

**File:** `browser_manager.py:505-520`
**Issue:** For non-empty `<style>` elements, `DOM_SERIALIZER_JS` compares `staticText.replace(/\s+/g, '')` against `res.css.replace(/\s+/g, '')` to detect runtime `sheet.insertRule()` additions. Because browser CSSOM serialization normalizes CSS (adding trailing semicolons, converting `#fff` to `rgb(255, 255, 255)`, expanding shorthands, and stripping CSS comments), almost every non-trivial static `<style>` block differs from `staticText`. As a result, unchanged inline `<style>` tags get duplicated as `<style data-recorder-cssom="true">...</style>` and consume `MAX_CSSOM_TOTAL_BYTES` (2 MiB) *before* `document.adoptedStyleSheets` and shadow root `adoptedStyleSheets` are serialized — potentially truncating real adopted styles out of the snapshot.
**Fix:** Only emit the extra `<style data-recorder-cssom="true">` block when there is concrete evidence of runtime mutation (e.g., comparing rule count against a parsed baseline or only emitting CSSOM rules for empty `<style>` elements / sheets modified via tracked `insertRule` / `deleteRule` / `replaceSync`), or reserve a dedicated portion of `MAX_CSSOM_TOTAL_BYTES` for `adoptedStyleSheets` so inline `<style>` elements cannot starve them.

### WR-03: `TIMING_SNAPSHOT_JS` Slices Web Vitals Behind `resource` Entries

**File:** `timing_probes.py:303-334`
**Issue:** `TIMING_SNAPSHOT_JS` pushes all `navigation` and `resource` entries first, appends Web Vitals entries afterward, and then applies `mapped.slice(0, maxEntries)` (where `maxEntries = 500`). On any resource-heavy page with ~480+ `resource` entries, all Web Vitals (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) are silently sliced off and marked `truncated: true` even when `WEB_VITALS_OBSERVER_JS` captured them cleanly.
**Fix:** Reserve capacity for Web Vitals (or append `navigation` + Web Vitals first and fill remaining slots up to `maxEntries` with `resource` entries), so the 6 Web Vitals types are not crowded out by network resource waterfalls.

### WR-04: `readStore()` Promise in `INDEXEDDB_SNAPSHOT_JS` Can Hang Forever on Cursor Exception

**File:** `storage_probes.py:473-507`
**Issue:** Inside `req.onsuccess`, `cursor.key`, `cursor.value`, and `cursor.continue()` execute without a `try/catch`. If any of them throws synchronously (e.g., `TransactionInactiveError`, `InvalidStateError`, or a structured-clone/DataError exception), the `Promise` returned by `readStore()` never resolves or rejects, hanging `await readStore(...)` -> `page.evaluate(INDEXEDDB_SNAPSHOT_JS)` until Playwright times out.
**Fix:** Wrap the body of `req.onsuccess` in `try { ... } catch (e) { resolve({ records: records, truncated: truncated, error: String(e) }); }` while keeping zero `await` calls before `cursor.continue()`.

### WR-05: `readBoundedResponseBody()` Buffers Up to `maxBodyBytes` Even When `remainingTotal` Is Exhausted

**File:** `storage_probes.py:856-901`
**Issue:** Inside `readBoundedResponseBody()`, the streaming `getReader()` loop checks `if (total > maxBytes)` and cancels early, but does **not** check `if (total > remainingTotal)`. When `remainingTotal` is small (e.g., 10 bytes) and `maxBodyBytes` is 2 MiB, every subsequent cached response still reads, buffers, and merges up to 2 MiB into a `Uint8Array` before discarding it as `max_cache_storage_bytes` (same pattern in the `clone.arrayBuffer()` fallback on lines 903-924).
**Fix:** Check `remainingTotal` inside the streaming loop before buffering further:
```js
const effectiveLimit = Math.min(maxBytes, remainingTotal);
if (total > effectiveLimit) {
    try { await reader.cancel(); } catch (e) {}
    const reason = (total > maxBytes) ? 'max_cache_storage_body_size' : 'max_cache_storage_bytes';
    return { opaque: false, body_status: 'TRUNCATED', body_b64: null, body_size: total, body_truncated: true, truncation_reason: reason };
}
```

### WR-06: Inconsistent Lock Discipline and Inline Session-Ref Duplication in `BrowserManager`

**File:** `browser_manager.py:837-861`, `browser_manager.py:2623-2652`, `browser_manager.py:2660-2665`, `browser_manager.py:2714-2719`, `browser_manager.py:2780-2785`, `browser_manager.py:2809-2812`, `browser_manager.py:2928-2934`, `browser_manager.py:3244-3266`
**Issue:**
- `_on_indexeddb_mutation()` calls `_sync_storage_session_refs(storage)` (which resets `_idb_mutation_counter`, `_idb_mutation_truncated_logged`, `_idb_bytes_written`, and `_seen_timing_keys`) *outside* `self.recorder.lock`, then acquires `self.recorder.lock` right after to mutate `_idb_mutation_counter` and `_idb_mutation_truncated_logged`.
- `_submit_timing_entries()` reads and mutates `self._seen_timing_keys` *outside* `self.recorder.lock`, then acquires `self.recorder.lock` right after for `_timing_counter`.
- `_capture_indexeddb()` and `_capture_cache_storage()` read/update `_idb_bytes_written` and `_cache_storage_bytes_written` outside `self.recorder.lock`.
- `_capture_cache_storage()` (lines 2809-2812) duplicates the `_cache_storage_storage_ref` reset inline instead of calling `self._sync_storage_session_refs(storage)` like `_capture_indexeddb()` and `_capture_timing_snapshot()`.
**Fix:** Move the `_sync_storage_session_refs()` state resets and `_seen_timing_keys` / `*_bytes_written` reads-and-updates under `self.recorder.lock` (while still releasing `self.recorder.lock` before calling `page.evaluate()` or `_submit_stream_event()`), and replace lines 2809-2812 in `_capture_cache_storage()` with `self._sync_storage_session_refs(storage)`.

### WR-07: `INDEXEDDB_HOOK_JS` Serializes `IDBKeyRange` Arguments as `{}`

**File:** `storage_probes.py:661-714`, `storage_probes.py:735`
**Issue:** `store.delete(key)` frequently accepts an `IDBKeyRange` (e.g., `IDBKeyRange.bound(1, 10)`). Because `IDBKeyRange` exposes `lower`, `upper`, `lowerOpen`, and `upperOpen` as prototype getters rather than own enumerable properties, `Object.keys(v)` returns `[]` and `safeVal()` emits `{}` — silently losing the deleted key range.
**Fix:** Handle `typeof IDBKeyRange !== 'undefined' && v instanceof IDBKeyRange` explicitly inside `safeVal()` in `INDEXEDDB_HOOK_JS`:
```js
if (typeof IDBKeyRange !== 'undefined' && v instanceof IDBKeyRange) {
    return {
        __type: 'IDBKeyRange',
        lower: safeVal(v.lower, seen, depth + 1, state),
        upper: safeVal(v.upper, seen, depth + 1, state),
        lowerOpen: Boolean(v.lowerOpen),
        upperOpen: Boolean(v.upperOpen)
    };
}
```

### WR-08: Missing / Vacuous Assertions in Two New Phase 20 Tests

**File:** `recorder_tests/test_indexeddb_and_cache_storage.py:865-867`, `recorder_tests/test_visual_timing_and_metadata.py:389-392`
**Issue:**
1. `test_live_indexeddb_binary_export_and_ghost_db_guard` (`test_indexeddb_and_cache_storage.py:865-867`) registers `unhandledrejection` and `error` listeners populating `window.__testPageErrors`, but never asserts `window.__testPageErrors` is empty — it only checks `console.jsonl` for two substrings. Unhandled rejections or page errors not echoed to `console.jsonl` would pass silently.
2. `test_timing_vitals_binding_guards_and_dedup_unit` (`test_visual_timing_and_metadata.py:389-392`) has the comment `# Static check: main_chrome_cdp never registers record_timing_vitals`, yet only asserts `'expose_binding("record_timing_vitals"' in bm_src` and `'WEB_VITALS_OBSERVER_JS' in bm_src` — it never inspects `_run_pure_cdp` (unlike `test_indexeddb_and_cache_storage.py:1091-1094`).
**Fix:**
1. Read and assert `window.__testPageErrors == []` via a page evaluate before finalizing (or assert zero matching entries via a Playwright page error callback).
2. Check `pure_cdp_src = inspect.getsource(bm_mod.BrowserManager._run_pure_cdp)` and assert `"WEB_VITALS_OBSERVER_JS" not in pure_cdp_src` and `"record_timing_vitals" not in pure_cdp_src`.

## Info

### IN-01: Duplicated JS Probe Helper Functions

**File:** `timing_probes.py:17-111` vs `timing_probes.py:200-301`, `storage_probes.py:269-276` vs `storage_probes.py:804-811`
**Issue:** `round2`, `round4`, `safeDetail`, `VITAL_TYPES`, `MAX_DETAIL_LEN`, and `mapVital`/`mapVitalFallback` are duplicated verbatim between `WEB_VITALS_OBSERVER_JS` and `TIMING_SNAPSHOT_JS` in `timing_probes.py`. Likewise, `uint8ToBase64` is duplicated identically between `INDEXEDDB_SNAPSHOT_JS` and `CACHE_STORAGE_SNAPSHOT_JS` in `storage_probes.py`.
**Fix:** Extract small Python string constants (e.g., `_UINT8_TO_B64_JS`, `_VITAL_MAPPER_JS`) and interpolate them into the standalone probe strings so each probe remains self-contained without drift.

### IN-02: `INDEXEDDB_SNAPSHOT_JS` Pass 1 / Pass 2 Budget Ordering Favors Later `ArrayBuffer` Over Earlier `Blob`/`File`

**File:** `storage_probes.py:397-436`, `storage_probes.py:565-610`
**Issue:** In Pass 1, `ArrayBuffer`/TypedArray payloads decrement `remainingBinaryBudget` immediately, while `Blob`/`File` entries defer decrementing until Pass 2. If record 1 is a 2 MiB `Blob` and record 2 is a 2 MiB `ArrayBuffer` under a 2 MiB budget, record 2 wins the budget and record 1 is truncated as `max_indexeddb_size`.
**Fix:** Reserve `Math.min(v.size, maxBinaryBytes)` in Pass 1 (or deduct lazily while honoring cursor order) if deterministic record-order truncation matters.

### IN-03: `INDEXEDDB_HOOK_JS` Logs Failed Async Requests as Normal Mutations

**File:** `storage_probes.py:729-755`
**Issue:** `INDEXEDDB_HOOK_JS` emits `add`/`put`/`delete`/`clear` synchronously right after `orig.apply(this, arguments)` returns an `IDBRequest`, before the asynchronous request succeeds or fails. For example, a duplicate `st.add(...)` that fails asynchronously with `ConstraintError` is recorded identically to a committed write (with no `outcome`/`error` field).
**Fix:** Keep synchronous invocation logging if desired, and optionally attach `onerror` or note `"phase": "invoked"` so downstream consumers do not mistake rejected writes for committed mutations.

### IN-04: CSSOM Byte Caps Measured in UTF-16 Code Units Instead of UTF-8 Bytes

**File:** `browser_manager.py:365-377`
**Issue:** `MAX_CSSOM_SHEET_BYTES` (`512 * 1024`) and `MAX_CSSOM_TOTAL_BYTES` (`2 * 1024 * 1024`) are compared against JS string `.length` (UTF-16 code units) rather than UTF-8 byte length. CSS containing non-ASCII characters (e.g., icon fonts, CJK content rules, emoji) can serialize up to 3× larger in UTF-8.
**Fix:** Measure byte length with `TextEncoder` when available (or document the cap as character units).

### IN-05: Redundant Function-Local `import datetime` Statements

**File:** `browser_manager.py:2628`, `browser_manager.py:2682`, `browser_manager.py:2835`
**Issue:** `datetime` is already imported at module level (`browser_manager.py:8`), so the local `import datetime` statements inside `_on_indexeddb_mutation()`, `_capture_indexeddb()`, and `_capture_cache_storage()` are redundant.
**Fix:** Remove the redundant local imports.

### IN-06: Negative Cap Config Values Not Clamped With `max(0, ...)`

**File:** `browser_manager.py:2663`, `browser_manager.py:2814`, `storage_probes.py:264`, `storage_probes.py:800`
**Issue:** `max_idb_binary_bytes` and `max_cache_storage_body_size` are not clamped with `max(0, ...)` (unlike `remainingTotalBytes`). Passing a negative number would make `blobRef.slice(0, maxBinaryBytes)` interpret it as a negative end offset if ever reached.
**Fix:** Clamp with `max(0, ...)` in Python and `Math.max(0, ...)` in JS.

### IN-07: Shared Non-Circular DAG References Labeled `"[Circular]"` in `safeVal()`

**File:** `storage_probes.py:445-456`, `storage_probes.py:701-712`
**Issue:** `safeVal()` adds visited objects to a `WeakSet` (`seen`) without deleting them on backtrack, so shared sibling references (`{ a: obj, b: obj }`) serialize `b` as `"[Circular]"` even though the object graph is acyclic.
**Fix:** Maintain an active-ancestor `Set` and call `seen.delete(v)` in a `finally` block after recursing (if preserving DAG fidelity matters).

---

_Reviewed: 2026-12-25T13:45:00Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: standard_
