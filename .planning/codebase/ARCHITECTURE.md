---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
<!-- refreshed: 2026-12-22 -->
# Architecture

**Analysis Date:** 2026-12-22

## System Overview

This repository hosts a dual-track Python workspace centered on **Browser Network Recorder & Replay** (core recorder + `replay/` engine + vendored `extensions/cookie-editor/`), alongside a self-contained **terminal coding agent sub-package** (`gemini_code/` / `gcode`).

```text
┌──────────────────────────────────────────────────────────────────────┐
│                           Entry Points                               │
├──────────────────┬──────────────────┬────────────────┬───────────────┤
│   Tkinter GUI    │   Record CLI     │   Replay CLI   │   gcode CLI   │
│`main.py`/`gui.py`│ `record_cli.py`  │ `replay_cli.py`│ `gcode.py` /  │
│                  │                  │                │`gemini_code/` │
└────────┬─────────┴────────┬─────────┴───────┬────────┴───────┬───────┘
         │  queues          │  queues         │ direct call    │ asyncio
         ▼                  ▼                 ▼                ▼
┌─────────────────────────────────────┐ ┌──────────────┐ ┌─────────────┐
│        Recording Subsystem          │ │Replay Engine │ │ gemini_code │
│ `browser_manager.py` (Thread + PW)  │ │  `replay/`   │ │  Sub-pkg    │
│ `network_recorder.py` (State Mach.) │ │  session.py  │ │  cli.py     │
│ `resource_classifier.py`            │ │  network.py  │ │  agent.py   │
│ `models.py`, `config.py`            │ │  matcher.py  │ │  llm.py     │
│                                     │ │  pages.py    │ │  tools.py   │
│ Optional ext: `extensions/cookie-`  │ │  loader.py   │ │  protocol.py│
│               `editor/` (MV3)       │ │coordinator.py│ │  auth.py    │
│                                     │ │  errors.py   │ │  session.py │
└──────────────────┬──────────────────┘ └──────▲───────┘ │  ui.py      │
                   │ writes                    │ streams │  prompts.py │
                   ▼                           │         └──────┬──────┘
┌──────────────────────────────────────────────┴────────┐       │
│            Capture Session Directory                  │       ▼
│ `storage.py` -> `captures/<YYYY-MM-DD_HH-MM-SS>/`     │ `~/.gemini_code/`
│  `manifest.jsonl`, `session.json`, `navigation.jsonl`,│ `cookies.json`,
│  `interaction.jsonl`, `mutations.jsonl`,              │ `config.json`,
│  `downloads.jsonl`, `websocket.jsonl`, `dom.jsonl`,   │ `sessions/`,
│  `resources/`, `request_bodies/`, `dom/`, `websocket/`│ `cache/`
└───────────────────────────────────────────────────────┘
```

## Component Responsibilities

