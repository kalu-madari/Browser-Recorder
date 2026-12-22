<!-- GSD:project-start source:PROJECT.md -->

## Project

**Browser Recorder**

Browser Recorder is a Python 3.10+ / Playwright desktop (Tkinter GUI) and headless CLI tool that captures browser sessions — network transactions (CDP + Playwright dual-source), request/response bodies, WebSockets, DOM snapshots, navigations, interactions, mutations, and downloads — to disk as JSONL/binary capture directories, paired with an offline Strict Mock Mode replay engine (`replay/`). It is used by operators, automated agents (`SKILL.md` / `record_cli.py`), and CI workflows that need faithful, reproducible session capture and offline replay.

**Core Value:** Recording and replay must be **truthful and strictly bounded**: records exist only inside the chosen Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit 0) means the capture was actually isolated and completely replayed with zero false passes.

### Constraints

- **Compatibility**: Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy**: Preserve full unredacted capture of every tab, password, token, cookie, and input value.
- **Repo Boundary**: Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies**: Keep runtime dependencies minimal and pinned (Playwright + explicit dev/test group for `websockets` / test runner).
- **Safety**: Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.

<!-- GSD:project-end -->

<!-- GSD:stack-start source:codebase/STACK.md -->

## Technology Stack

## Languages

- Python 3.10+ (environment running Python `3.12.10`) - All recorder, replay engine, CLI, GUI, test suites, and embedded `gemini_code` (`gcode`) coding agent code (`main.py`, `browser_manager.py`, `network_recorder.py`, `storage.py`, `gui.py`, `config.py`, `models.py`, `resource_classifier.py`, `record_cli.py`, `replay_cli.py`, `replay/`, `gemini_code/`, `tests/`)
- JavaScript (ES6+ / Manifest V3) - Injected DOM mutation/interaction tracking script inside `browser_manager.py` and bundled third-party Chrome extension Cookie-Editor `1.13.0` (`extensions/cookie-editor/cookie-editor.js`, `extensions/cookie-editor/interface/`)
- HTML / CSS - Bundled Cookie-Editor extension UI (`extensions/cookie-editor/interface/popup/`, `extensions/cookie-editor/interface/options/`, `extensions/cookie-editor/interface/sidepanel/`, `extensions/cookie-editor/interface/devtools/`)
- Windows Batch (`.bat` / `.cmd`) - Helper wrappers (`run_all.bat`, `gcode.cmd`)

## Runtime

- CPython `3.12.10` (declared requirement `requires-python = ">=3.10"` in `pyproject.toml`; `gemini-webapi` transitive dependency `curl_cffi` targets Python 3.10–3.13 per `GCODE.md`)
- Primary observed OS: Windows (`win32`, using `winreg`, `tasklist`, `ctypes.windll.kernel32.SetConsoleOutputCP`, `CREATE_NEW_PROCESS_GROUP` / `DETACHED_PROCESS`), with cross-platform path detection for macOS (`darwin`) and Linux in `config.py`
- Browser runtime: Playwright-managed Chromium and/or system Google Chrome / Edge (`chrome`, `chrome-beta`, `chrome-dev`, `chrome-canary`, `msedge`) attached via Chrome DevTools Protocol (CDP)
- `pip` (`26.3` installed) with `setuptools>=68` (`setuptools.build_meta`) build backend declared in `pyproject.toml`
- Lockfile: Missing (no `poetry.lock`, `uv.lock`, `Pipfile.lock`, or pinned `requirements.lock` detected; manifests use lower-bound version specifiers only)

## Frameworks

