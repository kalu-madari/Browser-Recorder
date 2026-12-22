# Domain Pitfalls: Browser Recorder Remediation

**Domain:** Playwright Sync API + CDP dual-source recording, concurrent session storage, strict offline replay, and Windows filesystem/GUI remediation  
**Researched:** 2026-12-22  
**Environment Verified:** Windows (`win32`), Python `3.12.10`, Playwright `1.65.2` (note: `BrowserContext.route_web_socket` and `Page.route_web_socket` verified present; `Download.path() -> pathlib.Path`, `Download.save_as(path) -> None`)  
**Scope Note:** Focused exclusively on Browser Recorder (`browser_manager.py`, `network_recorder.py`, `storage.py`, `resource_classifier.py`, `gui.py`, `record_cli.py`, `replay/`, root tests). `gemini_code/` / `gcode` / `pyproject.toml` / `tests/` are strictly out of scope.

---

## Critical Pitfalls

Mistakes that cause crashes, silent data loss, security bypasses, or false `PASS` verdicts during remediation.

### Pitfall 1: Playwright Sync API Greenlet / Thread Affinity Violations (`R6`, `S8`, `S2`)

- **Confidence:** HIGH (verified against Playwright architecture and `browser_manager.py` threading model)
- **What goes wrong:** Moving `response.body()`, `download.path()`, `download.save_as()`, `context.cookies()`, `page.close()`, or `recorder.stop_recording()` flush logic onto a background worker thread or the Tkinter main thread triggers `greenlet.error: cannot switch to a different thread` or deadlocks the Playwright event loop.
- **Why it happens:** Playwright's Sync API wraps an internal asyncio event loop using thread-local `greenlet` fibers. Every Playwright object (`Browser`, `BrowserContext`, `Page`, `Request`, `Response`, `Download`, `CDPSession`) belongs exclusively to the thread that called `sync_playwright().start()` (`BrowserManager.run()` in `browser_manager.py:445-534`). Calling **any** Playwright method from another thread—even a "read-only" getter like `response.body()`, `request.post_data_buffer`, or `response.headers`—switches greenlets across OS threads and crashes or corrupts state.
- **Codebase specifics:**
  - `gui.py:209-214`: `AppGUI.stop_recording()` invokes `self.recorder.stop_recording()` directly on the **Tkinter UI thread**, blocking the UI for up to 5 seconds (`network_recorder.py:288`) and racing with `BrowserManager.run()`'s `finally:` block (`browser_manager.py:514-534`), which collects `self.context.cookies()` into `storage.final_cookies`.
  - `gui.py:217-225`: `AppGUI.new_session()` joins the old `BrowserManager` thread for only `3s` even though `stop_recording()` can wait `5s`, allowing two browser threads to overlap on the same `user_data_dir` or Chrome CDP port.
  - `network_recorder.py:631`: `response.body()` runs on the Playwright callback thread alongside `self.storage.save_resource()` (SHA-256 hashing + disk write).
- **Consequences:** Random `greenlet.error` crashes under load, frozen Tkinter window on Stop, empty `"context_cookies": []` in `session.json`, or corrupted Chromium profile locks during `new_session()`.
- **Prevention:**
  1. **Strict thread-ownership boundary:** Only `BrowserManager.run()` may invoke Playwright APIs (`response.body()`, `request.post_data_buffer`, `download.save_as()`, `context.cookies()`, `cdp.send(...)`).
  2. **Split "read bytes" from "persist bytes" (`R6`, `S2`):** Read `body` bytes (or stream to a temp file via bounded CDP chunks) on the Playwright thread *outside* `self.recorder.lock`, then hand an immutable Python payload (`bytes` or temp-file path + metadata dict—**never** the `Response`/`Request` object) to a bounded persistence worker queue (`queue.Queue(maxsize=...)`).
  3. **Make `Stop` asynchronous via command queue + state machine (`R1`, `S8`):** When the user clicks Stop in Tkinter, **do not** block the UI thread or call `storage.finalize()` directly from `gui.py`. Enqueue a `STOP_RECORDING` command / transition `IDLE -> RECORDING -> DRAINING`, let `BrowserManager.run()` drain in-flight body reads and optionally capture `context.cookies()` on the Playwright thread, wait for the persistence worker to flush, **then** finalize storage once and post a `STOPPED` event back to the Tkinter queue.
  4. **Never pass Playwright objects to `StorageManager` or worker queues.** Extract plain dataclasses/primitives first.
  5. **Gate `new_session()` on confirmed completion** (not a shorter timeout than drain). Disable the Launch/New Session button until `BrowserManager` actually exits or signals `CLOSED`.
- **Detection / Warning signs:**
  - `greenlet.error: cannot switch to a different thread`
  - `tkinter` "Not Responding" during Stop
  - `session.json` containing `"context_cookies": []` when Stop is clicked before closing Chrome
  - Two concurrent `BrowserManager` instances touching `user_data/`

---

### Pitfall 2: CDP `Network.getResponseBody` / `response.body()` Eviction, Streaming, and `DRAINING` / `page.close()` Races (`R1`, `R3`, `R4`, `R11`)

- **Confidence:** HIGH (codebase verified + MEDIUM for Chromium cache eviction details via web search)
- **What goes wrong:** Attempting to read response bodies during `handle_request_finished`, `DRAINING`, or after `page.close()` / navigation frequently fails with `No resource with given identifier found`, `No data found for resource with given identifier`, or silently produces `"Body unavailable"` on valid empty responses.
- **Why it happens:**
  1. **Chromium evicts response bodies aggressively:** On navigation, redirect, tab reload, or `page.close()`, Chromium frees network buffers immediately. Waiting until `DRAINING` or `stop_recording()` to fetch `response.body()` for earlier requests guarantees high miss rates.
  2. **Streaming / SSE (`text/event-stream`) and chunked responses:** Chromium does not buffer a monolithic body for ongoing streams; `Network.getResponseBody` / `response.body()` fails or hangs on open streams.
  3. **Path-2 correlation skips body read (`R3`):** In `network_recorder.py:669-790`, when `handle_response` fails to match the fingerprint (e.g., Playwright `response` fired before CDP `responseReceived`), `handle_response` returns early at line `626` **without reading `response.body()`**. Later, `handle_request_finished` correlates on Path 2 (`CDP_CORRELATED`), and line `787` explicitly checks `if txn.correlation_state == "PLAYWRIGHT_ONLY"`, **skipping body retrieval for every Path-2 correlated transaction**.
  4. **Empty body conflated with failed body read (`R4`):** In `network_recorder.py:632, 792, 804`, `if body:` treats `b""` (a valid `200 OK` empty body, `HEAD` response, or `204`/`304`) identically to an exception, causing line `804-810` to stamp `txn.error = "Body unavailable"`. Note also: `HEAD` responses (`method == "HEAD"`) are missing from the status exclusion tuple at line `808`.
  5. **Late callback writes during `DRAINING` / `SEALED` (`R1`):** `handle_response`, `handle_request_finished`, `handle_request_failed`, `attach_cdp_response`, and `attach_cdp_loading_finished` lack `if not self.recording:` / state-machine gating (`network_recorder.py:430-484, 551-971`). Conversely, blindly dropping *all* callbacks the instant `Stop` is clicked breaks in-flight transactions that started during `RECORDING`!