| Component | Responsibility | File |
|-----------|----------------|------|
| Desktop GUI Entry | Initializes logging, verifies Playwright import, launches Tkinter root loop | `main.py` |
| Desktop UI Controller | Manages browser launch/stop, mode selector (`main_chrome` / `isolated`), Chrome debug banner, live stats, and 2,000-row capped Treeview via queue polling | `gui.py` |
| Headless Record CLI | Mutates global `config` singleton, runs `BrowserManager` + `NetworkRecorder` + `StorageManager` for `--duration`, prints capture directory to stdout | `record_cli.py` |
| Replay CLI | CLI wrapper around `ReplaySession`; exits `0` (PASS), `1` (fatal mismatches), or `2` (invalid dir) | `replay_cli.py` |
| Global Config | Defines `AppConfig` singleton `config`, env var overrides, cross-platform Chrome binary/profile discovery | `config.py` |
| Shared Data Models | Dataclasses for transactions, resources, WebSockets, DOM snapshots, navigations, interactions, mutations, downloads, and `GUIEvent` | `models.py` |
| Extension Classifier | Maps Content-Type, URL path, or Playwright resource type to file extensions | `resource_classifier.py` |
| Browser & Event Thread | Dedicated `threading.Thread` owning `sync_playwright()`, Chrome CDP attach or Chromium launch, init script injection, CDP/PW event wiring, command queue draining, DOM snapshots | `browser_manager.py` |
| Correlation State Machine | Thread-safe `RLock` recorder matching CDP and Playwright events via timing fingerprints, WebSocket capture, `FrameRegistry`, orphan flushing on close/stop | `network_recorder.py` |
| Session Persistence | Thread-safe `RLock` writer emitting JSONL manifests, human-readable `*_log.txt` files, atomic `session.json`, SHA-256-hashed binary resources, DOM HTML, WS payloads | `storage.py` |
| Replay Orchestrator | Coordinates loading, Chromium launch, catch-all route installation, navigation replay, mismatch collection, `ReplayResult` | `replay/session.py` |
| Streaming Recording Loader | Line-by-line JSONL reader (tolerant of truncated final line), lazy binary body loading with SHA-256 & size verification | `replay/loader.py` |
| Deterministic Request Matcher | Matches `(normalised_url, METHOD, page_id)` plus request body SHA-256 and safe-interchangeability checks; separates failure transactions | `replay/matcher.py` |
| Strict Mock Route Handler | Installs `**/*` interceptor; fulfills recorded responses (stripping hop-by-hop/encoding headers), aborts recorded failures, bypasses browser-internal schemes | `replay/network.py` |
| Replay Page Manager | Canonical `page_id` <-> live Playwright `Page` bidirectional mapping; discovers recorded page IDs | `replay/pages.py` |
| Sequence Coordinator | Tracks completed sequence numbers and guards against duplicate completion; scaffolds `wait_for()` for Phase 2+ | `replay/coordinator.py` |
| Replay Error Taxonomy | Typed `ReplayFatal` and `ReplayWarning` subclasses carrying structured diagnostic context | `replay/errors.py` |
| `gcode` Entry Points | Package launcher (`python -m gemini_code`), standalone script, Windows batch wrapper, console script in `pyproject.toml` | `gemini_code/__main__.py`, `gcode.py`, `gcode.cmd`, `pyproject.toml` |
| `gcode` CLI & REPL | Argparse dispatch (`auth`, `models`, `sessions`, one-shot `-p`, interactive REPL slash commands) | `gemini_code/cli.py` |
| `gcode` Agent Loop | Async tool-calling loop with permission prompts, read-only parallel tool execution, compaction, cwd switching | `gemini_code/agent.py` |
| `gcode` LLM Backend | Async wrapper over `gemini-webapi` (`GeminiClient`), streaming deltas, retries, cookie rotation persistence | `gemini_code/llm.py` |
| `gcode` Tool Protocol | Lenient parser/stripper for text-based `<tool_call>` XML, fenced JSON, and bare JSON calls | `gemini_code/protocol.py` |
| `gcode` ToolBox | Local tools (`read_file`, `write_file`, `edit_file`, `list_dir`, `glob_files`, `search_files`, `run_command`, `fetch_url`, `todo_write`), approval gates, destructive command blocklist | `gemini_code/tools.py` |
| `gcode` Auth / Session / UI / Prompts | Cookie import/interactive login/CDP grab, JSON session store, ANSI streaming UI with `StreamFilter`, system prompt builder with repo `AGENTS.md`/`GEMINI.md`/`CLAUDE.md` discovery | `gemini_code/auth.py`, `gemini_code/session.py`, `gemini_code/ui.py`, `gemini_code/prompts.py`, `gemini_code/config.py` |
| Vendored Browser Extension | Third-party Cookie-Editor v1.13.0 (MV3) optionally loaded in isolated Chromium mode | `extensions/cookie-editor/manifest.json` |

## Pattern Overview

**Overall:** Multi-threaded producer-consumer recorder with a deterministic single-threaded streaming replay engine, paired with a standalone async CLI agent sub-package.

**Key Characteristics:**
- **Zero-circular-dependency acyclic layering:** Core recorder (`config.py`, `models.py`, `resource_classifier.py` -> `storage.py` -> `network_recorder.py` -> `browser_manager.py` -> `gui.py`/`record_cli.py`/`main.py`), `replay/` (depends only on `replay.errors`), and `gemini_code/` (zero imports from the recorder or `replay/`) are completely decoupled at import time.
- **On-disk contract between recorder and replay:** The capture directory (`manifest.jsonl`, `session.json`, `navigation.jsonl`, etc.) is the sole interface between recording and replay.
- **Greenlet/thread isolation:** Playwright Sync API runs exclusively inside the `BrowserManager` thread (`browser_manager.py`). External callers communicate via `command_queue` (inbound) and `gui_msg_queue` / `gui_queue` (outbound).
- **Evidence-based HTTP correlation:** `NetworkRecorder` keeps CDP (`PendingCDPRecord`) and Playwright (`PendingPWRecord`) events strictly isolated until matching timing fingerprints prove correspondence — avoiding speculative FIFO pairing.
- **Strict Mock Mode by default:** `ReplaySession` registers the `**/*` Playwright route handler on the browser context before creating any page, blocking unmatched requests instead of leaking to the live network.
- **Text-protocol agent harness:** `gemini_code` adapts `gemini-webapi` (which lacks native function calling) into a Claude Code–style agent using `<tool_call>` XML framing and lenient JSON parsing.

## Layers