- Playwright for Python (`playwright>=1.40.0`, installed `1.65.2`) - Browser automation, CDP session management (`context.new_cdp_session`), CDP attach (`chromium.connect_over_cdp`), network route interception (`context.route("**/*", ...)`), persistent contexts, and cookie harvesting (`browser_manager.py`, `replay/session.py`, `replay/network.py`, `gemini_code/auth.py`, `main.py`)
- Tkinter (`tkinter`, `tkinter.ttk`, `messagebox`, `filedialog` — Python stdlib) - Desktop GUI for Browser Network Recorder using `clam` theme (`main.py`, `gui.py`)
- `gemini-webapi` (`gemini-webapi>=2.1.1`, installed `2.1.1`) - Unofficial async client for Google Gemini web app used by the embedded `gcode` CLI coding agent (`gemini_code/llm.py`)
- `asyncio` / `threading` / `queue` (Python stdlib) - Concurrency model: `BrowserManager` runs sync Playwright in a daemon thread communicating with Tkinter via `queue.Queue` (`browser_manager.py`, `gui.py`, `record_cli.py`); `gemini_code` runs async LLM streaming via `asyncio` (`gemini_code/agent.py`, `gemini_code/llm.py`, `gemini_code/cli.py`)
- `unittest` (Python stdlib) - Unit tests for `gemini_code` in `tests/` (`tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`), invoked via `python -m unittest discover -s tests -v`
- Standalone Python test/harness scripts at repo root (`test_*.py`) using `http.server` (`HTTPServer`, `ThreadingHTTPServer`), `playwright.sync_api` / `playwright.async_api`, and `websockets` (`test_reliability_websockets.py`); batched via `run_all.bat`
- No `pytest`, `jest`, `vitest`, or linter/formatter config detected
- `setuptools>=68` (`pyproject.toml`) - Packages only `gemini_code` as editable/installable console script `gcode = "gemini_code.cli:main"`
- `argparse` (Python stdlib) - CLI argument parsing in `record_cli.py`, `replay_cli.py`, and `gemini_code/cli.py`
- No bundler, transpiler, Docker, or CI config files (`.github/` absent)

## Key Dependencies

- `playwright>=1.40.0` (installed `1.65.2`, Apache-2.0, requires `greenlet`) - Listed in `requirements.txt`, `requirements-gcode.txt`, and `pyproject.toml`; drives recording (`browser_manager.py`), replay (`replay/session.py`), and interactive cookie capture (`gemini_code/auth.py`)
- `gemini-webapi>=2.1.1` (installed `2.1.1`, **AGPL-3.0**) - Listed in `requirements-gcode.txt` and `pyproject.toml`; drives Gemini web `batchexecute` / `StreamGenerate` RPCs and `__Secure-1PSIDTS` cookie rotation (`gemini_code/llm.py`). Note license differs from the repo's MIT `LICENSE`.
- `curl_cffi` (`0.16.3` installed, transitive dep of `gemini-webapi`) - Chrome TLS fingerprint impersonation for Gemini web requests
- `orjson` (`3.11.9` installed, transitive dep of `gemini-webapi`) - Fast JSON parsing inside `gemini-webapi`
- `pydantic` (`2.12.5` installed, transitive dep of `gemini-webapi`) - Data models inside `gemini-webapi`
- `loguru` (`0.7.3` installed, transitive dep of `gemini-webapi`) - Logging inside `gemini-webapi` (clamped to `ERROR` in `gemini_code/llm.py`)
- `greenlet` (`3.5.6` installed, transitive dep of `playwright`) - Sync API coroutine driver for Playwright
- `playwright-stealth>=1.0.6` (commented out in `requirements.txt`; optional runtime import in `browser_manager.py` via `try/except ImportError`) - Applies anti-automation evasions when `config.enable_stealth_mode` is true and installed
- `websockets` (`15.0.1` installed, undeclared in `requirements.txt`) - Imported by `test_reliability_websockets.py` for WebSocket reliability testing
- Bundled third-party extension: Cookie-Editor `1.13.0` by Moustachauve (`extensions/cookie-editor/manifest.json`) - Manifest V3 Chrome extension loaded into isolated persistent Chromium contexts when `config.extension_path` resolves to that directory
- `dataclasses`, `typing`, `hashlib` (SHA-256 response digests in `storage.py`), `json` (JSON/JSONL persistence), `base64`, `mimetypes`, `urllib.parse` / `urllib.request` / `urllib.error` (`gemini_code/tools.py` `fetch_url`), `ipaddress` (SSRF private-host blocking in `gemini_code/tools.py`), `socket` (`DevToolsActivePort` probing in `browser_manager.py`, DNS lookup in `gemini_code/tools.py`), `subprocess` (Chrome launch, `tasklist`, `git` snapshot, shell tool), `winreg` (Windows Chrome registry lookup in `config.py`), `ctypes` (Windows UTF-8 console output in `gemini_code/cli.py`), `difflib`, `fnmatch`, `re`, `html`, `secrets`, `logging`
- The repo manifests (`requirements.txt`, `requirements-gcode.txt`, `pyproject.toml`) only declare `playwright` and `gemini-webapi`. Other packages visible in global `pip list` (e.g., `fastapi`, `uvicorn`, `google-genai`, `anthropic`, `aiosqlite`, `faster-whisper`) are not imported by any source file in this repository.

