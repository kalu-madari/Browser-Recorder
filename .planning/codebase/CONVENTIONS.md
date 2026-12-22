---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
# Coding Conventions

**Analysis Date:** 2026-12-22

## Naming Patterns

**Files:**
- Use `snake_case.py` for all Python modules, CLIs, and scripts: `browser_manager.py`, `network_recorder.py`, `resource_classifier.py`, `record_cli.py`, `replay_cli.py`.
- Use short single-word `snake_case.py` module names inside packages: `replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/pages.py`, `replay/coordinator.py`, `replay/errors.py`, `replay/session.py`, and `gemini_code/agent.py`, `gemini_code/auth.py`, `gemini_code/cli.py`, `gemini_code/config.py`, `gemini_code/llm.py`, `gemini_code/prompts.py`, `gemini_code/protocol.py`, `gemini_code/session.py`, `gemini_code/tools.py`, `gemini_code/ui.py`.
- Use `test_<topic>.py` for both standalone root test scripts (`test_integration.py`, `test_frame_chain.py`, `test_recorder_unit.py`) and `tests/` unittest modules (`tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`).
- Keep one-off maintenance scripts (`patch_*.py`, `fix_*.py`, `debug_*.py`, `make_*.py`) out of version control — `.gitignore` explicitly excludes them.

**Functions:**
- Use `snake_case` for functions and methods across all three codebases: `determine_extension()` (`resource_classifier.py`), `compute_cdp_timing_fingerprint()` (`network_recorder.py`), `find_chrome_executable()` (`config.py`), `parse_tool_calls()` (`gemini_code/protocol.py`), `load_settings()` (`gemini_code/config.py`).
- Prefix module-private helpers and internal methods with a single leading underscore: `_default_extension_path()` (`config.py`), `_read_devtools_active_port()` (`browser_manager.py`), `_stream_jsonl()` and `_parse_line()` (`replay/loader.py`), `_normalise_url()` and `_make_key()` (`replay/matcher.py`), `_clean_body()` and `_normalize()` (`gemini_code/protocol.py`), `_execute_one()` (`gemini_code/agent.py`).
- Note spelling consistency: `replay/` uses British spelling (`_normalise_url` in `replay/matcher.py`), while `gemini_code/` uses American spelling (`_norm_cookie`, `_normalize` in `gemini_code/auth.py` and `gemini_code/protocol.py`). Match the surrounding module.

**Variables:**
- Use `snake_case` for local variables, instance attributes, and function parameters.
- Use `UPPER_SNAKE_CASE` for module-level constants: `_HERE` (`config.py`), `_BYPASS_PREFIXES` and `_ABORT_CODE` (`replay/network.py`), `APP_NAME`, `DEFAULT_MODEL`, `CONFIG_VERSION`, `DEFAULT_IGNORES` (`gemini_code/config.py`), `XML_RE`, `FENCE_RE`, `NAME_KEYS`, `ARGS_KEYS` (`gemini_code/protocol.py`), `AUTH_COOKIES` (`gemini_code/auth.py`), `SENSITIVE_RE`, `DANGEROUS_PATTERNS`, `BINARY_SUFFIXES`, `TEXT_SUFFIXES` (`gemini_code/tools.py`).
- Prefix internal/private instance attributes with a single underscore: `self._cdp_attached`, `self._opened_own_page` (`browser_manager.py`); `self._completed`, `self._max_completed`, `self._expected_sequences` (`replay/coordinator.py`); `self._pool` (`replay/matcher.py`); `self._fatal_mismatches`, `self._warnings`, `self._playwright` (`replay/session.py`); `self._specs` (`gemini_code/agent.py`).

**Types:**
- Use `PascalCase` for classes, dataclasses, and custom exceptions:
  - Recorder models (`models.py`): `WebSocketFrame`, `WebSocketState`, `ResourceRecord`, `TransactionState`, `GUIEvent`, `DOMSnapshotRecord`, `NavigationRecord`, `InteractionRecord`, `MutationRecord`, `DownloadRecord`.
  - Replay engine (`replay/`): `ReplaySession`, `RecordingLoader`, `RequestMatcher`, `PageManager`, `SequenceCoordinator`, `NetworkInterceptor`, `ReplayFatal`, `ReplayWarning`, `RecordingCorruption`, `UnexpectedRequest`.
  - Agent (`gemini_code/`): `Settings`, `ToolCall`, `ParseResult`, `Agent`, `ToolBox`, `ToolResult`, `ToolSpec`, `NeedsApproval`.