### 1. Configuration & Schema Layer (Core Recorder)
- Purpose: Provide process-wide defaults, environment overrides, Chrome discovery, and typed serialization schemas.
- Location: `config.py`, `models.py`, `resource_classifier.py`
- Contains: `AppConfig` dataclass + module-level `config` singleton, `chrome_user_data_dir()`, `find_chrome_executable()`, record dataclasses (`TransactionState`, `ResourceRecord`, `WebSocketState`, `WebSocketFrame`, `DOMSnapshotRecord`, `NavigationRecord`, `InteractionRecord`, `MutationRecord`, `DownloadRecord`, `GUIEvent`), `determine_extension()`.
- Depends on: Python stdlib only.
- Used by: `storage.py`, `network_recorder.py`, `browser_manager.py`, `gui.py`, `record_cli.py`.

### 2. Storage Layer (Core Recorder)
- Purpose: Thread-safe creation and incremental append persistence of session capture directories.
- Location: `storage.py`
- Contains: `StorageManager` guarded by `threading.RLock`. Writes immediately on finalization (no sequential buffering).
- Depends on: `models.py`, `config.py`.
- Used by: `network_recorder.py`, `browser_manager.py`, `gui.py`, `record_cli.py`.

### 3. Capture & Correlation Layer (Core Recorder)
- Purpose: Drive Playwright Chromium/Chrome, inject DOM/interaction observer JS, correlate dual-source (CDP + Playwright) events, track WebSockets and frame identity.
- Location: `network_recorder.py`, `browser_manager.py`
- Contains: `PendingCDPRecord`, `PendingPWRecord`, `compute_cdp_timing_fingerprint()`, `compute_pw_timing_fingerprint()`, `FrameRegistry`, `NetworkRecorder`, `BrowserManager`.
- Depends on: `storage.py`, `models.py`, `resource_classifier.py`, `config.py`, optional `playwright_stealth`, `playwright.sync_api`.
- Used by: `gui.py`, `record_cli.py`, root test scripts.

### 4. Presentation / Entry Layer (Core Recorder)
- Purpose: Present interactive controls (GUI) or scriptable CLI flags for recording.
- Location: `main.py`, `gui.py`, `record_cli.py`
- Contains: `AppGUI` (Tkinter polling `gui_msg_queue` and `gui_queue` every 50 ms), `record_cli.main()`.
- Depends on: `browser_manager.py`, `network_recorder.py`, `storage.py`, `config.py`, `models.py`.
- Used by: End users, CI / AI agent scripts.

### 5. Replay Package (`replay/`)
- Purpose: Deterministically replay captured sessions offline in Strict Mock Mode.
- Location: `replay/` (`errors.py`, `loader.py`, `matcher.py`, `pages.py`, `coordinator.py`, `network.py`, `session.py`, `__init__.py`) + `replay_cli.py`
- Contains: Error hierarchy, streaming JSONL loader with SHA-256 verification, deterministic request matcher, page lifecycle mapper, sequence tracker, Playwright route interceptor, session runner.
- Depends on: Python stdlib, `playwright.sync_api` (lazily imported in `ReplaySession._launch_browser()`). Zero imports from core recorder modules.
- Used by: `replay_cli.py`, `test_replay_foundation.py`.

### 6. `gemini_code/` Sub-Package (`gcode`)
- Purpose: Independent terminal coding agent backed by Gemini's web interface (`gemini.google.com`) via `gemini-webapi`.
- Location: `gemini_code/` + `gcode.py`, `gcode.cmd`, `pyproject.toml`
- Sub-layers:
  - Config & Persistence: `gemini_code/config.py`, `gemini_code/session.py`, `gemini_code/auth.py`
  - Model & Protocol: `gemini_code/llm.py`, `gemini_code/protocol.py`, `gemini_code/prompts.py`
  - Execution & Tools: `gemini_code/tools.py`, `gemini_code/agent.py`
  - Presentation: `gemini_code/ui.py`, `gemini_code/cli.py`, `gemini_code/__main__.py`
- Depends on: `gemini-webapi`, `playwright` (only inside `gemini_code/auth.py` for cookie capture). Zero imports from `browser_manager.py`, `network_recorder.py`, `storage.py`, or `replay/`.
- Used by: `gcode` CLI users and `tests/`.

### 7. Vendored Browser Extension
- Purpose: Optional Cookie-Editor v1.13.0 MV3 extension loaded into isolated persistent Chromium profiles when `config.extension_path` is set.
- Location: `extensions/cookie-editor/`
- Depends on: Chrome Extension Manifest V3 APIs (`cookies`, `tabs`, `storage`, `sidePanel`).
- Used by: `config.py:_default_extension_path()` -> `browser_manager.py` launch args (`--load-extension`).

## Data Flow

### Primary Request Path (Recording)