## Configuration

- Recorder configuration is defined as an in-memory dataclass singleton `config = AppConfig()` in `config.py` and mutated at startup by `record_cli.py` and `gui.py`
- Recorder env vars read in `config.py` and `browser_manager.py`: `BROWSER_RECORDER_EXTENSION_PATH`, `BROWSER_RECORDER_USER_DATA_DIR`, `BROWSER_RECORDER_MODE`, `BROWSER_RECORDER_CHROME_CHANNEL`, `BROWSER_RECORDER_CHROME_USER_DATA_DIR`, `BROWSER_RECORDER_CHROME_EXE`, `BROWSER_RECORDER_DEBUG_WAIT_SECONDS`, `CHROME_CONFIG_HOME`, `XDG_CONFIG_HOME`, `CHROME_USER_DATA_DIR`, `LOCALAPPDATA`, `PROGRAMFILES`, `PROGRAMFILES(X86)`
- `gemini_code` configuration lives at `~/.gemini_code/config.json` (JSON schema version `1` via `Settings` in `gemini_code/config.py`)
- `gemini_code` env vars read in `gemini_code/config.py`, `gemini_code/auth.py`, `gemini_code/cli.py`, and `gemini_code/ui.py`: `GEMINI_CODE_HOME`, `GEMINI_COOKIE_PATH` (defaulted via `os.environ.setdefault` to `~/.gemini_code/cache`), `GEMINI_CODE_MODEL`, `GEMINI_CODE_APPROVAL`, `GEMINI_CODE_SHOW_THOUGHTS`, `GEMINI_1PSID`, `GEMINI_1PSIDTS`, `GCODE_DEBUG`, `NO_COLOR`
- No `.env` files are present or loaded (no `python-dotenv` usage in repo source code)
- `pyproject.toml` - PEP 517/621 packaging manifest for `gcode` (`gemini_code` package only; does not package root recorder modules or `replay/`)
- `requirements.txt` - Core recorder dependency (`playwright>=1.40.0`)
- `requirements-gcode.txt` - Dependencies for `gemini_code` (`gemini-webapi>=2.1.1`, `playwright>=1.40.0`)
- `gcode.cmd` / `gcode.py` - Windows batch and Python launcher wrappers setting `PYTHONPATH` and invoking `gemini_code.cli:main`
- `run_all.bat` - Windows batch runner for root integration/reliability test scripts
- `.gitignore` - Excludes `captures/`, `user_data/`, logs, virtualenvs, and numerous generated `test_*` / `debug_*` scratch directories
- `captures/` - Timestamped session output directories (`YYYY-MM-DD_HH-MM-SS/`)
- `user_data/` - Isolated Chromium persistent profile directory
- `application.log`, `stderr.log` - Application logs at repo root
- Numerous generated test output directories (`test_captures*`, `test_*_out*`, `test_*_output*`, `debug_*`, `mock_failure_out`, `test_ws_lifecycle`, etc.)

## Platform Requirements

- Python `>=3.10` (verified on Python `3.12.10` on Windows)
- Playwright Chromium browser binary installed via `playwright install chromium`
- Tkinter GUI library (included with standard Windows/macOS Python installers; separate OS package on some Linux distros)
- Optional: Google Chrome `136+` (for `main_chrome` mode via `chrome://inspect/#remote-debugging`) or Microsoft Edge
- Optional: `git` on `PATH` (used by `gemini_code/prompts.py` `git_snapshot` to inject repo status into system prompt)
- Local desktop / CLI / CI execution target (no cloud hosting, containerization, or server deployment manifests present)
- Headless CLI execution supported for recording (`record_cli.py`) and offline replay (`replay_cli.py`)

<!-- GSD:stack-end -->

<!-- GSD:conventions-start source:CONVENTIONS.md -->

## Conventions

## Naming Patterns

