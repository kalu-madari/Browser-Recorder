---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
# Codebase Concerns

**Analysis Date:** 2026-12-22

## Tech Debt

**God Modules & Unbounded Inline Script:**
- Issue: `network_recorder.py` (1,137 lines / 1,017 non-blank) and `browser_manager.py` (1,018 lines / 952 non-blank) concentrate lifecycle management, CDP wiring, timing correlation, WebSocket capture, DOM serialization, mutation/interaction observers, and Chrome remote-debugging attachment in two monolithic files. `browser_manager.py:224-439` embeds ~215 lines of JavaScript as an inline raw string with no linting, syntax checking, or unit isolation.
- Files: `network_recorder.py`, `browser_manager.py`
- Impact: High cognitive load, frequent regressions during concurrent edits, and duplicated correlation logic across `handle_response` (`network_recorder.py:551-653`), `handle_request_finished` (`network_recorder.py:655-829`), and `handle_request_failed` (`network_recorder.py:831-971`).
- Fix approach: Extract the injected observer script to a standalone `.js` asset, split `network_recorder.py` into `correlation.py`, `frame_registry.py`, and `websocket_recorder.py`, and extract `_connect_to_main_chrome` / OS discovery helpers out of `browser_manager.py`.

**Dead Code & Stale Audit Claims:**
- Issue: Multiple helpers and configs are defined but never wired up or are contradicted by implementation:
  - `window.__recorder_serializeDOM` (`browser_manager.py:338-362`) is defined for Declarative Shadow DOM serialization, yet `capture_frame_dom` (`browser_manager.py:725-777`) calls `clone.outerHTML` instead.
  - `BrowserManager.recent_navs` (`browser_manager.py:100, 697`) is populated on every navigation and never read.
  - `BrowserManager._handle_navigation_failed` (`browser_manager.py:703-704`) is a `pass` stub.
  - `config.enable_har`, `config.enable_screenshots`, `config.save_headers`, `config.save_initiators`, `config.save_images`, `config.save_fonts`, `config.save_media` (`config.py:114-122`) are declared but not enforced in `network_recorder.py` / `storage.py`.
  - `replay/session.py:132` populates `SequenceCoordinator`, but it is never consulted during `_replay_navigations` or `NetworkInterceptor`.
  - `handoff.md` claims `record_text_input_values` masks sensitive fields, and `production_readiness_audit.md` claims `id()` is no longer used for identity — both claims are false against current source (see Known Bugs & Security Considerations).
- Files: `browser_manager.py`, `config.py`, `replay/session.py`, `handoff.md`, `production_readiness_audit.md`
- Impact: Downstream agents and developers rely on inaccurate docs and believe safety guards exist when they do not.
- Fix approach: Either wire up or remove dead code/flags, and replace stale root audit docs with a single source of truth.

**Stdout Debug Noise Breaking CLI Contract:**
- Issue: `browser_manager.py:169, 468, 470` executes bare `print("DEBUG: ...")` calls to stdout, while `record_cli.py:125` specifies that stdout is reserved strictly for printing `capture_dir` for agent consumption.
- Files: `browser_manager.py:169, 468, 470`, `record_cli.py:125`
- Impact: Any automated caller capturing `stdout` from `record_cli.py` receives debug lines mixed with the capture directory path.
- Fix approach: Replace `print("DEBUG: ...")` with `logger.debug(...)`.

**Inconsistent Config & Packaging Setup:**
- Issue: `config.py` exports a mutable module-level singleton `config = AppConfig()` that `record_cli.py:51-62` and `gui.py:27` mutate in place prior to late imports. Mixed line endings (LF in `config.py`, `gui.py`, `record_cli.py`, `README.md`; CRLF in `browser_manager.py`, `network_recorder.py`, `storage.py`, `models.py`) exist with no `.gitattributes` or `.editorconfig`.
- Files: `config.py`, `record_cli.py`, `gui.py`, `README.md`, `browser_manager.py`, `network_recorder.py`, `storage.py`, `models.py`
- Impact: Import-order sensitivity, noisy diffs, and impossible concurrent multi-session usage in a single Python process.
- Fix approach: Pass an explicit `AppConfig` instance into `StorageManager`, `NetworkRecorder`, and `BrowserManager` instead of mutating global state; add `.gitattributes` (`* text=auto`).

**Broad Exception Swallowing:**
- Issue: Core modules contain 66 `except Exception` blocks (`browser_manager.py`: 23, `storage.py`: 16, `replay/network.py`: 11, `network_recorder.py`: 10, `replay/session.py`: 5, `gui.py`: 1), many silently passing without logging (e.g., `browser_manager.py:508, 524, 532`, `network_recorder.py:512, 745, 799, 818, 978`, `replay/network.py:128, 136, 141, 165, 170, 176, 211`).
- Files: `browser_manager.py`, `storage.py`, `replay/network.py`, `network_recorder.py`, `replay/session.py`, `gui.py`
- Impact: Real bugs (permission failures, schema errors, detached frames, broken selectors) disappear silently during recording and replay.
- Fix approach: Narrow `except` clauses to expected Playwright/OS exceptions and log unexpected errors at `WARNING`/`ERROR` with context.

