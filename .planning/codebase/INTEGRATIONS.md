---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
# External Integrations

**Analysis Date:** 2026-12-22

## APIs & External Services

**Browser Automation & Chrome DevTools Protocol (CDP):**
- Chromium / Google Chrome / Microsoft Edge via Playwright (`playwright.sync_api`)
  - SDK/Client: `playwright` (`1.65.2`)
  - Per-page CDP session attachment (`browser_manager.py`): calls `self.context.new_cdp_session(page)`, enables `Network.enable` and `Page.enable`, and subscribes to:
    - `Network.requestWillBeSent`, `Network.responseReceived`, `Network.loadingFinished`, `Network.loadingFailed`
    - `Network.webSocketCreated`, `Network.webSocketWillSendHandshakeRequest`, `Network.webSocketHandshakeResponseReceived`, `Network.webSocketClosed`, `Network.webSocketFrameSent`, `Network.webSocketFrameReceived`
    - `Page.frameNavigated`, `Page.navigatedWithinDocument`
  - Main Chrome attach mode (`browser_manager.py`): reads `DevToolsActivePort` from the Chrome user data directory, checks TCP reachability on `localhost:<port>`, and attaches via `p.chromium.connect_over_cdp(endpoint, no_defaults=True, timeout=60000)` where `endpoint` is either a Playwright channel (`chrome`, `msedge`, etc.) or `ws://localhost:<port><ws_path>` when `BROWSER_RECORDER_CHROME_USER_DATA_DIR` is set.
  - Note: Chrome 136+ requires manual user opt-in at `chrome://inspect/#remote-debugging` ("Allow remote debugging for this browser instance") and confirmation prompt; `BrowserManager` emits `WAITING_FOR_CHROME_DEBUG` / `CONNECTING_CHROME` state events while polling up to `BROWSER_RECORDER_DEBUG_WAIT_SECONDS` (default `120` s).
  - Offline Replay Interception (`replay/session.py`, `replay/network.py`): installs catch-all Playwright route handler `self._context.route("**/*", ...)` before any page creation to enforce Strict Mock Mode (fulfills from disk or aborts; bypasses only `chrome-extension://`, `chrome://`, `devtools://`, `data:`, `about:`, `blob:`).
  - Auth: Local user consent / OS user profile permissions; no API key.

**DOM & Page JavaScript Bridge:**
- Injected init script via `self.context.add_init_script(...)` and exposed Python bindings `record_interaction` and `record_mutation` via `self.context.expose_binding(...)` (`browser_manager.py`)
  - Tracks DOM node identities via non-mutating `WeakMap` (`window.__recorder_getNodeId`), wraps `Element.prototype.attachShadow`, observes `MutationObserver` (`childList`, `attributes`, `characterData`), and batches mutations back into Python.

**LLM / AI Backend (Embedded `gcode` Agent Only):**
- Google Gemini Web App (`https://gemini.google.com/app`) — unofficial web protocol integration (no official API key or billing)
  - SDK/Client: `gemini-webapi` (`2.1.1`) wrapped in `GeminiWebLLM` (`gemini_code/llm.py`)
  - Underlying endpoints documented in `GCODE.md` (derived from `captures/2026-12-07_17-50-25`):
    - `POST /_/BardChatUi/data/batchexecute?rpcids=ESY5D` (account/preferences RPC)
    - `POST /_/BardChatUi/data/assistant.lamda.BardFrontendService/StreamGenerate` (streaming chat generation via `ChatSession.send_message_stream()`)
    - `geminiweb-pa.clients6.google.com/v1/processSession` (browser telemetry observed during capture)
  - Auth: Google session cookies (`__Secure-1PSID` and rotating `__Secure-1PSIDTS`) supplied via `GEMINI_1PSID` / `GEMINI_1PSIDTS` env vars or loaded from `~/.gemini_code/cookies.json` (`gemini_code/auth.py`). Rotated cookies are persisted back to `~/.gemini_code/cookies.json` and cached by `gemini-webapi` under `GEMINI_COOKIE_PATH` (`~/.gemini_code/cache`).
  - Note: No official Gemini API (`google-genai`), OpenAI, or Anthropic SDK is used by repo source code. Tool calling is implemented over a custom XML/JSON text protocol (`<tool_call>` / `<tool_result>`) in `gemini_code/protocol.py` because Gemini web has no native function calling.

**Arbitrary Public HTTP(S) Fetch (`gcode` Tool):**
- `fetch_url` tool in `gemini_code/tools.py`
  - SDK/Client: Python stdlib `urllib.request` / `urllib.parse` / `urllib.error`
  - Security controls: restricts scheme to `http`/`https`, resolves DNS via `socket.getaddrinfo` and blocks private/loopback/link-local/reserved IPs both pre-request and post-redirect, reads max `400_000` bytes, timeout `25` s, custom `User-Agent: Mozilla/5.0 (compatible; gcode/1.0; +https://github.com/)`.