1. User clicks **Launch Browser** (`gui.py:launch_browser`) or invokes `record_cli.py:main`.
2. Entry point constructs `StorageManager`, `NetworkRecorder`, and `BrowserManager` (thread), then calls `browser_manager.start()` and `recorder.start_recording()` (`record_cli.py:66-70`, `gui.py:187-196`).
3. `BrowserManager.run()` starts `sync_playwright()`, connects to Main Chrome via CDP (`_connect_to_main_chrome`) or launches isolated Chromium (`browser_manager.py:169-203`), optionally applies `playwright_stealth`, exposes `record_interaction` / `record_mutation` bindings, injects the WeakMap DOM/mutation/interaction init script (`browser_manager.py:210-415`), and emits `{"type": "STATE", "state": "READY"}`.
4. When a page is created (`on_page`), Playwright event listeners attach immediately, and CDP attachment (`Network.enable`, `Page.enable`) is queued on `command_queue` so it executes outside the `on("page")` callback (`browser_manager.py:661-686`).
5. For each HTTP request:
   - CDP `Network.requestWillBeSent` -> `NetworkRecorder.attach_cdp_request()` creates `PendingCDPRecord` in `pending_cdp` and emits GUI `STARTED` event (`network_recorder.py:368-420`).
   - Playwright `request` -> `NetworkRecorder.handle_request()` reads `post_data` / `post_data_buffer` outside lock (saving binary bodies to `request_bodies/`), stores `PendingPWRecord` in `pending_pw` (`network_recorder.py:481-534`).
   - CDP `Network.responseReceived` -> `attach_cdp_response()` computes `compute_cdp_timing_fingerprint()` and indexes `requestId` in `cdp_timing_fps` (`network_recorder.py:456-475`).
   - Playwright `response` -> `handle_response()` computes `compute_pw_timing_fingerprint()`. On match, pops both pending records, maps frame GUID -> CDP frame ID in `FrameRegistry`, merges into `TransactionState` (`CDP_CORRELATED`), reads `response.body()` outside lock, saves to `resources/` via `storage.save_resource()`, and emits GUI `UPDATED` (`network_recorder.py:536-652`).
   - Playwright `requestfinished` -> `handle_request_finished()` resolves via Path 1 (`pw_to_active`), Path 2 (late timing fingerprint), or Path 3 (`PLAYWRIGHT_ONLY` fallback), then calls `_finalize_txn()` (`network_recorder.py:654-819`).
   - Playwright `requestfailed` / CDP `Network.loadingFailed` -> records failure state (`FAILED_CORRELATED`, `PLAYWRIGHT_ONLY_FAILED`, or `CDP_ONLY_FAILED`) and finalizes (`network_recorder.py:423-454`, `821-965`).
6. `_finalize_txn()` guards idempotency via `txn.finalized`, records hostname in `recorded_hosts`, calls `StorageManager.finalize_transaction()` (updates `stats`, appends immediately to `network_log.txt` and `manifest.jsonl`), and pushes GUI `COMPLETED` (`network_recorder.py:981-998`, `storage.py:249-255`).
7. On `stop_recording()`, `NetworkRecorder` waits up to 5 s for in-flight requests, flushes remaining active/CDP-only/PW-only orphans and open WebSockets, resets `FrameRegistry`, and calls `storage.finalize()` to atomically update `session.json` and append the session summary to `network_log.txt` (`network_recorder.py:268-362`, `storage.py:438-441`).

### Secondary Flow: Main Chrome CDP Attachment (`main_chrome` mode)

1. `BrowserManager._connect_to_main_chrome()` checks `DevToolsActivePort` in the platform Chrome user data directory (`config.py:chrome_user_data_dir`) via TCP probe (`browser_manager.py:124-160`).
2. If not reachable, launches Chrome (unless custom user data dir override is set), emits `WAITING_FOR_CHROME_DEBUG` so the GUI shows the `chrome://inspect/#remote-debugging` banner (`gui.py:86-103`, `232-240`), and polls every 0.5 s up to `BROWSER_RECORDER_DEBUG_WAIT_SECONDS` (default 120 s).
3. Emits `CONNECTING_CHROME` and calls `p.chromium.connect_over_cdp(endpoint, no_defaults=True, timeout=60000)`.
4. Attaches to existing pages and opens one new page (`_opened_own_page`). On shutdown, scopes exported `final_cookies` to `recorded_hosts` instead of dumping all Chrome cookies, and only closes its own page if `start_url` was specified (`browser_manager.py:482-502`).

### Secondary Flow: Deterministic Replay Path (`replay/`)