## Known Bugs

**`BrowserManager` `print`/Exit & `record_cli.py` Teardown Bugs:**
- Symptoms:
  1. `record_cli.py:72-73` passes the **same** `gui_msg_queue` to both `NetworkRecorder` and `BrowserManager`. During startup wait, `GUIEvent` items are read and discarded; after `READY`, the queue is never drained and grows unboundedly during `time.sleep(args.duration)`.
  2. `record_cli.py:119-121` calls `recorder.stop_recording()` (which calls `storage.finalize()`), then `bm.stop()`, then calls `storage.finalize()` a **second time**, appending a duplicate `SESSION SUMMARY` section to `network_log.txt`.
  3. If `page.goto(self.start_url)` throws during `bm.run()` (`browser_manager.py:469`), `bm.run()` emits `ERROR` and terminates, while `record_cli.py:114` stays asleep for `args.duration` and exits with code `0`.
- Files: `record_cli.py:70-126`, `browser_manager.py:466-475`
- Trigger: Run `python record_cli.py --url https://nonexistent.invalid --duration 5` or any normal CLI recording.
- Workaround: Inspect `manifest.jsonl` and `application.log` manually to detect failed runs and ignore the duplicate summary block.
- Fix approach: Give `NetworkRecorder` a separate (or `None`/null) queue in CLI mode, poll `bm.is_alive()` and `gui_msg_queue` during the recording window to exit non-zero on `ERROR`, and call `storage.finalize()` exactly once after `bm.join()`.

**`final_cookies` Race Condition in `session.json`:**
- Symptoms: In GUI mode, `stop_recording()` (`gui.py:211`) calls `recorder.stop_recording()` → `storage.finalize()`, which writes `session.json` before `BrowserManager.run()`'s `finally:` block (`browser_manager.py:514-529`) collects `context.cookies()` into `storage.final_cookies`. Thus `session.json` is written with `"context_cookies": []` whenever recording stops before the browser exits.
- Files: `gui.py:209-214`, `browser_manager.py:514-529`, `storage.py:366-380`
- Trigger: Click "Stop Recording" in the GUI before closing the browser (especially in `main_chrome` mode).
- Workaround: Re-run `storage.finalize()` only after `bm.join()`.

**`stop_recording()` Destroys Live `FrameRegistry`:**
- Symptoms: `NetworkRecorder.stop_recording()` (`network_recorder.py:359`) replaces `self.frame_registry = FrameRegistry()`, wiping frame-ID mappings for any pages that remain open. Starting a second recording session in the same GUI browser causes subsequent frames to emit `frame_id = "unknown"`.
- Files: `network_recorder.py:359`
- Trigger: Launch browser in GUI → Start Recording → Stop Recording → Start Recording again on the same open tab.
- Workaround: Launch a new browser session per recording.

**Incomplete Recording-State Gating:**
- Symptoms: `handle_request` (`network_recorder.py:498`), `attach_cdp_request` (`network_recorder.py:381`), and `attach_cdp_websocket` (`network_recorder.py:1022`) check `if not self.recording: return`, but `handle_response`, `handle_request_finished`, `handle_request_failed`, `attach_cdp_response`, and `attach_cdp_loading_finished` do not. Late callbacks after `stop_recording()` can write transactions into a finalized manifest or mutate state during flush.
- Files: `network_recorder.py:430-484, 551-971`
- Trigger: Stop recording while slow requests are still completing or when browsing continues with the browser open.
- Workaround: Close the browser immediately after stopping recording.

**Legacy `id()` Fallback & Synthetic `frame_id` Still Present:**
- Symptoms:
  - `network_recorder.py:124, 501, 567, 669, 839` still fall back to `str(id(obj))` when Playwright's private `_impl_obj._guid` is absent.
  - `handle_request_failed` (`network_recorder.py:940-954`) still assigns synthetic `frame_id` values (`"main"`, `req_frame.name`, or `f"frame-{id(req_frame)}"`) to failed `NavigationRecord`s instead of querying `self.frame_registry.get_cdp_frame_id(req_frame)`.
- Files: `network_recorder.py:121-125, 500-501, 566-567, 668-669, 838-839, 940-954`
- Trigger: Any Playwright version update that alters `_impl_obj._guid`, or any failed navigation request.
- Workaround: None; correlation and navigation-to-frame links break for those records.

**Same-Second Session Directory Overwrite:**
- Symptoms: `StorageManager.__init__` (`storage.py:14-15`) names directories with 1-second timestamp precision (`%Y-%m-%d_%H-%M-%S`) and calls `os.makedirs(..., exist_ok=True)`. Two sessions started within the same second silently truncate and overwrite each other's files via `init_files()` (`storage.py:61-84`).
- Files: `storage.py:14-15, 61-84`
- Trigger: Rapid consecutive CLI runs or parallel tests sharing `output_dir`.
- Workaround: Add millisecond/UUID suffixes or fail on collision.