- Use `snake_case.py` for all Python modules, CLIs, and scripts: `browser_manager.py`, `network_recorder.py`, `resource_classifier.py`, `record_cli.py`, `replay_cli.py`.
- Use short single-word `snake_case.py` module names inside packages: `replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/pages.py`, `replay/coordinator.py`, `replay/errors.py`, `replay/session.py`, and `gemini_code/agent.py`, `gemini_code/auth.py`, `gemini_code/cli.py`, `gemini_code/config.py`, `gemini_code/llm.py`, `gemini_code/prompts.py`, `gemini_code/protocol.py`, `gemini_code/session.py`, `gemini_code/tools.py`, `gemini_code/ui.py`.
- Use `test_<topic>.py` for both standalone root test scripts (`test_integration.py`, `test_frame_chain.py`, `test_recorder_unit.py`) and `tests/` unittest modules (`tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`).
- Keep one-off maintenance scripts (`patch_*.py`, `fix_*.py`, `debug_*.py`, `make_*.py`) out of version control — `.gitignore` explicitly excludes them.
- Use `snake_case` for functions and methods across all three codebases: `determine_extension()` (`resource_classifier.py`), `compute_cdp_timing_fingerprint()` (`network_recorder.py`), `find_chrome_executable()` (`config.py`), `parse_tool_calls()` (`gemini_code/protocol.py`), `load_settings()` (`gemini_code/config.py`).
- Prefix module-private helpers and internal methods with a single leading underscore: `_default_extension_path()` (`config.py`), `_read_devtools_active_port()` (`browser_manager.py`), `_stream_jsonl()` and `_parse_line()` (`replay/loader.py`), `_normalise_url()` and `_make_key()` (`replay/matcher.py`), `_clean_body()` and `_normalize()` (`gemini_code/protocol.py`), `_execute_one()` (`gemini_code/agent.py`).
- Note spelling consistency: `replay/` uses British spelling (`_normalise_url` in `replay/matcher.py`), while `gemini_code/` uses American spelling (`_norm_cookie`, `_normalize` in `gemini_code/auth.py` and `gemini_code/protocol.py`). Match the surrounding module.
- Use `snake_case` for local variables, instance attributes, and function parameters.
- Use `UPPER_SNAKE_CASE` for module-level constants: `_HERE` (`config.py`), `_BYPASS_PREFIXES` and `_ABORT_CODE` (`replay/network.py`), `APP_NAME`, `DEFAULT_MODEL`, `CONFIG_VERSION`, `DEFAULT_IGNORES` (`gemini_code/config.py`), `XML_RE`, `FENCE_RE`, `NAME_KEYS`, `ARGS_KEYS` (`gemini_code/protocol.py`), `AUTH_COOKIES` (`gemini_code/auth.py`), `SENSITIVE_RE`, `DANGEROUS_PATTERNS`, `BINARY_SUFFIXES`, `TEXT_SUFFIXES` (`gemini_code/tools.py`).
- Prefix internal/private instance attributes with a single underscore: `self._cdp_attached`, `self._opened_own_page` (`browser_manager.py`); `self._completed`, `self._max_completed`, `self._expected_sequences` (`replay/coordinator.py`); `self._pool` (`replay/matcher.py`); `self._fatal_mismatches`, `self._warnings`, `self._playwright` (`replay/session.py`); `self._specs` (`gemini_code/agent.py`).
- Use `PascalCase` for classes, dataclasses, and custom exceptions:
- Use `PascalCase` for type aliases: `MatchKey = Tuple[str, str, Optional[str]]` (`replay/matcher.py`).
- Prefix test-double classes with a leading underscore: `_FakeImpl`, `_FakePage`, `_FakeFrame`, `_FakeRequest`, `_FakeResponse` (`test_recorder_unit.py`), `_FakeRoute` (`test_replay_foundation.py`). In `tests/`, plain `FakeLLM` (`tests/test_agent_loop.py`) is also used.

## Code Style

- No automated formatter is configured (no `black`, `ruff`, `isort`, or `flake8` config files exist in the repo, and none of these tools are installed in the Python 3.12.10 environment).
- Follow PEP 8 with 4-space indentation.
- Line endings are split by subsystem:
- Use ASCII section-banner comments in longer files:
- Quote style: double quotes `"` are dominant across `replay/`, `gemini_code/`, `config.py`, `browser_manager.py`, `storage.py`, `gui.py`, and `main.py`. `resource_classifier.py` mixes single quotes for MIME literals.
- No linter config (`pyproject.toml` only defines `[build-system]`, `[project]`, `[project.scripts]`, and `[tool.setuptools]` for the `gcode` package).
- Manual `# noqa: E402` appears in `record_cli.py` where `import config` must execute before late imports.
- `# pragma: no cover` appears occasionally (e.g., `gemini_code/agent.py`).
- Three distinct eras coexist; follow the modern convention for new files:

## Import Organization

- Root modules import sibling modules directly as top-level names: `from config import config`, `from models import TransactionState`, `from storage import StorageManager`, `from network_recorder import NetworkRecorder`, `from resource_classifier import determine_extension`.
- `replay/` uses absolute package imports: `from replay.errors import ReplayFatal`, `from replay.loader import RecordingLoader`, `from replay.matcher import RequestMatcher`.
- `gemini_code/` uses package-relative imports: `from . import prompts`, `from .config import Settings`, `from .protocol import ToolCall, parse_tool_calls`, `from .tools import NeedsApproval, ToolBox, ToolResult`.
- None configured. Entry points and tests manually prepend the repository root when run as scripts:
- `config.py` exports a module-level singleton `config = AppConfig()`.
- Scripts that override config (e.g., `record_cli.py`) mutate `config.config.*` **before** importing `storage`, `network_recorder`, or `browser_manager`, because modules capture the singleton at import time.

## Error Handling

- **Replay engine (`replay/errors.py`) — structured exception hierarchy (preferred pattern for deterministic subsystems):**
- **Agent (`gemini_code/`) — result objects and control exceptions:**
- **Legacy recorder modules (`browser_manager.py`, `network_recorder.py`, `storage.py`) — broad defensive catching:**
- **CLI exit codes:**

## Logging

- Instantiate module loggers with `logger = logging.getLogger(__name__)` (`storage.py`, `network_recorder.py`, `browser_manager.py`, `gui.py`, `replay/coordinator.py`, `replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/pages.py`, `replay/session.py`). Exception: `main.py` uses `logging.getLogger("main")`.
- Configure `logging.basicConfig(...)` only in top-level entry points (`main.py` writes to `application.log` at `INFO`; `replay_cli.py` logs to stderr with `--log-level`).
- **Formatting style:**
- **CLI stdout/stderr separation:**
- In `browser_manager.py`, avoid adding `print()` calls (3 exist in legacy code); use `logger` or push state dicts onto `self.gui_msg_queue`.

## Comments

- Explain **why** invariants and non-obvious behavior exist, especially concurrency/lifecycle rules:
- Explicitly list forbidden anti-patterns in design-critical module docstrings (see `replay/matcher.py` "Explicitly forbidden" block).
- **Module docstrings:** Required in `replay/*.py`, `gemini_code/*.py`, `record_cli.py`, and `replay_cli.py`. Include CLI usage/options/exit codes in CLI scripts and design constraints/layout in engine modules.
- **Class/function docstrings:**

## Function Design

- Prefer focused, single-responsibility functions in `replay/` (`_normalise_url`, `_body_sha256`, `_make_key`, `_parse_line`) and `gemini_code/protocol.py` (`_clean_body`, `_loads`, `_coerce_args`, `_normalize`, `_try_block`).
- Legacy core classes (`BrowserManager` at ~950 lines, `NetworkRecorder` at ~1017 lines, `ToolBox` in `gemini_code/tools.py` at ~826 lines) hold large handler methods. Avoid growing them further — extract cohesive helper functions or dataclasses.
- Use keyword-only parameters (`*`) for optional flags and disambiguation in `replay/`:
- Use `@dataclass` with `field(default_factory=...)` for structured state and records instead of loose dicts (`models.py`, `config.py`, `network_recorder.py`, `gemini_code/config.py`, `gemini_code/protocol.py`, `gemini_code/tools.py`).
- Provide `.to_dict(self) -> dict` returning `asdict(self)` on serialized records in `models.py` (with explicit nested conversion where needed, e.g., `WebSocketState.to_dict`).
- Return `Optional[T]` / `T | None` on lookup/helper failures in `config.py`, `browser_manager.py`, `gemini_code/auth.py`, and `replay/matcher.py`.
- Return generators (`Iterator[dict]`) for streaming IO in `replay/loader.py` instead of materializing full manifests in memory.
- Return `ToolResult` dataclass instances from all agent tools (`gemini_code/tools.py`).