1. `replay_cli.py:main()` validates `capture_dir`, builds `ReplaySession(capture_dir, headless=..., strict=...)`, and invokes `session.run()` (`replay_cli.py:72-80`).
2. `_load_recording()` validates `session.json`, streams `manifest.jsonl` once to populate `SequenceCoordinator` and a second pass to populate `RequestMatcher`, then scans `manifest.jsonl` and `navigation.jsonl` via `PageManager.discover_page_ids()` (`replay/session.py:106-131`).
3. `_launch_browser()` starts headless/headed Chromium with `ignore_https_errors=True` (`replay/session.py:133-140`).
4. `_install_network_interceptor()` binds `context.route("**/*", ...)` to `NetworkInterceptor.handle_route()` **before** creating any page (`replay/session.py:142-158`).
5. `_replay_navigations()` opens the primary page, registers it against `recorded_page_ids[0]`, and navigates sequentially through `navigation.jsonl` entries (secondary/popup page IDs emit `UnsupportedReplayFeature` warnings) (`replay/session.py:160-216`).
6. For each intercepted request, `NetworkInterceptor.handle_route()` bypasses internal schemes (`chrome://`, `chrome-extension://`, `devtools://`, `data:`, `about:`, `blob:`), resolves `page_id`, checks failure transactions first (`route.abort("failed")`), then matches normal transactions in `RequestMatcher`. Matched responses load bodies via `RecordingLoader.load_response_body()` (verifying SHA-256 and byte size), strip hop-by-hop/encoding/length headers, and call `route.fulfill(...)`. Unmatched requests invoke `on_mismatch(UnexpectedRequest)` and return synthetic `502` in strict mode or `route.continue_()` in non-strict mode (`replay/network.py:114-269`).
7. `_shutdown()` closes context, browser, and Playwright, returning a `ReplayResult` summary (`replay/session.py:230-296`).

### Secondary Flow: DOM, Navigation, Interaction, Mutation & WebSocket Capture

- **Navigations:** CDP `Page.frameNavigated` and `Page.navigatedWithinDocument` enqueue commands processed in `_drain_commands()` -> `_handle_navigation_event()`, saving `navigation.jsonl` / `navigation_log.txt`, correlating `loaderId` via `loader_to_seq`, and queuing a DOM snapshot (`browser_manager.py:648-650`, `688-747`).
- **DOM snapshots:** `capture_frame_dom()` clones `document.documentElement` off-DOM, syncs `input`/`textarea`/`select` live values onto the clone, encodes UTF-8, and writes `dom/<page_id>/<frame_id>/<seq>.html` + `dom.jsonl` (`browser_manager.py:765-822`).
- **Interactions & mutations:** Exposed bindings (`record_interaction`, `record_mutation`) enqueue work onto `command_queue`. Interactions attach `frame_target_chain` (ordered iframe node IDs from WeakMap `__recorder_getNodeId` or fallback `data-r-id` for OOPIF-safe replay) and persist to `interaction.jsonl` / `interaction_log.txt`; mutations persist to `mutations.jsonl` (`browser_manager.py:868-1018`).
- **Downloads:** `page.on("download")` records metadata only (`path="UNSAVED_METADATA_ONLY"`) to `downloads.jsonl` to avoid blocking the Playwright sync event loop (`browser_manager.py:837-866`).
- **WebSockets:** CDP `Network.webSocket*` events call `NetworkRecorder.attach_cdp_websocket*()`, saving connection lifecycle rows and frame payloads (>=1000 bytes text or any binary saved to `websocket/<ws_id>/<seq>.{txt,bin}`) to `websocket.jsonl` / `websocket_log.txt` (`browser_manager.py:642-647`, `network_recorder.py:1003-1137`).

### Secondary Flow: `gemini_code` Agent Loop

1. Entry point (`gemini_code/cli.py:main`) loads settings from `~/.gemini_code/config.json` + env vars, loads or creates a `Session`, initializes `ToolBox` and `UI`, and connects `GeminiWebLLM` using cookies from `~/.gemini_code/cookies.json`.
2. `Agent.run_turn()` wraps the first message with `prompts.build_system_prompt()` (includes cwd listing, git snapshot, tool specs, and repo `AGENTS.md`/`GEMINI.md`/`CLAUDE.md`).
3. Streams chunks from `GeminiWebLLM.stream()` through `StreamFilter` (hides `<tool_call>` JSON from terminal output).
4. `protocol.parse_tool_calls()` extracts tool calls; if parsing fails, sends a protocol error `<tool_result>` back for retry.
5. `Agent._execute_all()` runs read-only batches concurrently via `asyncio.gather()`, executes mutating calls sequentially, intercepts `NeedsApproval` to prompt `y`/`n`/`always` (or auto-approve/deny per mode), and appends results to `Session` transcript.
6. Loop repeats up to `settings.max_iterations` (default 40) until no tool call is emitted, then persists `session.metadata` and transcript to `~/.gemini_code/sessions/`.

**State Management:**
- Recorder: Global mutable `config` singleton (`config.py`), `RLock`-protected dicts inside `NetworkRecorder` and `StorageManager`, cross-thread `queue.Queue` channels (`gui_queue`, `gui_msg_queue`, `command_queue`).
- Replay: Self-contained per-`ReplaySession` instances (`matcher._pool`, `page_manager._pages`, `coordinator._completed`, `_fatal_mismatches`, `_warnings`).
- `gemini_code`: Per-run `Settings`, `Session` persisted as JSON in `~/.gemini_code/sessions/`, `auto_approve` set in memory on `Agent`, `todos` state on `ToolBox`.