**`duration.seconds` Wraps at 24 Hours:**
- Symptoms: `_write_session_summary` (`storage.py:446`) computes `divmod(duration.seconds, 3600)` instead of `duration.total_seconds()`, dropping full days on recordings longer than 24 hours.
- Files: `storage.py:446`
- Trigger: Any recording lasting ≥ 24 hours.

**Blank-Line `None` Crash in `RecordingLoader`:**
- Symptoms: `_parse_line` (`replay/loader.py:96-99`) returns `None` for blank lines. `iter_transactions`, `iter_interactions`, and `iter_mutations` filter `if record is None: continue`, but `iter_navigations`, `iter_dom_snapshots`, `iter_downloads`, and `iter_websocket_events` (`replay/loader.py:203-235`) do not, yielding `None` to callers.
- Files: `replay/loader.py:96-100, 203-235`
- Trigger: Any blank line inside `navigation.jsonl`, `dom.jsonl`, `downloads.jsonl`, or `websocket.jsonl`.

**`new_session()` Thread Overlap Race in GUI:**
- Symptoms: `AppGUI.new_session()` (`gui.py:217-225`) joins the old `BrowserManager` for only `3s` while `recorder.stop_recording()` itself can block up to `5s` (`network_recorder.py:288`). If the old browser has not exited, `_reset_ui_for_new_session` launches a new `BrowserManager` sharing the same `user_data_dir` or Chrome CDP port.
- Files: `gui.py:217-232`, `network_recorder.py:288`
- Trigger: Click "New Session" while network requests are in flight.

**Timing Fingerprint Collision Fallback Uses FIFO:**
- Symptoms: When multiple CDP requests share an identical timing fingerprint (common on localhost or cached/coalesced HTTP/2 responses), `handle_response` (`network_recorder.py:575-577`), `handle_request_finished` (`network_recorder.py:685-687`), and `handle_request_failed` (`network_recorder.py:855-857`) execute `self.cdp_timing_fps[fp].pop(0)`, reverting to FIFO matching inside the colliding bucket.
- Files: `network_recorder.py:575-577, 685-687, 855-857`
- Trigger: Concurrent identical requests with identical microsecond timing milestones (e.g., cached assets, mock servers).

**`Binary` POST Body Matching Stubbed in Replay:**
- Symptoms: `_recorded_body_sha256` (`replay/matcher.py:287-297`) returns `None` whenever a request used `post_data_file` instead of inline `post_data`. Its comment states it will read the file when needed, but no read occurs.
- Files: `replay/matcher.py:287-297`
- Trigger: Replaying two concurrent POST requests to the same URL with distinct binary payloads.

**Shadow DOM & Custom Serializer Bugs:**
- Symptoms: `window.__recorder_serializeDOM` (`browser_manager.py:338-362`) is never called by `capture_frame_dom`, does not escape `<`, `>`, or `&` in text nodes or attributes, and emits closing tags for void elements (e.g., `<br></br>`). Because `capture_frame_dom` uses `clone.outerHTML`, open/closed Shadow DOM content is omitted from saved HTML snapshots.
- Files: `browser_manager.py:338-362, 725-777`
- Trigger: Recording pages built with Web Components / Shadow DOM.

**SPA Navigation Replay Performs Full Reloads:**
- Symptoms: `ReplaySession._replay_navigations` (`replay/session.py:191-225`) invokes `page.goto(to_url)` for every record in `navigation.jsonl`, including `history_push_state` / `navigatedWithinDocument` entries, and ignores all secondary pages (`pid != primary_page_id`).
- Files: `replay/session.py:182-225`
- Trigger: Replaying any multi-tab session or SPA using `history.pushState` / hash routing.

**`run_all.bat` Masks Reliability Test Failures:**
- Symptoms: `run_all.bat:16` prints `ALL TESTS PASSED!` *before* running the four `test_reliability_*.py` scripts (`run_all.bat:17-20`), and never checks `%errorlevel%` after them. It also omits 9 other tracked test scripts (including `test_replay_foundation.py` and `test_recorder_unit.py`).
- Files: `run_all.bat:16-20`
- Trigger: Any failure in `test_reliability_*.py` goes unnoticed with a green banner.

## Security Considerations

**Unredacted Sensitive Input & Auth Data Captured in Plaintext:**
- Risk: `config.record_text_input_values` defaults to `False` (`config.py:124`), yet `browser_manager.py:991-992` explicitly bypasses it (`# Always record value — no filtering`). Passwords (`<input type="password">`), CVVs, tokens, API keys, and PII typed into forms are written in **plaintext** to `interaction.jsonl` and `interaction_log.txt`. Full `Authorization` headers, `Cookie`/`Set-Cookie` headers, POST bodies, and `context_cookies` are persisted unencrypted in `manifest.jsonl`, `network_log.txt`, `session.json`, and `request_bodies/`.
- Files: `config.py:124`, `browser_manager.py:394-403, 991-992`, `storage.py:225-226, 290-303, 372`
- Current mitigation: Only a red GUI warning label in `main.py:30` (`WARNING: Network captures may contain passwords, cookies, tokens...`). `captures/` and `user_data/` are gitignored, though ~1.07 GB of real captures/profile data currently sit unencrypted on disk (`captures/`: 955.64 MB / 98 session dirs, `user_data/`: 119.2 MB).
- Recommendations: Honor `config.record_text_input_values` and redact `type="password"` / sensitive attributes by default; add optional header/cookie redaction (`authorization`, `cookie`, `set-cookie`, `x-api-key`); document retention/cleanup commands for `captures/` and `user_data/`.