- **Consequences:** Missing bodies on Path-2 transactions, false `"Body unavailable"` errors on empty `200`/`HEAD` responses, post-`SEALED` writes into a finalized `manifest.jsonl`, or deadlocks waiting for streaming responses during `DRAINING`.
- **Prevention:**
  1. **Model `DRAINING` accurately (`R1`):**
     - `RECORDING`: accept new requests AND complete in-flight requests.
     - `DRAINING`: **reject new requests** (`requestWillBeSent`, Playwright `request`, new DOM/interaction/mutation/download events), **still accept completion/body events** *only* for request IDs already admitted while `RECORDING`. Never blindly gate `handle_response` / `handle_request_finished` with `if not self.recording: return` if you want in-flight draining to succeed—gate by `(state == RECORDING) or (state == DRAINING and is_tracked_inflight(id))`.
     - `SEALED`: reject everything; zero writes to manifest/storage.
  2. **Unified response-body finalization helper (`R3`):** Call a single helper for *any* completed transaction that has a response (`status` present), expects a body (not `HEAD`, `204`, `304`, or redirect without body), and has `txn.resource is None`—covering Path 1, Path 2, Path 3, and delayed CDP-only reconciliation (`R11`).
  3. **Track `body_fetch_status` independently of `len(body)` (`R4`):** Distinguish `FETCHED_BYTES` (`len > 0`), `FETCHED_EMPTY` (`body == b""`, valid, NOT an error), `SKIPPED_BY_POLICY` (config/HEAD/redirect/size-limit), `EVICTED_OR_UNAVAILABLE` (Playwright/CDP error), and `STREAMING_TRUNCATED`. Only set `txn.error = "Body unavailable"` on actual fetch failure when a body was expected.
  4. **Never stall `DRAINING` indefinitely on streams or closed pages:** Enforce a hard monotonic deadline on `DRAINING` (and keep it coordinated with `BrowserManager` shutdown). On `page.close()`, immediately mark only that page's in-flight entries terminal (`INCOMPLETE (Page Closed)`) and drop body-read attempts for the closed page instead of calling `response.body()`.
  5. **Keep size limits pre-RAM (`S2`):** Prefer `Content-Length` preflight rejection / CDP `Network.dataReceived` incremental streaming to a temp file (or explicit truncation marker) rather than calling `response.body()` unconditionally on a 500 MB download. Note: CDP `Network.getResponseBody` returns the entire body as a single base64 JSON string in memory—if you use it as fallback for CDP-only records (`R11`), check `encodedDataLength` / `Content-Length` first.
- **Detection / Warning signs:**
  - `CDP_CORRELATED` transactions having `resource: null` and `error: "Body unavailable"` when the same URL succeeded on Path 1
  - Valid `200 OK` with `Content-Length: 0` or `HEAD` requests showing `error: "Body unavailable"`
  - `DRAINING` always waiting the full timeout (5s) when an SSE/long-poll endpoint is open
  - New lines appearing in `manifest.jsonl` after `SESSION SUMMARY`

---

### Pitfall 3: Ambiguous Fingerprint Collisions & Duplicate Failure Handling Without Speculative Merging (`R2`, `R5`)

- **Confidence:** HIGH (directly verified in `network_recorder.py:575-577, 685-687, 855-857` and `replay/matcher.py:250-311`)
- **What goes wrong:**
  1. When two concurrent requests produce the exact same timing fingerprint (common on `127.0.0.1`, cached responses, or coalesced HTTP/2 streams), `self.cdp_timing_fps[fp].pop(0)` pops the first CDP record **without even checking URL, method, or page_id**. This silently cross-contaminates headers, `post_data`, cookies, and response bodies between unrelated requests.
  2. Conversely, if a fix over-corrects by merging duplicate CDP + Playwright failures heuristically (by URL + method alone), two *distinct* failing requests to the same endpoint (e.g., two parallel `fetch('/api/poll')` calls that both abort) collapse into one failure, causing Strict Replay to fail with `UnexpectedRequest` on the second call.
- **Why it happens:**
  - `network_recorder.py` stores `cdp_timing_fps[fp]` as a bare list of `request_id` strings and uses FIFO `.pop(0)` in all three handlers (`handle_response:577`, `handle_request_finished:687`, `handle_request_failed:857`).
  - Failed requests rarely have usable server-side timing fingerprints (no `Network.responseReceived` fired), so CDP emits `CDP_ONLY_FAILED` (`attach_cdp_loading_finished:436-463`) while Playwright emits `PLAYWRIGHT_ONLY_FAILED` (`handle_request_failed:900-934`). Both end up as separate failure records in `manifest.jsonl` for one physical browser failure!
  - `replay/matcher.py` consumes *one* failure record per aborted route (`_try_match_failure`), leaving the duplicate failure dangling in `self._pool`, which then breaks strict "zero pending required transactions" (`P1`).
