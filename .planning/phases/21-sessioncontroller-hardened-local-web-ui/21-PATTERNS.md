# Phase 21: `SessionController` & Hardened Local Web UI - Pattern Map

**Mapped:** 2026-12-25
**Files analyzed:** 24 (18 new, 3 modified, 1 preserved-with-read-only-hook, 6 new tests — note `browser_manager.py` counted under preserved/optional)
**Analogs found:** 17 / 24 (7 vanilla static web assets have no authored repo analog; see `## No Analog Found`)

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `session_controller.py` | controller / service | event-driven (queue pump + state machine) | `gui.py` | exact |
| `web_ui/__init__.py` | config / package entry | lazy loader | `replay/__init__.py` | exact |
| `web_ui/security.py` | middleware / utility | request-response validation | `replay/loader.py` (`resolve_path`) + `resource_classifier.py` (`sanitize_filename_component`) | role-match |
| `web_ui/sse.py` | pub-sub hub | streaming (bounded fan-out) | `gui.py` (`_put_control` drop-oldest / lock-free snapshot) | partial |
| `web_ui/inspector.py` | service | file-I/O (read-only lazy bounded) | `har_exporter.py` + `screencast_exporter.py` | exact |
| `web_ui/launcher.py` | utility | subprocess / OS lifecycle | `config.py` (`find_chrome_executable`) + `screencast_exporter.py` (`shell=False` argv) | role-match |
| `web_ui/server.py` | controller / route | request-response + streaming (SSE) | `recorder_tests/test_resource_bounds.py` (`_BurstServer`) + `export_har_cli.py` (exit/error mapping) | partial |
| `web_ui/static/index.html` | view / shell | request-response (SPA bootstrap) | *(none — vendored `extensions/cookie-editor/` excluded)* | none |
| `web_ui/static/theme-init.js` | script / bootstrap | sync pre-paint init | *(none)* | none |
| `web_ui/static/theme.css` | config / styles | static asset | *(none)* | none |
| `web_ui/static/app.css` | config / styles | static asset | *(none)* | none |
| `web_ui/static/app.js` | controller / client | event-driven (`EventSource` + `fetch`) | *(none)* | none |
| `web_ui/static/views.js` | component | UI rendering (6 views) | *(none)* | none |
| `web_ui/static/inspector.js` | component | UI rendering (4 tabs + waterfall) | *(none)* | none |
| `config.py` *(modify)* | config | lookup / discovery | `config.py` (self) | exact |
| `persistence_worker.py` *(modify)* | service / worker | batch / FIFO queue | `persistence_worker.py` (self) | exact |
| `browser_manager.py` *(read-only contract)* | service / browser thread | event-driven | `browser_manager.py` (self) | exact |
| `main.py` *(modify)* | entry point / CLI | request-response (startup dispatch) | `export_har_cli.py` (`argparse` + exit codes) + `main.py` (self) | exact |
| `recorder_tests/test_session_controller.py` | test (unit) | event-driven | `recorder_tests/test_gui_async_ux.py` + `recorder_tests/test_gui_v3_controls.py` | exact |
| `recorder_tests/test_web_ui_security.py` | test (unit) | request-response | `recorder_tests/test_replay_loader.py` (path containment) | role-match |
| `recorder_tests/test_web_ui_api.py` | test (unit) | request-response + streaming | `recorder_tests/test_gui_v3_controls.py` + `recorder_tests/test_resource_bounds.py` | role-match |
| `recorder_tests/test_web_ui_launcher.py` | test (unit) | subprocess / mocked OS | `recorder_tests/test_record_cli_contract.py` | role-match |
| `recorder_tests/test_web_ui_integration.py` | test (integration) | browser E2E (`@pytest.mark.integration`) | `recorder_tests/test_pure_cdp_mode.py` + `recorder_tests/test_resource_bounds.py` | role-match |
| `recorder_tests/test_main_entrypoint.py` | test (unit) | CLI dispatch | `recorder_tests/test_record_cli_contract.py` | exact |

> **Tracked-source gate verified:** Every analog listed above was confirmed git-tracked via `git ls-files`. Zero gitignored or vendored mirror paths are used.

---

## Pattern Assignments

### `session_controller.py` (controller / service, event-driven)

**Analog:** `gui.py` (preserved untouched for `--tk` and Tk contract tests)