**Main Chrome CDP Attachment Exposure (Uncommitted Feature):**
- Risk: The uncommitted `main_chrome` mode (`browser_manager.py:124-166`, `gui.py:76`, `record_cli.py:42`) instructs users to enable `chrome://inspect/#remote-debugging` on their primary daily Google Chrome profile and attaches via `p.chromium.connect_over_cdp(...)`. While enabled, *any* local process can control the user's real browser, bypass App-Bound Encryption (`v20`), and exfiltrate all authenticated sessions/cookies. In addition, when `BROWSER_RECORDER_CHROME_USER_DATA_DIR` is set, `_read_devtools_active_port` (`browser_manager.py:20-38`) trusts arbitrary port/path strings from `DevToolsActivePort` without validating the port range or websocket path.
- Files: `browser_manager.py:20-38, 124-166, 514-525`, `README.md:40-42`, `gui.py:76`, `record_cli.py:42`
- Current mitigation: `browser_manager.py:515-521` filters exported `final_cookies` to `recorder.recorded_hosts`, and `config.py:21` keeps `isolated` as the CLI default (though `gui.py:76` defaults the GUI dropdown to **Main Chrome**).
- Recommendations: Default GUI mode back to `isolated` or require explicit per-session confirmation; remind users to disable `chrome://inspect/#remote-debugging` after capture; validate `1 <= port <= 65535` and `ws_path.startswith("/devtools/")`.

**Path Traversal in `RecordingLoader.resolve_path()`:**
- Risk: `RecordingLoader.resolve_path()` (`replay/loader.py:242-244`) returns `os.path.join(self.capture_dir, relative_path)` with no containment check. A crafted recording containing `file_path: "../../..."` or an absolute path causes `load_body()` (`replay/loader.py:252-298`) to read arbitrary files from the host filesystem and return them as HTTP responses to the replay browser.
- Files: `replay/loader.py:242-298`
- Current mitigation: None.
- Recommendations: Normalize with `os.path.realpath` and assert `os.path.commonpath([capture_dir_real, target_real]) == capture_dir_real`; reject absolute paths and `..` segments.

**WebSockets Escape Strict Mock Mode in Replay:**
- Risk: `NetworkInterceptor` (`replay/network.py:31, 159`) uses Playwright's `context.route("**/*", ...)`, which does **not** intercept WebSocket connections. Replaying an untrusted or authenticated recording in Strict Mock Mode still allows outbound `ws://`/`wss://` traffic to live production servers.
- Files: `replay/network.py:31`, `replay/session.py:163-166`
- Current mitigation: Documented in `replay/network.py:31` docstring only; no runtime block exists.
- Recommendations: Block or mock WebSockets via CDP `Fetch`/`Network` interception or explicit CSP/init-script guard during Strict Mock Mode.

**TLS Verification Disabled in Replay:**
- Risk: `ReplaySession._launch_browser()` (`replay/session.py:148`) launches the context with `ignore_https_errors=True` (unlike `browser_manager.py:209, 217` which uses `False`). Combined with `--non-strict` or WebSocket escape, invalid certificates are accepted silently.
- Files: `replay/session.py:148`, `replay_cli.py:52`
- Current mitigation: None when strict mode is weakened.
- Recommendations: Restrict `ignore_https_errors=True` to pure offline strict mode only, or mock TLS origins cleanly.

**`save_request_body` Filename Unsanitized & In-Process Extension Bundling:**
- Risk: `storage.py:106` builds `f"{req_id}_request.bin"` directly from `req_id` without sanitizing path separators. `extensions/cookie-editor/` (`manifest.json`) is bundled with `cookies`, `tabs`, `storage`, `sidePanel` permissions and loaded automatically in isolated mode. No `.env` file is present in the repo root, and no hardcoded API keys were detected in core `browser_recorder` Python source files.
- Files: `storage.py:104-113`, `extensions/cookie-editor/manifest.json`
- Current mitigation: `pw_id` currently comes from Playwright GUIDs or `id()`.
- Recommendations: Sanitize `req_id` to `[A-Za-z0-9._-]`; make loading `extensions/cookie-editor` opt-in rather than default.

## Performance Bottlenecks