## Key Abstractions

**Timing Fingerprint Correlation (`network_recorder.py`):**
- Purpose: Match CDP `Network.responseReceived` and Playwright `response`/`requestfinished` events without guessing via FIFO order.
- Examples: `compute_cdp_timing_fingerprint()`, `compute_pw_timing_fingerprint()`, `PendingCDPRecord`, `PendingPWRecord`.
- Pattern: Two-stage pending isolation + exact 6-milestone timing key lookup under `self.lock`. Note: collisions are tracked in `self.counters["fingerprint_collisions"]`.

**Canonical Frame Registry (`network_recorder.py`):**
- Purpose: Map Playwright `Frame` internal `_guid` values to CDP `frameId` strings, scoped per `page_id` for leak-free cleanup on page close.
- Examples: `FrameRegistry` (`map_frame`, `remove_frame`, `handle_page_close`, `get_cdp_frame_id`).
- Pattern: Thread-safe bidirectional page-indexed registry.

**Non-Mutating DOM Node Identity (`browser_manager.py`):**
- Purpose: Assign stable element IDs for mutations, interactions, and iframe chains without mutating live DOM attributes.
- Examples: JS `WeakMap` (`nodeIds`) exposed via `window.__recorder_getNodeId`, consumed by `_build_frame_target_chain()`.
- Pattern: Injected init script + WeakMap registry.

**Streaming JSONL Contract (`storage.py`, `replay/loader.py`):**
- Purpose: Decouple recording from replay with append-only, crash-tolerant manifests and SHA-256-verified external binary files.
- Examples: `StorageManager.finalize_transaction()`, `RecordingLoader._stream_jsonl()`, `RecordingLoader.load_body()`.
- Pattern: Append-only JSONL + content-verified sidecar binary storage.

**Typed Replay Diagnostics (`replay/errors.py`):**
- Purpose: Make every mismatch explicit with severity (`FATAL` vs `WARNING`) and structured keyword context (`ctx`).
- Examples: `UnexpectedRequest`, `RequestMismatch`, `MissingBinaryBody`, `CorruptBinaryBody`, `MissingPage`, `ReplaySequenceMismatch`, `UnsupportedReplayFeature`.
- Pattern: Exception hierarchy with contextual `__str__`.

**Text-Based Tool Protocol (`gemini_code/protocol.py`, `gemini_code/tools.py`):**
- Purpose: Enable structured tool calling over Gemini web text streams with safety approval gates.
- Examples: `ToolCall`, `ParseResult`, `ToolSpec`, `ToolResult`, `NeedsApproval`, `ToolBox`.
- Pattern: Command pattern + lenient parser + exception-based permission gate.

## Entry Points

**Desktop Recorder GUI:**
- Location: `main.py` -> `gui.py:AppGUI`
- Triggers: `python main.py`
- Responsibilities: Check Playwright availability, configure `application.log`, launch Tkinter event loop, manage browser & recording lifecycle.

**Headless Recorder CLI:**
- Location: `record_cli.py:main()`
- Triggers: `python record_cli.py --url <URL> [--output-dir] [--duration] [--headed] [--main-chrome] [--no-cdp] [--no-dom] [--no-interactions]`
- Responsibilities: Patch global `config`, wait for `READY` state (120 s timeout for `main_chrome`, 30 s for `isolated`), sleep `--duration`, finalize capture, print capture path to stdout.

**Deterministic Replay CLI:**
- Location: `replay_cli.py:main()`
- Triggers: `python replay_cli.py <capture_dir> [--headed] [--non-strict] [--log-level]`
- Responsibilities: Run `ReplaySession`, print `ReplayResult`, return `0`/`1`/`2`.

**`gcode` Coding Agent CLI:**
- Location: `gemini_code/cli.py:main()` (invoked via `python -m gemini_code`, `python gcode.py`, `gcode.cmd`, or installed `gcode` script from `pyproject.toml`)
- Triggers: Interactive REPL, one-shot `-p`, or subcommands `auth`, `models`, `sessions`.
- Responsibilities: Manage Gemini web cookies, connect `GeminiWebLLM`, run `Agent` loop.

**Legacy Recorder Test Runner:**
- Location: `run_all.bat`
- Triggers: Manual execution on Windows.
- Responsibilities: Sequentially runs 7 integration/feature scripts (exits on first error) plus 4 reliability scripts.

## Architectural Constraints

