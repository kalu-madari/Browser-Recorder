# Phase 19: Worker & Service Worker CDP Capture - Pattern Map

**Mapped:** 2026-12-25
**Files analyzed:** 3 (2 new, 1 modified)
**Analogs found:** 3 / 3

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `worker_cdp.py` (new) | service (CDP target router) | event-driven / request-response | `pure_cdp_client.py` (module structure, dataclasses, JSON-RPC `msg_id`/`_pending_rpcs`, forbidden-method guard) + `browser_manager.py` (`_truncate_str`, `_MAX_CONSOLE_*`, `_enable_cdp_downloads`/`_disable_cdp_downloads`, listener cleanup) | role-match |
| `browser_manager.py` (modify) | adapter (browser event thread) | event-driven | `browser_manager.py` (`_attach_cdp_session` lines 2113-2164, `_collect_final_state_now` lines 783-797, `apply_capabilities` lines 1028-1059, `run()` shutdown lines 1916-1919, `_on_page_close` lines 3074-3105, `_emit_worker_event` / `_on_cdp_target_*` lines 3260-3355, `_disable_cdp_downloads` lines 3868-3929) | exact (self) |
| `recorder_tests/test_worker_cdp.py` (new) | test | unit + integration / event-driven | `recorder_tests/test_sse_and_workers.py` (lines 62-219), `recorder_tests/test_main_chrome_cdp_downloads.py` (`_FakeCDPSession`, `_FakeBrowser` lines 29-80), `recorder_tests/test_pure_cdp_mode.py` (lines 26-44), `recorder_tests/test_network_provenance_extrainfo.py` (lines 1-37) | exact (role + data flow) |

> **Tracked-source gate:** All analog files confirmed git-tracked via `git ls-files`: `browser_manager.py`, `config.py`, `network_recorder.py`, `persistence_worker.py`, `pure_cdp_client.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_main_chrome_cdp_downloads.py`, `recorder_tests/test_network_provenance_extrainfo.py`, `recorder_tests/test_pure_cdp_mode.py`, `recorder_tests/test_sse_and_workers.py`, `storage.py`.
> **Out-of-scope / untouched:** `config.py` (`AppConfig` locked by `test_config_honesty.py:128-134`), `models.py` (`SCHEMA_VERSION = 3`), `network_recorder.py` (`pending_cdp` must not receive worker events), `pure_cdp_client.py` (zero `Runtime.enable` invariant), `BrowserManager._browser_cdp_session` (owned by CDP downloads), `gui.py`, `record_cli.py`, `replay/`, and `gcode` / `gemini_code/`.

---

## Pattern Assignments

### `worker_cdp.py` (service, event-driven / request-response) — WRK-01, WRK-02

**Analogs:**
- `pure_cdp_client.py` (module docstring, imports, forbidden-method guard, dataclass state record, `_pending_rpcs` / `_next_id` JSON-RPC dispatch)
- `browser_manager.py` (`_truncate_str`, `_MAX_CONSOLE_*`, `_enable_cdp_downloads` browser/mode/callable guards, `_disable_cdp_downloads` `remove_listener`/`off` + `detach()` cleanup, `_on_console_message` / `_on_page_error` bounded record formatting)
- `network_recorder.py` (bounded FIFO dict eviction idiom — see `18-PATTERNS.md` & `network_recorder.py:489-490,646-652`)

**Imports & module constants pattern** (`pure_cdp_client.py:14-43` and `browser_manager.py:29-45`):
```python
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)
```
Reuse or mirror console/worker truncation constants from `browser_manager.py:30,41-44`:
```python
_WORKER_TARGET_TYPES = ("worker", "service_worker", "shared_worker")
_MAX_CONSOLE_ARGS = 20
_MAX_CONSOLE_ARG_LEN = 4096
_MAX_CONSOLE_TEXT_LEN = 16384
_MAX_CONSOLE_STACK_LEN = 16384
```
Module-level router bounds (keep out of `AppConfig` — see `test_config_honesty.py:128-134`):
- `max_worker_sessions=64`, `max_worker_inflight_per_session=256`, bounded `_pending_rpc` FIFO.

**Mode / forbidden-command defense-in-depth guard** (`pure_cdp_client.py:41-42,147-154`):
```python
_FORBIDDEN_METHOD_PREFIXES = ("Runtime.",)
_FORBIDDEN_EXACT_METHODS = frozenset({"Log.enable", "Debugger.enable"})
```
```python
    def _assert_method_allowed(self, method: str) -> None:
        if method in _FORBIDDEN_EXACT_METHODS or any(
            method.startswith(prefix) for prefix in _FORBIDDEN_METHOD_PREFIXES
        ):
            raise RuntimeError(
                f"PureCDPClient forbids CDP method {method!r} to avoid triggering "
                "Runtime.enable / console inspector side effects."
            )
```
In `WorkerCDPRouter`, enforce defense-in-depth: refuse to enable/attach or send `Runtime.enable` whenever `browser_mode == "main_chrome_cdp"`.