**Per-Event File Open/Close Churn:**
- Problem: Every transaction, navigation, interaction, mutation batch, and WebSocket frame opens, writes, flushes, and closes 1–2 separate files (`storage.py:157, 168, 171, 200, 208, 216, 219, 274, 282, 396, 412, 430`).
- Files: `storage.py`
- Cause: Stateless `with open(..., "a")` inside every persistence method.
- Improvement path: Keep long-lived buffered file handles per stream (or a dedicated writer thread with bounded queue + periodic `flush()`/`fsync()`), closed cleanly in `finalize()`.

**Unbounded In-Memory Collections:**
- Problem: Several runtime structures grow without eviction during long sessions:
  - `NetworkRecorder.loader_to_seq` (`network_recorder.py:193, 418`) is never cleared on page close or `stop_recording()`.
  - `WebSocketState.frames` (`network_recorder.py:1132`) retains every frame in memory even after streaming it to `websocket.jsonl` and `websocket/`.
  - `BrowserManager.recent_navs` (`browser_manager.py:100, 697`) and `BrowserManager.frame_urls` (`browser_manager.py:99, 661`) are never pruned on frame detach or page close.
  - `StorageManager.stats` is fine, but `gui.py:322` runs `min(self.tree_item_map.keys())` on every insert beyond 2,000 rows (`O(N)` per insert instead of `collections.deque` `O(1)`).
  - `gui_queue` and `command_queue` are unbounded `queue.Queue()` instances.
- Files: `network_recorder.py:193, 1132`, `browser_manager.py:99-100, 661, 697`, `gui.py:321-325`
- Cause: Missing eviction/cleanup hooks in `handle_page_close`, `remove_frame`, and `attach_cdp_websocket_frame`.
- Improvement path: Drop `ws_state.frames` retention (keep only a count), prune `frame_urls` on detach/close, clear `loader_to_seq` on close/stop, delete unused `recent_navs`, and use a `deque` in `gui.py`.

**Double Full Pass Over `manifest.jsonl` on Replay Load:**
- Problem: `ReplaySession._load_recording()` (`replay/session.py:126-131`) iterates `self.loader.iter_transactions()` twice and accumulates every `sequence` integer in a Python list, negating `RecordingLoader`'s O(1) streaming design on large captures.
- Files: `replay/session.py:126-131`
- Cause: Separate loops for `coordinator.load_sequences()` and `matcher.load_transactions()`.
- Improvement path: Read `manifest.jsonl` in a single pass.

**Synchronous Body Reads on Playwright Callback Thread:**
- Problem: `response.body()` (`network_recorder.py:631`) and `self.storage.save_resource()` run synchronously in the Playwright event callback thread (outside `self.lock`), blocking processing of other network events during large downloads (up to `config.max_resource_size` = 100 MB).
- Files: `network_recorder.py:628-649`
- Cause: Sync Playwright API enforces single-thread greenlet ownership; disk writes and SHA-256 hashing are executed inline alongside `response.body()`.
- Improvement path: Offload SHA-256 hashing and file writing to a background I/O worker thread after retrieving `body` bytes.

## Fragile Areas

**Private Playwright Internals (`_impl_obj._guid`):**
- Files: `network_recorder.py:121-125, 500-501, 566-567, 668-669, 838-839`
- Why fragile: `_impl_obj` and `_guid` are undocumented private attributes in Playwright Python. Any minor Playwright upgrade can silently trigger the `id()` fallback, reintroducing memory-address reuse collisions across transactions and frames.
- Safe modification: Pin Playwright carefully and write regression tests verifying `_guid` exists on `Request` and `Frame` objects on upgrade.
- Test coverage: `test_reliability_tx_id.py` checks uniqueness within a run, not absence of `id()` fallback.

**Cross-Origin (OOPIF) Frame Identity & Non-Deterministic `data-r-id`:**
- Files: `browser_manager.py:226-247, 902-960`, `models.py:141-155`
- Why fragile: `getNodeId()` uses an in-page monotonic `nextId++` counter stored in a `WeakMap` (never written to `data-r-id` attribute!), while `_build_frame_target_chain` (`browser_manager.py:943`) falls back to `get_attribute('data-r-id')` and emits `"UNKNOWN"` whenever resolution fails. Cross-origin iframe timing differences during async rendering will shift `nextId++` between recording and replay.
- Safe modification: Keep `target_selector` + `target_tag` + `target_text` intact as fallback; test changes with `test_frame_chain.py` and `test_cross_origin.py`.
- Test coverage: Covered for basic chains (`test_frame_chain.py`, `test_cross_origin.py`); no stress test for dynamically reordered OOPIFs.

**DOM Mutation Flushing & `record_mutation` Binding Races:**
- Files: `browser_manager.py:260-315, 428-433`
- Why fragile: Mutations are buffered in JS (`pendingMutations`) and only flushed when length exceeds 50 or when an interaction fires (`flushMutations()`). Mutations occurring right before navigation/unload or during passive rendering with <50 changes are silently lost.
- Safe modification: Add `pagehide` / `visibilitychange` flush hooks before changing mutation schemas.
- Test coverage: Basic `characterData` tests exist (`test_chardata_child_index.py`, `test_chardata_verify.py`); unload-loss is untested.