**Imports pattern** (`gui.py:3-18`):
```python
from collections import deque
import queue
import os
import threading
import time
from dataclasses import replace
from typing import Dict, Optional
from browser_manager import BrowserManager
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager
from config import AppConfig, config
from har_exporter import export_capture_to_har
import logging
from models import CaptureState, GUIEvent

logger = logging.getLogger(__name__)
```

**Core pattern — Terminal-preserving control queue** (`gui.py:38-46`, `81-118`):
```python
_TERMINAL_CONTROL_STATES = (
    "ERROR",
    "CLOSED",
    "RECORDING_STOPPED",
    "NEW_SESSION_READY",
    "READY_TO_DESTROY",
    "HAR_EXPORT_DONE",
    "HAR_EXPORT_ERROR",
)

def _put_control(
    control_q: Optional[queue.Queue],
    msg: dict,
    *,
    fallback_deque: Optional[deque] = None,
    fallback_lock: Optional[threading.Lock] = None,
    control_lock: Optional[threading.Lock] = None,
) -> bool:
    """Non-blocking emit onto bounded control_queue; preserves terminal states."""
    if control_q is None:
        return False
    try:
        control_q.put_nowait(msg)
        return True
    except queue.Full:
        # Drops oldest non-terminal item while preserving FIFO order.
        ...
```
Reuse `gui._put_control` directly (or mirror it verbatim) so `ERROR`, `CLOSED`, `RECORDING_STOPPED`, `NEW_SESSION_READY`, `HAR_EXPORT_DONE`, and `HAR_EXPORT_ERROR` are never dropped under queue pressure.

**Core pattern — Async lifecycle workers & session generation guard** (`gui.py:594-629`, `631-935`):
- `launch_browser()`: guards `self._stopping or self._resetting_session or self._closing`, increments `self._session_gen += 1`, drains stale `gui_msg_queue` (`maxsize=256`) and `gui_queue` (`maxsize=4096`), constructs `StorageManager(base_dir, cfg=self.cfg)`, `NetworkRecorder(self.storage, self.gui_queue, cfg=self.cfg)`, and `BrowserManager(self.recorder, self.gui_msg_queue, browser_mode=selected_mode, cfg=self.cfg)`.
- `start_recording()`: if `self.recorder.state == CaptureState.SEALED`, verifies previous `persistence_worker` is not alive, creates new `StorageManager`, increments `self._session_gen`, calls `self.recorder.prepare_next_session(new_storage)`, then calls `browser_manager.apply_capabilities(new_storage)` and `self.recorder.start_recording()`.
  - **CRITICAL hook re-attachment:** `NetworkRecorder` instantiates `PersistenceWorker(storage, cfg=self.cfg)` inside BOTH `__init__` (`network_recorder.py:624`) AND `prepare_next_session()` (`network_recorder.py:1102`). `SessionController` MUST attach `recorder.persistence_worker.on_txn_finalized = self._on_txn_finalized` after BOTH initial construction AND every `prepare_next_session()`.
- `_begin_async_stop()`: runs `finalize_capture_session(recorder, browser_manager, storage, stop_browser=False)` on a daemon thread and emits `RECORDING_STOPPED` onto `gui_msg_queue`.
- `new_session()`: joins active `_stop_thread` (timeout `35.0`), runs `finalize_capture_session(..., stop_browser=True, join_timeout=30.0)` on a daemon thread, and emits `NEW_SESSION_READY`.
- `_start_har_export(src_dir, out_path)`: runs `export_capture_to_har(src_dir, out_path)` on a daemon thread and emits `HAR_EXPORT_DONE` / `HAR_EXPORT_ERROR`.

**Config mutation rule** (`gui.py:447-485`, enforced by `recorder_tests/test_config_honesty.py`):
```python
self.cfg = replace(self.cfg, **updates)
return self.cfg
```
Never mutate global `config.config` singleton inside `SessionController`.

**Live-code caveats to handle in `InspectorRingBuffer` (`maxlen=2000`):**
1. Strip/null `txn.post_data` on ingress — keep only metadata (`has_post_data`, `post_data_file`, `post_data_sha256`, `post_data_truncated`, `request_body_status`).
2. Compute `is_error = (event_type == "FAILED") or bool(txn.error) or (txn.status is not None and txn.status >= 400)` because `network_recorder.py` never emits `GUIEvent(type="FAILED")`.
3. Update `resource`, `body_status`, `post_data_file`, and `request_body_status` from the `on_txn_finalized` metadata callback fired by `PersistenceWorker`.