**Dataclass state & JSON-RPC command tracking pattern** (`pure_cdp_client.py:72-104,128-139,309-325`):
```python
@dataclass
class _PureCDPRequest:
    key: Tuple[str, str]
    session_id: str
    request_id: str
    ...
```
```python
        self._next_id = 0
        self._pending_rpcs: Dict[int, Tuple[str, Any]] = {}
```
```python
    def _dispatch_message(self, msg: Dict[str, Any]) -> None:
        if "id" in msg:
            msg_id = msg["id"]
            with self._lock:
                waiter = self._sync_waiters.pop(msg_id, None)
                tag = self._pending_rpcs.pop(msg_id, None)
            if waiter is not None:
                ...
                return
            if tag is not None:
                self._handle_rpc_response(tag, msg)
            return

        method = msg.get("method", "")
        params = msg.get("params") or {}
        session_id = msg.get("sessionId") or ""
```
Adapt for single-threaded (Playwright-thread-owned) `WorkerCDPRouter`: decode `Target.receivedMessageFromTarget`'s JSON `message` string inside `try/except`, route `"id"` replies via bounded `_pending_rpc` (purged on session detach), and dispatch `"Network.*"` / `"Runtime.*"` events by `session_id` without ever calling `NetworkRecorder.attach_cdp_*`.

**Dedicated browser CDP session guard pattern** (`browser_manager.py:3481-3506` + `19-RESEARCH.md` `ctx.browser` fix):
```python
        new_session_fn = getattr(self.browser, "new_browser_cdp_session", None)
        if not callable(new_session_fn):
            ...
```
Resolve `browser_obj = self._get_browser()` as `self.browser or getattr(self.context, "browser", None)` because `launch_persistent_context()` in `browser_manager.py:1099` explicitly sets `self.browser = None`. Store the session privately inside `WorkerCDPRouter` (never in `BrowserManager._browser_cdp_session`).

**Safe truncation & console/exception record formatting** (`browser_manager.py:48-52,2913-2960`):
```python
def _truncate_str(value: str, max_len: int):
    s = "" if value is None else str(value)
    if len(s) > max_len:
        return s[:max_len], True
    return s, False
```
```python
            record = {
                "event_id": event_id,
                "kind": "console",
                "page_id": page_id,
                "timestamp": datetime.datetime.now().isoformat(),
                "type": getattr(msg, "type", "log") or "log",
                "text": text,
                "args": serialized_args,
                "location": location,
                "truncated": truncated,
            }
```
Match unredacted values with explicit length/arg caps and `truncated: bool`, plus mandatory provenance fields (`worker_id`, `target_type`, `target_id`, `session_id`, `source`).

**Listener cleanup & safe detach pattern** (`browser_manager.py:3912-3929`):
```python
            for ev_name, handler in (
                ("Browser.downloadWillBegin", self._on_cdp_download_will_begin),
                ("Browser.downloadProgress", self._on_cdp_download_progress),
            ):
                for method_name in ("remove_listener", "off"):
                    fn = getattr(session, method_name, None)
                    if callable(fn):
                        try:
                            fn(ev_name, handler)
                        except Exception:
                            pass
                        break
            detach_fn = getattr(session, "detach", None)
            if callable(detach_fn):
                try:
                    detach_fn()
                except Exception as exc:
                    logger.debug("Browser CDP session detach failed: %s", exc)
```
Copy this exact `remove_listener` → `off` fallback and swallowed `detach()` pattern when tearing down `_worker_browser_cdp` (and page worker listeners on `detach_page` / `close`).

---

### `browser_manager.py` (adapter, event-driven) — WRK-01, WRK-02

**Analog:** `browser_manager.py` (existing CDP download & worker lifecycle hooks in the same file)

**1. `__init__` state initialization** (`browser_manager.py:448-458,487-490`):
```python
        self._cdp_attached = False
        self._browser_cdp_session = None
        ...
        self._pure_cdp = None
        ...
        self._worker_counter = 0
        ...
        self._attached_worker_sessions: set = set()
```
Instantiate `self._worker_cdp = WorkerCDPRouter(...)` wired to `self._emit_worker_event`, browser resolver (`lambda: self.browser or getattr(self.context, "browser", None)`), `browser_mode`, `enable_worker_capture`, and a callback to downgrade `storage.set_capabilities({"workers": "lifecycle_only"})`. Keep `self._browser_cdp_session` untouched and keep `self._attached_worker_sessions` for backward-compatible direct calls in `test_sse_and_workers.py`.