**CDP Event Timing & Non-Atomic Shutdown:**
- Files: `browser_manager.py:454-534, 624-650`, `network_recorder.py:278-374`
- Why fragile: `BrowserManager` inherits from `threading.Thread` (cannot be restarted once stopped) and uses `page.wait_for_timeout(100)` polling to drive `_drain_commands()` on the Playwright thread. Events fired while `command_queue` drains during shutdown race with `finally:` teardown and `page.is_closed()`.
- Safe modification: Never call Playwright APIs from any thread other than `BrowserManager.run()`.
- Test coverage: Covered partially by `test_reliability_page_close.py`; no test covers GUI multi-session start/stop/restart.

## Scaling Limits

**Local Disk Capture Footprint:**
- Current capacity: 98 recorded sessions consume **955.64 MB** in `captures/` (~9.75 MB average per session), plus **119.2 MB** in `user_data/`.
- Limit: No retention policy, compression, deduplication (identical JS/CSS/images duplicated across sessions), or disk-quota guard (`config.max_resource_size` is 100 MB *per resource*, `config.max_dom_snapshot_size` is 50 MB *per snapshot*).
- Scaling path: Add content-addressed deduplication across sessions, gzip compression for JSONL/HTML artifacts, and a configurable max-session-size / retention policy.

**`RequestMatcher` Holds Full Manifest in RAM:**
- Current capacity: Loads every transaction dict from `manifest.jsonl` into `self._pool` (`replay/matcher.py:92-127`).
- Limit: Multi-hundred-MB manifests (with large inline `request_headers` / `post_data` / `response_headers`) will spike replay process memory despite `RecordingLoader` streaming.
- Scaling path: Index `manifest.jsonl` into SQLite or byte-offset index for very large captures.

**Playwright Single-Process Sync Greenlet:**
- Current capacity: One Chromium context, one command-drain loop polling every 100 ms (`browser_manager.py:487-492`).
- Limit: High-throughput sessions (thousands of frames/mutations per second) or dozens of open tabs serialize through a single Python thread and 100 ms command drain cadence.
- Scaling path: Migrate to Playwright async API (`asyncio`) or reduce poll latency via event-driven waking.

## Dependencies at Risk

**Unpinned `playwright` Dependency:**
- Risk: `requirements.txt` contains only `playwright>=1.40.0` with no upper bound or lockfile. Because `network_recorder.py` reads private `_impl_obj._guid` attributes and `browser_manager.py` relies on `connect_over_cdp(..., no_defaults=True)` (a newer Playwright API flag not present in 1.40.0!), fresh installs on old versions fail at runtime and future major versions can break private-attribute access.
- Impact: Broken installs or silent regression to `id()` correlation.
- Migration plan: Pin tested Playwright range (verify minimum version supporting `no_defaults=True` on `connect_over_cdp`), add a lockfile (`requirements.lock` / `uv.lock`), and check in `.github/` CI.

**Commented-Out Optional `playwright-stealth`:**
- Risk: `requirements.txt` comments out `# playwright-stealth>=1.0.6`, while `config.enable_stealth_mode` defaults to `True` (`config.py:125`) and `browser_manager.py:12-15` silently falls back to `Stealth = None`.
- Impact: Users believe stealth mode is active when only Chromium launch flags are applied.
- Migration plan: Explicitly log when `enable_stealth_mode=True` but `playwright_stealth` is absent, or declare it as an optional extra.

**Mixed Python Runtime Bytecode:**
- Risk: `replay/__pycache__/` contains both `*.cpython-312.pyc` and `*.cpython-314.pyc`, indicating mixed execution across Python 3.12 and 3.14 (and `pyproject.toml` belongs to the unrelated `gcode` package).
- Impact: Environment drift and inconsistent behavior (e.g., Tkinter / Playwright wheels on Python 3.14).
- Migration plan: Standardize on one pinned Python version in repo metadata and remove the stray `gcode` files.

**No CI/CD Pipeline:**
- Risk: No `.github/` directory or automated CI workflow exists; verification relies solely on manual execution of the broken `run_all.bat`.
- Impact: Regressions commit directly without automated test or lint gates.

## Missing Critical Features

**Phase 2+ Replay Engine (DOM, Interactions, Multi-Page, WebSockets):**
- Problem: `replay/` only implements Phase 1 network interception (`ReplaySession` replays only `recorded_page_ids[0]` via `page.goto` and ignores `interaction.jsonl`, `mutations.jsonl`, `dom.jsonl`, `downloads.jsonl`, and `websocket.jsonl`).
- Blocks: Full deterministic end-to-end session replay.

**Download Content Persistence:**
- Problem: `BrowserManager._handle_download` (`browser_manager.py:847-873`) explicitly skips calling `download.path()` due to sync Playwright blocking, saving `"UNSAVED_METADATA_ONLY"`.
- Blocks: Replaying or inspecting downloaded files.

**Cross-Origin / Closed Shadow DOM & Request-to-Interaction Causality:**
- Problem: Closed shadow roots cannot be inspected or serialized; no causal ID links a user click/submit to the network request it triggered.
- Blocks: Deterministic forensic attribution and replay on Web Component / complex SPA apps.