- **Threading (Recorder):** Playwright Sync API objects are greenlet/thread-bound to `BrowserManager.run()`. Do not call Playwright methods (`page.evaluate`, `download.path`, etc.) from the Tkinter thread or background worker threads — always enqueue onto `BrowserManager.command_queue`.
- **Threading (Replay):** `replay/` is strictly single-threaded in Phase 1. `SequenceCoordinator.wait_for()` raises `ReplaySequenceMismatch` immediately instead of blocking.
- **Asyncio (`gemini_code`):** Uses `asyncio` for streaming Gemini responses and concurrent read-only tool execution (`asyncio.gather`). Interactive confirmation prompts offload to a worker thread via `asyncio.to_thread()`.
- **Global state:** `config.py` exposes a module-level mutable singleton `config`. `record_cli.py` explicitly mutates `config.config` **before** importing `storage`, `network_recorder`, or `browser_manager`. `gui.py` mutates `config.headless = False` in `AppGUI.__init__()`. `gemini_code/config.py` mutates `os.environ.setdefault("GEMINI_COOKIE_PATH", str(CACHE_DIR))` at import time.
- **Circular imports:** None detected across core recorder, `replay/`, or `gemini_code/`. Each subsystem forms a clean DAG.
- **Cross-origin / OOPIF frames:** `capture_frame_dom()` skips `chrome://`, `chrome-extension://`, `devtools://`, and `edge://` frames. `_build_frame_target_chain()` records `"UNKNOWN"` when iframe element node IDs cannot be resolved.
- **Downloads:** Intentionally metadata-only (`UNSAVED_METADATA_ONLY`) because `download.path()` blocks the Playwright Sync API event loop.
- **Platform support:** `config.py` handles Windows/macOS/Linux Chrome paths, but `gui.py` uses Tkinter/Windows fonts (`Segoe UI`, `Consolas`), `_is_browser_process_running()` in `browser_manager.py` only inspects Windows `tasklist` (returns `False` on non-Windows), and `gcode.cmd` / `run_all.bat` are Windows-only.
- **Phase 1 replay scope:** `ReplaySession` only replays primary-page navigations and HTTP request/response mocking. Popup/secondary pages, DOM interaction replay, Shadow DOM replay, download replay, and WebSocket replay are not yet implemented.
- **Uncommitted work:** `gemini_code/`, `tests/`, `gcode.py`, `gcode.cmd`, `GCODE.md`, `pyproject.toml`, `requirements-gcode.txt`, and several `test_*.py` / audit `.md` files exist as untracked working-tree files; core recorder files (`README.md`, `browser_manager.py`, `config.py`, `gui.py`, `network_recorder.py`, `record_cli.py`) have local modifications.

## Anti-Patterns

### Global Config Import-Order Coupling

**What happens:** `record_cli.py` mutates `config.config.*` fields and uses deferred local imports (`# noqa: E402`) to ensure downstream modules see updated values, while `gui.py` mutates `config.headless = False` during `__init__`.
**Why it's wrong:** Makes concurrent sessions, unit testing, and programmatic reuse fragile because configuration leaks across tests/callers in the same process.
**Do this instead:** Pass an explicit `AppConfig` instance into `StorageManager`, `NetworkRecorder`, and `BrowserManager` constructors (matching how `gemini_code/` passes `Settings` explicitly into `Agent`, `GeminiWebLLM`, and `ToolBox`).

### Speculative / FIFO Correlation (Historically Avoided, Watch RequestMatcher)

**What happens:** `replay/matcher.py:_recorded_body_sha256()` only hashes inline `post_data` strings and returns `None` for binary `post_data_file` bodies (comment notes SHA is not recorded in the manifest for request bodies).
**Why it's wrong:** Two identical POST URLs with different binary payloads cannot be discriminated by SHA-256 without reading the file from disk, forcing fallback to `_candidates_interchangeable()` or ambiguity errors.
**Do this instead:** Record `post_data_sha256` in `TransactionState` (`models.py`) and `StorageManager.save_request_body()` (`storage.py`), and verify it in `replay/matcher.py`.

### Double Streaming Pass & Unused Coordinator Hook in Replay

**What happens:** `replay/session.py:_load_recording()` iterates `manifest.jsonl` three times (`sequences`, `matcher.load_transactions`, and `page_manager.discover_page_ids`), and `SequenceCoordinator.notify()` is never called by `NetworkInterceptor._fulfill_route()` or `_abort_route()`.
**Why it's wrong:** Unnecessary I/O on large captures and dead sequence-tracking state during replay.
**Do this instead:** Collect sequences, page IDs, and matcher entries in a single streaming pass inside `ReplaySession._load_recording()`, and wire `coordinator.notify(seq)` into `NetworkInterceptor` once Phase 2 interaction gating begins.

### Stale CLI / Schema Documentation