---

### `web_ui/__init__.py` (config / package entry, lazy loader)

**Analog:** `replay/__init__.py`

**Pattern** (`replay/__init__.py:1-12`):
Keep `web_ui/__init__.py` thin — module docstring plus a lazy `run_web_ui()` wrapper that imports `web_ui.server` inside the function body (no barrel re-exports, no side-effecting imports at package load time, consistent with `CONVENTIONS.md` and `gemini_code/__init__.py`). Use **LF** line endings.

---

### `web_ui/security.py` (middleware / utility, request-response validation)

**Analogs:** `replay/loader.py:327-376` (`resolve_path`) + `resource_classifier.py:25-39` (`sanitize_filename_component`)

**Path containment pattern — DO NOT hand-roll** (`replay/loader.py:327-376`):
```python
def resolve_path(self, relative_path: str) -> str:
    if not isinstance(relative_path, str) or not relative_path:
        raise RecordingCorruption("Invalid empty or non-string relative path", relative_path=relative_path)
    if "\x00" in relative_path:
        raise RecordingCorruption("Path contains null byte", relative_path=relative_path)
    if relative_path.startswith(("/", "\\")):
        raise RecordingCorruption("Absolute or UNC path is not allowed", relative_path=relative_path)
    if len(relative_path) >= 2 and relative_path[1] == ":":
        raise RecordingCorruption("Drive-qualified or drive-relative path is not allowed", relative_path=relative_path)
    if os.path.isabs(relative_path) or PureWindowsPath(relative_path).is_absolute():
        raise RecordingCorruption("Absolute path is not allowed", relative_path=relative_path)
    if ".." in relative_path.replace("\\", "/").split("/"):
        raise RecordingCorruption("Parent directory traversal ('..') is not allowed", relative_path=relative_path)
    candidate = (self._base_real / relative_path).resolve(strict=False)
    try:
        contained = candidate.is_relative_to(self._base_real)
    except ValueError:
        contained = False
    if not contained:
        raise RecordingCorruption("Path escapes capture directory", relative_path=relative_path, resolved=str(candidate))
    return str(candidate)
```
Pair `RecordingLoader(capture_dir).resolve_path(rel_path)` with an explicit subdir prefix allowlist (`resources/`, `request_bodies/`, `websocket/`, `screenshots/`, `screencast/`, `indexeddb/`, `cache_storage_bodies/`).

**Filename sanitization pattern** (`resource_classifier.py:25-39`):
```python
def sanitize_filename_component(value: str, fallback: str = "item", max_len: int = 80) -> str:
    if not isinstance(value, str):
        return fallback
    cleaned = value.strip(" .")
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", cleaned)
    cleaned = cleaned.strip(" .")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    stem = cleaned.split(".", 1)[0].upper()
    if stem in _WIN_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    cleaned = cleaned[:max_len].strip(" .")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned
```
Use `sanitize_filename_component()` for optional destination filenames in `POST /api/session/export-har`.

**Auth, Host, Origin, Sec-Fetch-Site & CSP requirements:** See `21-RESEARCH.md` Section 5 (`secrets.token_urlsafe(32)`, `hmac.compare_digest`, `HttpOnly; SameSite=Strict; Path=/`, `421` on wrong `Host`, `403` on bad `Origin`/`Sec-Fetch-Site`/non-JSON mutation, strict CSP with `script-src 'self'`).

---

### `web_ui/sse.py` (pub-sub hub, streaming)

**Analog:** `gui.py:81-118` (non-blocking bounded drop-oldest pattern)

**Core pattern:** Copy the non-blocking bounded-queue discipline from `gui._put_control`, adapted to fan-out:
- Maintain `self._clients: list[queue.Queue]` guarded by `self._lock = threading.Lock()`.
- Per-client bounded `queue.Queue(maxsize=512)`.
- Snapshot `queues = list(self._clients)` under lock, release lock **before** calling `put_nowait()` (zero locks held during socket I/O).
- On `queue.Full`: `q.get_nowait()` (drop oldest) and enqueue `("resync", "{}")` sentinel.
- Keepalive heartbeat `: ping\n\n` every `15` seconds so dead sockets terminate handler threads cleanly via `finally: hub.unsubscribe(q)`.

