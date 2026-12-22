---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
# Technology Stack

**Analysis Date:** 2026-12-22

## Languages

**Primary:**
- Python 3.10+ (environment running Python `3.12.10`) - All recorder, replay engine, CLI, GUI, test suites, and embedded `gemini_code` (`gcode`) coding agent code (`main.py`, `browser_manager.py`, `network_recorder.py`, `storage.py`, `gui.py`, `config.py`, `models.py`, `resource_classifier.py`, `record_cli.py`, `replay_cli.py`, `replay/`, `gemini_code/`, `tests/`)

**Secondary:**
- JavaScript (ES6+ / Manifest V3) - Injected DOM mutation/interaction tracking script inside `browser_manager.py` and bundled third-party Chrome extension Cookie-Editor `1.13.0` (`extensions/cookie-editor/cookie-editor.js`, `extensions/cookie-editor/interface/`)
- HTML / CSS - Bundled Cookie-Editor extension UI (`extensions/cookie-editor/interface/popup/`, `extensions/cookie-editor/interface/options/`, `extensions/cookie-editor/interface/sidepanel/`, `extensions/cookie-editor/interface/devtools/`)
- Windows Batch (`.bat` / `.cmd`) - Helper wrappers (`run_all.bat`, `gcode.cmd`)

## Runtime

**Environment:**
- CPython `3.12.10` (declared requirement `requires-python = ">=3.10"` in `pyproject.toml`; `gemini-webapi` transitive dependency `curl_cffi` targets Python 3.10–3.13 per `GCODE.md`)
- Primary observed OS: Windows (`win32`, using `winreg`, `tasklist`, `ctypes.windll.kernel32.SetConsoleOutputCP`, `CREATE_NEW_PROCESS_GROUP` / `DETACHED_PROCESS`), with cross-platform path detection for macOS (`darwin`) and Linux in `config.py`
- Browser runtime: Playwright-managed Chromium and/or system Google Chrome / Edge (`chrome`, `chrome-beta`, `chrome-dev`, `chrome-canary`, `msedge`) attached via Chrome DevTools Protocol (CDP)

**Package Manager:**
- `pip` (`26.3` installed) with `setuptools>=68` (`setuptools.build_meta`) build backend declared in `pyproject.toml`
- Lockfile: Missing (no `poetry.lock`, `uv.lock`, `Pipfile.lock`, or pinned `requirements.lock` detected; manifests use lower-bound version specifiers only)

## Frameworks

**Core:**
- Playwright for Python (`playwright>=1.40.0`, installed `1.65.2`) - Browser automation, CDP session management (`context.new_cdp_session`), CDP attach (`chromium.connect_over_cdp`), network route interception (`context.route("**/*", ...)`), persistent contexts, and cookie harvesting (`browser_manager.py`, `replay/session.py`, `replay/network.py`, `gemini_code/auth.py`, `main.py`)
- Tkinter (`tkinter`, `tkinter.ttk`, `messagebox`, `filedialog` — Python stdlib) - Desktop GUI for Browser Network Recorder using `clam` theme (`main.py`, `gui.py`)
- `gemini-webapi` (`gemini-webapi>=2.1.1`, installed `2.1.1`) - Unofficial async client for Google Gemini web app used by the embedded `gcode` CLI coding agent (`gemini_code/llm.py`)
- `asyncio` / `threading` / `queue` (Python stdlib) - Concurrency model: `BrowserManager` runs sync Playwright in a daemon thread communicating with Tkinter via `queue.Queue` (`browser_manager.py`, `gui.py`, `record_cli.py`); `gemini_code` runs async LLM streaming via `asyncio` (`gemini_code/agent.py`, `gemini_code/llm.py`, `gemini_code/cli.py`)