- **Consequences:** Cross-wired request/response data in recordings (silent truthfulness bug), or false `FAIL` / false `PASS` in Strict Replay when duplicate failure pairs exist.
- **Prevention:**
  1. **Check bucket cardinality and identity before popping (`R2`):**
     - First filter candidate `cdp_rec` entries by **hard invariants**: exact `url`, `method` (uppercased), and `page_id` (and `frame_id` if already mapped).
     - If **0** candidates match: leave both sides uncorrelated (do NOT pop an unrelated entry out of the bucket!).
     - If **1** candidate matches: correlate cleanly.
     - If **>1** candidates match with identical `(fp, url, method, page_id)`: **refuse to correlate** via `pop(0)`. Mark the group/records with `correlation_state = "AMBIGUOUS_COLLISION"` (preserving a `collision_group_id` linking the ambiguous candidates), keep both sides' raw facts truthful without speculative merging, and record the collision count.
  2. **Do not speculatively merge duplicate failures (`R5`):**
     - Keep both the CDP failure record and the Playwright failure record persisted for forensic truthfulness, **or** mark duplicate failure pairs explicitly with a shared `failure_group_id` + `failure_role` (only when provenance matches: same `page_id`, `url`, `method`, overlapping request/completion window, and no contradicting timing/IDs; otherwise mark `AMBIGUOUS_FAILURE_LINK`).
     - In `replay/matcher.py`, consume **at most one physical failure group** per intercepted failing request (marking sibling records in the same `failure_group_id` as satisfied/superseded, **never** collapsing unrelated distinct failures that lack a shared `failure_group_id`).
  3. **Avoid mutating `self.cdp_timing_fps[fp]` destructively during failed lookups.** If a Playwright request arrives before its matching candidate or collides with another, deleting the wrong `cdp_id` from `cdp_timing_fps[fp]` strands the true owner as a `CDP-only` orphan.
  4. **Never drop `id()` fallback prematurely without handling missing `_guid` cleanly:** Log/raise explicitly or generate a stable per-object `WeakKeyDictionary` UUID token instead of `str(id(obj))` (Python reuses `id()` immediately after GC).
- **Detection / Warning signs:**
  - `manifest.jsonl` containing a `GET /a` transaction whose `request_headers` or `post_data` belong to `POST /b`
  - `counters["fingerprint_collisions"] > 0`
  - Replay ending with leftover `CDP_ONLY_FAILED` entries matching the exact URL/method of an already-aborted `PLAYWRIGHT_ONLY_FAILED` entry

---

### Pitfall 4: `download.path()` Blocking & Temp-File Deletion Lifecycle on Windows (`R8`)

- **Confidence:** HIGH (verified against installed Playwright `1.65.2` signatures, `browser_manager.py:847-885`, and Playwright docs)
- **What goes wrong:** Implementing `R8` naively causes one of three failures:
  1. Calling `download.path()` on the `BrowserManager.run()` event thread **blocks the thread** until the entire download completes (potentially minutes for a large file), stalling `_drain_commands()`, CDP event processing, and Stop handling.
  2. Calling `download.path()` or `download.save_as()` on a background thread crashes with `greenlet.error: cannot switch to a different thread`.
  3. Saving only the string returned by `download.path()` (without copying the file before `context.close()`) leaves a **dangling path**: Playwright **deletes all temporary download files when the browser context closes**. On Windows, antivirus scanning or open file handles can also trigger `PermissionError` (`WinError 32: The process cannot access the file because it is being used by another process`) during concurrent copy/hash.
- **Why it happens:**
  - `browser_manager.py:878-884` already noted the blocking/greenlet issue and fell back to `record.success = True; record.path = "UNSAVED_METADATA_ONLY"`—which lies about success.
  - Playwright's Sync API `Download.path()` and `Download.save_as(target)` both block the calling greenlet until Chromium finishes writing the download to disk.
  - `Download.suggested_filename` is **untrusted server-supplied input** (`Content-Disposition`): it can contain `../`, drive letters, colons, trailing dots, or Windows reserved names (`CON`, `NUL`, `COM1.pdf`).
- **Consequences:** Frozen recording loop during large downloads, missing downloaded files after browser exit, fake `success=True`, Windows `WinError 32` copy failures, or path traversal via malicious `suggested_filename`.
- **Prevention:**
  1. **Never use `suggested_filename` directly as the disk filename.** Store downloads under a safe synthetic filename in `downloads/` (e.g., `f"{dl_id}{safe_ext}"` using `resource_classifier` / whitelist sanitizer), while preserving the raw `suggested_filename` strictly as metadata in `downloads.jsonl`.
  2. **Copy with `download.save_as(dest_path)` (or stream-copy from `download.path()` before context close), then verify size + SHA-256.** Note that `download.save_as()` does **not** return a SHA-256; hash the saved file in chunks (`64 KB` buffer, not `read()` all into RAM!) on the persistence worker thread after `save_as()` returns.
  3. **Respect `download.failure()` and `IDLE/DRAINING/SEALED`:**
     - Check `download.failure()` (Playwright returns a string error reason if canceled/failed, `None` if succeeded). Only set `success = True` when the file exists on disk, `failure() is None`, size <= policy limit (if enforced), and SHA-256 is computed.
     - Enforce `R1` capture boundary: ignore downloads initiated outside `RECORDING` (in `IDLE`/`DRAINING`/`SEALED`).
  4. **Guard `context.close()` / `main_chrome` behavior:**
     - Wait/account for in-flight downloads during `DRAINING` with an explicit timeout; if timed out, cancel or mark `success = False`, `error = "INCOMPLETE (Download did not finish before stop/close)"` rather than hanging indefinitely or reporting `success = True`.
     - **Important `main_chrome` caveat:** In `main_chrome` (`connect_over_cdp`), `BrowserManager` does not own the user's Chrome context lifecycle—verify `accept_downloads` behavior and never close the user's context prematurely.
  5. **Windows file-lock / path-length resilience:** Use `pathlib.Path`, handle `PermissionError`/`OSError` explicitly, record `success = False` with error detail (never swallow silently), and avoid exceeding `MAX_PATH` (keep `downloads/<dl_id>.<ext>` short).
- **Detection / Warning signs:**
  - `downloads.jsonl` showing `success: true` with `path: "UNSAVED_METADATA_ONLY"` or a path inside `%LOCALAPPDATA%\Temp\playwright-artifacts-*` that disappears after exit
  - Entire recording freezing (no new network records) while a large download runs
  - `WinError 32` when hashing immediately after Chromium completes writing

---

### Pitfall 5: Windows Path Traversal & Filename Hazards (`S6`, `S9`, `R8`)