**Privacy / Redaction Pipeline:**
- Problem: No configurable secret scrubbing for passwords, auth headers, cookies, or PII before writing to disk; no HAR/WARC export for interoperability.
- Blocks: Safe sharing of recordings for debugging or bug reports.

**Session Restart / Reuse & Graceful `BrowserManager` Reset:**
- Problem: `BrowserManager` subclasses `threading.Thread`, preventing restart on the same instance, and `stop_recording()` wipes `frame_registry`.
- Blocks: Reliable multi-recording workflows inside the GUI.

## Test Coverage Gaps

**Unchecked & Excluded Core Tests:**
- What's not tested (in `run_all.bat`): `test_recorder_unit.py`, `test_replay_foundation.py`, `test_frame_chain.py`, `test_dom_interaction.py`, `test_cross_origin.py`, `test_failed_requests5.py`, `test_registry_stress.py`, `test_chardata_child_index.py`, `test_chardata_verify.py`, and the untracked `test_main_chrome_cdp.py`.
- Files: `run_all.bat`
- Risk: Replay engine, unit tests, and frame-chain tests can break without failing the advertised suite runner.
- Priority: High

**No GUI, `record_cli.py`, or `replay_cli.py` End-to-End Tests:**
- What's not tested: `gui.py` (state transitions, `WAITING_FOR_CHROME_DEBUG`, `new_session()` restart race, multi-recording lifecycle, cookie export timing) and `record_cli.py` (stdout cleanliness, error exit codes, double-`finalize()`).
- Files: `gui.py`, `record_cli.py`, `replay_cli.py`
- Risk: CLI/GUI regressions (like the ones documented under Known Bugs) go uncaught.
- Priority: High

**No Security / Path Traversal / Privacy Redaction Tests:**
- What's not tested: Malicious `file_path` traversal in `RecordingLoader.resolve_path()`, password/token redaction in `BrowserManager._handle_interaction`, and WebSocket blocking in Strict Mock Mode.
- Files: `replay/loader.py`, `replay/network.py`, `browser_manager.py`
- Risk: Silent data leaks or arbitrary local file reads on untrusted captures.
- Priority: High

**No Long-Duration Memory / File-Handle Stress Tests:**
- What's not tested: `WebSocketState.frames` growth, `loader_to_seq` growth, `frame_urls`/`recent_navs` growth, and `storage.py` file-handle churn over multi-hour sessions.
- Files: `network_recorder.py`, `browser_manager.py`, `storage.py`
- Risk: OOM or severe disk I/O degradation on long-lived SPA recordings.
- Priority: Medium

**No `replay/matcher.py` Binary Body Discrimination Test:**
- What's not tested: Matching concurrent POST requests with identical URL/method and different binary (`post_data_file`) payloads.
- Files: `replay/matcher.py`
- Risk: Wrong response served or false `RequestMismatch` on binary uploads.
- Priority: Medium

**No Tests for `resource_classifier.py`:**
- What's not tested: MIME edge cases, query strings, unknown extensions, and extension length boundary handling.
- Files: `resource_classifier.py`
- Risk: Misclassified resource extensions and skewed `session.json` stats.
- Priority: Low

## Repository Hygiene

**Concurrent Uncommitted Modifications Across 6 Core Files:**
- Issue: Active uncommitted edits span `README.md`, `browser_manager.py`, `config.py`, `gui.py`, `network_recorder.py`, and `record_cli.py` (`6 files changed, 514 insertions(+), 106 deletions(-)`), introducing the `main_chrome` CDP attachment mode and `recorded_hosts` cookie filtering.
- Files: `README.md`, `browser_manager.py`, `config.py`, `gui.py`, `network_recorder.py`, `record_cli.py`
- Impact: Any new feature branch or automated refactor risks merge conflicts or accidentally mixing/reverting WIP `main_chrome` changes.
- Fix approach: Review, test, and commit (or stash/branch) the `main_chrome` changes before starting unrelated work.

**Unrelated Project (`gemini_code` / `gcode`) Committed/Dropped Into Repo Root:**
- Issue: Untracked files belonging to an unrelated coding-agent project sit directly inside `browser_recorder`: `GCODE.md`, `gcode.cmd`, `gcode.py`, `gemini_code/`, `pyproject.toml` (declares `name = "gcode"`), `requirements-gcode.txt`, and `tests/` (unit tests for `gemini_code`, not `browser_recorder`).
- Files: `GCODE.md`, `gcode.cmd`, `gcode.py`, `gemini_code/`, `pyproject.toml`, `requirements-gcode.txt`, `tests/`
- Impact: `pip install -e .` installs the wrong package, `pytest` runs the wrong test suite, and repo navigation is severely confused.
- Fix approach: Move `gemini_code` / `gcode` to its own separate repository directory.