**Testing:**
- `unittest` (Python stdlib) - Unit tests for `gemini_code` in `tests/` (`tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`), invoked via `python -m unittest discover -s tests -v`
- Standalone Python test/harness scripts at repo root (`test_*.py`) using `http.server` (`HTTPServer`, `ThreadingHTTPServer`), `playwright.sync_api` / `playwright.async_api`, and `websockets` (`test_reliability_websockets.py`); batched via `run_all.bat`
- No `pytest`, `jest`, `vitest`, or linter/formatter config detected

**Build/Dev:**
- `setuptools>=68` (`pyproject.toml`) - Packages only `gemini_code` as editable/installable console script `gcode = "gemini_code.cli:main"`
- `argparse` (Python stdlib) - CLI argument parsing in `record_cli.py`, `replay_cli.py`, and `gemini_code/cli.py`
- No bundler, transpiler, Docker, or CI config files (`.github/` absent)

## Key Dependencies

**Critical:**
- `playwright>=1.40.0` (installed `1.65.2`, Apache-2.0, requires `greenlet`) - Listed in `requirements.txt`, `requirements-gcode.txt`, and `pyproject.toml`; drives recording (`browser_manager.py`), replay (`replay/session.py`), and interactive cookie capture (`gemini_code/auth.py`)
- `gemini-webapi>=2.1.1` (installed `2.1.1`, **AGPL-3.0**) - Listed in `requirements-gcode.txt` and `pyproject.toml`; drives Gemini web `batchexecute` / `StreamGenerate` RPCs and `__Secure-1PSIDTS` cookie rotation (`gemini_code/llm.py`). Note license differs from the repo's MIT `LICENSE`.
- `curl_cffi` (`0.16.3` installed, transitive dep of `gemini-webapi`) - Chrome TLS fingerprint impersonation for Gemini web requests
- `orjson` (`3.11.9` installed, transitive dep of `gemini-webapi`) - Fast JSON parsing inside `gemini-webapi`
- `pydantic` (`2.12.5` installed, transitive dep of `gemini-webapi`) - Data models inside `gemini-webapi`
- `loguru` (`0.7.3` installed, transitive dep of `gemini-webapi`) - Logging inside `gemini-webapi` (clamped to `ERROR` in `gemini_code/llm.py`)
- `greenlet` (`3.5.6` installed, transitive dep of `playwright`) - Sync API coroutine driver for Playwright

**Optional / Dev / Test:**
- `playwright-stealth>=1.0.6` (commented out in `requirements.txt`; optional runtime import in `browser_manager.py` via `try/except ImportError`) - Applies anti-automation evasions when `config.enable_stealth_mode` is true and installed
- `websockets` (`15.0.1` installed, undeclared in `requirements.txt`) - Imported by `test_reliability_websockets.py` for WebSocket reliability testing
- Bundled third-party extension: Cookie-Editor `1.13.0` by Moustachauve (`extensions/cookie-editor/manifest.json`) - Manifest V3 Chrome extension loaded into isolated persistent Chromium contexts when `config.extension_path` resolves to that directory

**Standard Library Usage (notable):**
- `dataclasses`, `typing`, `hashlib` (SHA-256 response digests in `storage.py`), `json` (JSON/JSONL persistence), `base64`, `mimetypes`, `urllib.parse` / `urllib.request` / `urllib.error` (`gemini_code/tools.py` `fetch_url`), `ipaddress` (SSRF private-host blocking in `gemini_code/tools.py`), `socket` (`DevToolsActivePort` probing in `browser_manager.py`, DNS lookup in `gemini_code/tools.py`), `subprocess` (Chrome launch, `tasklist`, `git` snapshot, shell tool), `winreg` (Windows Chrome registry lookup in `config.py`), `ctypes` (Windows UTF-8 console output in `gemini_code/cli.py`), `difflib`, `fnmatch`, `re`, `html`, `secrets`, `logging`

**Note on Installed Environment vs. Declared Manifests:**
- The repo manifests (`requirements.txt`, `requirements-gcode.txt`, `pyproject.toml`) only declare `playwright` and `gemini-webapi`. Other packages visible in global `pip list` (e.g., `fastapi`, `uvicorn`, `google-genai`, `anthropic`, `aiosqlite`, `faster-whisper`) are not imported by any source file in this repository.