---

### `web_ui/inspector.py` (service, file-I/O)

**Analogs:** `har_exporter.py:1-90` + `screencast_exporter.py:195-205`

**Imports & read-only loader pattern** (`har_exporter.py:1-18`):
```python
from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List, Optional

from replay.loader import RecordingLoader
```

**Stream iteration & safe path resolution pattern** (`replay/loader.py:309-321`):
```python
def iter_optional_jsonl(self, filename: str, *, label: str) -> Iterator[dict]:
    path = self.resolve_path(filename)
    if not os.path.exists(path):
        return
    yield from _stream_jsonl(
        path,
        label=label,
        on_truncation=self._record_truncation,
    )
```
- Allowlist strictly the 14 stream names: `websocket`, `sse`, `workers`, `messaging`, `webrtc`, `cookies`, `web_storage`, `indexeddb`, `cache_storage`, `console`, `dialogs`, `screenshots`, `screencast`, `timing`.
- Reuse `_is_text_mime()` logic from `har_exporter.py:19-34` for MIME classification.
- Stateless open -> bounded read (`1 MiB` = `1_048_576` bytes preview cap, with `?download=1` streaming option) -> immediate close inside `with open(...)` for Windows `os.replace()` safety.
- Return `{"status": "pending", "body_status": "PENDING"}` (HTTP `202`) if ring buffer entry has `resource is None` and `body_status == "PENDING"` during live recording; if `SEALED`, fall back to lazy `manifest.jsonl` lookup.

---

### `web_ui/launcher.py` (utility, subprocess / OS lifecycle)

**Analogs:** `config.py:63-107` (`find_chrome_executable`) + `screencast_exporter.py:8-10, 80-90` (`shell=False` argv subprocess)

**Core pattern:**
- Use `subprocess.Popen(argv, shell=False, ...)` strictly with argv lists (on `win32`, pass `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP`).
- Fallback chain: `find_chrome_executable("chrome")` -> `find_chrome_executable("msedge")` -> discoverable Playwright Chromium binary -> `webbrowser.open(url)`.
- Launch with dedicated UI `--user-data-dir` (never `user_data/` or real Chrome profile), `--app={url}`, `--window-size=1360,860`, `--no-first-run`, `--no-default-browser-check`.
- **Windows handoff safety:** Never tie server shutdown to `Popen.wait()` returning (Chrome/Edge can absorb `--app=` into an existing process and exit `0` immediately).

---

### `web_ui/server.py` (controller / route, request-response + streaming)

**Analogs:** `recorder_tests/test_resource_bounds.py:869-875` (`ThreadingHTTPServer` subclass) + `export_har_cli.py:49-65` (structured exception-to-status mapping)

**Server subclass pattern** (`recorder_tests/test_resource_bounds.py:869-874`):
```python
class _BurstServer(ThreadingHTTPServer):
    # Windows loopback overflows stdlib's default backlog (5) under a 40-fetch burst.
    request_queue_size = 64

server = _BurstServer(("127.0.0.1", 0), _BurstHandler)
port = server.server_address[1]
```
For `LocalWebUIServer(ThreadingHTTPServer)`, ALSO set:
```python
allow_reuse_address = False  # Prevents Win32 SO_REUSEADDR port hijacking
daemon_threads = True        # Lingering SSE threads must not block exit
request_queue_size = 64      # Matches _BurstServer loopback tuning
```

**Error mapping pattern** (`export_har_cli.py:55-65`):
- `RecordingCorruption` / `ValueError` -> `400` / `403` JSON error
- `FileNotFoundError` / `MissingBinaryBody` -> `404` JSON error
- Settings mutation while recording/draining/stopping/resetting -> `409 Conflict`
- Missing/invalid auth token or cookie -> `401 Unauthorized`
- Bad `Host` header -> `421 Misdirected Request`
- Bad `Origin` / `Sec-Fetch-Site` / non-JSON mutation -> `403 Forbidden`
- Suppress verbose stdlib `log_message()` request logging so tokens/cookies/paths never leak to stderr/logs.