**Bundled Browser Extension:**
- Cookie-Editor `1.13.0` (`extensions/cookie-editor/manifest.json`)
  - Permissions: `cookies`, `tabs`, `storage`, `sidePanel`, optional host `<all_urls>`
  - Integration: Loaded automatically in `isolated` browser mode when `config.extension_path` points to `extensions/cookie-editor` (`config.py`, `browser_manager.py`). Disabled (`config.extension_path = None`) in `record_cli.py` headless CLI mode.

**OS / Local Tooling Integrations:**
- Windows Registry (`winreg` in `config.py`): reads `SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe` under `HKLM`/`HKCU` to locate Chrome binary.
- Windows `tasklist` (`subprocess.run` in `browser_manager.py`): checks whether `chrome.exe` or `msedge.exe` is already running before spawning a detached browser process.
- Windows Console API (`ctypes.windll.kernel32.SetConsoleOutputCP(65001)` in `gemini_code/cli.py`): enables UTF-8 output.
- Git CLI (`subprocess.run(["git", ...])` in `gemini_code/prompts.py`): gathers repository state snapshot for `gcode` system prompt.
- Local Shell Execution (`subprocess.Popen` in `gemini_code/tools.py`): runs `powershell` (Windows default) or `bash`/`cmd`/`sh` commands on behalf of `gcode` with timeouts and destructive-command blocklist.

## Data Storage

**Databases:**
- None (no SQLite, PostgreSQL, MySQL, MongoDB, or ORM dependencies in repo source code)

**File Storage:**
- Local filesystem only
- Recorder session artifacts managed by `StorageManager` (`storage.py`) under `<output_dir>/<YYYY-MM-DD_HH-MM-SS>/` (default `captures/`):
  - `manifest.jsonl` - Append-only structured transaction log (JSON Lines)
  - `session.json` - Top-level session metadata and aggregate statistics
  - `network_log.txt` - Chronological human-readable request/response log
  - `resources/<seq:06d><ext>` - Captured response bodies (capped at `config.max_resource_size`, default 100 MB)
  - `request_bodies/<req_id>_request.bin` - Captured POST/PUT/request payloads
  - `dom/` and `dom.jsonl` - DOM snapshots (capped at `config.max_dom_snapshot_size`, default 50 MB) and manifest
  - `navigation.jsonl` and `navigation_log.txt` - Frame/document/history navigation events
  - `interaction.jsonl` and `interaction_log.txt` - User interaction and mutation events
  - `websocket/` and `websocket.jsonl` / `websocket_log.txt` - WebSocket handshake/frame/close records
  - Note: `README.md` and `SKILL.md` reference older names (`manifest.json`, `bodies/`, `dom_snapshots/`, `interactions.jsonl`); `storage.py` is the source of truth.
- `gemini_code` state under `~/.gemini_code/` (override via `GEMINI_CODE_HOME`, defined in `gemini_code/config.py`):
  - `config.json` - User settings
  - `cookies.json` - Google session cookies (`chmod 0o600` attempted on save)
  - `cache/` - Rotated cookie cache for `gemini-webapi`
  - `sessions/<id>.json` - Conversation transcripts and model metadata (`gemini_code/session.py`, atomic `.tmp` rename write)
  - `browser_profile/` - Persistent Chromium profile used during `gcode auth`
  - `gcode.log` - Error log
- Per-project / global instruction files read by `gemini_code/prompts.py`: `AGENTS.md`, `GEMINI.md`, `CLAUDE.md`, `.gemini/AGENTS.md`, `.gemini_code/AGENTS.md`, `~/.gemini_code/AGENTS.md`

**Caching:**
- In-memory dicts/registries inside `NetworkRecorder` (`network_recorder.py`), `BrowserManager` (`browser_manager.py`), and `RequestMatcher` (`replay/matcher.py`)
- Cookie rotation cache on disk at `~/.gemini_code/cache/` (`GEMINI_COOKIE_PATH`)
- No Redis, Memcached, or external cache service

## Authentication & Identity

**Recorder (`browser_recorder`):**
- No user accounts or auth provider; operates locally.
- Can piggyback on the user's real authenticated Chrome session via CDP (`main_chrome` mode) or an isolated persistent profile (`user_data/`).
- Recorded captures intentionally store raw cookies, headers, tokens, and request/response bodies when `config.save_cookies` / `config.save_headers` are enabled (`config.py`, `main.py` warning banner).

**`gcode` Agent (`gemini_code`):**
- Auth Provider: Google account web session (cookies only; no OAuth app, no client ID/secret, no API key).
- Four cookie acquisition paths in `gemini_code/auth.py`:
  1. Interactive Playwright Chromium sign-in at `https://gemini.google.com/app` (`login_interactive`)
  2. Attach to already-running Chrome over CDP (`grab_from_cdp`, default `http://localhost:9222`)
  3. Read from an unlocked existing Chromium profile directory (`grab_from_profile`)
  4. Import from JSON export or Netscape `cookies.txt` (`import_cookies_file`)