- **Confidence:** HIGH (verified against `replay/loader.py:242-244`, `resource_classifier.py:55-60`, `storage.py:106`, and Python `win32` path semantics)
- **What goes wrong:** Naive containment checks like `target.startswith(capture_dir)`, `os.path.abspath(...)`, or raw `Path.is_relative_to(...)` without resolving symlinks/junctions are bypassable on Windows, and unvalidated extensions/IDs can write arbitrary files, NTFS Alternate Data Streams, or illegal device paths.
- **Why it happens (Windows-specific edge cases):**
  1. **Sibling prefix bypass:** `target.startswith("C:\\cap\\s1")` matches `"C:\\cap\\s10\\secret"`.
  2. **Drive-relative paths (`C:foo`):** On Windows, `C:..\secret` is relative to the *per-drive CWD* (not `C:\`). Calling `os.path.join(capture_dir, "C:foo")` discards `capture_dir` on Windows!
  3. **Absolute paths & rooted paths (`\Windows\win.ini`, `C:\...`, `\\server\share\...`, `\\?\C:\...`):** `os.path.join(base, "/etc/passwd")` or `os.path.join(base, "C:\\foo")` silently discards `base` and returns the attacker's path!
  4. **Mixed slashes & encoded separators:** Untrusted `relative_path` values like `..\\..\\secret` or `resources/../../secret` or `resources\..\dom\x`.
  5. **Symlinks & NTFS Junctions (`mklink /J`):** `os.path.abspath()` and lexical `Path.is_relative_to()` / `os.path.commonpath()` **do not resolve symlinks or NTFS junctions**. A junction inside `capture_dir/resources` pointing to `C:\Users\victim\.ssh` passes lexical checks completely.
  6. **Cross-drive `ValueError`:** Both `os.path.commonpath([p1, p2])` and `Path(p1).relative_to(p2)` raise `ValueError` when paths are on different drives (`C:` vs `D:`) or mixing UNC and local drive paths. Uncaught `ValueError` crashes the loader instead of raising a structured `CorruptCapture` / security error.
  7. **Case-insensitivity & trailing dot/space:** Windows treats `C:\Capture` and `c:\capture` as identical, silently strips trailing `.` and ` ` from filenames, reserves `CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9` (even with extensions like `NUL.txt`), and treats `:` as NTFS Alternate Data Stream syntax (`file.bin:evil`).
  8. **Extended-length prefix mismatch (`\\?\`):** `os.path.realpath()` or `Path.resolve()` may preserve or normalize `\\?\` inconsistently with un-prefixed paths, causing false rejections or bypasses if not normalized consistently.
  9. **Codebase bugs:**
     - `replay/loader.py:242-244`: `resolve_path()` does `return os.path.join(self.capture_dir, relative_path)` with **zero** checks.
     - `resource_classifier.py:55-60`: checks `1 < len(ext) <= 10 and ext.startswith(".")` and splits `?`/`#`, but allows characters like `\`, `/`, `:`, `;`, `*`, `?`, `"`, `<`, `>`, `|`, control chars, whitespace, and trailing dots! Note also `mimetypes.guess_extension(mime)` on Windows reads the **Windows Registry** (`HKCR`), which can return unexpected/malformed or non-standard extensions (e.g., `.obj`, `.txt` quirks, or uppercase).
     - `storage.py:106`: `filename = f"{req_id}_request.bin"` inserts `req_id` directly with no sanitization (`pw_id` could contain unexpected chars if `_guid` changes or in adversarial tests).
     - `storage.py:139-141`: `os.path.join(self.dom_dir, record.page_id, record.frame_id)` trusts `page_id`/`frame_id` directly as directory names.
- **Consequences:** Arbitrary local file read during replay (`S6`), host files leaked to replay browser, crash/write failure on Windows during recording (`S9`), or path-escape writes during capture.
- **Prevention:**
  1. **Containment check in `RecordingLoader.resolve_path()` (`S6`):**
     - Reject empty strings, NUL bytes (`\x00`), drive letters/colons (`ntpath.splitdrive(p)[0] != ""`), leading `/` or `\`, and `..` path components before joining (also reject raw backslashes if manifest spec mandates forward slashes, or normalize `\` -> `/` strictly and re-check).
     - Resolve **both** root and target using `os.path.realpath()` / `Path.resolve(strict=False)` (on Python 3.12, `Path.resolve()` resolves Windows symlinks and NTFS junctions!).
     - Catch `(ValueError, OSError, RuntimeError)` (cross-drive, UNC mismatch, symlink loops) and convert to a typed fatal error (`PathTraversalError` / `CorruptRecording`).
     - Verify containment using `target_real.is_relative_to(base_real)` **and** reject `target_real == base_real` when expecting a file inside the capture root. Prefer `Path.resolve().is_relative_to()` over raw string `os.path.commonpath()` because `pathlib` handles Windows case-folding and avoids mixed-case mismatches.
     - Note: Check `os.path.islink()` / `stat.FILE_ATTRIBUTE_REPARSE_POINT`? `Path.resolve()` follows junctions to their real target, so containment catches the escape automatically; if you also want to disallow symlinks/junctions altogether inside captures, check `not p.is_symlink()` and Windows reparse attribute along parent components.
  2. **Strict extension allowlist in `resource_classifier.py` (`S9`):**
     - Apply regex `re.fullmatch(r"\.[a-z0-9]{1,9}", ext)` (lowercased) to **both** URL-derived extensions **and** `mimetypes.guess_extension(mime)` output (don't trust the Windows registry blindly!).
     - Fallback to `.bin` (or MIME-map fallback) whenever validation fails.
     - Normalize `req_id`, `ws_id`, `page_id`, `frame_id` in `storage.py` to `[A-Za-z0-9._-]+` (reject `.` / `..`, prefix or hash reserved Windows names `CON`/`NUL`/`PRN`/`AUX`/`COM1-9`/`LPT1-9`, strip trailing dots/spaces).
- **Detection / Warning signs:**
  - `resolve_path("../../Windows/win.ini")` or `resolve_path("C:\\Windows\\win.ini")` or `resolve_path("C:secret.txt")` returning a path outside `capture_dir`
  - `ValueError: Paths don't have the same drive` during replay
  - `OSError: [Errno 22] Invalid argument` saving resources on Windows due to `:`, `*`, or reserved device names

---

### Pitfall 6: Strict Offline Replay Isolation Gotchas — `service_workers="block"`, `route_web_socket`, `ignore_https_errors`, and Route Failure Handling (`P3`, `P5`, `P1`)

- **Confidence:** HIGH (verified against Playwright `1.65.2` API inspection, `replay/session.py:148-166`, `replay/network.py:55-220`)
- **What goes wrong:** Installing `context.route("**/*", ...)` gives a false sense of offline isolation. Live outbound traffic silently escapes Strict Mock Mode through at least **four** distinct channels, and `NetworkInterceptor` masks fulfillment failures and reports false `PASS` verdicts.
- **Why it happens:**
  1. **WebSockets escape `context.route` (`P3`):** Playwright's HTTP route interceptor does **not** block `ws://` / `wss://` frames. Even though Playwright `1.65.2` supports `context.route_web_socket(pattern, handler)` (verified present on `BrowserContext` and `Page`):
     - If you call `ws.connect_to_server()`, it opens a real live outbound socket!
     - If you omit `ws.connect_to_server()` **and do not call `ws.close()`**, Playwright completes a fake opening handshake and leaves the client JS hanging in an open/zombie state (or waiting forever for server frames).
     - Calling `ws.close()` immediately cleanly denies the socket offline and triggers client `onclose`—**however**, aggressive SPA reconnect loops can spam errors during replay, and the session must still record an `UnsupportedReplayFeature` / policy violation if required WebSocket activity occurred (`P1`).
     - Match pattern gotcha: ensure the pattern matches **all** WebSocket URLs (`re.compile(r".*")` or `ws://` + `wss://` globs), not just `wss://*` or a single host, because partial globs silently leak unmatched origins!
  2. **Service Workers intercept fetches before `context.route` (`P3`):**
     - Passing `service_workers="block"` to `browser.new_context(service_workers="block")` disables Service Worker registration and prevents SWs from hijacking HTTP fetches or spawning background network requests outside route handlers.
     - **Gotcha:** `service_workers="block"` causes `navigator.serviceWorker.register(...)` to reject in page JS. Some recorded SPAs may treat a rejected SW registration as a startup error or trigger extra fallback fetches/warnings; test how `replay/session.py` reports expected vs unexpected requests and console errors under `service_workers="block"`.
     - **Gotcha:** Any existing SW in a reused persistent profile wouldn't be freshly blocked cleanly; always launch strict replay in an **ephemeral** `browser.new_context()` (never `launch_persistent_context` with real user data).
  3. **`ignore_https_errors=True` (`P3`):**
     - `replay/session.py:148` unconditionally sets `ignore_https_errors=True` even in `--non-strict` mode. If combined with any leak (WebSocket, DNS prefetch, `non-strict` passthrough), the replay browser silently trusts invalid/self-signed/MITM certificates!
     - If pure offline strict mode uses `ignore_https_errors=True` so recorded HTTPS origins can be fulfilled without live certs (note: Chromium still accepts `route.fulfill()` for `https://` URLs **without** `ignore_https_errors=True` in most cases because Playwright intercepts before TLS handshake—**verify with a real HTTPS test** rather than assuming `ignore_https_errors=True` is required!), disabling it closes the TLS-bypass exposure completely.
  4. **Other outbound leak vectors in Chromium:**
     - `_BYPASS_PREFIXES` in `replay/network.py:55-62` allows `blob:`, `data:`, `about:`, `chrome://`, `devtools://`, `chrome-extension://` — safe if checked tightly, **but** note `url.startswith("blob:")` can wrap `http(s)` origins if abused; keep `context` free of extensions (don't load `cookie-editor` in replay!).
     - DNS prefetch / preconnect / WebRTC / `sendBeacon` / `EventSource`: verify isolation with a **real local socket listener test** (HTTP + HTTPS + `ws://` via `websockets`) asserting **zero bytes / zero connections accepted** during strict replay.
  5. **Swallowed `route.fulfill` / `route.abort` failures & `status or 200` coercion (`P5`):**
     - `replay/network.py:194`: `status = txn.get("status") or 200` silently turns missing (`None`) or `0` status into HTTP `200 OK`!
     - `replay/network.py:155`: `self.matcher.match(...)` **removes the transaction from `self._pool` BEFORE `route.fulfill()` / `route.abort()` succeeds**. If body loading fails or `route.fulfill()` throws (e.g., invalid status code or malformed header), the pending transaction was already consumed, hiding it from pending-count validation!
     - `replay/network.py:128, 136, 141, 165, 170, 176, 211`: bare `except Exception: pass` silently hides `route.continue_()`, `route.fulfill()`, and `route.abort()` failures.
     - Note also Playwright `route.fulfill(status=...)` quirks: HTTP `204`/`304`/`1xx` responses **must not** include a non-empty `body` (Chromium rejects them), and `strip_headers` should preserve multi-value `Set-Cookie` headers properly if present.
- **Consequences:** Real network requests made during "offline" replay, false `PASS` exit 0 when responses failed to fulfill, invalid `200` responses served for statusless transactions, or crashed `route.fulfill()` on `204`/`304`.
- **Prevention:**
  1. Launch replay context with `service_workers="block"`, no extensions, and `ignore_https_errors=False` (only relax if a test proves a specific Playwright version needs it for mocked HTTPS, and **never** in `--non-strict` mode).
  2. Install `context.route_web_socket(re.compile(r".*"), handler)` **before** creating any page. In strict mode, do NOT call `connect_to_server()`, record a fatal/unsupported event per policy, and call `ws.close()` (catching already-closed exceptions narrowly and logging).
  3. **Install route interceptors at the `context` level** (not just `page`), so popups, iframes, and dedicated Web Workers are covered.
  4. **Strict `status` validation (`P5`):** Validate `isinstance(status, int) and 100 <= status <= 599` (never `or 200`). Fail fatally with structured error if invalid/missing.
  5. **Peek/reserve before commit, consume only on confirmed dispatch (`P5`):** Separate `matcher.match()` / `commit()` (or rollback on dispatch error) so failed `route.fulfill()` / `route.abort()` both emits `on_mismatch(ReplayFatal)` AND does not silently decrement pending count.
  6. **Handle `SequenceCoordinator.notify()` carefully (`P2`):** `coordinator.notify(seq)` raises `ReplaySequenceMismatch` on duplicate notification (`replay/coordinator.py:66-70`, verified by `test_double_notify_raises`). Ensure `notify()` is called **once** per confirmed fulfilled/aborted sequence—never in both `on_mismatch` and `_fulfill_route`, and never on a failed `route.fulfill()` followed by retry. Also check how `SequenceCoordinator` handles `R5` duplicate failure records sharing a `failure_group_id` so skipped duplicate siblings don't stay stuck in `pending_sequences()`.
  7. **Verify with real outbound tests (`P3`):** Test strict replay against a live ephemeral `127.0.0.1` HTTP server and `websockets` server that were **NOT** in the recording, asserting zero connections hit either server.
- **Detection / Warning signs:**
  - Any connection log line appearing on a local test HTTP/WS server during Strict Replay
  - `manifest.jsonl` entry with `"status": null` replayed as `200 OK`
  - `ReplaySession.run()` returning `PASS` (exit 0) when `route.fulfill()` threw or `websocket.jsonl` had frames

---

### Pitfall 7: Breaking Existing Tests, Uncommitted `main_chrome` Edits, and Hidden Repo-Boundary Hazards (`T1`, `P6`, `P4`)

- **Confidence:** HIGH (verified directly via `git diff --stat`, `test_recorder_unit.py`, `test_replay_foundation.py`, and `run_all.bat`)
- **What goes wrong:** Refactoring `network_recorder.py`, `browser_manager.py`, and `replay/` without checking existing test contracts and the active dirty working tree breaks existing suites, silently reverts uncommitted `main_chrome` functionality, or triggers false confidence from the broken `run_all.bat`.
- **Specific hazards verified in the repo:**
  1. **Active uncommitted modifications across 6 core files:**
     - `README.md`, `browser_manager.py` (+368 lines/-), `config.py` (+93 lines), `gui.py` (+117 lines/-), `network_recorder.py` (+8 lines), `record_cli.py` (+30 lines/-) — total `514 insertions(+), 106 deletions(-)`.
     - These contain the `main_chrome` CDP attachment mode and `recorded_hosts` cookie filtering. Any `git checkout`, wholesale file rewrite, or blind refactor risks clobbering WIP work.
  2. **Stale duplicate file `network_recorder_old.py` (87 KB) in repo root:** Gitignored scratch file sitting next to `network_recorder.py`; easy to misread or edit by mistake during searches.
  3. **Existing tracked test assertions that intentionally encode OLD (buggy) behavior:**
     - `test_replay_foundation.py` → `TestRecordingLoader.test_truncated_final_line_tolerated` **explicitly asserts** that a truncated final JSONL line is silently ignored! Fixing **`P6`** (surfacing malformed final lines as warning/fatal per policy) **will break this test** unless the test is intentionally updated in the same change to assert the new policy (both strict fatal and explicit non-strict warning if supported).
     - `test_recorder_unit.py` → `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw` calls `recorder.stop_recording()` directly with a non-empty `pending_pw` and **waits out the full 5s drain timeout** (no fake clock). Changing `stop_recording()` to require a separate `BrowserManager` command or changing the flush contract will hang or break this test unless updated cleanly.
     - `test_recorder_unit.py` → `test_handle_response_path1_maps_frame_registry`, `test_handle_request_failed_navigation_with_none_frame_does_not_crash`, `test_poll_queues_updates_stats_for_small_batches`, `test_navigation_maps_correct_tab_main_frame`: rely on internal method signatures (`handle_response`, `handle_request_failed`, `poll_queues`) and `FrameRegistry` behavior.
     - `test_replay_foundation.py` → `TestSequenceCoordinator.test_double_notify_raises` (must stay passing when wiring `P2`), `TestRequestMatcher.test_candidates_interchangeable_helper` (will need updating when `P4` adds headers + body hash + error checks to `_candidates_interchangeable`), `TestNetworkInterceptor.test_unexpected_request_strict_mode_blocked` (keep aligned with `P5`).
     - `test_replay_foundation.py` → `TestRecordingLoaderPerformance.test_large_recording_memory_efficiency` asserts `tracemalloc` peak < 10 MB over 100,000 JSONL lines — keep streaming invariants intact during `P6`/`P7`!
  4. **`run_all.bat` lies about pass/fail and omits 9+ tests:** Prints `ALL TESTS PASSED!` *before* running the four `test_reliability_*.py` scripts and never checks `%errorlevel%`. Hardcoded ports (`8080–9500`) collide across legacy scripts (`8093`, `8097`, `9102`), making parallel execution fail intermittently.
  5. **Unrelated `tests/` directory & `pyproject.toml` belong to `gcode` / `gemini_code`:** Running plain `pytest` or `python -m unittest discover -s tests` executes **zero** Browser Recorder tests (only `gemini_code`'s 47 tests). New recorder tests **must not** be mixed blindly into `gemini_code`'s `tests/` or break its `pyproject.toml`. Use a dedicated directory (e.g., `recorder_tests/` or explicit module invocation in the test runner / CI) and document the boundary (`D4`).
  6. **Mixed CRLF/LF line endings:** `browser_manager.py`, `network_recorder.py`, `storage.py`, `models.py` are CRLF; `config.py`, `gui.py`, `record_cli.py`, `README.md` are LF. Large line-ending flips create unreadable diffs during review.
- **Prevention:**
  1. Snapshot/inspect `git diff` of the 6 dirty files before editing; preserve `main_chrome` and `recorded_hosts` behavior while fixing R1–R14 / S1–S11.
  2. Never touch `network_recorder_old.py`, `gemini_code/`, `gcode*`, `pyproject.toml`, or `tests/` (gcode's).
  3. Update tests whose assertions conflict with intentional defect fixes (`test_truncated_final_line_tolerated` for `P6`, `_candidates_interchangeable` test for `P4`) explicitly with regression rationale in the same plan/task.
  4. Keep `test_recorder_unit.py` and `test_replay_foundation.py` passing at every phase boundary, and inject a configurable drain timeout so unit tests don't sleep 5s each.
  5. In the new `T1` test suite: bind ephemeral port `0` (`HTTPServer(("127.0.0.1", 0), ...)`), write strictly to `tempfile.TemporaryDirectory()`, enforce per-test timeouts, declare `websockets` explicitly in dev dependencies, and fail nonzero on **any** error.
- **Detection / Warning signs:**
  - `git diff` unexpectedly reverting `main_chrome` or `recorded_hosts` lines
  - `pytest` running 47 `gemini_code` tests and reporting "all passed" while 0 recorder tests ran
  - `test_truncated_final_line_tolerated` failing immediately after implementing `P6`
  - Flaky `OSError: [WinError 10048] Only one usage of each socket address` in browser integration tests

---

## Moderate Pitfalls

### Pitfall 8: Binary Request Body Encoding Corruption & Missing Hash in Replay Matching (`P4`, `S2`)
- **What goes wrong:** In `replay/matcher.py:287-294`, `_recorded_body_sha256()` encodes inline `post_data` using `.encode("utf-8", errors="replace")` (silently corrupting non-UTF-8 sequences to `U+FFFD`) and returns `None` whenever `post_data_file` was used instead of inline `post_data`. Two POST requests to the same URL with distinct binary payloads compare as `"unknown"` and can match the wrong response.
- **Prevention:** Compute SHA-256 over the **actual raw bytes** (`request.post_data_buffer` at record time, persisted in `manifest.jsonl` and verified from `post_data_file` at replay time via `RecordingLoader.load_body()` with containment check from `S6`). Enforce `S2` request-body size limit *before* copying unbounded buffers into memory.

### Pitfall 9: `StorageManager` Same-Second Collision, Silent Write Failures & Double `finalize()` (`S1`, `S5`, `S7`)
- **What goes wrong:**
  - `storage.py:14-15` uses `%Y-%m-%d_%H-%M-%S` + `os.makedirs(..., exist_ok=True)` and truncates files with `"w"` in `init_files()` — two CLI runs or parallel tests in the same second silently wipe each other.
  - `storage.py` catches `OSError`/`Exception`, logs it, and returns `None`/`False` — callers ignore the return value, so disk-full or permission failures finish with CLI exit code `0`.
  - `record_cli.py:119-121` calls `recorder.stop_recording()` (which calls `storage.finalize()`), then `bm.stop()`, then `storage.finalize()` **again**, writing duplicate `SESSION SUMMARY` blocks.
  - `record_cli.py:72-73` shares one unbounded `gui_msg_queue` between `NetworkRecorder` and `BrowserManager`, leaking memory in headless mode and never waking up if `bm.run()` hits `ERROR` on `page.goto()` (`S4`, `S7`).
- **Prevention:** Use `%Y-%m-%d_%H-%M-%S_%f_<short-uuid>` + `os.makedirs(..., exist_ok=False)` and guard `init_files()` against non-empty directories (`S1`). Return structured write results / latch a `storage_error` state that fails `finalize()` and exits nonzero (`S5`). Assign a **single finalize owner** in `try/finally` after `bm.join()` (`S7`). Split browser-control state queue from bounded/optional UI event queue (`S4`).

### Pitfall 10: `stop_recording()` Wiping Live `FrameRegistry` & Leaking Session State (`R9`, `R10`, `R12`)
- **What goes wrong:** `network_recorder.py:359` replaces `self.frame_registry = FrameRegistry()` while tabs remain open in GUI mode, breaking subsequent recordings on the same browser (`frame_id = "unknown"`). Meanwhile `loader_to_seq` and `recorded_hosts` (`R12`), `_page_frames` GUID sets (`R9`), and `BrowserManager.recent_navs` / `frame_urls` (`R10`) never clean up.
- **Prevention:** Keep live `FrameRegistry` mappings across Stop/Start cycles when the browser stays open, purging only closed pages/detached frames (`_page_frames.pop(page_id)` + discard GUIDs and delete empty sets). Reset per-session state (`loader_to_seq`, `recorded_hosts`, counters, pending maps) cleanly at session start/end without destroying live frame identity.

### Pitfall 11: `shadow DOM` Serializer Escaping & Void-Element Bugs (`R7`)
- **What goes wrong:** `window.__recorder_serializeDOM` (`browser_manager.py:338-362`) is currently dead code, does **not** escape `<`, `>`, `&`, or `"` in text/attributes, and emits closing tags for HTML void elements (`<br></br>`, `<img ...></img>`). Simply switching `capture_frame_dom` from `clone.outerHTML` to `__recorder_serializeDOM` produces corrupt HTML snapshots.
- **Prevention:** If wiring `__recorder_serializeDOM`, properly escape text nodes (`&`, `<`, `>`) and attribute values (`&`, `"`, `<`, `>`), skip closing tags on the HTML void element set (`area, base, br, col, embed, hr, img, input, link, meta, param, source, track, wbr`), handle `<script>`/`<style>` raw text carefully, and explicitly note that **closed** shadow roots remain inaccessible from page JS. Test with HTML5 validation fixtures (attributes containing quotes/ampersands, void tags, nested open shadow roots).

### Pitfall 12: `WebSocketState.frames` Unbounded RAM Retention & Stream Frame Loss (`S3`)
- **What goes wrong:** `network_recorder.py:1132` appends every frame to `ws_state.frames` even after streaming it to `websocket.jsonl`. High-throughput WS sessions OOM. Also, deleting `ws_state.frames` blindly could break `ws_state.to_dict()` or frame counts in `websocket_log.txt` if callers still iterate it.
- **Prevention:** Replace `frames: list` accumulation with an integer `frame_count` (and byte total), write frames incrementally through the bounded persistence worker (`R6`/`S3`), and remove any code reading `ws_state.frames` during `finalize()`.

### Pitfall 13: Single-Pass Replay Loading & `None` Yield from Blank JSONL Lines (`P6`, `P7`)
- **What goes wrong:** `replay/session.py:126-131` iterates `manifest.jsonl` twice, and `iter_navigations` / `iter_dom_snapshots` / `iter_downloads` / `iter_websocket_events` (`replay/loader.py:203-235`) forget `if record is None: continue`, yielding `None` on blank lines. Fixing `P6` (malformed final JSONL line) without distinguishing *truly empty trailing newline* (`""`) from *truncated partial JSON object* (`'{"id": "tx-1'`) causes false corruption errors on normal files.
- **Prevention:** Treat empty/whitespace-only lines cleanly (skip, never yield `None`). Treat **any** non-empty unparseable JSON line—including the final line—as corruption (fatal in strict mode; explicit warning + counter in non-strict mode if supported). Combine sequence collection and matcher loading into a single pass over `manifest.jsonl` (`P7`).

---

## Minor Pitfalls

### Pitfall 14: `duration.seconds` Wrapping at 24 Hours
- **What goes wrong:** `storage.py:446` uses `divmod(duration.seconds, 3600)` instead of `int(duration.total_seconds())`, dropping full days for sessions >= 24 hours.
- **Prevention:** Use `total_seconds = int(duration.total_seconds())` before `divmod`.

### Pitfall 15: `print("DEBUG: ...")` Corrupting `record_cli.py` stdout Contract
- **What goes wrong:** `browser_manager.py:169, 468, 470` prints debug text to stdout, violating `record_cli.py:125` (stdout reserved exclusively for `capture_dir`).
- **Prevention:** Replace with `logger.debug(...)` (logging routed to stderr/file) and assert stdout is strictly a single existing directory path in CLI tests.

### Pitfall 16: `config.py` Mutable Singleton & Import-Order Sensitivity (`R13`, `T1`)
- **What goes wrong:** `record_cli.py` and `gui.py` mutate global `config` before late imports. Parallel tests or sequential unit tests altering `config.save_response_bodies` / `config.max_resource_size` bleed state into later tests.
- **Prevention:** Restore modified `config` fields in `tearDown` (or pass explicit `AppConfig` instances into constructors as modules are refactored).

### Pitfall 17: Unverified `schema_version` / Legacy Captures (`R14`) & Licensing (`D3`)
- **What goes wrong:** Rejecting captures that lack `schema_version` breaks existing replay regression fixtures (`test_replay_foundation.py`'s `_make_capture_dir()` writes `session.json` without `schema_version`). Bundling `extensions/cookie-editor/` without its GPL-3.0 license text/notices risks redistribution noncompliance.
- **Prevention:** Treat missing `schema_version` as legacy v0/v1 with an explicit compatibility path/warning (while emitting current `schema_version` on all new captures). Bundle GPL-3.0 `LICENSE` and upstream provenance notice in `extensions/cookie-editor/` (`D3`).

### Pitfall 18: `main_chrome` `DevToolsActivePort` Validation
- **What goes wrong:** When `BROWSER_RECORDER_CHROME_USER_DATA_DIR` is set, `_read_devtools_active_port` (`browser_manager.py:20-38`) should not trust arbitrary port numbers or non-`/devtools/` websocket paths.
- **Prevention:** Validate `1 <= port <= 65535` and `ws_path.startswith("/devtools/")`.

---

## Phase-Specific Warnings

Aligned with the audit remediation order in `PROJECT.md`:

| Phase Topic | Likely Pitfall | Mitigation |
|-------------|---------------|------------|
| **Phase 1: Recording Integrity & Storage Foundations (`R1–R3`, `S1`, `S5`)** | Pitfall 2 (`DRAINING` dropping in-flight completions vs accepting new ones; Path-2 missing body), Pitfall 3 (blind `pop(0)` / destructive bucket deletion), Pitfall 9 (same-second collisions, ignored write errors) | Gate `DRAINING` by `(already_tracked_inflight)` not `not self.recording`; use shared body-finalization helper; filter bucket by `(url, method, page_id)` and mark `AMBIGUOUS_COLLISION`; `exist_ok=False` + UUID + latched storage error state |
| **Phase 2: Replay Truthfulness & Isolation (`P1–P7`, `R5`)** | Pitfall 6 (`route_web_socket` zombie handshake vs `ws.close()`; `service_workers="block"` rejections; `ignore_https_errors=True`; `status or 200`; consuming before dispatch; `coordinator.notify()` double-notify), Pitfall 3 (`R5` collapsing distinct failures), Pitfall 7 (`test_truncated_final_line_tolerated` breaking on `P6`), Pitfall 8 (`post_data_file` SHA `None` & UTF-8 replacement) | Context-level `route` + `route_web_socket` (close without `connect_to_server()`); verify isolation with real local HTTP + WS listeners; reserve-then-commit matching; consume only linked `failure_group_id` siblings; single-pass loader distinguishing blank lines vs malformed final JSON; update conflicting unit tests intentionally |
| **Phase 3: Concurrency, Resource Limits, Windows Path Safety, Downloads & GUI (`R4`, `R6–R12`, `S2–S4`, `S6–S9`)** | Pitfall 1 (Sync API greenlet cross-thread crash on `response.body()`, `download.save_as()`, `cookies()`, Tkinter `Stop`), Pitfall 4 (`download.path()` blocking + temp file deleted on context close + Windows `WinError 32` + untrusted `suggested_filename`), Pitfall 5 (Windows drive-relative `C:foo`, UNC, NTFS junctions, `ValueError` cross-drive, registry MIME quirks, reserved names `CON`/`NUL`), Pitfall 10 (wiping live `FrameRegistry`), Pitfall 11 (unescaped shadow DOM serializer), Pitfall 12 (`ws_state.frames` OOM) | Strict Playwright-thread ownership + immutable queue to persistence worker; `download.save_as()` to synthetic filename + streaming SHA-256 + `download.failure()`; `Path.resolve().is_relative_to()` + explicit pre-join Windows rejection + `[a-z0-9]{1,9}` extension allowlist; preserve live `FrameRegistry` across Stop/Start; fix serializer escaping & void tags; replace `ws_state.frames` with counter |
| **Phase 4: Test Harness, CI, Config, Docs & Licensing (`T1`, `R13–R14`, `S10–S11`, `D1–D4`)** | Pitfall 7 (`run_all.bat` masking failures, hardcoded port collisions, `gemini_code`'s `tests/` & `pyproject.toml` collision, uncommitted `main_chrome` diff, CRLF/LF churn), Pitfall 15 (stdout debug noise), Pitfall 16 (`config` global mutation leaks), Pitfall 17 (legacy captures lacking `schema_version`) | Ephemeral port `0`, `tempfile.TemporaryDirectory()`, per-test timeouts, declared `websockets` dev dep, dedicated recorder test directory separate from `gemini_code/tests/`, pin Playwright >= version supporting `no_defaults=True` & `route_web_socket`, keep `main_chrome` intact |

---

## Sources

- **Local codebase inspection (HIGH confidence):**
  - `network_recorder.py` (lines 250–990: `handle_page_close`, `stop_recording`, `attach_cdp_*`, `handle_request`, `handle_response`, `handle_request_finished`, `handle_request_failed`)
  - `browser_manager.py` (lines 445–550, 835–890: thread loop, `finally:` cookies/close, `_handle_download`, `print("DEBUG: ...")`)
  - `storage.py` (lines 1–160, 360–470: `init_files`, `save_resource`, `save_request_body`, `save_dom_snapshot`, `finalize`, `_write_session_summary`)
  - `gui.py` (lines 190–260: `stop_recording`, `new_session`, `poll_queues`)
  - `resource_classifier.py` (lines 1–70: `determine_extension`)
  - `replay/loader.py` (lines 200–310: `iter_*`, `resolve_path`, `load_body`)
  - `replay/network.py` (lines 1–230: `_BYPASS_PREFIXES`, `handle_route`, `_fulfill_route`)
  - `replay/session.py` (lines 120–260: `_load_recording`, `_launch_browser`, `_install_network_interceptor`, `_replay_navigations`)
  - `replay/matcher.py` (lines 250–311: `_recorded_body_sha256`, `_candidates_interchangeable`)
  - `replay/coordinator.py` (lines 1–111: `notify`, `pending_sequences`)
  - `test_recorder_unit.py`, `test_replay_foundation.py`, `git diff --stat`, `git status --short`
- **Local runtime verification (HIGH confidence):**
  - Installed `playwright` version `1.65.2`; verified `BrowserContext.route_web_socket`, `Page.route_web_socket`, `Download.path() -> pathlib.Path`, `Download.save_as(path) -> None`
- **Project docs (HIGH confidence):**
  - `.planning/PROJECT.md`, `.planning/codebase/CONCERNS.md`, `.planning/codebase/TESTING.md`
- **External Playwright / Python Windows docs via web search (MEDIUM confidence):**
  - Playwright docs: `route_web_socket` mocking vs `connect_to_server()`, `service_workers="block"`, `Download.path()`/`save_as()` blocking and deletion on context close, Sync API thread-local greenlet ownership
  - Chromium CDP: `Network.getResponseBody` eviction on navigation/close and streaming (`text/event-stream`) behavior
  - Python Windows path semantics: `Path.resolve()` + `is_relative_to()` vs lexical `os.path.commonpath()`, drive-relative `C:foo`, UNC paths, and NTFS junctions