---

### `config.py` *(modify)* (config, lookup / discovery)

**Analog:** `config.py:63-107` (self)

**Exact lines to update** (preserve **LF** line endings; **do NOT add or remove any `AppConfig` dataclass fields**):
- `win32` branch (`config.py:69-72`): add `winreg` lookup for `SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe` mirroring the existing `chrome.exe` lookup (`config.py:77-88`).
- `darwin` branch (`config.py:92-99`): add `/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge` and `~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge` when `channel == "msedge"`.
- `linux` branch (`config.py:100-106`): check `("microsoft-edge", "microsoft-edge-stable")` when `channel == "msedge"`.
- Add `find_app_window_executable() -> str` helper using `find_chrome_executable("chrome")` then `find_chrome_executable("msedge")`.
- Leave `AppConfig` docstring/fields untouched until Phase 22 (`CLI-04`) to preserve `test_config_honesty.py` (`len(field_names) in (49, 51)`).

---

### `persistence_worker.py` *(modify)* (service / worker, batch / FIFO queue)

**Analog:** `persistence_worker.py:79-85`, `448-467` (self)

**Minimal additive change** (preserve **LF** line endings):
- Add optional keyword-only parameter `on_txn_finalized: Optional[Callable[[dict], None]] = None` on `PersistenceWorker.__init__` (stored as `self.on_txn_finalized = on_txn_finalized`). Default `None` keeps zero impact on all existing callers/tests.
- In `_execute_task("finalize_transaction")` immediately after `self.storage.finalize_transaction(txn)` (`persistence_worker.py:466`), **outside `self._cond`**, invoke callback with a metadata-only dict (`sequence`, `resource`, `body_status`, `post_data_file`, `request_body_status` — zero raw body bytes), wrapped in `try/except Exception` logging via `logger.debug(...)` so a UI callback error never kills the persistence thread.

---

### `browser_manager.py` *(preserved read-only contract)*

**Analog:** `browser_manager.py:814, 829-844` (self)

**Locked contract:**
- **Do NOT add keys to `get_stream_counters()`** — `recorder_tests/test_gui_v3_controls.py:25-38` asserts the exact 12-key set (`console`, `dialogs`, `web_storage`, `indexeddb`, `cache_storage`, `cookies`, `sse`, `workers`, `messaging`, `webrtc`, `screenshots`, `timing`).
- Read `screencast` count cleanly in `SessionController` via `getattr(bm, "_screencast_counter", 0)` (`browser_manager.py:814`).
- Preserve **CRLF** line endings if ever touched (prefer zero edits to `browser_manager.py` in Phase 21).

---

### `main.py` *(modify)* (entry point / CLI, startup dispatch)

**Analogs:** `main.py:1-39` (self) + `export_har_cli.py:27-44` (`argparse` pattern)

**Preserve LF line endings & existing behavior:**
- Keep `logging.basicConfig(level=logging.INFO, filename="application.log", format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")` and Playwright import check (`main.py:9-23`).
- Parse CLI args via `argparse`: `--tk`, `--no-open`, `--port` (int, default `0`); honor `BROWSER_RECORDER_UI=tk`.
- Default: lazy-import `web_ui.run_web_ui()` so `--tk` never imports `web_ui` and vice versa.
- On unexpected `OSError` during Web UI startup (when not explicit `--port` collision) and if `tkinter` imports cleanly, log error and fall back to legacy `AppGUI` (`main.py:26-34` preserved verbatim).

---

### Test Files (Wave 0 + Integration)

All new test files go under `recorder_tests/` with **LF** line endings and `pytest` markers (`@pytest.mark.unit` / `@pytest.mark.integration`).

