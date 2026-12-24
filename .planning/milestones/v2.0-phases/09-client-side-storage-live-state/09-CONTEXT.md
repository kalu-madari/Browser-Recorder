# Phase 9: Client-Side Storage & Live State - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Capture browser-side persistence state and live mutations in default Playwright + CDP modes (`isolated` and `main_chrome`): `localStorage`/`sessionStorage` snapshots (`STO-01`) and live mutations (`STO-02`), bounded `IndexedDB` snapshots (`STO-03`), `Cache Storage` metadata (`STO-04`), and live cookie jar diffs (`STO-05`).

</domain>

<decisions>
## Implementation Decisions

### Web Storage (`STO-01`, `STO-02`)
- **D-01:** Capture `localStorage` and `sessionStorage` snapshots per origin/page to `web_storage.jsonl` (`kind: "snapshot"`) on `load`, `pagehide`/`beforeunload` (best-effort), and Stop/shutdown (for open pages while `RECORDING`).
- **D-02:** Hook `Storage.prototype.setItem`, `Storage.prototype.removeItem`, and `Storage.prototype.clear` (idempotent, non-breaking passthrough distinguishing `localStorage` vs `sessionStorage` via `this === window.localStorage`) plus cross-tab `window` `storage` events, emitting `kind: "mutation"` rows to `web_storage.jsonl` (`operation: "setItem" | "removeItem" | "clear" | "storage_event"`, `key`, `old_value`, `new_value`, `origin`, `page_id`, `timestamp`).
- **D-03:** Enforce bounds: **64 KB cap per value** and **2 MB cap per snapshot** with `truncated: true` when clipped. Full unredacted capture preserved.

### IndexedDB (`STO-03`)
- **D-04:** Snapshot `IndexedDB` databases via `indexedDB.databases()` + read-only transactions on `load` (best-effort) and Stop/shutdown, persisting JSON payloads into `indexeddb/<safe_name>.json` through `PersistenceWorker` `"stream_artifact"` (causal artifact-before-manifest write into `indexeddb.jsonl`, `path_field="artifact_path"`).
- **D-05:** Add `AppConfig.max_indexeddb_size: int = 25 * 1024 * 1024` (25 MB). Bound capture to **max 1,000 records per object store** and track session-cumulative `indexeddb` bytes against `max_indexeddb_size` (setting `truncated: true` and `truncation_reason` when capped; never writing a dangling `artifact_path` on artifact write failure).
- **D-06:** Summarize binary/non-JSON values (`ArrayBuffer`, `ArrayBuffer.isView` TypedArrays, `Blob`, `File`, `Date`, `RegExp`, circular refs) safely: e.g. `{"__type": "Blob", "byteLength": ..., "type": ...}` / `{"__type": "ArrayBuffer", "byteLength": ...}` / `Date.toISOString()` so serialization never throws.

### Cache Storage (`STO-04`)
- **D-07:** Snapshot `Cache Storage` metadata via `window.caches.keys()` -> `cache.keys()` -> `cache.match(req)` on `load` (best-effort) and Stop/shutdown into `cache_storage.jsonl` (metadata only: `cache_name`, `url`, `method`, `status`, `status_text`, `headers`, `content_length`, `page_id`, `origin`, `timestamp`).
- **D-08:** Enforce bounds: **max 50 caches** and **500 entries per cache** with `truncated: true` when clipped. Gracefully skip origins where `caches` is undefined or denied (non-secure contexts, `about:blank`, `data:`, opaque origins).

### Live Cookie Jar (`STO-05`)
- **D-09:** Track live cookie jar changes into `cookies.jsonl` via **1.5 s `context.cookies()` diff polling** on the Playwright thread inside `BrowserManager.run()`'s main loop, plus a final diff at Stop/shutdown (inside `_collect_cookies_now()` while `RECORDING` or before seal).
- **D-10:** Key cookies uniquely by `(name, domain, path)` and emit `change: "added" | "updated" | "deleted"` rows (full unredacted cookie dicts) when the serialized cookie state differs from the previous snapshot. Honor the existing `recorded_hosts` filter in `main_chrome` mode (`_cookie_matches_hosts`).

### Config Flags, Persistence & Capabilities
- **D-11:** Add explicit `AppConfig` flags (all defaulting to `True`, plus `max_indexeddb_size`):
  - `enable_web_storage_capture: bool = True`
  - `enable_indexeddb_capture: bool = True`
  - `enable_cache_storage_capture: bool = True`
  - `enable_live_cookies: bool = True`
  - `max_indexeddb_size: int = 25 * 1024 * 1024`