- Use `PascalCase` for type aliases: `MatchKey = Tuple[str, str, Optional[str]]` (`replay/matcher.py`).
- Prefix test-double classes with a leading underscore: `_FakeImpl`, `_FakePage`, `_FakeFrame`, `_FakeRequest`, `_FakeResponse` (`test_recorder_unit.py`), `_FakeRoute` (`test_replay_foundation.py`). In `tests/`, plain `FakeLLM` (`tests/test_agent_loop.py`) is also used.

## Code Style

**Formatting:**
- No automated formatter is configured (no `black`, `ruff`, `isort`, or `flake8` config files exist in the repo, and none of these tools are installed in the Python 3.12.10 environment).
- Follow PEP 8 with 4-space indentation.
- Line endings are split by subsystem:
  - **LF** (preferred for all new code): `config.py`, `gui.py`, `main.py`, `record_cli.py`, `replay_cli.py`, `resource_classifier.py`, all of `replay/*.py`, all of `gemini_code/*.py`.
  - **CRLF** (legacy core modules — preserve line endings when making small edits to avoid noisy diffs): `browser_manager.py`, `models.py`, `network_recorder.py`, `storage.py`.
- Use ASCII section-banner comments in longer files:
  - In `replay/*.py` and `record_cli.py`:
    ```python
    # ---------------------------------------------------------------------------
    # Section name
    # ---------------------------------------------------------------------------
    ```
  - In class method groups inside `replay/coordinator.py`:
    ```python
    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #
    ```
  - In `gemini_code/*.py`:
    ```python
    # ------------------------------------------------------------------ tools
    ```
- Quote style: double quotes `"` are dominant across `replay/`, `gemini_code/`, `config.py`, `browser_manager.py`, `storage.py`, `gui.py`, and `main.py`. `resource_classifier.py` mixes single quotes for MIME literals.

**Linting:**
- No linter config (`pyproject.toml` only defines `[build-system]`, `[project]`, `[project.scripts]`, and `[tool.setuptools]` for the `gcode` package).
- Manual `# noqa: E402` appears in `record_cli.py` where `import config` must execute before late imports.
- `# pragma: no cover` appears occasionally (e.g., `gemini_code/agent.py`).

**Typing:**
- Three distinct eras coexist; follow the modern convention for new files:
  - **`gemini_code/*.py` (Python 3.10+ modern style — follow for new modules):** Always start with `from __future__ import annotations`, use PEP 604 unions (`str | None`), built-in generics (`list[str]`, `dict[str, Any]`, `tuple[str, bool, str]`, `set[str]`), and `pathlib.Path`.
  - **`replay/*.py` and `replay_cli.py`:** Always start with `from __future__ import annotations`, use `typing` generics (`Optional[...]`, `Dict[...]`, `List[...]`, `Tuple[...]`, `Iterator[...]`), and keyword-only arguments (`*, label: str`, `*, headless: bool = True, strict: bool = True`).
  - **Root recorder modules (`browser_manager.py`, `storage.py`, `gui.py`, `main.py`, `config.py`, `models.py`, `network_recorder.py`):** Omit `from __future__ import annotations`; mix `Optional[...]`/`Dict[...]` annotations with untyped method signatures (e.g., `StorageManager.get_next_dom_snapshot_id(self, page_id, frame_id)` in `storage.py`). Use `os.path` rather than `pathlib.Path`.

## Import Organization

**Order (in `replay/` and `gemini_code/`):**
1. Module docstring
2. `from __future__ import annotations`
3. Standard library imports (alphabetical)
4. Third-party imports (if any; optional imports guarded with `try/except ImportError`, e.g., `playwright_stealth` in `browser_manager.py` and `winreg` in `config.py`)
5. Local / package imports

**Package Import Style:**
- Root modules import sibling modules directly as top-level names: `from config import config`, `from models import TransactionState`, `from storage import StorageManager`, `from network_recorder import NetworkRecorder`, `from resource_classifier import determine_extension`.
- `replay/` uses absolute package imports: `from replay.errors import ReplayFatal`, `from replay.loader import RecordingLoader`, `from replay.matcher import RequestMatcher`.
- `gemini_code/` uses package-relative imports: `from . import prompts`, `from .config import Settings`, `from .protocol import ToolCall, parse_tool_calls`, `from .tools import NeedsApproval, ToolBox, ToolResult`.

**Path Aliases:**
- None configured. Entry points and tests manually prepend the repository root when run as scripts:
  - `sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))` (`replay_cli.py`, `test_replay_foundation.py`, `test_integration.py`).
  - `sys.path.insert(0, str(Path(__file__).resolve().parents[1]))` (`tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`).