**What happens:** `SKILL.md` and `README.md` document `--no-strict` for `replay_cli.py` (actual flag: `--non-strict`), `SKILL.md` lists `bodies/`, `dom_snapshots/`, `interactions.jsonl`, and WebSockets inside `manifest.jsonl` (actual layout: `resources/`, `request_bodies/`, `dom/`, `interaction.jsonl`, `websocket.jsonl` + `websocket/`), and `SKILL.md` claims `main.py` includes a replay launcher (not present in `gui.py`). Also `README.md` references `manifest.json` instead of `manifest.jsonl`, and states Main Chrome is the default in GUI (`gui.py` defaults combobox to Main Chrome, while `config.py` defaults `browser_mode` to `"isolated"`).
**Why it's wrong:** Misleads users and AI agents invoking the CLI or reading capture artifacts.
**Do this instead:** Update `README.md` and `SKILL.md` to match `replay_cli.py`, `storage.py`, `config.py`, and `gui.py`.

### Root-Level Scratch / Patch Script Clutter

**What happens:** Dozens of gitignored one-off `patch_*.py`, `fix_*.py`, `debug_*.py`, `network_recorder_old.py`, and generated `test_*_out*` directories sit alongside production modules in the repo root.
**Why it's wrong:** Obscures active source files and bloats workspace scans (e.g., `captures/` has 12,605 files, `test_tx_id_output_final/` has 11,777 files).
**Do this instead:** Periodically clean gitignored scratch outputs and move permanent test scripts under a dedicated test directory.

## Error Handling

**Strategy:** Fail loudly with typed exceptions in `replay/`; isolate and log exceptions in `BrowserManager`/`NetworkRecorder`/`StorageManager` so a single failed resource or frame does not crash an active recording session.

**Patterns:**
- **Recorder defensive isolation:** `browser_manager.py`, `network_recorder.py`, and `storage.py` catch exceptions around Playwright body reads, CDP session attachment, DOM snapshot evaluation, and file writes, logging via `logging.getLogger(__name__)` and marking records with explicit error strings (`"Body unavailable"`, `"INCOMPLETE (Page Closed)"`, `"INCOMPLETE (CDP-only: ...)"`).
- **Recorder fatal startup propagation:** `BrowserManager.run()` catches top-level exceptions, emits `{"type": "STATE", "state": "ERROR", "error": str(e)}`, and always emits `CLOSED` in `finally`.
- **Replay typed error hierarchy:** Every replay failure derives from `ReplayFatal` or `ReplayWarning` (`replay/errors.py`). `NetworkInterceptor` delegates fatal mismatches to `ReplaySession._on_mismatch()`, which logs `[REPLAY FATAL]` and appends to `_fatal_mismatches`.
- **Replay crash tolerance:** `RecordingLoader._stream_jsonl()` tolerates a truncated/malformed final JSONL line (logging a warning), while raising `RecordingCorruption` on any malformed non-final line.
- **`gemini_code` typed boundaries:** `AuthRequired` and `LLMError` (`gemini_code/llm.py`) separate session expiration from transport failures with automatic retries; `NeedsApproval` (`gemini_code/tools.py`) implements interactive permission control flow.

## Cross-Cutting Concerns

**Logging:**
- Core recorder: Python stdlib `logging`. `main.py` configures `basicConfig(level=INFO, filename="application.log")`. `record_cli.py` writes status messages to `stderr` so `stdout` carries only the capture directory path. `browser_manager.py` still contains a few `print("DEBUG: ...")` calls.
- Replay: `replay_cli.py` configures `logging.basicConfig` with `--log-level` (default `INFO`).
- `gemini_code`: Writes error logs to `~/.gemini_code/gcode.log` (`gemini_code/cli.py:_setup_logging()`).

**Validation:**
- Recorder: `config.max_resource_size` (100 MB) and `config.max_dom_snapshot_size` (50 MB) guard memory/disk usage. `resource_classifier.py` sanitizes extensions. `NetworkRecorder._finalize_txn()` enforces single-write idempotency.
- Replay: `RecordingLoader._validate_sequence()` enforces positive integer `sequence`. `RecordingLoader.load_body()` verifies optional SHA-256 and exact byte size. `RequestMatcher` rejects mismatched or ambiguous request bodies with `RequestMismatch`.
- `gemini_code`: `tools.py` blocks destructive shell patterns unless `allow_dangerous` is set, marks `.env`/key/credential files as sensitive, keeps `.git` read-only, and blocks private/local addresses in `fetch_url`.

**Authentication & Sensitive Data:**
- Recorder: Does not perform auth itself; `main_chrome` mode attaches to the user's real Chrome profile (via Chrome remote debugging approval) and filters exported `context_cookies` to `recorded_hosts` only. Warning labels in `main.py` and `README.md` remind users that captures contain cookies, tokens, and passwords.
- `gemini_code`: Stores Google session cookies in `~/.gemini_code/cookies.json` (with rotation cache in `~/.gemini_code/cache/`). Never commits credentials into the repo.

---

*Architecture analysis: 2026-12-22*