- **D-12:** Route every disk write through `PersistenceWorker` `"stream_jsonl"` / `"stream_artifact"` with `required=False` (non-blocking under queue pressure, tracked in `dropped_stream_events`) so core HTTP `manifest.jsonl` stays protected.
- **D-13:** Update `BrowserManager.apply_capabilities()` honestly (leaving `main_chrome_cdp` untouched):
  - `"web_storage": "supported" if self.cfg.enable_web_storage_capture else "disabled"`
  - `"indexeddb": "supported" if self.cfg.enable_indexeddb_capture else "disabled"`
  - `"cache_storage": "supported" if self.cfg.enable_cache_storage_capture else "disabled"`
  - `"cookies_live": "supported" if (self.cfg.save_cookies and self.cfg.enable_live_cookies) else "disabled"`
- **D-14:** Preserve Phase 6 replay classification: `web_storage.jsonl`, `indexeddb.jsonl`, `cache_storage.jsonl`, and `cookies.jsonl` remain behavioral/state streams (`UnsupportedReplayFeature` under strict/non-strict honesty policy).

### Agent's Discretion
- Exact JS helper names and `expose_binding` names (`record_web_storage`).
- Whether Stop-time storage snapshots run inside `finalize_capture_session()` (via a priority command or synchronous Playwright-thread hook) — keep it bounded with a short timeout so Stop never hangs on unresponsive tabs.
- Handling `SecurityError` cleanly on `about:blank`, `data:`, sandboxed iframes, and cross-origin storage access.

</decisions>

<canonical_refs>
## Canonical References

- `.planning/PROJECT.md` — v2.0 goals, unredacted data policy, repo boundaries
- `.planning/REQUIREMENTS.md` — `STO-01`..`STO-05`
- `.planning/ROADMAP.md` — Phase 9 scope and success criteria
- `.planning/phases/06-schema-v3-foundation-replay-compatibility/06-CONTEXT.md` — `SCHEMA_VERSION = 3`, lazy `"stream_jsonl"` / `"stream_artifact"` contract, replay split policy
- `browser_manager.py` — `_collect_cookies_now()`, `apply_capabilities()`, `run()` loop, `_drain_commands()`, `_drain_priority_commands()`, `on_page()`
- `persistence_worker.py` — `"stream_jsonl"`, `"stream_artifact"`, `dropped_stream_events`
- `storage.py` — `append_stream_jsonl()`, `save_stream_artifact()`, `self.capabilities`
- `config.py` — `AppConfig`
- `recorder_tests/test_config_honesty.py` — `_EXPECTED_COMMITTED_FIELDS` (must be updated when adding `AppConfig` fields!)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `PersistenceWorker` `"stream_artifact"` already enforces causal artifact-before-manifest ordering and clears `path_field` to `None` on artifact failure (zero dangling pointers).
- `BrowserManager._collect_cookies_now()` already handles `main_chrome` `recorded_hosts` filtering cleanly on the Playwright thread via `_cookie_matches_hosts()`.
- `BrowserManager.run()` already runs a periodic monotonic tick (`last_cdp_reconcile` every `0.5 s`) — adding a `last_cookie_poll` tick every `1.5 s` reuses the exact same non-blocking loop pattern.

### Integration Points
- `config.py`: add `enable_web_storage_capture`, `enable_indexeddb_capture`, `enable_cache_storage_capture`, `enable_live_cookies`, `max_indexeddb_size`.
- `browser_manager.py`:
  - `WEB_STORAGE_HOOK_JS` init script + `record_web_storage` binding (installed when `enable_web_storage_capture=True`).
  - JS snapshot constants (`WEB_STORAGE_SNAPSHOT_JS`, `INDEXEDDB_SNAPSHOT_JS`, `CACHE_STORAGE_SNAPSHOT_JS`) evaluated strictly on the Playwright thread inside bounded `capture_page_storage` commands (triggered on `load` and Stop).
  - `_poll_live_cookies()` called every `1.5 s` in `run()` and inside `_collect_cookies_now()` / Stop path.
  - `apply_capabilities()` updated for `web_storage`, `indexeddb`, `cache_storage`, and `cookies_live`.
- `recorder_tests/test_config_honesty.py`: update `_EXPECTED_COMMITTED_FIELDS` and field count for the 5 new `AppConfig` fields.

</code_context>

<specifics>
## Specific Ideas

- Never let a slow/broken origin's `IndexedDB` or `Cache Storage` snapshot stall Stop/shutdown — skip `about:`/`chrome:`/`devtools:`/`data:` URLs immediately, guard every JS promise with `try/catch`, and respect `self.running`.
- For `cookies.jsonl`, reset `_last_cookie_state` when starting a new session (`start_recording` / `prepare_next_session`) or on first poll during `RECORDING` so the baseline reflects the actual session start cleanly.
- Remember `Storage.prototype` methods can be called inside try/catch blocks where `this` throws `SecurityError` — always invoke the original method first and return its result unchanged without altering page behavior or exceptions.

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within Phase 9 scope.

</deferred>

---

*Phase: 09-Client-Side Storage & Live State*
*Context gathered: 2026-12-24*