**Config Mutation Ordering:**
- `config.py` exports a module-level singleton `config = AppConfig()`.
- Scripts that override config (e.g., `record_cli.py`) mutate `config.config.*` **before** importing `storage`, `network_recorder`, or `browser_manager`, because modules capture the singleton at import time.

## Error Handling

**Patterns:**
- **Replay engine (`replay/errors.py`) — structured exception hierarchy (preferred pattern for deterministic subsystems):**
  - Base classes `ReplayFatal(Exception)` (`severity = "FATAL"`) and `ReplayWarning(Exception)` (`severity = "WARNING"`), both storing `self.message` and structured `self.ctx = ctx` keyword arguments formatted in `__str__`.
  - Never silently swallow a `ReplayFatal`. Raise domain-specific subclasses (`RecordingLoadError`, `RecordingCorruption`, `MissingBinaryBody`, `CorruptBinaryBody`, `UnexpectedRequest`, `RequestMismatch`, `ReplaySequenceMismatch`) with diagnostic context:
    ```python
    raise RecordingCorruption(
        f"Malformed JSON on line {lineno} of {label}",
        path=path,
        lineno=lineno,
        detail=str(exc),
    )
    ```
  - Use `ReplaySession` mismatch callback (`on_mismatch`) to collect fatal errors and warnings rather than aborting inside Playwright route callbacks (`replay/network.py`, `replay/session.py`).
- **Agent (`gemini_code/`) — result objects and control exceptions:**
  - Tool executions return `ToolResult(ok: bool, output: str, display: str = "", meta: dict[str, Any] = ...)` instead of raising for expected user/IO errors (`gemini_code/tools.py`).
  - Raise `NeedsApproval(summary, diff=None, meta=None)` as control flow to pause execution for user confirmation (`gemini_code/tools.py`, handled in `gemini_code/agent.py`).
  - Catch narrow stdlib exception tuples where ignoring invalid external input: `except (OSError, ValueError):` (`gemini_code/config.py`), `except (TypeError, ValueError):` (`gemini_code/auth.py`), `except (UnicodeDecodeError, LookupError):` (`gemini_code/tools.py`).
- **Legacy recorder modules (`browser_manager.py`, `network_recorder.py`, `storage.py`) — broad defensive catching:**
  - High density of `except Exception as e:` handlers (23 in `browser_manager.py`, 16 in `storage.py`, 10 in `network_recorder.py`) that log and return `None`/`False` so browser/IO glitches do not crash the capture thread. When modifying these files, prefer narrowing exception types and preserving explicit error logging rather than adding silent `except Exception: pass` blocks.
- **CLI exit codes:**
  - `record_cli.py`: returns `0` on success, `1` on browser startup failure.
  - `replay_cli.py`: returns `0` on clean replay, `1` on fatal mismatches, `2` on invalid CLI arguments/missing capture directory.

## Logging

**Framework:** Standard library `logging` in the recorder and replay engine; direct UI/console output in `gemini_code/`.

**Patterns:**
- Instantiate module loggers with `logger = logging.getLogger(__name__)` (`storage.py`, `network_recorder.py`, `browser_manager.py`, `gui.py`, `replay/coordinator.py`, `replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/pages.py`, `replay/session.py`). Exception: `main.py` uses `logging.getLogger("main")`.
- Configure `logging.basicConfig(...)` only in top-level entry points (`main.py` writes to `application.log` at `INFO`; `replay_cli.py` logs to stderr with `--log-level`).
- **Formatting style:**
  - In `replay/*.py`, use lazy `%`-style formatting:
    ```python
    logger.debug(
        "SequenceCoordinator: %d sequences registered (max=%d)",
        len(sequences),
        max(sequences) if sequences else 0,
    )
    ```
  - In legacy root modules (`storage.py`, `browser_manager.py`, `network_recorder.py`), f-strings are common (`logger.error(f"Failed to save resource {filename}: {e}")`). Prefer lazy `%`-style in new code.
- **CLI stdout/stderr separation:**
  - `record_cli.py` reserves `stdout` exclusively for the resulting capture directory path (for script/agent consumption) and sends all status/error messages to `stderr` (`print(..., file=sys.stderr)`).
  - `gemini_code/` routes user-facing output through `gemini_code/ui.py` (`UI.write`, `UI.line`, `UI.info`, `UI.confirm`, `UI.tool_start`); `gemini_code/agent.py` does not call `print()`. `gemini_code/auth.py` (7 calls) and `gemini_code/cli.py` (17 calls) use `print()` for CLI output.
- In `browser_manager.py`, avoid adding `print()` calls (3 exist in legacy code); use `logger` or push state dicts onto `self.gui_msg_queue`.

## Comments