**2. `_collect_final_state_now` Stop hook** (`browser_manager.py:783-797`):
```python
    def _collect_final_state_now(self) -> None:
        """Capture final storage, timing, and cookie diffs on the Playwright thread while RECORDING."""
        if not self.context or not self.recorder.can_admit_new():
            return
        ...
        self._collect_cookies_now()
        self._disable_cdp_downloads()
```
Add `self._worker_cdp.detach_all(emit_events=True)` alongside `self._disable_cdp_downloads()` so `detached` rows are emitted inside the Stop interval before `begin_drain()`.

**3. `apply_capabilities` off-thread re-enable pattern** (`browser_manager.py:1028-1059`):
```python
            "workers": "supported" if getattr(self.cfg, "enable_worker_capture", True) else "disabled",
```
```python
        if (
            self._cdp_attached
            and self.browser is not None
            and self.is_alive()
            and threading.current_thread() is not self
            and storage is not self._cdp_download_storage_ref
        ):
            self._enqueue_command(
                {"action": "enable_cdp_downloads", "storage": storage},
                critical=True,
            )
```
Keep pre-run `caps["workers"]` returning `"supported"` / `"disabled"` / `"not_implemented"` (required by `test_sse_and_workers.py:99-123`). Mirror the off-thread command enqueue pattern with `{"action": "enable_worker_cdp", "storage": storage}` and dispatch it right next to `enable_cdp_downloads` (`browser_manager.py:2088-2089`):
```python
            elif action == "enable_cdp_downloads":
                self._enable_cdp_downloads(storage=cmd.get("storage"))
```

**4. `run()` shutdown hook** (`browser_manager.py:1917-1919`):
```python
                        self._stop_all_screencasts()
                        self._disable_cdp_downloads()
```
Call `self._worker_cdp.close()` right next to `self._disable_cdp_downloads()`.

**5. `_attach_cdp_session` page-level auto-attach** (`browser_manager.py:2139-2164`):
```python
            if getattr(self.cfg, "enable_worker_capture", True):
                cdp.on("Target.attachedToTarget", lambda event: self._on_cdp_target_attached(page_id, event))
                cdp.on("Target.detachedFromTarget", lambda event: self._on_cdp_target_detached(page_id, event))
                try:
                    cdp.send(
                        "Target.setAutoAttach",
                        {
                            "autoAttach": True,
                            "waitForDebuggerOnStart": False,
                            "flatten": True,
                        },
                    )
                except Exception as exc:
                    logger.debug("Target.setAutoAttach unsupported/failed for %s: %s", page_id, exc)
                    self._emit_worker_event(
                        page_id,
                        {
                            "kind": "lifecycle",
                            "event": "attach_error",
                            "target_type": "auto_attach",
                            "error": str(exc),
                        },
                    )
```
Replace inline `flatten: True` `Target.setAutoAttach` with `self._worker_cdp.attach_page(page_id, cdp)` (which wires `Target.attachedToTarget`, `Target.detachedFromTarget`, `Target.receivedMessageFromTarget`, sends `flatten=False` with `filter=[{"type": "worker", "exclude": False}, {"exclude": True}]`, and ensures the dedicated browser CDP session is attached). Skip completely when `browser_mode == "main_chrome_cdp"`.

**6. `_on_page_close` page cleanup** (`browser_manager.py:3092-3101`):
```python
        if page_id in self.cdp_sessions:
            try:
                self._stop_screencast_on_page(page_id)
                # Playwright automatically detaches CDP on page close, 
                # we just need to clean up our reference.
                del self.cdp_sessions[page_id]
            except Exception as e:
                logger.error(f"Error cleaning up CDP session for {page_id}: {e}")
```
Call `self._worker_cdp.detach_page(page_id)` alongside `self._stop_screencast_on_page(page_id)` (never detach browser-level Service/Shared Workers on a single tab close).

**7. `_emit_worker_event` & backward-compatible `_on_cdp_target_*`** (`browser_manager.py:3260-3355`):
```python
        if not self.recorder.can_admit_new():
            return
        if not getattr(self.cfg, "enable_worker_capture", True):
            return
        import datetime
        with self.recorder.lock:
            self._worker_counter += 1
            wid = f"wrk-{self._worker_counter:06d}"
        record = dict(fields)
        record["event_id"] = wid
        record["page_id"] = page_id
        record["timestamp"] = datetime.datetime.now().isoformat()
        self._submit_stream_event("workers", "workers.jsonl", record, required=False)
```
Keep `_on_cdp_target_attached()` and `_on_cdp_target_detached()` working cleanly when called directly on an unstarted `BrowserManager` (asserted by `recorder_tests/test_sse_and_workers.py:125-138`).

