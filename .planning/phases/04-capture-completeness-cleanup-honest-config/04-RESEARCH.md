# Phase 04: Capture Completeness, Cleanup & Honest Config — Research

**Researched:** 2026-12-23
**Domain:** Browser Recorder capture fidelity (DOM/Shadow DOM, downloads, frame/navigation lifecycle cleanup, CDP-only reconciliation, `DevToolsActivePort` validation, `AppConfig` honesty & injection)
**Confidence:** HIGH (all source files read directly; `R8` empirically verified against live ephemeral HTTP server on Windows Python `3.12.10` / Playwright `1.65.2`)

## Summary

Phase 04 resolves six requirements (`REC-07`, `REC-08`, `REC-09`, `REC-10`, `REC-11`, `REC-13`) plus `DevToolsActivePort` validation (Roadmap SC 3) and Phase 3 open review item `I-06`. Every gap was verified directly against the current repository code, and the mandatory `R8` download spike was executed under both `isolated` (`launch_persistent_context(..., accept_downloads=True)`) and `main_chrome` (`connect_over_cdp(..., no_defaults=True)`) modes against a slow local HTTP server on `127.0.0.1:0`.

Two findings stand out as high-impact surprises for planning:
1. **`R8` (`main_chrome` remote CDP downloads):** With Playwright `1.65.2` and `connect_over_cdp(endpoint, no_defaults=True)` (the mode `browser_manager.py:345` uses to avoid mutating a user's real Chrome profile), **Playwright's `page.on("download")` never fires at all** and page-level CDP download events never fire (`cdp_events=[]`). Sending `Browser.setDownloadBehavior(behavior="allowAndName", ...)` on a browser-level CDP session delivers CDP download events/files but alters the user's **browser-global** download folder, which is unsafe as a silent default. Meanwhile, in `isolated` mode, `download.save_as()` **does not block** concurrent Playwright network events (`request`, `response`, `requestfinished`) — greenlet switching pumps them cleanly — though calling `save_as()` synchronously inside `BrowserManager._drain_commands()` pauses draining other queued commands (`capture_dom`, `navigation`, `record_interaction`, `snapshot_cookies`) and `stop()` until completion or cancellation.
2. **`REC-08` & `REC-13` existing test contracts:** `recorder_tests/test_record_cli_contract.py:529` explicitly asserts `downloads.jsonl` does **not** exist when no downloads occur (so `StorageManager.init_files()` must NOT eagerly create `downloads.jsonl`). `recorder_tests/test_record_cli_contract.py:416-418` explicitly asserts global `config.config` flags were mutated (so removing global mirroring in `record_cli.py` requires updating that test in the same plan).

**Primary recommendation:** Execute Phase 04 in three small, clean plans: (1) DOM Shadow DOM serialization (`REC-07`) + `DevToolsActivePort` validation + `FrameRegistry`/navigation leak fixes (`REC-09`, `REC-10`), (2) honest download persistence (`REC-08`) + bounded CDP-only reconciliation (`REC-11`), and (3) complete `AppConfig` honesty audit + `self.cfg` injection finishing `I-06` (`REC-13`). Keep `SCHEMA_VERSION = 2` (all additions are additive and backward-compatible).

---

## 1. Executive Summary & Architectural Fit

### Integration with Phase 3 Foundations

Phase 04 builds directly on Phase 3's bounded persistence and concurrency contracts:

- **`PersistenceWorker` (`persistence_worker.py`):** Single-consumer FIFO daemon thread (`WriteTask` kinds at `persistence_worker.py:44-56`). All manifest/JSONL appends and chunked SHA-256 writes run off `NetworkRecorder.lock` and off Playwright event callbacks.
  - `storage.py:24-52` provides `_write_bytes_atomic_chunked(filepath, data, *, chunk_size=65536)` — note it accepts in-memory `bytes`. For downloads (`REC-08`), add a **file-to-file streaming hash/finalize helper** (e.g., `_hash_file_chunked()` + `os.replace()`) so multi-hundred-MB downloads never load into RAM.
  - `storage.py:286-289` shows the Phase 3 `predict_*_path` pattern (`predict_request_body_path()`). Mirror this with `predict_download_path(dl_id, suggested_filename, url)` returning synthetic `downloads/<safe_dl_id><safe_ext>` without ever putting `suggested_filename` on disk.
  - `storage.py:114-123` latches required write failures into sticky `has_required_write_failure` / `storage_errors` via `_record_write_result()`. Download manifest/file errors should flow through the same `StorageWriteResult` contract.
- **Queue Separation & Teardown (`browser_manager.py`, `network_recorder.py`):**
  - `BrowserManager` owns the Playwright Sync API thread (`BrowserManager.run()`), drains `_priority_commands` and `command_queue` (`maxsize=8192`), and emits lifecycle states onto `control_queue`.
  - `NetworkRecorder.finalize_capture_session()` (`network_recorder.py:2419-2473`) owns the 5-step teardown: `begin_drain() -> wait_for_inflight() -> stop/join BM (or snapshot_cookies) -> seal_and_flush() -> storage.finalize()`.
  - `REC-11` (`reconcile_cdp_only`) fits cleanly inside `BrowserManager`'s main loop (periodic off-lock sweep) and inside `handle_page_close()` / `seal_and_flush(force=True)` — strictly preserving the rule that Playwright IPC stays on the Playwright thread and disk I/O runs on `PersistenceWorker`.
- **Full Unredacted Capture Boundary:** Per project rules (`GEMINI.md` / `ROADMAP.md`), passwords, tokens, cookies, tabs, and input values MUST remain fully unredacted in DOM snapshots, interactions, and network logs. `REC-13` removes/documents the misleading `record_text_input_values=False` flag without introducing redaction.
- **Schema Compatibility (`SCHEMA_VERSION = 2`):**
  - `models.py:6` defines `SCHEMA_VERSION: int = 2`. No bump to `3` is needed:
    - New `DownloadRecord` fields carry safe defaults so legacy `v1`/`v2` rows remain readable (`replay/loader.py:285-287` streams `downloads.jsonl` dicts without strict field allowlisting).
    - `correlation_state = "CDP_ONLY_UNCORRELATED"` is not in `replay/matcher.py:69` (`_FAILURE_STATES = frozenset({"CDP_ONLY_FAILED", "PLAYWRIGHT_ONLY_FAILED"})`), so replay naturally routes it to `_pool`, never `_failure_pool`.
    - Optional `capabilities` / `limitations` dict in `session.json` is ignored by `validate_schema_version()` (`models.py:29-42`).

### Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| DOM serialization (`__recorder_serializeDOM`) | Browser JS (init script) | `BrowserManager.capture_frame_dom` / `PersistenceWorker` | Only browser DOM JS can traverse live open `shadowRoot`s and form state; worker writes HTML & SHA-256 off-lock. |
| Download capture (`download.save_as`) | `BrowserManager` (PW thread) | `PersistenceWorker` / `StorageManager` | Playwright `Download` is greenlet-bound to the PW thread; chunked hashing, `os.replace`, and `downloads.jsonl` append belong on the worker/storage layer. |
| `FrameRegistry.remove_frame` cleanup (`REC-09`) | `NetworkRecorder.FrameRegistry` | `BrowserManager._on_frame_detached` | Registry owns `_mapping` and `_page_frames` invariants under `self.lock`. |
| `frame_urls`/`latest_nav_id`/`latest_dom_id` cleanup (`REC-10`) | `BrowserManager` | — | Owned and mutated exclusively on the Playwright thread. |
| CDP-only grace reconciliation (`REC-11`) | `NetworkRecorder` | `BrowserManager` (periodic tick) / `PersistenceWorker` | `NetworkRecorder` owns `pending_cdp`, `cdp_timing_fps`, and lifecycle state; BM triggers periodic ticks. |
| `DevToolsActivePort` validation | `browser_manager._read_devtools_active_port` | — | Boundary validation before building CDP WebSocket URL. |
| `AppConfig` honesty & `self.cfg` injection (`REC-13`, `I-06`) | `config.py` / `BrowserManager` / `gui.py` / `record_cli.py` | Docs (`README.md`, `SKILL.md`, `handoff.md` noted) | Each component reads exclusively its injected `self.cfg`; global singleton mutation removed. |

---

## 2. Detailed Findings & Exact Code Locations

### 2.1 `REC-07` (`R7`): `__recorder_serializeDOM` & DOM Snapshot Pipeline

**Current implementation & defects** (`[VERIFIED: browser_manager.py:416-420, 521-547, 960-1035]`):

1. **Defined but NEVER invoked:**
   - `window.__recorder_serializeDOM` is defined inside `self.context.add_init_script(...)` at `browser_manager.py:521-547`.
   - `capture_frame_dom()` at `browser_manager.py:982-1003` ignores it completely and instead evaluates an inline `sync_js` using `document.documentElement.cloneNode(true)` + `clone.outerHTML`, which silently drops **all** shadow roots.
2. **Gated behind `enable_interactions`:**
   - `self.context.add_init_script(...)` sits inside `if config.enable_interactions:` (`browser_manager.py:416`). Running with `--no-interactions` (while `enable_dom_snapshots=True`) never injects `window.__recorder_serializeDOM` at all.
3. **Missing HTML escaping for text nodes & incomplete attribute escaping:**
   - `browser_manager.py:523`:
     > `if (node.nodeType === Node.TEXT_NODE) return node.nodeValue;`
     Unescaped `&`, `<`, `>` in text nodes emit malformed HTML. Note: raw-text elements (`script`, `style`, `xmp`, `iframe`, `noembed`, `noframes`, `noscript`, `plaintext`) must **not** HTML-escape their text children, whereas normal elements MUST escape `& -> &amp;`, `< -> &lt;`, `> -> &gt;`.
   - `browser_manager.py:529`:
     > `html += ' ' + attr.name + '="' + attr.value.replace(/"/g, '&quot;') + '"';`
     Missing `& -> &amp;`, `< -> &lt;`, `> -> &gt;` (escape `&` **first** to avoid double-escaping).
4. **No void-element handling:**
   - `browser_manager.py:543`:
     > `html += '</' + node.tagName.toLowerCase() + '>';`
     Unconditionally closes HTML void elements (`area`, `base`, `br`, `col`, `embed`, `hr`, `img`, `input`, `link`, `meta`, `param`, `source`, `track`, `wbr`), emitting invalid HTML such as `<input ...></input>` and `<br></br>`.
5. **Form live state not captured by `__recorder_serializeDOM`:**
   - Current `sync_js` (`browser_manager.py:986-999`) syncs `input`/`textarea`/`select` live `.value`/`.checked` onto a clone (note: even `sync_js` puts `.value` into `value="..."` on `<textarea>` instead of text content, and doesn't sync `<option selected>`!). The fixed serializer should serialize live `input` (`checked` for checkbox/radio, `value` attribute for all others including `type="password"` — **unredacted!**), `<textarea>` escaped live text content, and `<option selected>` state directly during serialization without mutating the live DOM.
6. **`<template>` content & `<!DOCTYPE>` missing:**
   - `browser_manager.py:540-542` iterates `node.childNodes` only; for `HTMLTemplateElement`, children live in `node.content.childNodes` (required for nested declarative shadow templates).
   - Starts at `document.documentElement` (`browser_manager.py:546`), omitting `document.doctype` serialization (`<!DOCTYPE html>`) and not guarding `if (!document.documentElement) return '';`.
7. **Open vs closed shadow roots:**
   - `node.shadowRoot` (`browser_manager.py:533`) only exposes **open** shadow roots. **Closed** shadow roots (`attachShadow({ mode: 'closed' })`) return `node.shadowRoot === null` and are unavailable to DOM serialization.
   - Emitting `<template shadowrootmode="open">...</template>` accurately represents open shadow roots. **Explicitly document** that closed shadow roots are unavailable (do **not** expose closed shadow roots via a WeakMap monkey-patch inside the serializer; note `browser_manager.py:444-449` currently wraps `attachShadow` only for `observeMutations(shadowRoot)`).
8. **`main_chrome` pre-existing tabs:**
   - In `main_chrome` mode, tabs open *before* `add_init_script()` ran will not have `window.__recorder_serializeDOM`. In `capture_frame_dom()`, check `typeof window.__recorder_serializeDOM === 'function'`; if absent (e.g., pre-existing tab or `about:blank` created before injection), either inject the serializer function inline in the evaluate payload or define a single shared JS constant `DOM_SERIALIZER_JS` reused in both `add_init_script` (gated on `self.cfg.enable_dom_snapshots`) and `capture_frame_dom()`. Using a shared Python constant guarantees zero drift and works on pre-existing tabs.
9. **Line 416 `add_init_script` split:**
   - Inject `DOM_SERIALIZER_JS` whenever `self.cfg.enable_dom_snapshots` is `True` (independent of `self.cfg.enable_interactions`).
   - Keep `record_interaction`/`record_mutation` bindings and interaction/mutation script gated on `self.cfg.enable_interactions`.

**Recommended minimal serializer design (single JS source constant):**
- Escape helpers: `escapeText(s)` (`&`, `<`, `>`), `escapeAttr(s)` (`&`, `"`, `<`, `>`).
- `VOID_ELEMENTS` set of all 14 HTML5 void tags.
- `RAW_TEXT_ELEMENTS` set (`script`, `style`, `xmp`, `iframe`, `noembed`, `noframes`, `noscript`, `plaintext`).
- Serialize `document.doctype` prefix if present, then `serializeNode(document.documentElement)`.
- For `Node.COMMENT_NODE`: `'<!--' + node.nodeValue + '-->'`.
- For `input` (`checkbox`/`radio`): reflect live `node.checked` as presence/absence of `checked`; other `input`: reflect live `node.value` as `value="..."` (unredacted!).
- For `textarea`: emit live `escapeText(node.value)` instead of stale child text nodes.
- For `option`: reflect live `node.selected` as presence/absence of `selected`.
- For `node.shadowRoot` (open only): emit `<template shadowrootmode="open">...</template>` recursing over `node.shadowRoot.childNodes`.
- For `HTMLTemplateElement`: recurse over `node.content.childNodes` when present.
- Note: also guard `node.attributes` iteration and return `''` if `!document.documentElement`.

---

### 2.2 `REC-08` (`R8`): Downloads & Mandatory Empirical Spike Results

**Current implementation & defects:**
- `models.py:242-255`: `DownloadRecord` currently has fields:
  > `download_id`, `sequence`, `page_id`, `frame_id`, `timestamp`, `url`, `suggested_filename`, `path=None`, `error=None`, `success=False`
  No `size`, `sha256`, `status`, `capture_mode`, or `truncated` fields exist.
- `storage.py:55-85`: `StorageManager` creates `resources/`, `request_bodies/`, `websocket/`, `dom/` — **it does NOT create `downloads/`**!
- `storage.py:124-147`: `init_files()` does **NOT** create `downloads.jsonl` eagerly. **Preserve this!** `recorder_tests/test_record_cli_contract.py:529` explicitly asserts:
  > `assert not os.path.exists(os.path.join(storage.capture_dir, "downloads.jsonl"))`
- `browser_manager.py:1132-1174`: `_handle_download()` fabricates fake success:
  > `record.success = True`
  > `record.path = "UNSAVED_METADATA_ONLY"`
- `browser_manager.py:1139`: `frame_id="unknown"` hardcoded (`Download` originates from page context in Playwright; note `download.page` may be present so we can map `main_frame` if available or leave `"unknown"`).
- `browser_manager.py:345`: `main_chrome` attaches with `p.chromium.connect_over_cdp(endpoint, no_defaults=True, timeout=60000)`.
- `browser_manager.py:402,409`: `isolated` mode launches with `accept_downloads=True`.

#### Empirical `R8` Spike Results (Live Verification)

**Environment:** Windows (`win32`), CPython `3.12.10`, Playwright `1.65.2`, Chromium revision `1255` (`chrome-win64/chrome.exe`), ephemeral `ThreadingHTTPServer(("127.0.0.1", 0))`. All temp dirs used isolated scratch paths (never real `user_data/` or `captures/` or user Chrome).

Endpoints tested:
- `/slow-download`: `200 OK`, `Content-Disposition: attachment; filename="test.txt"`, `Content-Length: 1500`, 6 chunks × 250 bytes, 0.30s delay per chunk (~1.5s streaming).
- `/fail-download`: `200 OK`, `Content-Disposition: attachment; filename="broken.txt"`, `Content-Length: 100000`, sends `b"partial-bytes"`, waits 0.2s, sends TCP RST (`SO_LINGER`).
- `/slow-cancel`: `200 OK`, `Content-Disposition: attachment; filename="cancel.bin"`, 40 chunks × 512 bytes, 0.25s delay per chunk.
- `/ping?during=1` / `/ping?during=2` (and `?inline=1` / `?inline=2`): fast `200 OK` JSON scheduled via `setTimeout` at `200ms` and `600ms` inside the page to test concurrent Playwright event delivery during `save_as()`.

##### Mode A: `isolated` (`launch_persistent_context(..., accept_downloads=True)`)

| Test Case | Observed Result | Exact Timing / Values / Exceptions |
|-----------|----------------|------------------------------------|
| Slow download (`save_as` outside handler) | **PASS** — file saved cleanly | `download` event fired at `0.375s` (`suggested='test.txt'`); `dl.save_as(tmp_dest)` ran `0.422s -> 1.906s` (**`1.484s`**); `dl.failure() => None`; `size=1500`, `sha256=a28e39eb9ee83e2e...` |
| Concurrent network events during `save_as()` (outside handler) | **Events NOT blocked** | `/ping?during=1`: `requestfinished` at `0.422s`; `/ping?during=2`: `request` `0.735s`, `response` `0.750s`, `requestfinished` `0.797s` (all fired *while* `save_as` awaited completion) |
| Concurrent network events during `save_as()` (inline inside `on("download")` handler) | **Events NOT blocked** | Handler entered at `0.094s`, finished at `1.641s` (**`1.547s`**); `/ping?inline=1`: `0.250s -> 0.313s`; `/ping?inline=2`: `0.641s -> 0.704s`; `size=1500`, `failure=None` |
| `dl.path()` after `save_as()` | **Succeeds** | `WindowsPath('C:/Users/NAVEEN~1/AppData/Local/Temp/playwright-artifacts-GDLgzd/805d551b-b6e4-4971-a4c8-4bc712731eb9')`, `exists=True` |
| Windows `WinError 32` check immediately after `save_as()` | **No `WinError 32`** | `os.replace(tmp_dest, dest)` succeeded immediately; immediate `os.replace(dest, dest2)` + `os.remove(dest2)` succeeded; `dl.delete()` succeeded |
| Failed download (`/fail-download`, TCP RST mid-body) | **Raises; no partial file** | `dl.save_as(dest_fail)` raised `Error: Download.save_as: canceled` after `~1.187s`; `dl.failure() => 'canceled'`; `dl.path()` raised `Error: Download.path: canceled`; `dest_fail` `exists=False` |
| Cancelled download (`/slow-cancel`, `dl.cancel()`) | **Raises cleanly** | `dl.cancel()` succeeded; `dl.failure() => 'canceled'`; `dl.save_as()` raised `Error: Download.save_as: canceled`; `dl.path()` raised `Error: Download.path: canceled` |

##### Mode B: `main_chrome` simulation (`connect_over_cdp(endpoint, ...)`)

| Sub-mode | `page.on("download")` | `save_as()` / `path()` / `failure()` | CDP Download Events |
|----------|-----------------------|--------------------------------------|---------------------|
| **`connect_over_cdp(endpoint, no_defaults=True)`** *(what `browser_manager.py:345` uses!)* | **NEVER FIRES** (timed out 5s on `/slow-download`, `/fail-download`, and `/slow-cancel`) | N/A (no Playwright `Download` object created) | **None** on page CDP session (`cdp_events=[]`) |
| `no_defaults=True` + explicit `browser.new_browser_cdp_session().send("Browser.setDownloadBehavior", {"behavior": "allowAndName", "downloadPath": dir, "eventsEnabled": True})` | **STILL `False`** (Playwright still does not emit `download`!) | N/A (no PW `Download` object) | **9 events fired:** `Browser.downloadWillBegin` (`frameId`, `guid`, `url`, `suggestedFilename='test.txt'`) -> `Browser.downloadProgress` (`state='completed'`, `receivedBytes=1500`, `totalBytes=1500`, `guid=...`); file written as `<guid>` inside `cdp_dl_dir` |
| `connect_over_cdp(endpoint)` (`no_defaults=False`, default) | **Fires normally** | `save_as()` returned in `1.484s` (`size=1500`, `sha256=a28e39eb9ee83e2e...`, `failure()=None`); `dl.path()` worked locally; no `WinError 32`; `dl.delete()` succeeded; `/fail-download` raised `Error: Download.save_as: canceled` (`failure()='canceled'`); `/slow-cancel` `dl.cancel()` gave `failure()='canceled'` | N/A (Playwright handled internally) |

##### Windows Spike Pitfall Discovered (Relevant to `recorder_tests/`!)
- Launching Playwright's raw Chromium binary (`p.chromium.executable_path`) with `--user-data-dir` pointing to a Windows **8.3 short path** (`C:\Users\NAVEEN~1\AppData\Local\Temp\...` returned by `tempfile.mkdtemp()` on Windows) triggered a native OS GUI popup dialog (`Failed To Create Data Directory: Chromium cannot read and write to its data directory`) and `DevToolsActivePort` never appeared.
- **Fix for Phase 4/5 integration tests:** When launching a raw Chromium subprocess for CDP tests on Windows, resolve `--user-data-dir` to a **long path** (or use a subdirectory with `os.makedirs(..., exist_ok=True)` and avoid `8.3` `~1` paths / pass `GetLongPathNameW`), pass `--headless=new --disable-gpu`, and terminate the process tree with `taskkill /T /F /PID <pid>` in `finally:`.

#### Architectural Design Recommendation for `REC-08`

1. **`DownloadRecord` (`models.py:242-255`)** — additive backward-compatible fields with defaults:
   - `size: int = 0`
   - `sha256: Optional[str] = None`
   - `status: str = "UNKNOWN"` (`"COMPLETED"`, `"FAILED"`, `"CANCELLED"`, `"SKIPPED_TOO_LARGE"`, `"UNSUPPORTED_CDP_MODE"`)
   - `capture_mode: str = "isolated"` (`"isolated"` | `"main_chrome"`)
   - `truncated: bool = False`
   - Reuse existing `path: Optional[str] = None`, `error: Optional[str] = None`, `success: bool = False`.
   - Never set `success=True` unless `save_as()` completed, `dl.failure()` is `None`, the file exists, size was measured, SHA-256 was computed, and the file was atomically moved into `downloads/<dl_id><safe_ext>`.
2. **Synthetic Path Safety (`storage.py`):**
   - Create `self.downloads_dir = os.path.join(self.capture_dir, "downloads")` in `StorageManager.__init__` (`exist_ok=False`), while keeping `downloads.jsonl` **lazily created** on first `save_download_record()` call (preserves `test_record_cli_contract.py:529`).
   - Add `predict_download_path(dl_id: str, suggested_filename: str, url: str) -> str`:
     - `safe_id = sanitize_filename_component(dl_id, fallback="dl")`
     - Extract extension from `suggested_filename` via `_sanitize_extension(os.path.splitext(suggested_filename)[1])`; if invalid/absent, fall back to `determine_extension(url, "", "")` (which itself returns safe `^\.[a-z0-9]{1,9}$` or `.bin`).
     - Return `f"downloads/{safe_id}{safe_ext}"` — **NEVER** include `suggested_filename` stem on disk (prevents path traversal, Windows reserved names like `CON.txt`, ADS, trailing dots/spaces, and Unicode issues).
3. **File Persistence Flow (`isolated` mode):**
   - On `page.on("download")`: check `self.recorder.can_admit_new()`, enqueue `record_download` onto `command_queue` (`critical=True`).
   - In `_handle_download(page_id, download)`:
     - Track `download` in an active-downloads set so `stop()`/`_on_page_close()` can call `download.cancel()` to avoid stalling teardown indefinitely on a multi-minute download.
     - Note on `_drain_commands()` starvation: While `save_as()` does NOT block `page.on("request")`/`response`/`cdp.on(...)` events, it **does** pause draining subsequent `command_queue` commands (`capture_dom`, `navigation`, `record_interaction`, `snapshot_cookies`). Accept this documented limitation for `isolated` mode (since PW `Download` objects are bound to the PW thread and cannot be awaited on another thread), **or** ensure `dl.save_as()` checks/cancels cleanly on `self.running == False` and document the tradeoff.
     - Write via `download.save_as(tmp_abs_path)` where `tmp_abs_path = final_abs_path + ".tmp"`.
     - Immediately check `failure = download.failure()`.
     - On exception or non-`None` `failure`: remove `tmp_abs_path` if present; emit `DownloadRecord(success=False, path=None, error=str(failure or exc), status=("CANCELLED" if "cancel" in str(failure or exc).lower() else "FAILED"), size=0, sha256=None, capture_mode="isolated")`.
     - On success (`failure is None` and `os.path.isfile(tmp_abs_path)`):
       - Enforce size bound if desired (note: `max_resource_size` is currently 100 MB; check whether downloads should reuse `max_resource_size` — if oversized, remove `tmp_abs_path` and record `success=False, status="SKIPPED_TOO_LARGE", truncated=True, size=file_size, error=...` — never read whole file into RAM!).
       - Hand off to `PersistenceWorker` via a new `WriteTask(kind="download_finalize", ...)` (or `finalize_download`) that computes SHA-256 in 64 KiB chunks (`_hash_file_chunked()`), runs `os.replace(tmp_abs_path, final_abs_path)` atomically, updates `record.path = rel_path`, `record.size = size`, `record.sha256 = sha256`, `record.success = True`, `record.status = "COMPLETED"`, and appends to `downloads.jsonl`!
       - Call `download.delete()` best-effort after `save_as()` finishes (on PW thread) so Playwright cleans up `%TEMP%\playwright-artifacts-*`.
4. **Honest `main_chrome` Remote CDP Mode Handling:**
   - Do **NOT** remove `no_defaults=True` from `browser_manager.py:345` (it is required to protect the user's real Chrome profile and is the reason `SAF-10` pins `playwright>=1.60.0,<1.66`).
   - Do **NOT** silently send `Browser.setDownloadBehavior(allowAndName)` on a user's real Chrome session (it mutates browser-global download directory for all Chrome tabs, including non-recorded user downloads, and leaves the setting broken if the recorder crashes).
   - **Recommended honest reporting:**
     - Record capability metadata in `session.json` (e.g., `"capabilities": {"downloads": "supported" | "unsupported_main_chrome_no_defaults", "shadow_dom": "open_only"}`).
     - Log a clear `WARNING` in `BrowserManager._connect_to_main_chrome()` stating that file download capture is unavailable in `main_chrome` mode (`no_defaults=True`).
     - If a `download` event *ever* does fire while `self._cdp_attached` is `True`, handle it honestly: attempt `save_as()` only if supported, and catch/report `UNSUPPORTED_CDP_MODE` / `FAILED` with the real error rather than fabricating `success=True`.
     - *(Optional v2 follow-up: opt-in `Browser.setDownloadBehavior` flag if users ever request capturing `main_chrome` downloads despite hijacking Chrome's global download directory.)*

---

### 2.3 `REC-09` (`R9`): `FrameRegistry.remove_frame` Memory Leak

**Exact location:** `network_recorder.py:324-366` (`[VERIFIED: network_recorder.py:324-366]`).

```python
    def remove_frame(self, pw_frame):
        if not pw_frame:
            return
        with self.lock:
            try:
                self._mapping.pop(pw_frame, None)
            except TypeError:
                pass
```

**Defect:**
- `remove_frame()` pops `pw_frame` from `self._mapping`, **but never discards `pw_frame` from `self._page_frames[page_id]` and never deletes empty `WeakSet` entries from `self._page_frames`**.
- Over long sessions with many iframes created/detached on a single long-lived page (or pages closed without explicit `handle_page_close`), empty `WeakSet` keys accumulate indefinitely in `self._page_frames`.

**Subtle edge case:**
- At `framedetached` time, `getattr(pw_frame, "page", None)` may already be `None` or detached. Maintain an O(1) auxiliary `self._frame_to_page: weakref.WeakKeyDictionary[Any, str]` populated in `map_frame()` so `remove_frame()` knows the exact `page_id` even if `pw_frame.page` is `None`.
- If `page_id` is not found in `_frame_to_page`, fall back to `getattr(getattr(pw_frame, "page", None), "_page_id", None)`.
- Discard `pw_frame` from `frame_set = self._page_frames.get(page_id)` and if `not frame_set`, `del self._page_frames[page_id]`.
- Keep `self._page_frames[page_id]` as a `weakref.WeakSet` (`test_capture_lifecycle.py:236` asserts `isinstance(recorder.frame_registry._page_frames["page-gc"], weakref.WeakSet)`).
- Also clean up `_frame_to_page.pop(frame, None)` in `handle_page_close()`.
- In `remove_frame()`, consider a lightweight sweep of any already-empty `WeakSet`s? Only if needed — popping empty sets in `remove_frame()` and `handle_page_close()` keeps every operation O(1) while guaranteeing no detached-frame leak; an explicit prune helper can also run in `seal_and_flush()`.

---

### 2.4 `REC-10` (`R10`): Dead `recent_navs` & Frame/Nav Map Cleanup

**Exact locations** (`[VERIFIED: browser_manager.py:118-121, 922, 954, 1020, 1049, 1059, 1066-1079, 1170, 1309-1310]`):

- `browser_manager.py:118`: `self.frame_urls = {} # frame_id -> url` — written at line 954, read at line 953; **never purged** on detach or page close.
- `browser_manager.py:119`: `self.recent_navs = {} # nav_id -> NavigationRecord` — written at line 1049; **never read anywhere in the repository**.
- `browser_manager.py:120`: `self.latest_nav_id = {}` — written at line 1059, read at line 1310 (`_handle_interaction`); **never purged** on detach or page close.
- `browser_manager.py:121`: `self.latest_dom_id = {}` — written at line 1170 (actually line `1124`? wait let's check exact line from our read: `self.latest_dom_id[f_id] = record.snapshot_id` inside `capture_frame_dom` around line 1094-1102!), read at line 1309 (`_handle_interaction`); **never purged** on detach or page close.
- `browser_manager.py:922`: `page.on("framedetached", lambda f: self.recorder.frame_registry.remove_frame(f))` — discards registry mapping **without** reading `cdp_frame_id` first or purging `frame_urls`, `latest_nav_id`, `latest_dom_id`.
- `browser_manager.py:1066-1079`: `_on_page_close(page_id)` pops `self.pages_by_id` and `self.cdp_sessions` and calls `self.recorder.handle_page_close(page_id)`, **but never purges** `frame_urls`, `latest_nav_id`, or `latest_dom_id`.

*(Note exact line number check for `self.latest_dom_id` write in `browser_manager.py`: it is inside `capture_frame_dom()` immediately after `submit_storage_task` for `dom_snapshot`, ~line 1075.)*

**Exact fix design:**
1. Remove `self.recent_navs = {}` and `self.recent_navs[nav_id] = record` completely.
2. Track `self._page_frame_ids: Dict[str, set] = {}` (mapping `page_id -> set[cdp_frame_id]`) on `BrowserManager`. Populate whenever a non-`"unknown"` `frame_id` is written into `frame_urls`, `latest_nav_id`, or `latest_dom_id`.
3. Add `self._purge_frame_state(frame_id: str, page_id: Optional[str] = None)`:
   - Guard `if not frame_id or frame_id == "unknown": return`.
   - Pop `frame_id` from `self.frame_urls`, `self.latest_nav_id`, and `self.latest_dom_id`.
   - If `page_id` is given, discard `frame_id` from `self._page_frame_ids[page_id]` and delete empty set.
4. Replace `page.on("framedetached", ...)` with `page.on("framedetached", lambda f: self._on_frame_detached(page_id, f))`:
   - Read `cdp_frame_id = self.recorder.frame_registry.get_cdp_frame_id(frame)` **BEFORE** calling `remove_frame(frame)`!
   - Call `self.recorder.frame_registry.remove_frame(frame)`.
   - Call `self._purge_frame_state(cdp_frame_id, page_id=page_id)`.
5. In `_on_page_close(page_id)`:
   - Pop `frame_ids = self._page_frame_ids.pop(page_id, set())`.
   - For each `fid` in `frame_ids`: call `self._purge_frame_state(fid)` (covers main frame and any subframes whose `framedetached` never fired!).
   - Also clear `self.frame_urls`, `self.latest_nav_id`, `self.latest_dom_id`, `self._page_frame_ids` if resetting for a new session (though `AppGUI` creates a fresh `BrowserManager` per `launch_browser`).
6. **Thread safety:** All four dicts are mutated/read exclusively on the Playwright thread (`on_page` events + `_drain_commands()`). No extra lock needed.

---

### 2.5 `REC-11` (`R11`): Bounded Grace-Window Reconciliation for CDP-Only Pending Records (`CDP_ONLY_UNCORRELATED`)

**Current defects** (`[VERIFIED: network_recorder.py:36-56, 725-755, 861-868, 1255-1281, 1321-1346]`):

1. `PendingCDPRecord` (`network_recorder.py:36-56`) discards response metadata (`status`, `statusText`, `headers`, `mimeType`, `response_time`) and completion state (`loading_finished`, `loading_finished_monotonic`, `completion_time`).
2. `attach_cdp_response()` (`network_recorder.py:1321-1346`) ignores `event["response"]` entirely unless `timing` produces a fingerprint!
3. `attach_cdp_loading_finished()` (`network_recorder.py:1255-1281`) only records `encoded_data_length` when `error is None`, leaving completed CDP-only requests sitting in `self.pending_cdp` forever until `handle_page_close()` **silently deletes them** (`network_recorder.py:861-868`) or `seal_and_flush()` writes them with `correlation_state="FINALIZED"` and misleading `error="INCOMPLETE (CDP-only: no Playwright event observed)"` (`network_recorder.py:725-755`).
4. In long-running sessions, CDP-only requests (e.g., browser background fetches, service worker/preconnect/redirect/beacon/font/preflight requests where Playwright never emitted a matching timing fingerprint) leak in `self.pending_cdp` and `self.cdp_timing_fps` until Stop!

**Recommended design:**
1. Enrich `PendingCDPRecord` with optional fields (all defaulted so existing tests constructing `PendingCDPRecord` stay compatible):
   - `response_status: Optional[int] = None`
   - `response_status_text: Optional[str] = None`
   - `response_headers: Dict[str, str] = field(default_factory=dict)`
   - `content_type: str = ""`
   - `response_time: Optional[str] = None`
   - `loading_finished: bool = False`
   - `loading_finished_monotonic: Optional[float] = None`
   - `completion_time: Optional[str] = None`
2. In `attach_cdp_response(event)`:
   - Always store `status`, `statusText`, `headers`, `content_type` (from `headers` case-insensitive or `resp.get("mimeType")`), and `response_time` onto `cdp_rec` when `request_id in self.pending_cdp` — **even if `timing` is missing**.
   - Continue computing/registering `fp` when `timing` is present (preserving existing collision protection).
3. In `attach_cdp_loading_finished(request_id, error=None, encoded_data_length=None)`:
   - On `not error`, in addition to updating `_cdp_encoded_lengths`, set `cdp_rec.loading_finished = True`, `cdp_rec.loading_finished_monotonic = time.monotonic()`, `cdp_rec.completion_time = datetime.now().isoformat()`.
4. Add `cdp_only_grace_sec: float = 2.0` parameter to `NetworkRecorder.__init__` (matching existing `failure_group_window_sec: float = 2.0` pattern so unit tests can use fast values like `0.05`s).
5. Add `reconcile_cdp_only(self, *, now: Optional[float] = None, force: bool = False, max_batch: int = 256, page_id: Optional[str] = None) -> int`:
   - Collect eligible `PendingCDPRecord`s under `self.lock` (bounded by `max_batch`, or unlimited when `force=True`):
     - `cdp_rec.loading_finished is True`
     - `page_id is None or cdp_rec.page_id == page_id`
     - `force or (now_ts - cdp_rec.loading_finished_monotonic) >= self.cdp_only_grace_sec`
   - For each eligible record:
     - Pop from `self.pending_cdp`, pop from `self._cdp_encoded_lengths`, remove `cdp_rec.request_id` from `self.cdp_timing_fps[cdp_rec.fp]` (deleting empty buckets!).
     - Build `TransactionState`:
       - `correlation_state = "CDP_ONLY_UNCORRELATED"`
       - `status`, `status_text`, `response_headers`, `content_type`, `response_time`, `completion_time`, `completed = True`
       - `schema_version = SCHEMA_VERSION`
       - `error = None` (it completed successfully at CDP level — do **not** falsely label it `INCOMPLETE` or bump `stats["failed"]`!)
       - `body_status = BodyStatus.NOT_APPLICABLE.value if not _should_expect_body(method, status) else BodyStatus.UNAVAILABLE.value` (honestly reports that CDP response body was not fetched via `Network.getResponseBody`).
     - Increment `self._inflight_submissions += 1` under lock; finalize strictly off-lock via `self._finalize_txn(txn)` in `try/finally`.
   - Call `reconcile_cdp_only()` from:
     - `BrowserManager.run()` periodic loop (every ~0.5–1.0s, off-lock and cheap when `pending_cdp` is empty).
     - `handle_page_close(page_id)` (`force=True, page_id=page_id`) **before** deleting remaining incomplete `pending_cdp` entries for that page (so completed CDP-only requests on a closing tab are preserved instead of silently dropped!).
     - `seal_and_flush()` (`force=True`) **before** flushing remaining incomplete (`loading_finished=False`) `pending_cdp` orphans (which keep `error="INCOMPLETE (CDP-only: no Playwright event observed)"` and `correlation_state="CDP_ONLY_UNCORRELATED"` or `"FINALIZED"` — recommend `"CDP_ONLY_UNCORRELATED"` for completed and keeping `"FINALIZED"` or `"CDP_ONLY_UNCORRELATED"` for incomplete; verify with `grep` — no existing unit test asserts `"FINALIZED"` on incomplete CDP-only orphans!).
6. **Late Playwright arrival interaction:** Once a CDP record is reconciled and popped from `self.pending_cdp` + `self.cdp_timing_fps`, a late Playwright `handle_response()` will cleanly fall through to `PLAYWRIGHT_ONLY` without cross-wiring or duplicate CDP IDs.
7. **Optional `Network.getResponseBody`?** Out of scope unless explicitly requested — Playwright `response.body()` handles normal traffic, and calling `cdp.send("Network.getResponseBody")` on background/reconciled requests risks unbounded memory or evicted Chromium body buffers. Documenting `body_status="UNAVAILABLE"` for `CDP_ONLY_UNCORRELATED` is honest and safe.
8. **Replay compatibility (`replay/matcher.py:69`, `replay/network.py:361`):**
   - Verified: `_FAILURE_STATES = frozenset({"CDP_ONLY_FAILED", "PLAYWRIGHT_ONLY_FAILED"})`, so `CDP_ONLY_UNCORRELATED` goes to `_pool`, not `_failure_pool`.
   - Wait: verify what `replay/network.py` does when fulfilling a `status=200` transaction with `resource=None` and `body_status="UNAVAILABLE"` — it fulfills cleanly as empty/error depending on strict mode (no crash).

---

### 2.6 `DevToolsActivePort` Validation (Roadmap SC 3)

**Exact location:** `browser_manager.py:23-41` (`[VERIFIED: browser_manager.py:23-41]`):

```python
def _read_devtools_active_port(user_data_dir: str):
    """Read (port, ws_path) from Chrome's DevToolsActivePort file if valid."""
    if not user_data_dir:
        return None
    dap_path = os.path.join(user_data_dir, "DevToolsActivePort")
    if not os.path.isfile(dap_path):
        return None
    try:
        with open(dap_path, "r", encoding="utf-8") as fh:
            lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        if not lines:
            return None
        port = int(lines[0])
        ws_path = lines[1] if len(lines) > 1 else "/devtools/browser"
        if not ws_path.startswith("/"):
            ws_path = "/" + ws_path
        return port, ws_path
    except Exception:
        return None
```

**Defects:**
1. No port bounds check: `0`, `-1`, `65536`, `99999`, or `"+9222"` pass `int(lines[0])`.
2. No WebSocket path check: `ws_path` accepts arbitrary paths (`/evil`, `/../foo`, whitespace, `\x00`, query/fragment injection).

**Recommended validation rules:**
- Line 0 must match `re.fullmatch(r"[0-9]+", lines[0])` and `1 <= int(lines[0]) <= 65535`.
- Line 1 (if present; default `"/devtools/browser"` if single-line file) must:
  - Start with `"/devtools/"` (do **not** silently prepend `"/"` to arbitrary garbage — or only accept `lines[1].startswith("/devtools/")`).
  - Contain no whitespace, control characters (`\x00`..`\x1f`, `\x7f`), `"\\"`, `"?"`, `"#"`, or `".."` path segment.
- Return `None` if any check fails.
- Existing test `test_main_chrome_cdp.py:60` checks `("9222\n/devtools/browser/abc-123\n")` -> `(9222, "/devtools/browser/abc-123")`, which passes strictly.

---

### 2.7 `REC-13` (`R13`): Complete `AppConfig` Flag Audit & Global `config` Reads (`I-06`)

#### Complete Audit Table — All 27 Fields on `AppConfig` (`config.py:110-137`)

| # | Field | Default | Code Sites Reading It | Status | Recommended Action |
|---|-------|---------|-----------------------|--------|--------------------|
| 1 | `output_dir` | `"captures"` | `gui.py:188`, `record_cli.py:86,93,113` | Wired | Keep; read via `self.cfg` in GUI/CLI |
| 2 | `max_resource_size` | `100 MiB` | `network_recorder.py:1216`, `storage.py:304,308` | Wired | Keep (also optionally bound download size) |
| 3 | `max_dom_snapshot_size` | `50 MiB` | `storage.py:410` | Wired | Keep |
| 4 | `max_request_body_size` | `25 MiB` | `network_recorder.py:149,154,168,184,192`, `storage.py:340,344` | Wired | Keep |
| 5 | `max_ws_frame_size` | `10 MiB` | `network_recorder.py:2292`, `storage.py:802,806` | Wired | Keep |
| 6 | `max_persist_queue_items` | `10_000` | `persistence_worker.py:84` | Wired | Keep |
| 7 | `max_persist_queue_bytes` | `256 MiB` | `persistence_worker.py:85` | Wired | Keep |
| 8 | `save_response_bodies` | `True` | `network_recorder.py:1188,2330` | Wired | Keep |
| 9 | `save_request_bodies` | `True` | `network_recorder.py:176,1173,1423` | Wired (note `L-02`) | Keep; optionally gate `post_data_buffer` read/hash on `save_request_bodies` (`L-02`) OR explicitly document that `post_data_sha256` is still computed for replay matching |
| 10 | `save_cookies` | `True` | `browser_manager.py:245` | Wired | Keep (via `self.cfg`) |
| 11 | `save_headers` | `True` | *None* | **Dead** | **Remove** (or explicitly mark `# UNIMPLEMENTED / fixed always-on`). Recommendation: **remove** misleading dead flag — headers are always captured for truthful replay — and document always-on behavior. |
| 12 | `save_initiators` | `True` | *None* | **Dead** | **Remove** — CDP initiators are always recorded when CDP is enabled. |
| 13 | `save_images` | `True` | *None* | **Dead** | **Remove** — resource-type filtering is unimplemented; all response types are saved under `save_response_bodies`. |
| 14 | `save_fonts` | `True` | *None* | **Dead** | **Remove** — same as `save_images`. |
| 15 | `save_media` | `False` | *None* | **Dead & Misleading** | **Remove!** Default `False` falsely claims media is skipped while media responses are saved unconditionally. |
| 16 | `enable_cdp` | `True` | `browser_manager.py:855,875,927` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.enable_cdp` |
| 17 | `enable_har` | `True` | *None* | **Dead & Misleading** | **Remove!** HAR export is not implemented anywhere in the repo. |
| 18 | `enable_dom_snapshots` | `True` | `browser_manager.py:709,964,1022,1113` | Wired | Keep; also gate `DOM_SERIALIZER_JS` init script injection on `self.cfg.enable_dom_snapshots` |
| 19 | `enable_screenshots` | `False` | *None* | **Dead** | **Remove!** Screenshot capture is not implemented anywhere in the repo. |
| 20 | `enable_interactions` | `True` | `browser_manager.py:416` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.enable_interactions` (and decouple `DOM_SERIALIZER_JS`) |
| 21 | `record_text_input_values` | `False` | *None* (contradicted by `browser_manager.py:1291-1292` `# Always record value — no filtering`) | **Dead & Actively Misleading** | **Remove!** Do **NOT** wire redaction — full unredacted capture is an intentional product rule. Note stale false claims in `handoff.md:152,311` and legacy untracked `test_interactions.py:63,128,144`. |
| 22 | `enable_stealth_mode` | `True` | `browser_manager.py:385,413` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.enable_stealth_mode` |
| 23 | `headless` | `True` | `gui.py:127`, `record_cli.py:87`, `browser_manager.py:400,407` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.headless`; GUI creates its own `AppConfig(headless=False, ...)` instead of mutating global `config.headless` |
| 24 | `browser_mode` | env `BROWSER_RECORDER_MODE` / `"isolated"` | `gui.py:353`, `record_cli.py:88`, `browser_manager.py:107,376` | Wired | Keep |
| 25 | `chrome_channel` | env `BROWSER_RECORDER_CHROME_CHANNEL` / `"chrome"` | `browser_manager.py:313` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.chrome_channel` |
| 26 | `extension_path` | env `BROWSER_RECORDER_EXTENSION_PATH` / bundled Cookie-Editor | `browser_manager.py:392,394,395` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.extension_path` |
| 27 | `user_data_dir` | env `BROWSER_RECORDER_USER_DATA_DIR` / `<repo>/user_data` | `browser_manager.py:399` *(global `config`!)* | Wired (global read!) | Migrate to `self.cfg.user_data_dir` |

*(Note: verify whether any tracked file outside `config.py` references the 8 removed dead flags — our repo-wide `Select-String` across all recorder modules, `replay/`, and `recorder_tests/` returned **zero** hits! Only untracked `test_interactions.py:63,128,144` references `record_text_input_values`.)*

#### Remaining Global `config` Reads Across All Recorder Modules (`I-06`)

| File | Exact Line(s) | Current Expression | Fix |
|------|---------------|--------------------|-----|
| `browser_manager.py` | `313` | `getattr(config, "chrome_channel", "chrome")` | `getattr(self.cfg, "chrome_channel", "chrome")` |
| `browser_manager.py` | `385` | `getattr(config, 'enable_stealth_mode', False)` | `getattr(self.cfg, 'enable_stealth_mode', False)` |
| `browser_manager.py` | `392, 394, 395` | `config.extension_path` | `self.cfg.extension_path` |
| `browser_manager.py` | `399` | `config.user_data_dir or "./user_data"` | `self.cfg.user_data_dir or "./user_data"` |
| `browser_manager.py` | `400, 407` | `headless=config.headless` | `headless=self.cfg.headless` |
| `browser_manager.py` | `413` | `getattr(config, 'enable_stealth_mode', False)` | `getattr(self.cfg, 'enable_stealth_mode', False)` |
| `browser_manager.py` | `416` | `if config.enable_interactions:` | `if self.cfg.enable_interactions:` |
| `browser_manager.py` | `855, 875, 927` | `config.enable_cdp` | `self.cfg.enable_cdp` |
| `record_cli.py` | `95-102` | `config.config.<field> = cfg.<field>` mirroring block | **Remove** mirroring block; pass `cfg=cfg` only. **Update `recorder_tests/test_record_cli_contract.py:416-418` accordingly!** |
| `gui.py` | `127` | `config.headless = False` | Store `self.cfg = AppConfig(headless=False)` (or copy global defaults with `dataclasses.replace(config, headless=False)`), pass `cfg=self.cfg` to `StorageManager`, `NetworkRecorder`, `BrowserManager` |
| `gui.py` | `188` | `os.path.abspath(config.output_dir)` | `os.path.abspath(self.cfg.output_dir)` |
| `network_recorder.py` | `400` | `self.cfg = cfg if cfg is not None else config` | Already clean (default fallback only) |
| `storage.py` | `55` | `self.cfg = cfg if cfg is not None else config` | Already clean (default fallback only) |
| `persistence_worker.py` | `83` | `self.cfg = cfg if cfg is not None else config` | Already clean (default fallback only) |

*(Note: `gui.py` lines `275–841` also contain `.config(text=...)` / `.config(state=...)` — those are Tkinter widget `.config()` calls, NOT `AppConfig`.)*

*(Phase 3 review items out of Phase 4 core scope — do NOT bundle unrelated refactors: `L-01`, `L-03`, `L-04`, `I-02`, `I-03`, `I-04`, `I-05`. `I-06`'s optional `StorageManager` context manager can be left out or kept minimal; `L-02` only intersects `save_request_bodies` semantics and should be documented clearly if left untouched.)*

#### Full Unredacted Capture Documentation
- `config.py` module/class docstring on `AppConfig`: explicitly state that **Browser Recorder performs full unredacted capture** of all tabs, passwords, auth tokens, cookies, headers, request/response bodies, and form/text input values by design, and that no filtering/redaction flags exist.
- `main.py:30-32` already displays a Tkinter warning banner (`"WARNING: Network captures may contain passwords, cookies, tokens, and other sensitive personal data."`).
- Note `handoff.md:152,311` contains stale false claims about `record_text_input_values` redaction; Phase 5 docs alignment (`DOC-01..04`) should reconcile `README.md`/`SKILL.md` (and note `handoff.md` staleness).

---

## 3. File Line Endings & Pre-existing WIP Inventory

### On-Disk Line Endings (Measured via Byte Scan — MUST Preserve!)

| File | CRLF Count | LF-only Count | Convention to Preserve |
|------|------------|---------------|------------------------|
| `config.py` | 0 | 139 | **LF** |
| `models.py` | 255 | 0 | **CRLF** |
| `storage.py` | 1052 | 0 | **CRLF** |
| `persistence_worker.py` | 0 | 530 | **LF** |
| `network_recorder.py` | 2473 | 0 | **CRLF** |
| `browser_manager.py` | 1349 | 0 | **CRLF** |
| `resource_classifier.py` | 107 | 0 | **CRLF** |
| `gui.py` | 873 | 0 | **CRLF** |
| `record_cli.py` | 246 | 0 | **CRLF** |
| `replay/loader.py` | 0 | 456 | **LF** |
| `replay/session.py` | 0 | 475 | **LF** |
| `recorder_tests/test_capture_lifecycle.py` | 364 | 0 | **CRLF** |
| `recorder_tests/test_storage_contract.py` | 438 | 0 | **CRLF** |
| `recorder_tests/test_record_cli_contract.py` | 538 | 0 | **CRLF** |
| `recorder_tests/test_resource_bounds.py` | 0 | 1222 | **LF** |
| `recorder_tests/test_gui_async_ux.py` | 0 | 612 | **LF** |
| `recorder_tests/conftest.py` | 0 | 128 | **LF** |
| `test_main_chrome_cdp.py` | 0 | 494 | **LF** |

### Pre-existing Unstaged WIP (MUST Preserve — Do Not Revert!)

From `git status --short` and `git diff`:
- **`config.py`** (unstaged `M`): Contains `main_chrome` WIP hunks adding `import sys`, `_default_browser_mode()`, `_default_chrome_channel()`, `chrome_user_data_dir()`, `find_chrome_executable()`, and `AppConfig` fields `browser_mode` and `chrome_channel`. **Preserve every single one of these functions and fields verbatim when editing `config.py` for `REC-13`.**
- **`README.md`** (unstaged `M`): Contains `main_chrome` launch instructions (`chrome://inspect/#remote-debugging`, App-Bound Encryption `v20` note). Do not revert or overwrite in Phase 4 (full README alignment is Phase 5 `DOC-01`/`DOC-02`/`DOC-04`).
- **`.planning/config.json`** (unstaged `M`): Leave untouched.
- **Untracked `gcode` & audit/test files**: Do not touch `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `replay/`, `captures/`, or `user_data/`.

---

## 4. Risks, Edge Cases & Backward Compatibility

| Risk / Edge Case | Impact | Mitigation |
|------------------|--------|------------|
| **Eagerly creating `downloads.jsonl` in `init_files()`** | Breaks `recorder_tests/test_record_cli_contract.py:529` | Create `downloads/` directory only; create `downloads.jsonl` lazily on first `save_download_record()`. |
| **Removing dead `AppConfig` flags breaks legacy root scripts** | Untracked `test_interactions.py:63,128,144` sets `config.record_text_input_values = ...` (Python allows setting arbitrary attrs on dataclass instances, so it won't raise `AttributeError`, though it's misleading) | Document removed flags in `config.py` docstring; verify zero references in `recorder_tests/` and tracked source files. |
| **Removing `record_cli.py:95-102` global mirroring** | Breaks `recorder_tests/test_record_cli_contract.py:416-418` which asserts `config.config.enable_* is False` | Update that test in the same plan to assert `BrowserManager.cfg` received the flags AND global `config.config` remained untouched! Also clean up `test_resource_bounds.py:889-894`. |
| **Slow `download.save_as()` stalling `_drain_commands()` & `stop()`** | Concurrent `capture_dom`, `navigation`, `record_interaction`, `snapshot_cookies` wait behind a huge download | Track active `Download` objects; cancel them on `stop()` / `_on_page_close()` (note: confirm whether Playwright allows `dl.cancel()` from greenlet — yes in spike!). Enforce optional size bound and document that PW thread pumps network callbacks concurrently during `save_as()`. |
| **Path traversal / Windows reserved names via `download.suggested_filename`** | `../../evil.exe`, `CON.txt`, `file.txt.`, `foo:bar` | NEVER use `suggested_filename` stem on disk. Always write to `downloads/<safe_dl_id><safe_ext>` using `sanitize_filename_component` + `_sanitize_extension`. Keep raw `suggested_filename` strictly as JSON metadata. |
| **`download.save_as()` on `main_chrome` (`no_defaults=True`)** | `page.on("download")` never fires; silent missing downloads | Log honest `WARNING` on connect, write `capabilities.downloads = "unsupported_main_chrome_no_defaults"` in `session.json`, never fabricate `success=True`. Do NOT silently remove `no_defaults=True` or hijack global Chrome download directory with `Browser.setDownloadBehavior`. |
| **Windows 8.3 short paths (`NAVEEN~1`) in CDP subprocess tests** | Native OS error popup dialog (`Failed To Create Data Directory`) | Use long paths (`os.makedirs(..., exist_ok=True)`, never raw 8.3 `tempfile.mkdtemp()` directly into Chrome CLI `--user-data-dir`), `--headless=new --disable-gpu`, and `taskkill /T /F /PID` cleanup in tests. |
| **Multi-GB download hashing into RAM** | OOM crash if using `Path.read_bytes()` | Stream SHA-256 in 64 KiB chunks (`_hash_file_chunked()`) on `PersistenceWorker`, then `os.replace(tmp_path, final_path)`. |
| **Detached frame losing `pw_frame.page` before `remove_frame()`** | `_page_frames` leak persists | Maintain `self._frame_to_page: weakref.WeakKeyDictionary[Any, str]` in `FrameRegistry`. |
| **`framedetached` ordering in `BrowserManager`** | Calling `remove_frame()` before reading `get_cdp_frame_id()` prevents purging `frame_urls`/`latest_nav_id`/`latest_dom_id` | Read `cdp_frame_id` FIRST, then call `remove_frame()`, then purge `cdp_frame_id` (skipping `"unknown"`). |
| **Raw-text elements in `__recorder_serializeDOM`** | Escaping `<` / `&` inside `<script>` or `<style>` corrupts captured JS/CSS | Skip `escapeText()` for `script`, `style`, `xmp`, `iframe`, `noembed`, `noframes`, `noscript`, `plaintext`. |
| **`CDP_ONLY_UNCORRELATED` + `replay/matcher.py`** | Misclassifying completed CDP-only txn as failure would abort replay requests | Keep `error=None` when CDP `loadingFinished` succeeded (`not error`), and verify `CDP_ONLY_UNCORRELATED` is NOT in `replay/matcher.py:_FAILURE_STATES` (`frozenset({"CDP_ONLY_FAILED", "PLAYWRIGHT_ONLY_FAILED"})`). |

---

## 5. Recommended Plan Breakdown

Three cohesive, independently verifiable plans with crisp wave ordering:

| Plan | Wave | Scope | Files Touched | Key Verification |
|------|------|-------|---------------|------------------|
| **04-01** | 1 | **`REC-07`, `REC-09`, `REC-10`, `DevToolsActivePort` validation** — Extract shared `DOM_SERIALIZER_JS` (HTML escaping, raw-text tags, void elements, live form values unredacted, `<template>.content`, `<!DOCTYPE>`, open shadow roots only; inject gated on `enable_dom_snapshots`), invoke in `capture_frame_dom()`; fix `FrameRegistry.remove_frame` leak with `_frame_to_page`; remove `recent_navs` and purge `frame_urls`/`latest_nav_id`/`latest_dom_id` on detach & page close; harden `_read_devtools_active_port` (`1..65535`, `/devtools/`). | `browser_manager.py`, `network_recorder.py`, `recorder_tests/test_dom_and_cleanup.py` (new), `test_main_chrome_cdp.py` (optional or new assertions in `recorder_tests/`) | Unit tests for `FrameRegistry.remove_frame`, detach/close map purging, `DevToolsActivePort` edge cases; live Chromium integration test verifying open shadow root capture, HTML escaping, void elements, `<input type="password">` unredacted value, closed shadow root documented absent, and `--no-interactions` DOM capture. |
| **04-02** | 2 | **`REC-08`, `REC-11`** — Extend `DownloadRecord` additively; create `downloads/` dir (NOT `downloads.jsonl` eagerly) + `predict_download_path()` + chunked file-hash/atomic-move helper in `storage.py`; add `download_finalize` task to `PersistenceWorker`; wire real `download.save_as()` in `isolated` mode with active-download cancel-on-stop, honest failure/cancel reporting, and `main_chrome` `no_defaults=True` capability reporting in `session.json`; enrich `PendingCDPRecord` and add bounded `reconcile_cdp_only()` (`CDP_ONLY_UNCORRELATED`) called from BM loop, `handle_page_close`, and `seal_and_flush`. | `models.py`, `storage.py`, `persistence_worker.py`, `network_recorder.py`, `browser_manager.py`, `recorder_tests/test_downloads_and_cdp_reconcile.py` (new) | Unit tests for `predict_download_path()` traversal/reserved-name safety, chunked download finalization, failed/cancelled/oversize downloads, lazy `downloads.jsonl`, `reconcile_cdp_only()` grace window + `handle_page_close` + `seal_and_flush`; live ephemeral HTTP slow/fail/cancel download integration test in `isolated` mode + `connect_over_cdp(no_defaults=True)` honesty test (long temp path, `--headless=new`). |
| **04-03** | 2 *(or 3 after 04-02 to avoid `browser_manager.py` merge conflicts)* | **`REC-13` & `I-06`** — Remove the 8 dead/misleading `AppConfig` flags (`save_headers`, `save_initiators`, `save_images`, `save_fonts`, `save_media`, `enable_har`, `enable_screenshots`, `record_text_input_values`), add explicit full-unredacted-capture docstring on `AppConfig` (preserving all `main_chrome` WIP hunks in `config.py`!), migrate all remaining global `config` reads in `browser_manager.py` and `gui.py` to `self.cfg`, remove `record_cli.py:95-102` global mirroring, update `recorder_tests/test_record_cli_contract.py:416-418` (and clean up `test_resource_bounds.py:889-894`). | `config.py`, `browser_manager.py`, `gui.py`, `record_cli.py`, `recorder_tests/test_record_cli_contract.py`, `recorder_tests/test_resource_bounds.py`, `recorder_tests/test_config_honesty.py` (new) | Unit test asserting every remaining `AppConfig` field has real code coverage, dead flags are absent, `record_cli.main()` does NOT mutate global `config.config`, `BrowserManager` respects injected `cfg` even when global `config` differs, full suite green. |

**Sequencing note:** Put **04-01** -> **04-02** -> **04-03** sequentially (all three touch `browser_manager.py`, so serial execution eliminates merge conflicts and keeps each commit atomic).

---

## 6. Validation Architecture

### Test Framework & Runner

| Property | Value |
|----------|-------|
| Framework | `pytest` (configured via `pytest-recorder.ini`, `timeout = 60`, `timeout_method = thread`, `addopts = -ra --strict-markers`) |
| Test directory | `recorder_tests/` (strictly isolated from `gcode`'s `tests/`) |
| Quick unit run | `pytest -c pytest-recorder.ini -m unit` |
| Full recorder suite | `pytest -c pytest-recorder.ini` |
| Legacy unit check (read-only) | `python -m unittest discover -s tests -v` (must remain untouched/green) |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Verification Target | File Exists? |
|--------|----------|-----------|------------------------------|--------------|
| **REC-07** | `__recorder_serializeDOM` escapes HTML text & attrs, skips raw-text tags, omits void closing tags, captures live unredacted inputs & `<textarea>`/`<option>`, captures open shadow roots (closed unavailable), works when `enable_interactions=False` | integration (Chromium + `127.0.0.1:0`) | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k shadow` | ❌ Wave 1 (`04-01`) |
| **REC-08** | `predict_download_path` blocks traversal/reserved names; `save_as()` persists real bytes, SHA-256, and `COMPLETED`; failed/cancelled downloads record `success=False` & `failure()` with no fake `UNSAVED_METADATA_ONLY`; lazy `downloads.jsonl`; `main_chrome` `no_defaults=True` reports honest limitation in `session.json` | unit + integration (ephemeral slow/fail/cancel HTTP server + long-path headless CDP Chromium) | `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k download` | ❌ Wave 2 (`04-02`) |
| **REC-09** | `FrameRegistry.remove_frame` discards GUID/frame from `_page_frames` (even if `pw_frame.page` is `None`) and deletes empty `WeakSet` entries | unit | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k frame_registry` | ❌ Wave 1 (`04-01`) |
| **REC-10** | `recent_navs` removed; `frame_urls`, `latest_nav_id`, `latest_dom_id` purged on `framedetached` (lookup before `remove_frame`) and `page.close` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k nav_cleanup` | ❌ Wave 1 (`04-01`) |
| **REC-11** | Completed CDP-only `PendingCDPRecord`s finalize after bounded grace window with `correlation_state="CDP_ONLY_UNCORRELATED"`, status/headers preserved, `error=None`, `body_status="UNAVAILABLE"` (or `NOT_APPLICABLE`); `handle_page_close` & `seal_and_flush` reconcile cleanly; incomplete orphans keep `INCOMPLETE` error | unit | `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k cdp_only` | ❌ Wave 2 (`04-02`) |
| **SC 3 (`DevToolsActivePort`)** | Rejects port `<1` / `>65535` / non-digits, rejects non-`/devtools/` paths, whitespace, `..`, query/fragment, control chars | unit | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k devtools_active_port` | ❌ Wave 1 (`04-01`) |
| **REC-13** (+ `I-06`) | Dead/misleading flags removed from `AppConfig`; `AppConfig` documents full unredacted capture; `browser_manager.py`, `gui.py`, `record_cli.py` use injected `self.cfg` with zero global `config` mutation | unit | `pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py` + updated `test_record_cli_contract.py` | ❌ Wave 3 (`04-03`) |

### Ephemeral Test Fixtures & Safety Notes
- Always bind local HTTP servers to `("127.0.0.1", 0)`.
- Always isolate `user_data_dir` and `output_dir` under `tmp_path` (never real `user_data/` or `captures/`).
- For any test spawning a raw Chromium binary with `--remote-debugging-port` on Windows, resolve `--user-data-dir` to a **long path** (avoiding 8.3 `~1` short names that trigger the `Failed To Create Data Directory` GUI dialog), pass `--headless=new --disable-gpu`, and clean up via `taskkill /T /F /PID` in `finally:`.
- Keep all Phase 4 tests verifying **full unredacted capture** (e.g., assert password input values are preserved verbatim in DOM snapshots).

### Sampling Rate
- **Per plan:** `pytest -c pytest-recorder.ini` on targeted test file(s)
- **Phase gate:** Full `pytest -c pytest-recorder.ini` green before `/gsd-verify-work`

---

## Sources & Evidence

- Direct source inspection (read in full or full relevant sections this session):
  - `config.py:1-139` (`[VERIFIED]`), plus `git diff config.py`
  - `models.py:1-255` (`[VERIFIED]`)
  - `storage.py:1-1052` (`[VERIFIED]`)
  - `persistence_worker.py:1-530` (`[VERIFIED]`)
  - `network_recorder.py:1-2473` (`[VERIFIED]`)
  - `browser_manager.py:1-1349` (`[VERIFIED]`)
  - `resource_classifier.py:1-107` (`[VERIFIED]`)
  - `gui.py:1-800` (`[VERIFIED]`)
  - `record_cli.py:1-246` (`[VERIFIED]`)
  - `main.py:1-39` (`[VERIFIED]`)
  - `replay/loader.py:1-456` (`[VERIFIED]`)
  - `replay/matcher.py:55-210` (`[VERIFIED]`)
  - `replay/network.py:320-396` (`[VERIFIED]`)
  - `pytest-recorder.ini:1-12` (`[VERIFIED]`)
  - `recorder_tests/conftest.py:1-128`, `test_record_cli_contract.py:20-100,400-435,529`, `test_storage_contract.py:400-438`, `test_capture_lifecycle.py:215-260`, `test_resource_bounds.py:50-100,882-961`, `test_correlation_integrity.py:1-120`, `test_main_chrome_cdp.py:1-90` (`[VERIFIED]`)
  - `.planning/phases/03-async-persistence-resource-bounds-non-blocking-ux/03-REVIEW-DISPOSITION.md:1-40` (`[VERIFIED]`)
  - `README.md:1-96`, `SKILL.md:1-107`, `handoff.md:152,311` (`[VERIFIED]`)
- Empirical spike executed this session on Windows `3.12.10` / Playwright `1.65.2` / Chromium `1255` against ephemeral `127.0.0.1:0` `ThreadingHTTPServer` (scratch scripts cleaned up afterward).

## Metadata

- **Confidence breakdown:** Standard/existing stack: HIGH | Architecture & line locations: HIGH | `R8` empirical isolated & CDP behavior: HIGH | Pitfalls & backward compat: HIGH
- **Research date:** 2026-12-23
- **Valid until:** 2027-01-22 (or until Playwright minor version changes)