| Test File | Analog(s) | Key Patterns to Copy |
|-----------|-----------|----------------------|
| `recorder_tests/test_session_controller.py` | `recorder_tests/test_gui_async_ux.py:26-49, 62-97` + `recorder_tests/test_gui_v3_controls.py:42-68` | `_make_txn()`, `_wait_until()`, `_FakeCounterBM`, `_LockSpy` (assert `get_stream_counters()` never touches `recorder.lock`); test `InspectorRingBuffer` `maxlen=2000`, `post_data` stripping, `is_error` on `COMPLETED` with `status>=400`/error, `on_txn_finalized` hook re-attachment across `prepare_next_session()`. |
| `recorder_tests/test_web_ui_security.py` | `recorder_tests/test_replay_loader.py:110-140` | Parametrized traversal inputs (`../`, `\x00`, `C:\Windows\win.ini`, `\\host\share`, symlink escape); verify `allow_reuse_address is False`, `127.0.0.1` bind, `401`/`421`/`403` guards, CSP headers, `open-folder` rejecting client path. |
| `recorder_tests/test_web_ui_api.py` | `recorder_tests/test_gui_v3_controls.py:71-100` + `recorder_tests/test_resource_bounds.py:869-874` | `_create_minimal_v3_capture(tmp_path)` helper; verify all 14 allowlisted streams, `202 pending` fallback, `1 MiB` body cap, `PUT /api/settings` validation (reject `bool` as `int`, unknown keys, `409` while recording, global `config` untouched), `SSEHub` `maxsize=512` drop-oldest + `resync` sentinel. |
| `recorder_tests/test_web_ui_launcher.py` | `recorder_tests/test_record_cli_contract.py:59-99` | Monkeypatch `sys.platform`, `shutil.which`, `os.path.isfile`, `subprocess.Popen`, `webbrowser.open`; verify `msedge` on `darwin`/`linux`, `winreg` on `win32`, dedicated UI `--user-data-dir`, `shell=False`, and non-termination on child exit `0`. |
| `recorder_tests/test_web_ui_integration.py` | `recorder_tests/test_pure_cdp_mode.py:78-105` | `@pytest.mark.integration` with ephemeral `LocalWebUIServer` + Playwright Chromium; test auth `#token=` stripping, Light/Dark toggle persistence, unredacted `Authorization`/`Set-Cookie` (zero `••••` masking), stored XSS payload `<img src=x onerror=window.__xss=1>` leaving `window.__xss === undefined`, segmented waterfall bar. |
| `recorder_tests/test_main_entrypoint.py` | `recorder_tests/test_record_cli_contract.py:29-48` | Monkeypatch `web_ui.run_web_ui`, `tkinter.Tk`, `gui.AppGUI`, and `BROWSER_RECORDER_UI`; verify default Web UI, `--tk`, `--no-open`, `--port`, and startup `OSError` fallback to Tk. |

---

## Shared Patterns

### 1. Line Endings (EOL) Convention
**Source:** Verified across repo via Python byte scan.
- **LF (`\n` only — required):** All new files (`session_controller.py`, `web_ui/*.py`, `web_ui/static/*`, `recorder_tests/test_*.py`), plus modified `main.py`, `config.py`, `persistence_worker.py`. (`recorder_tests/test_phase5_repo_gates.py:34-38` enforces strict LF on manifests/docs/workflows via `_read_lf_text`.)
- **CRLF (`\r\n`):** Existing `gui.py`, `browser_manager.py`, `record_cli.py` — do not rewrite EOL if untouched.

### 2. Threading, Lock-Ordering & Queue Discipline
**Source:** `persistence_worker.py:7-9`, `gui.py:81-118`, `browser_manager.py:829-844`
- **Never** hold `PersistenceWorker._cond`, `SSEHub._lock`, or `NetworkRecorder.lock` while performing disk I/O, socket I/O, or invoking callbacks.
- Use `gui_queue` (`maxsize=4096`), `gui_msg_queue` (`maxsize=256`), and per-client SSE queues (`maxsize=512`).
- Use `BrowserManager.get_stream_counters()` (lock-free, locked 12-key dict) — never call Playwright or `recorder.lock` from HTTP handler threads.
- Preserve `gui._put_control` terminal-state retention for `ERROR`, `CLOSED`, `RECORDING_STOPPED`, `NEW_SESSION_READY`, `READY_TO_DESTROY`, `HAR_EXPORT_DONE`, `HAR_EXPORT_ERROR`.

### 3. Capture-Root Path Containment (`SAF-06`)
**Source:** `replay/loader.py:327-376`, `screencast_exporter.py:201`
**Apply to:** `web_ui/inspector.py`, `web_ui/security.py`, `web_ui/server.py` (`/api/body`, `/api/artifact`, `/api/streams/<name>`)
Always resolve recording-relative paths through `RecordingLoader(capture_dir).resolve_path(rel_path)` plus an explicit subdir allowlist. For `/api/session/open-folder`, accept **no** client-supplied path; verify `os.path.realpath(capture_dir)` stays inside `output_dir` and invoke `os.startfile` / `open` / `xdg-open` with `shell=False`.