**8. Async stream submission** (`browser_manager.py:2874-2890`):
```python
    def _submit_stream_event(self, stream_name: str, filename: str, record: dict, *, required: bool) -> None:
        try:
            est_bytes = max(
                256,
                len(json.dumps(record, ensure_ascii=False, default=str).encode("utf-8")),
            )
        except Exception:
            est_bytes = 512
        self.recorder.submit_storage_task(
            WriteTask(
                kind="stream_jsonl",
                payload=(stream_name, filename, record),
                estimated_bytes=est_bytes,
                required=required,
            )
        )
```
All worker records flow through `_emit_worker_event` → `_submit_stream_event("workers", "workers.jsonl", record, required=False)` — zero direct disk I/O in `worker_cdp.py`.

---

### `recorder_tests/test_worker_cdp.py` (test, unit + integration / event-driven) — WRK-01, WRK-02, WRK-03

**Analogs:**
- `recorder_tests/test_main_chrome_cdp_downloads.py` (`_FakeCDPSession`, `_FakeBrowser`, `_wait_for_ready`)
- `recorder_tests/test_sse_and_workers.py` (`_ThreadingHTTPServer`, `_start_server`, `_read_jsonl`, `_wait_ready`, live headless Chromium + `finalize_capture_session`)
- `recorder_tests/test_pure_cdp_mode.py` (pure-CDP `Runtime.enable` exclusion assertions)
- `recorder_tests/test_network_provenance_extrainfo.py` (imports & pytest marker style)

**Fake CDP session & browser test-double pattern** (`recorder_tests/test_main_chrome_cdp_downloads.py:29-80`):
```python
class _FakeCDPSession:
    def __init__(self, *, fail_send=None, fail_cancel=None, fail_default=None, fail_detach=None):
        self.commands = []
        self.listeners = {}
        self.removed = []
        self.detached = False
        ...

    def on(self, event_name, handler):
        self.listeners.setdefault(event_name, []).append(handler)

    def remove_listener(self, event_name, handler):
        self.removed.append((event_name, handler))
        handlers = self.listeners.get(event_name, [])
        if handler in handlers:
            handlers.remove(handler)

    def send(self, method, params=None):
        self.commands.append((method, dict(params or {})))
        ...
        return {}

    def detach(self):
        self.detached = True
        ...

    def emit(self, event_name, payload):
        for handler in list(self.listeners.get(event_name, [])):
            handler(payload)


class _FakeBrowser:
    def __init__(self, session=None, *, expose_session=True, contexts=None):
        self._session = session
        self._expose_session = expose_session
        self.contexts = contexts if contexts is not None else [object()]
        if expose_session:
            self.new_browser_cdp_session = self._new_browser_cdp_session

    def _new_browser_cdp_session(self):
        return self._session
```
Extend `_FakeCDPSession.send()` in `test_worker_cdp.py` to support:
- returning `{"sessionId": ...}` for `Target.attachToTarget`
- simulating a re-entrant `Target.targetInfoChanged` emission *inside* `send("Target.attachToTarget")` to prove the `_attaching_target_ids` sentinel prevents duplicate SW attachment
- simulating `Protocol error (Target.sendMessageToTarget): No session with given id` (must NOT downgrade to `lifecycle_only`) vs `"Only flatten protocol"` / `"When using flat protocol"` (MUST downgrade to `lifecycle_only`)
- exposing `_FakeContext` with `.browser = _FakeBrowser(...)` to prove `self.browser = None` fallback works for persistent contexts.

**Pure-CDP exclusion test pattern** (`recorder_tests/test_pure_cdp_mode.py:26-44`):
Verify that when `browser_mode == "main_chrome_cdp"`, `WorkerCDPRouter` attaches nothing and sends zero `Runtime.enable` / `Target.setAutoAttach` / `Target.setDiscoverTargets` commands.