**When to Comment:**
- Explain **why** invariants and non-obvious behavior exist, especially concurrency/lifecycle rules:
  - Why `PendingCDPRecord` and `PendingPWRecord` stay isolated until timing fingerprint matching (`network_recorder.py`).
  - Why strict-sequential buffering was removed in `StorageManager.__init__` (`storage.py`).
  - Why `frame_target_chain` avoids relying on CDP `frame_id` for OOPIF replay (`models.py`).
  - Why trailing malformed JSONL lines are tolerated in `_stream_jsonl` (`replay/loader.py`).
  - Why `GEMINI_COOKIE_PATH` is set before loading `gemini-webapi` (`gemini_code/config.py`).
- Explicitly list forbidden anti-patterns in design-critical module docstrings (see `replay/matcher.py` "Explicitly forbidden" block).

**Docstrings:**
- **Module docstrings:** Required in `replay/*.py`, `gemini_code/*.py`, `record_cli.py`, and `replay_cli.py`. Include CLI usage/options/exit codes in CLI scripts and design constraints/layout in engine modules.
- **Class/function docstrings:**
  - `replay/*.py` uses NumPy-style parameter sections (`Parameters\n----------`) on core classes like `NetworkInterceptor` and `ReplaySession`, plus concise triple-quoted docstrings on helpers.
  - `gemini_code/*.py` uses concise single-line triple-quoted docstrings.
  - Legacy root files (`browser_manager.py`, `storage.py`, `gui.py`, `resource_classifier.py`, `config.py`, `models.py`) largely omit docstrings except on newer helpers (e.g., `PendingCDPRecord`, `compute_cdp_timing_fingerprint` in `network_recorder.py`; `_read_devtools_active_port` in `browser_manager.py`). Add docstrings on all new public functions and classes.

## Function Design

**Size:**
- Prefer focused, single-responsibility functions in `replay/` (`_normalise_url`, `_body_sha256`, `_make_key`, `_parse_line`) and `gemini_code/protocol.py` (`_clean_body`, `_loads`, `_coerce_args`, `_normalize`, `_try_block`).
- Legacy core classes (`BrowserManager` at ~950 lines, `NetworkRecorder` at ~1017 lines, `ToolBox` in `gemini_code/tools.py` at ~826 lines) hold large handler methods. Avoid growing them further — extract cohesive helper functions or dataclasses.

**Parameters:**
- Use keyword-only parameters (`*`) for optional flags and disambiguation in `replay/`:
  ```python
  def __init__(self, capture_dir: str, *, headless: bool = True, strict: bool = True):
  def _stream_jsonl(path: str, *, label: str) -> Iterator[dict]:
  ```
- Use `@dataclass` with `field(default_factory=...)` for structured state and records instead of loose dicts (`models.py`, `config.py`, `network_recorder.py`, `gemini_code/config.py`, `gemini_code/protocol.py`, `gemini_code/tools.py`).
- Provide `.to_dict(self) -> dict` returning `asdict(self)` on serialized records in `models.py` (with explicit nested conversion where needed, e.g., `WebSocketState.to_dict`).

**Return Values:**
- Return `Optional[T]` / `T | None` on lookup/helper failures in `config.py`, `browser_manager.py`, `gemini_code/auth.py`, and `replay/matcher.py`.
- Return generators (`Iterator[dict]`) for streaming IO in `replay/loader.py` instead of materializing full manifests in memory.
- Return `ToolResult` dataclass instances from all agent tools (`gemini_code/tools.py`).

## Module Design

**Exports:**
- Use `__all__` in package entry points that define a public API: `gemini_code/__init__.py` defines `__all__ = ["__version__", "main"]`.
- `replay/__init__.py` is documentation-only and does not re-export submodules — import directly from the specific submodule (e.g., `from replay.session import ReplaySession`).
- Most root modules rely on default module exports without `__all__`.

**Barrel Files:**
- Do not create barrel re-export files. Keep `replay/__init__.py` thin (docstring only) and `gemini_code/__init__.py` limited to `__version__` and lazy `main()` wrapper to avoid slow or side-effecting imports at package load time.

**Concurrency & Global State:**
- Guard shared mutable state inside `StorageManager` (`storage.py`) and `FrameRegistry` (`network_recorder.py`) with `threading.RLock()`.
- Communicate between `BrowserManager` (background `threading.Thread`, `daemon = True`) and UI/CLI consumers exclusively via `queue.Queue` instances (`gui_msg_queue`, `command_queue`, `gui_queue`), never touching Tkinter widgets from the browser thread.
- Keep `replay/` single-threaded by design (see `replay/coordinator.py` docstring).

---

*Convention analysis: 2026-12-22*
