# Phase 9: Client-Side Storage & Live State — Discussion Log

**Date:** 2026-12-24
**Mode:** Interactive discuss-phase

## Areas Selected
1. Web Storage snapshots & mutation bounds (`STO-01`, `STO-02`)
2. IndexedDB bounds & artifact layout (`STO-03`)
3. Cache Storage scope & caps (`STO-04`)
4. Live cookie tracking (`STO-05`)

## Questions & Selections

### 1. Web Storage
- **Options:** Full lifecycle + bounded values (Recommended) / Load & Stop only / Higher bounds
- **Selected:** Full lifecycle + bounded values — snapshot `localStorage`/`sessionStorage` on `load`, `pagehide`/`beforeunload`, and Stop; live hook `setItem`/`removeItem`/`clear` + cross-tab `storage` event; `64 KB` cap/value, `2 MB` cap/snapshot (`+ truncated`).

### 2. IndexedDB
- **Options:** 25 MB `max_indexeddb_size` (Recommended) / Smaller 5 MB cap Stop-only / Include small base64 binaries
- **Selected:** `25 MB` `max_indexeddb_size` — snapshot on `load` (best-effort) and Stop/shutdown to `indexeddb/<safe>.json` via `"stream_artifact"`; max `1,000` records/store; summarize binary `ArrayBuffer`/`TypedArray`/`Blob` values safely with explicit `truncated` flag.

### 3. Cache Storage
- **Options:** Metadata-only on load & Stop (Recommended) / Stop-only metadata / Larger metadata cap
- **Selected:** Metadata-only on `load` & Stop — cache name, request URL, method, status, headers, content-length/size; max `50` caches and `500` entries/cache (`+ truncated`).

### 4. Live Cookie Tracking
- **Options:** `1.5 s` `context.cookies()` diff polling + Stop diff (Recommended) / Polling + `document.cookie` hook / Slow `5 s` polling
- **Selected:** `1.5 s` `context.cookies()` diff polling + Stop diff — emits `added`/`updated`/`deleted` rows to `cookies.jsonl` on the Playwright thread (honoring `recorded_hosts` filter in `main_chrome`).

## Deferred Ideas
None.