**Live isolated Chromium integration test pattern** (`recorder_tests/test_sse_and_workers.py:62-89,141-219`):
```python
def _start_server():
    server = _ThreadingHTTPServer(("127.0.0.1", 0), _SSEHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _read_jsonl(path: Path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
```
```python
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
        ...
        enable_worker_capture=True,
    )
    ...
        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
```
Use ephemeral `("127.0.0.1", 0)` server serving `/`, `/worker.js` (dedicated Worker doing `fetch`, XHR, `console.*`, thrown error), `/sw.js` (Service Worker doing `fetch`, `console.*`, thrown error), and API endpoints (`/worker-api`, `/sw-api`). Assert:
- `workers.jsonl` contains dedicated `worker` and `service_worker` lifecycle, network, console, and exception rows with `worker_id`, `target_type`, `session_id`
- zero duplicate `attached` rows for the same `target_id`
- `detached` emitted cleanly on Stop/teardown
- zero worker API URLs inside `recorder.pending_cdp` or `manifest.jsonl`
- `BrowserManager._browser_cdp_session` remains `None` (untouched).

**Markers & test command** (`pytest-recorder.ini`, `recorder_tests/test_network_provenance_extrainfo.py`):
- Mark unit tests `@pytest.mark.unit` and Chromium tests `@pytest.mark.integration`.
- Run: `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py -q`

---

## Shared Patterns

### `AppConfig` Field Count Lock & No New Runtime Dependencies
**Sources:** `recorder_tests/test_config_honesty.py:128-134`, `requirements.lock`
**Apply to:** `worker_cdp.py`, `browser_manager.py`
- Reuse existing `cfg.enable_worker_capture`; do **not** add fields to `AppConfig` (`assert len(field_names) in (43, 45)`).
- Use Python stdlib + existing Playwright `CDPSession` only (no runtime `websockets` import).

### Non-Blocking Stream Persistence (`workers.jsonl`)
**Source:** `browser_manager.py:2874-2890,3260-3272`
**Apply to:** `worker_cdp.py`, `browser_manager.py`
- All emitted records go through `BrowserManager._emit_worker_event(page_id, fields)` → `WriteTask(kind="stream_jsonl", ("workers", "workers.jsonl", record), required=False)`.
- Gate emission on `self.recorder.can_admit_new()`.

### Unredacted Bounded Capture Policy
**Source:** `browser_manager.py:41-52,2913-2960`, `GEMINI.md`
**Apply to:** `worker_cdp.py`
- Preserve request/response headers, console arguments, and exception messages unredacted.
- Enforce explicit caps (session count, in-flight requests/session, pending RPC count, console arg count/len, text/stack len) with `truncated: bool` flags.

### Pure-CDP (`main_chrome_cdp`) & `_browser_cdp_session` Isolation
**Sources:** `pure_cdp_client.py:41-42,147-154`, `browser_manager.py:3481-3555,3868-3929`
**Apply to:** `worker_cdp.py`, `browser_manager.py`
- Never instantiate/enable `WorkerCDPRouter` or send `Runtime.enable` in `main_chrome_cdp` mode.
- Never reuse or clear `BrowserManager._browser_cdp_session`; always obtain a separate `new_browser_cdp_session()` via `self.browser or getattr(self.context, "browser", None)`.
- Never call `NetworkRecorder.attach_cdp_*` from worker sessions (`pending_cdp` stays unpolluted).

### Defensive Teardown & Listener Removal
**Source:** `browser_manager.py:3912-3929`
**Apply to:** `worker_cdp.py`, `browser_manager.py`
- Wrap every `sendMessageToTarget`, `detachFromTarget`, `setAutoAttach(False)`, `setDiscoverTargets(False)`, and `detach()` in `try/except Exception`.
- Check `remove_listener` then `off` on CDP sessions before detaching.
- Distinguish `"No session with given id"` / target-closed races from non-flat protocol rejection errors before degrading to `lifecycle_only`.

### Contract Compatibility with Existing Tests
**Source:** `recorder_tests/test_sse_and_workers.py:92-138`
**Apply to:** `browser_manager.py`
- Keep `apply_capabilities()` returning `capabilities["workers"] == "supported"` pre-run when `enable_worker_capture=True` (only dynamically updating to `"lifecycle_only"` upon runtime CDP rejection).
- Keep `BrowserManager._on_cdp_target_attached()` and `_on_cdp_target_detached()` working directly without `run()`.

---

## No Analog Found

None — every component, lifecycle hook, error guard, and test double maps to an existing git-tracked pattern in `pure_cdp_client.py`, `browser_manager.py`, or `recorder_tests/`.

## Metadata

**Analog search scope:** `pure_cdp_client.py`, `browser_manager.py`, `recorder_tests/test_sse_and_workers.py`, `recorder_tests/test_main_chrome_cdp_downloads.py`, `recorder_tests/test_pure_cdp_mode.py`, `recorder_tests/test_network_provenance_extrainfo.py`, `recorder_tests/test_config_honesty.py`
**Files scanned:** 7
**Pattern extraction date:** 2026-12-25