**43+ Gitignored Patch, Debug, Backup, and Scratch Scripts in Repo Root:**
- Issue: One-off fix/patch/debug scripts and stale logs clutter the root directory (hidden from `git status` only by `.gitignore`): `debug_dups.py`, `debug_lambda.py`, `debug_page_close.py`, `debug_post.py`, `evaluate_test_results.py`, `fix_corr.py`, `fix_dataclass.py`, `fix_dataclass2.py`, `fix_docstring.py`, `fix_id_again.py`, `fix_indent.py`, `fix_indent2.py`, `fix_loading_finished.py`, `fix_pw_id.py`, `fix_registry.py`, `fix_snapshots.py`, `fix_snapshots2.py`, `fix_syntax.py`, `fix_test_cross.py`, `fix_transaction.py`, `inspect_failed.py`, `make_audit.py`, `make_report.py`, `mock_failure.py`, `network_recorder_old.py` (87 KB stale copy), `patch.diff`, `patch_audit.py`, `patch_binary_post.py`, `patch_bm.py`, `patch_browser_manager.py`, `patch_correlation.py`, `patch_correlation2.py`, `patch_correlation_final.py`, `patch_failed.py`, `patch_failed_requests.py`, `patch_fix.py`, `patch_fixes.py`, `patch_network_recorder.py`, `patch_network_recorder_safe.py`, `patch_regex.py`, `patch_states.py`, `patch_stop.py`, `revert_id.py`, `stress_test_script.py`, `application.log` (46 KB), `stderr.log`.
- Impact: High noise during code search/grep, risk of editing `network_recorder_old.py` instead of `network_recorder.py`, and accidental re-execution of destructive patch scripts.
- Fix approach: Archive or delete these scratch artifacts outside the working tree.

**22 Untracked `test_*.py` Scripts Alongside 20 Tracked Root Tests:**
- Issue: No `tests/` directory belongs to `browser_recorder`; 20 tracked tests and 22 untracked diagnostic/adversarial scripts coexist in the root (`test_adversarial_correlation.py`, `test_adversarial_frames.py`, `test_completeness_audit.py`, `test_correlation_state_machine.py`, `test_dl.py`, `test_failed_requests.py`–`4.py`, `test_frame_id.py`, `test_frame_mapping*.py`, `test_iframe_leak.py`, `test_large_scale_stress.py`, `test_main_chrome_cdp.py`, `test_page_close_*.py`, `test_post_body_integrity.py`, `test_timing_failed.py`, `test_transaction_id_uniqueness.py`).
- Impact: Unclear which tests are authoritative regression gates versus throwaway diagnostics.
- Fix approach: Move authoritative tests into a dedicated `tests/` directory (after relocating `gemini_code`'s `tests/`), promote needed untracked tests (e.g., `test_main_chrome_cdp.py`, `test_correlation_state_machine.py`), and delete superseded scratch tests.

**24 Audit / Report Markdown Files Cluttering Root:**
- Issue: 15 tracked (`dom_interaction_hardening_audit.md`, `dom_interaction_precommit_audit.md`, `dom_snapshot_implementation_report.md`, `dom_snapshot_verification_report.md`, `http_correlation_implementation_report.md`, `navigation_history_implementation_report.md`, `production_hardening_audit.md`, `production_reliability_audit.md`, `recording_completeness_implementation_report.md`, `recording_format_gap_audit.md`, `recording_format_implementation_audit.md`, `replay_engine_architecture_audit.md`, `replay_foundation_adversarial_audit.md`, `replay_foundation_audit.md`, `user_interaction_implementation_report.md`) plus 9 untracked (`functional_completeness_audit.md`, `handoff.md`, `http_correlation_adversarial_verification_report.md`, `http_correlation_final_audit.md`, `http_correlation_finalization_audit.md`, `http_correlation_state_machine_implementation_report.md`, `production_readiness_audit.md`, `recording_completeness_audit.md`, `websocket_stress_verification_report.md`) point-in-time reports live in the repo root, several contradicting current code.
- Impact: Root directory clutter and stale, conflicting architectural claims.
- Fix approach: Move historical reports under `docs/audits/` (or `.planning/archive/`) and maintain current docs in `README.md` / `.planning/codebase/`.

**40 Generated Output Directories (~1.16 GB) in Repo Root:**
- Issue: `captures/` (955.64 MB across 98 sessions), `user_data/` (119.2 MB), and 38 generated test/debug output dirs (85.4 MB combined — including `test_tx_id_output_final/` 35.68 MB, `test_registry_stress_data/` 12.89 MB, `test_failed_requests_user_data/` 7.87 MB, `test_stress_output/` 4.05 MB, `test_fc_*`, `test_post_body_output*`, `test_captures_*`, `debug_*`, `mock_failure_out/`) persist in the working tree.
- Impact: Heavy disk consumption, slow recursive searches/IDE indexing, and lingering unencrypted browser cookies/profile data in `captures/` and `user_data/`.
- Fix approach: Update tests to write into `tempfile.TemporaryDirectory()` and clean up all generated `test_*` / `debug_*` / `mock_failure_out` directories.

---

*Concerns audit: 2026-12-22*