- Supports direct env var injection via `GEMINI_1PSID` and `GEMINI_1PSIDTS`.
- `gemini_code/auth.py` persists cookies with `os.chmod(..., 0o600)` (note: Windows ACLs do not enforce POSIX mode bits).

## Monitoring & Observability

**Error Tracking:**
- None (no Sentry, Datadog, OpenTelemetry, or crash reporting service)

**Logs:**
- Recorder: Python stdlib `logging` writing to local file `application.log` at `INFO` level (`main.py`), plus `stderr.log` observed in repo root and console output in `record_cli.py` / `replay_cli.py` (`--log-level` flag)
- `gcode`: local log file `~/.gemini_code/gcode.log` (`gemini_code/config.py`), `gemini-webapi` (`loguru`) clamped to `ERROR` (`gemini_code/llm.py`), optional tracebacks with `GCODE_DEBUG=1`

## CI/CD & Deployment

**Hosting:**
- Local machine only (desktop GUI + CLI tools); no cloud hosting or container configuration detected

**CI Pipeline:**
- None detected (no `.github/workflows/`, `.gitlab-ci.yml`, `azure-pipelines.yml`, or Jenkinsfile)
- Manual Windows batch test runner: `run_all.bat`

## Environment Configuration

**Recorder Env Vars (all optional):**
- `BROWSER_RECORDER_MODE` - `"main_chrome"` or `"isolated"` (default `"isolated"`, though `gui.py` UI defaults radio/combobox to `"Main Chrome (Your Logins & Cookies)"`)
- `BROWSER_RECORDER_CHROME_CHANNEL` - Browser channel name (default `"chrome"`, supports `chrome-beta`, `chrome-dev`, `chrome-canary`, `msedge`)
- `BROWSER_RECORDER_CHROME_USER_DATA_DIR` - Override Chrome user data dir (triggers explicit `ws://localhost:<port><ws_path>` CDP endpoint)
- `BROWSER_RECORDER_CHROME_EXE` - Explicit path to Chrome/Edge executable
- `BROWSER_RECORDER_USER_DATA_DIR` - Override isolated Chromium profile path (default `./user_data`)
- `BROWSER_RECORDER_EXTENSION_PATH` - Override extension directory (default `./extensions/cookie-editor` if present)
- `BROWSER_RECORDER_DEBUG_WAIT_SECONDS` - Seconds to poll for Chrome `DevToolsActivePort` (default `"120"`)
- `CHROME_CONFIG_HOME`, `XDG_CONFIG_HOME`, `CHROME_USER_DATA_DIR` - Linux Chrome profile lookup fallbacks (`config.py`)

**`gcode` Env Vars (all optional except auth source):**
- `GEMINI_CODE_HOME` - Override `~/.gemini_code` state directory
- `GEMINI_COOKIE_PATH` - Directory for `gemini-webapi` rotated cookie cache (defaulted to `~/.gemini_code/cache`)
- `GEMINI_1PSID` - Direct override for Google `__Secure-1PSID` cookie (takes precedence over `cookies.json`)
- `GEMINI_1PSIDTS` - Optional companion `__Secure-1PSIDTS` cookie
- `GEMINI_CODE_MODEL` - Override default model name
- `GEMINI_CODE_APPROVAL` - Tool approval mode: `ask`, `auto`, or `deny`
- `GEMINI_CODE_SHOW_THOUGHTS` - Show model thoughts when `1`/`true`/`yes`
- `GCODE_DEBUG` - Print full tracebacks when truthy (`gemini_code/cli.py`)
- `NO_COLOR` - Disable ANSI colors (`gemini_code/config.py`, `gemini_code/ui.py`)

**Secrets location:**
- No `.env` file present in the repository root
- `gcode` Google cookies stored outside the repo at `~/.gemini_code/cookies.json` and `~/.gemini_code/cache/`
- Recorder captures under `captures/` and `user_data/` (both gitignored) may contain sensitive cookies, headers, tokens, and session payloads

## Webhooks & Callbacks

**Incoming:**
- None (no HTTP server endpoints exposed by the application; test scripts spin up temporary localhost `HTTPServer`/`ThreadingHTTPServer` and `websockets` servers solely during test execution)

**Outgoing:**
- None (no webhook dispatchers)
- Internal in-process callbacks: Playwright event listeners (`request`, `response`, `requestfinished`, `requestfailed`, `close`, `load`, `framedetached`, `download`), CDP event listeners, and `expose_binding` JS-to-Python callbacks in `browser_manager.py`

---

*Integration audit: 2026-12-22*