## Configuration

**Environment:**
- Recorder configuration is defined as an in-memory dataclass singleton `config = AppConfig()` in `config.py` and mutated at startup by `record_cli.py` and `gui.py`
- Recorder env vars read in `config.py` and `browser_manager.py`: `BROWSER_RECORDER_EXTENSION_PATH`, `BROWSER_RECORDER_USER_DATA_DIR`, `BROWSER_RECORDER_MODE`, `BROWSER_RECORDER_CHROME_CHANNEL`, `BROWSER_RECORDER_CHROME_USER_DATA_DIR`, `BROWSER_RECORDER_CHROME_EXE`, `BROWSER_RECORDER_DEBUG_WAIT_SECONDS`, `CHROME_CONFIG_HOME`, `XDG_CONFIG_HOME`, `CHROME_USER_DATA_DIR`, `LOCALAPPDATA`, `PROGRAMFILES`, `PROGRAMFILES(X86)`
- `gemini_code` configuration lives at `~/.gemini_code/config.json` (JSON schema version `1` via `Settings` in `gemini_code/config.py`)
- `gemini_code` env vars read in `gemini_code/config.py`, `gemini_code/auth.py`, `gemini_code/cli.py`, and `gemini_code/ui.py`: `GEMINI_CODE_HOME`, `GEMINI_COOKIE_PATH` (defaulted via `os.environ.setdefault` to `~/.gemini_code/cache`), `GEMINI_CODE_MODEL`, `GEMINI_CODE_APPROVAL`, `GEMINI_CODE_SHOW_THOUGHTS`, `GEMINI_1PSID`, `GEMINI_1PSIDTS`, `GCODE_DEBUG`, `NO_COLOR`
- No `.env` files are present or loaded (no `python-dotenv` usage in repo source code)

**Build:**
- `pyproject.toml` - PEP 517/621 packaging manifest for `gcode` (`gemini_code` package only; does not package root recorder modules or `replay/`)
- `requirements.txt` - Core recorder dependency (`playwright>=1.40.0`)
- `requirements-gcode.txt` - Dependencies for `gemini_code` (`gemini-webapi>=2.1.1`, `playwright>=1.40.0`)
- `gcode.cmd` / `gcode.py` - Windows batch and Python launcher wrappers setting `PYTHONPATH` and invoking `gemini_code.cli:main`
- `run_all.bat` - Windows batch runner for root integration/reliability test scripts
- `.gitignore` - Excludes `captures/`, `user_data/`, logs, virtualenvs, and numerous generated `test_*` / `debug_*` scratch directories

**Runtime Directories / Artifacts (ignored by git):**
- `captures/` - Timestamped session output directories (`YYYY-MM-DD_HH-MM-SS/`)
- `user_data/` - Isolated Chromium persistent profile directory
- `application.log`, `stderr.log` - Application logs at repo root
- Numerous generated test output directories (`test_captures*`, `test_*_out*`, `test_*_output*`, `debug_*`, `mock_failure_out`, `test_ws_lifecycle`, etc.)

## Platform Requirements

**Development:**
- Python `>=3.10` (verified on Python `3.12.10` on Windows)
- Playwright Chromium browser binary installed via `playwright install chromium`
- Tkinter GUI library (included with standard Windows/macOS Python installers; separate OS package on some Linux distros)
- Optional: Google Chrome `136+` (for `main_chrome` mode via `chrome://inspect/#remote-debugging`) or Microsoft Edge
- Optional: `git` on `PATH` (used by `gemini_code/prompts.py` `git_snapshot` to inject repo status into system prompt)

**Production:**
- Local desktop / CLI / CI execution target (no cloud hosting, containerization, or server deployment manifests present)
- Headless CLI execution supported for recording (`record_cli.py`) and offline replay (`replay_cli.py`)

---

*Stack analysis: 2026-12-22*