## Module Design

- Use `__all__` in package entry points that define a public API: `gemini_code/__init__.py` defines `__all__ = ["__version__", "main"]`.
- `replay/__init__.py` is documentation-only and does not re-export submodules — import directly from the specific submodule (e.g., `from replay.session import ReplaySession`).
- Most root modules rely on default module exports without `__all__`.
- Do not create barrel re-export files. Keep `replay/__init__.py` thin (docstring only) and `gemini_code/__init__.py` limited to `__version__` and lazy `main()` wrapper to avoid slow or side-effecting imports at package load time.
- Guard shared mutable state inside `StorageManager` (`storage.py`) and `FrameRegistry` (`network_recorder.py`) with `threading.RLock()`.
- Communicate between `BrowserManager` (background `threading.Thread`, `daemon = True`) and UI/CLI consumers exclusively via `queue.Queue` instances (`gui_msg_queue`, `command_queue`, `gui_queue`), never touching Tkinter widgets from the browser thread.
- Keep `replay/` single-threaded by design (see `replay/coordinator.py` docstring).

<!-- GSD:conventions-end -->

<!-- GSD:architecture-start source:ARCHITECTURE.md -->

## Architecture

## System Overview

```text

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
- Depends on: `gemini-webapi`, `playwright` (only inside `gemini_code/auth.py` for cookie capture). Zero imports from `browser_manager.py`, `network_recorder.py`, `storage.py`, or `replay/`.
- Used by: `gcode` CLI users and `tests/`.

### 7. Vendored Browser Extension

- Purpose: Optional Cookie-Editor v1.13.0 MV3 extension loaded into isolated persistent Chromium profiles when `config.extension_path` is set.
- Location: `extensions/cookie-editor/`
- Depends on: Chrome Extension Manifest V3 APIs (`cookies`, `tabs`, `storage`, `sidePanel`).
- Used by: `config.py:_default_extension_path()` -> `browser_manager.py` launch args (`--load-extension`).

## Data Flow

### Primary Request Path (Recording)

### Secondary Flow: Main Chrome CDP Attachment (`main_chrome` mode)

### Secondary Flow: Deterministic Replay Path (`replay/`)

### Secondary Flow: DOM, Navigation, Interaction, Mutation & WebSocket Capture

- **Navigations:** CDP `Page.frameNavigated` and `Page.navigatedWithinDocument` enqueue commands processed in `_drain_commands()` -> `_handle_navigation_event()`, saving `navigation.jsonl` / `navigation_log.txt`, correlating `loaderId` via `loader_to_seq`, and queuing a DOM snapshot (`browser_manager.py:648-650`, `688-747`).
- **DOM snapshots:** `capture_frame_dom()` clones `document.documentElement` off-DOM, syncs `input`/`textarea`/`select` live values onto the clone, encodes UTF-8, and writes `dom/<page_id>/<frame_id>/<seq>.html` + `dom.jsonl` (`browser_manager.py:765-822`).
- **Interactions & mutations:** Exposed bindings (`record_interaction`, `record_mutation`) enqueue work onto `command_queue`. Interactions attach `frame_target_chain` (ordered iframe node IDs from WeakMap `__recorder_getNodeId` or fallback `data-r-id` for OOPIF-safe replay) and persist to `interaction.jsonl` / `interaction_log.txt`; mutations persist to `mutations.jsonl` (`browser_manager.py:868-1018`).
- **Downloads:** `page.on("download")` records metadata only (`path="UNSAVED_METADATA_ONLY"`) to `downloads.jsonl` to avoid blocking the Playwright sync event loop (`browser_manager.py:837-866`).
- **WebSockets:** CDP `Network.webSocket*` events call `NetworkRecorder.attach_cdp_websocket*()`, saving connection lifecycle rows and frame payloads (>=1000 bytes text or any binary saved to `websocket/<ws_id>/<seq>.{txt,bin}`) to `websocket.jsonl` / `websocket_log.txt` (`browser_manager.py:642-647`, `network_recorder.py:1003-1137`).

### Secondary Flow: `gemini_code` Agent Loop

- Recorder: Global mutable `config` singleton (`config.py`), `RLock`-protected dicts inside `NetworkRecorder` and `StorageManager`, cross-thread `queue.Queue` channels (`gui_queue`, `gui_msg_queue`, `command_queue`).
- Replay: Self-contained per-`ReplaySession` instances (`matcher._pool`, `page_manager._pages`, `coordinator._completed`, `_fatal_mismatches`, `_warnings`).
- `gemini_code`: Per-run `Settings`, `Session` persisted as JSON in `~/.gemini_code/sessions/`, `auto_approve` set in memory on `Agent`, `todos` state on `ToolBox`.

## Key Abstractions

- Purpose: Match CDP `Network.responseReceived` and Playwright `response`/`requestfinished` events without guessing via FIFO order.
- Examples: `compute_cdp_timing_fingerprint()`, `compute_pw_timing_fingerprint()`, `PendingCDPRecord`, `PendingPWRecord`.
- Pattern: Two-stage pending isolation + exact 6-milestone timing key lookup under `self.lock`. Note: collisions are tracked in `self.counters["fingerprint_collisions"]`.
- Purpose: Map Playwright `Frame` internal `_guid` values to CDP `frameId` strings, scoped per `page_id` for leak-free cleanup on page close.
- Examples: `FrameRegistry` (`map_frame`, `remove_frame`, `handle_page_close`, `get_cdp_frame_id`).
- Pattern: Thread-safe bidirectional page-indexed registry.
- Purpose: Assign stable element IDs for mutations, interactions, and iframe chains without mutating live DOM attributes.
- Examples: JS `WeakMap` (`nodeIds`) exposed via `window.__recorder_getNodeId`, consumed by `_build_frame_target_chain()`.
- Pattern: Injected init script + WeakMap registry.
- Purpose: Decouple recording from replay with append-only, crash-tolerant manifests and SHA-256-verified external binary files.
- Examples: `StorageManager.finalize_transaction()`, `RecordingLoader._stream_jsonl()`, `RecordingLoader.load_body()`.
- Pattern: Append-only JSONL + content-verified sidecar binary storage.
- Purpose: Make every mismatch explicit with severity (`FATAL` vs `WARNING`) and structured keyword context (`ctx`).
- Examples: `UnexpectedRequest`, `RequestMismatch`, `MissingBinaryBody`, `CorruptBinaryBody`, `MissingPage`, `ReplaySequenceMismatch`, `UnsupportedReplayFeature`.
- Pattern: Exception hierarchy with contextual `__str__`.
- Purpose: Enable structured tool calling over Gemini web text streams with safety approval gates.
- Examples: `ToolCall`, `ParseResult`, `ToolSpec`, `ToolResult`, `NeedsApproval`, `ToolBox`.
- Pattern: Command pattern + lenient parser + exception-based permission gate.

## Entry Points

- Location: `main.py` -> `gui.py:AppGUI`
- Triggers: `python main.py`
- Responsibilities: Check Playwright availability, configure `application.log`, launch Tkinter event loop, manage browser & recording lifecycle.
- Location: `record_cli.py:main()`
- Triggers: `python record_cli.py --url <URL> [--output-dir] [--duration] [--headed] [--main-chrome] [--no-cdp] [--no-dom] [--no-interactions]`
- Responsibilities: Patch global `config`, wait for `READY` state (120 s timeout for `main_chrome`, 30 s for `isolated`), sleep `--duration`, finalize capture, print capture path to stdout.
- Location: `replay_cli.py:main()`
- Triggers: `python replay_cli.py <capture_dir> [--headed] [--non-strict] [--log-level]`
- Responsibilities: Run `ReplaySession`, print `ReplayResult`, return `0`/`1`/`2`.
- Location: `gemini_code/cli.py:main()` (invoked via `python -m gemini_code`, `python gcode.py`, `gcode.cmd`, or installed `gcode` script from `pyproject.toml`)
- Triggers: Interactive REPL, one-shot `-p`, or subcommands `auth`, `models`, `sessions`.
- Responsibilities: Manage Gemini web cookies, connect `GeminiWebLLM`, run `Agent` loop.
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

### Speculative / FIFO Correlation (Historically Avoided, Watch RequestMatcher)

### Double Streaming Pass & Unused Coordinator Hook in Replay

### Stale CLI / Schema Documentation

### Root-Level Scratch / Patch Script Clutter

## Error Handling

- **Recorder defensive isolation:** `browser_manager.py`, `network_recorder.py`, and `storage.py` catch exceptions around Playwright body reads, CDP session attachment, DOM snapshot evaluation, and file writes, logging via `logging.getLogger(__name__)` and marking records with explicit error strings (`"Body unavailable"`, `"INCOMPLETE (Page Closed)"`, `"INCOMPLETE (CDP-only: ...)"`).
- **Recorder fatal startup propagation:** `BrowserManager.run()` catches top-level exceptions, emits `{"type": "STATE", "state": "ERROR", "error": str(e)}`, and always emits `CLOSED` in `finally`.
- **Replay typed error hierarchy:** Every replay failure derives from `ReplayFatal` or `ReplayWarning` (`replay/errors.py`). `NetworkInterceptor` delegates fatal mismatches to `ReplaySession._on_mismatch()`, which logs `[REPLAY FATAL]` and appends to `_fatal_mismatches`.
- **Replay crash tolerance:** `RecordingLoader._stream_jsonl()` tolerates a truncated/malformed final JSONL line (logging a warning), while raising `RecordingCorruption` on any malformed non-final line.
- **`gemini_code` typed boundaries:** `AuthRequired` and `LLMError` (`gemini_code/llm.py`) separate session expiration from transport failures with automatic retries; `NeedsApproval` (`gemini_code/tools.py`) implements interactive permission control flow.

## Cross-Cutting Concerns

- Core recorder: Python stdlib `logging`. `main.py` configures `basicConfig(level=INFO, filename="application.log")`. `record_cli.py` writes status messages to `stderr` so `stdout` carries only the capture directory path. `browser_manager.py` still contains a few `print("DEBUG: ...")` calls.
- Replay: `replay_cli.py` configures `logging.basicConfig` with `--log-level` (default `INFO`).
- `gemini_code`: Writes error logs to `~/.gemini_code/gcode.log` (`gemini_code/cli.py:_setup_logging()`).
- Recorder: `config.max_resource_size` (100 MB) and `config.max_dom_snapshot_size` (50 MB) guard memory/disk usage. `resource_classifier.py` sanitizes extensions. `NetworkRecorder._finalize_txn()` enforces single-write idempotency.
- Replay: `RecordingLoader._validate_sequence()` enforces positive integer `sequence`. `RecordingLoader.load_body()` verifies optional SHA-256 and exact byte size. `RequestMatcher` rejects mismatched or ambiguous request bodies with `RequestMismatch`.
- `gemini_code`: `tools.py` blocks destructive shell patterns unless `allow_dangerous` is set, marks `.env`/key/credential files as sensitive, keeps `.git` read-only, and blocks private/local addresses in `fetch_url`.
- Recorder: Does not perform auth itself; `main_chrome` mode attaches to the user's real Chrome profile (via Chrome remote debugging approval) and filters exported `context_cookies` to `recorded_hosts` only. Warning labels in `main.py` and `README.md` remind users that captures contain cookies, tokens, and passwords.
- `gemini_code`: Stores Google session cookies in `~/.gemini_code/cookies.json` (with rotation cache in `~/.gemini_code/cache/`). Never commits credentials into the repo.

<!-- GSD:architecture-end -->

<!-- GSD:skills-start source:skills/ -->

## Project Skills

No project skills found. Add skills to any of: `.agents/skills/`, `.agents/skills/`, `.cursor/skills/`, `.github/skills/`, or `.codex/skills/` with a `SKILL.md` index file.
<!-- GSD:skills-end -->

<!-- GSD:workflow-start source:GSD defaults -->

## GSD Workflow Enforcement

Before using Edit, Write, or other file-changing tools, start work through a GSD command so planning artifacts and execution context stay in sync.

Use these entry points:
- `/gsd-fast` for a trivial task inline, with no subagents and no PLAN.md
- `/gsd-quick` for small fixes, doc updates, and ad-hoc tasks
- `/gsd-debug` for investigation and bug fixing
- `/gsd-execute-phase` for planned phase work

Do not make direct repo edits outside a GSD workflow unless the user explicitly asks to bypass it.
<!-- GSD:workflow-end -->

<!-- GSD:profile-start -->

## Developer Profile

> Profile not yet configured. Run `/gsd-profile-user` to generate your developer profile.
> This section is managed by `generate-claude-profile` -- do not edit manually.
<!-- GSD:profile-end -->