### 4. Locked Contract Tests (Do Not Break)
| Test File | Key Assertion |
|-----------|---------------|
| `recorder_tests/test_config_honesty.py` | `AppConfig` has exact 49 or 51 fields; zero dead flags; zero global `config.<attr>` refs in `BrowserManager` or `AppGUI` outside `__init__`. |
| `recorder_tests/test_deduplication.py:397-402` | `"enable_dedup" not in gui_src` and `"enable_dedup" not in record_cli_src` and `"--no-dedup" not in record_cli_src`. (OK to expose `enable_dedup` inside `web_ui/static/views.js`.) |
| `recorder_tests/test_phase5_repo_gates.py:55-86` | `requirements.txt`, `requirements.lock`, `requirements-dev.txt` unchanged and LF-ended — zero new Python runtime dependencies. |
| `recorder_tests/test_gui_v3_controls.py:25-38` | `get_stream_counters()` returns exact 12 keys; `gui.AppGUI` untouched. |
| `recorder_tests/test_gui_async_ux.py` | `gui.py` queue sizes (`4096`/`256`), worker names, and O(1) eviction preserved untouched. |
| `recorder_tests/test_pure_cdp_mode.py:67-73` | `"Main Chrome (Pure CDP"` and `"main_chrome_cdp"` remain in `gui.py`; `PureCDPClient` forbids `Runtime.*`/`Log.enable`/`Debugger.enable`. |

### 5. Full Unredacted Data Policy
**Source:** `GEMINI.md`, `config.py:113-117`, `21-RESEARCH.md`
Display **all** captured headers, `Authorization` tokens, `Set-Cookie` values, passwords, and bodies verbatim in both Light Hybrid and VS Code Dark Modern themes — zero dot-masking (`••••`). Render exclusively with `document.createElement` + `textContent` (zero `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`document.write`) and `<iframe sandbox="">` for HTML preview.

### 6. Logging Convention
**Source:** `CONVENTIONS.md`, `gui.py:18`, `main.py:14`
Every new module uses `logger = logging.getLogger(__name__)`. Only `main.py` calls `logging.basicConfig(...)`. **Never** log auth tokens, session cookies, or unredacted request bodies.

---

## No Analog Found

Files with no close authored match in the repo (use `21-RESEARCH.md` Sections 5 & 6 + approved mockups `.planning/design/v4-light-hybrid.jpg` and `.planning/design/v4-vscode-dark.jpg`):

| File | Role | Data Flow | Reason |
|------|------|-----------|--------|
| `web_ui/static/index.html` | view / shell | static asset | First authored browser SPA in repo (`extensions/cookie-editor/` is vendored third-party MV3 extension) |
| `web_ui/static/theme-init.js` | script / bootstrap | sync pre-paint | First CSP-safe `script-src 'self'` theme initializer |
| `web_ui/static/theme.css` | config / styles | static asset | New Light Hybrid / VS Code Dark Modern CSS custom properties |
| `web_ui/static/app.css` | config / styles | static asset | New split-pane shell layout styles |
| `web_ui/static/app.js` | controller / client | event-driven (`EventSource` + `fetch`) | First vanilla ES6+ SPA client with `#token=` -> cookie auth bootstrap |
| `web_ui/static/views.js` | component | UI rendering | First multi-view renderer (`Network`, `Streams`, `Storage`, `Console`, `Media`, `Settings`) |
| `web_ui/static/inspector.js` | component | UI rendering | First XSS-safe `textContent`-only Request Inspector (`Headers \| Body \| Timing \| TLS`) |

---

## Metadata

**Analog search scope:** Repo root (`config.py`, `main.py`, `gui.py`, `persistence_worker.py`, `browser_manager.py`, `network_recorder.py`, `models.py`, `resource_classifier.py`, `har_exporter.py`, `screencast_exporter.py`, `export_har_cli.py`, `record_cli.py`), `replay/`, `recorder_tests/`.
**Files scanned:** 19 tracked source/test files inspected directly.
**Pattern extraction date:** 2026-12-25
