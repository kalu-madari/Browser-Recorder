# Phase 19: Worker & Service Worker CDP Capture - Research

**Researched:** 2026-12-25
**Domain:** Playwright Python `1.65.2` / Chromium `1255` non-flattened CDP target routing, Worker & Service Worker / Shared Worker `Network` + `Runtime` capture, bounded JSONL persistence
**Confidence:** HIGH

## Project Constraints (from GEMINI.md)

- **Compatibility**: Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy**: Preserve full unredacted capture of every tab, password, token, cookie, and input value (including worker request/response headers and console payloads — no redaction/masking).
- **Repo Boundary**: Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies**: Keep runtime dependencies minimal and pinned (`playwright==1.65.2`, `greenlet==3.5.6` in `requirements.lock`; zero new runtime deps — `websockets` is dev/test-only).
- **Safety**: Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.
- **Schema & Mode Boundaries** (from `STATE.md` / `REQUIREMENTS.md` / `test_pure_cdp_mode.py`):
  - Keep `SCHEMA_VERSION = 3` (`models.py:6`) with strictly additive optional fields.
  - Leave `Runtime.enable` strictly disabled in `main_chrome_cdp` (pure-CDP) mode.
  - Do not touch `BrowserManager._browser_cdp_session` (owned by CDP download capture in `browser_manager.py:3546,3879`).
  - Do not leak worker network events into `NetworkRecorder.pending_cdp` (`network_recorder.py:635`).

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| WRK-01 | Add `worker_cdp.py` using page-level `Target.setAutoAttach(flatten=False)` (dedicated Workers) and a dedicated browser-level CDP session using `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)` (Service/Shared Workers), routing child commands via `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` without touching `BrowserManager._browser_cdp_session` or leaking into `NetworkRecorder.pending_cdp`. | Empirically verified on Playwright `1.65.2` / Chromium `1255` in both `launch` and `launch_persistent_context` modes; includes `filter` support on page `setAutoAttach`, `ctx.browser` fallback for persistent contexts, and in-flight `_attaching_target_ids` race guard. |
| WRK-02 | Enable `Network.enable` and `Runtime.enable` on attached worker sessions (strictly gated off `main_chrome_cdp` pure-CDP mode) to record worker `fetch`/XHR requests, responses, console logs, and exceptions into bounded `workers.jsonl` records with explicit `worker_id`/`target_type`/`session_id` provenance and graceful `lifecycle_only` fallback if CDP rejects non-flat attach. | Empirical probe confirmed `Network.*` (incl. `*ExtraInfo`), `Runtime.consoleAPICalled`, and `Runtime.exceptionThrown` arrive cleanly over `Target.receivedMessageFromTarget` for dedicated, Service, and Shared Workers; bounded session/request/console caps and `lifecycle_only` downgrade path documented. |
| WRK-03 | Verify dedicated Worker + Service Worker capture, Stop/teardown cleanup, and zero `pending_cdp` leakage against real isolated headless Chromium. | Validation Architecture defines unit tests (fakes, races, bounds, degradation, pure-CDP guard) plus isolated headless Chromium integration test verifying dedicated Worker + Service Worker capture, Stop/teardown detachment, and empty/unpolluted `NetworkRecorder.pending_cdp`. |
</phase_requirements>

## Summary

Playwright Python `1.65.2` cannot route flattened (`flatten=True`) child CDP commands or receive flattened child CDP events because `CDPSession.send(method, params)` has no `sessionId` argument and strips child `sessionId` frames internally [VERIFIED: `.planning/research/PITFALLS.md`, empirical probe this session]. However, our live empirical probes against installed Playwright `1.65.2` + Chromium `1255` (`159.0.8154.6`) confirm that **non-flattened** routing (`flatten=False`) with `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` works cleanly for all three worker types in **both** `chromium.launch()` and `chromium.launch_persistent_context()`:
- **Dedicated Workers (`type == "worker"`):** page-level `Target.setAutoAttach(autoAttach=True, waitForDebuggerOnStart=False, flatten=False, filter=[{"type": "worker", "exclude": False}, {"exclude": True}])` attaches exclusively to dedicated workers and delivers `Network.requestWillBeSent`, `Network.responseReceived`, `Runtime.consoleAPICalled`, and `Runtime.exceptionThrown`.
- **Service Workers & Shared Workers (`type in ("service_worker", "shared_worker")`):** a **dedicated** browser-level CDP session (`browser.new_browser_cdp_session()`, separate from `BrowserManager._browser_cdp_session`) using `Target.setDiscoverTargets(discover=True, filter=[...])` + `Target.getTargets()` + `Target.attachToTarget(targetId=..., flatten=False)` attaches to both existing and newly created Service Workers and Shared Workers and captures their `Network.*` (including `*ExtraInfo`) and `Runtime.*` events.

Three critical codebase-specific traps were uncovered during research:
1. **Greenlet yield duplicate-attach race (empirically reproduced):** `browser_cdp.send("Target.attachToTarget", ...)` yields the Playwright greenlet loop, allowing `Target.targetInfoChanged` to fire *while* `Target.targetCreated`'s attach is still in flight — attaching the same Service Worker **twice** with two different `sessionId`s and duplicating every event. `WorkerCDPRouter` must reserve `targetId` in an in-flight `_attaching_target_ids` set *before* calling `Target.attachToTarget`.
2. **Default `isolated` mode sets `self.browser = None` (`browser_manager.py:1099`):** When `cfg.extension_path` is set (the default Cookie-Editor extension), `BrowserManager.run()` uses `launch_persistent_context()` and leaves `self.browser = None`. Empirically verified: `self.context.browser` IS non-`None` and exposes `new_browser_cdp_session()`. `WorkerCDPRouter` must resolve `self.browser or getattr(self.context, "browser", None)`.
3. **`test_config_honesty.py:124-131` locks `AppConfig` field count:** `test_dead_flags_removed_and_all_fields_accounted()` asserts `len(field_names) in (43, 45)` and rejects any unexpected fields on `AppConfig`. Phase 19 should **reuse the existing `enable_worker_capture` flag** and keep router bounds as module constants (with optional constructor kwargs on `WorkerCDPRouter`), avoiding any `AppConfig` schema change (CLI parity flags belong to Phase 22 `CLI-04`).

**Primary recommendation:** Implement a self-contained, single-threaded (Playwright-thread-owned) `WorkerCDPRouter` in `worker_cdp.py` with bounded session/request/RPC tables, in-flight `targetId` reservation, `page_cdp` worker-only filter (with Python-side `targetId` dedup fallback), `self.context.browser` resolution, and strict `main_chrome_cdp` exclusion — keeping `BrowserManager._on_cdp_target_attached()` / `_on_cdp_target_detached()` backward-compatible for `test_sse_and_workers.py` and leaving `BrowserManager._browser_cdp_session` and `NetworkRecorder.pending_cdp` completely untouched.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Dedicated Worker attach/routing (`setAutoAttach(flatten=False)`) | `worker_cdp.py` (`WorkerCDPRouter`) | `browser_manager.py` (page CDP session hookup) | Isolates non-flat JSON-RPC routing and child session maps from `BrowserManager` (~4,363 lines) and from page `Network.*` listeners. |
| Service/Shared Worker discovery & attach (`setDiscoverTargets` + `attachToTarget(flatten=False)`) | `worker_cdp.py` (`WorkerCDPRouter`) | `browser_manager.py` (browser handle + Stop/close lifecycle) | Dedicated `_worker_browser_cdp` avoids clobbering `BrowserManager._browser_cdp_session` (owned by CDP download capture). |
| Worker `Network`/`Runtime` event normalization & bounding | `worker_cdp.py` | — | Enforces session, in-flight request, RPC, text, and console-arg caps before leaving the Playwright thread. |
| Persistence of `workers.jsonl` | `PersistenceWorker` (`stream_jsonl`, `required=False`) | `storage.py` | Existing non-blocking, bounded async JSONL writer; zero disk I/O on Playwright thread or under `NetworkRecorder.lock`. |
| Pure-CDP exclusion (`main_chrome_cdp`) | `browser_manager.py` + `worker_cdp.py` (defense-in-depth) | `pure_cdp_client.py` (untouched) | Guarantees `Runtime.enable` is never sent in `main_chrome_cdp` mode. |
| Page-level request/response correlation | `network_recorder.py` (untouched) | — | Worker CDP events never call `attach_cdp_request()` / `attach_cdp_response()`; zero `pending_cdp` leakage. |

## Standard Stack

### Core
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| Python stdlib (`json`, `dataclasses`, `datetime`, `logging`, `typing`, `collections`) | Python `3.12.10` (requires `>=3.10`) | JSON-RPC envelopes for `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget`, bounded FIFO maps (`dict` / `deque`), dataclasses, logging | Zero new dependencies; matches repo conventions and `requirements.lock` gate. [VERIFIED: `python --version`, `test_phase5_repo_gates.py:61-91`] |
| Playwright for Python (`playwright`) | `1.65.2` (`chromium-1255`, Chrome `159.0.8154.6`) | `context.new_cdp_session(page)` and `browser.new_browser_cdp_session()` (`CDPSession.send`/`on`/`detach`/`remove_listener`) | Sole pinned runtime dependency in `requirements.lock`. [VERIFIED: `pip show playwright`, empirical probe] |

### Supporting
| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `PersistenceWorker` (`WriteTask(kind="stream_jsonl")`) | in-repo | Bounded async writer for `workers.jsonl` (`required=False`) | Every emitted worker lifecycle, network, console, and exception event. [VERIFIED: `browser_manager.py:2874-2890,3272`] |
| `pytest` + `pytest-timeout` | `9.2.0` / `2.4.0` (dev-only) | Unit and isolated headless Chromium integration tests | Verification via `pytest -c pytest-recorder.ini`. [VERIFIED: `pytest-recorder.ini`, `python -m pytest --version`] |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Non-flat `CDPSession` routing in `worker_cdp.py` | Direct CDP WebSocket (`websockets.sync.client`) with `flatten=True` | `websockets==15.0.1` is **dev-only** in `requirements-dev.txt` (forbidden in runtime by `test_phase5_repo_gates.py:70-90`) and `isolated` mode doesn't open `--remote-debugging-port`. |
| Keeping `enable_worker_capture` + module constants | Adding new `AppConfig` fields in Phase 19 | Breaks `test_config_honesty.py:124-131` (`assert len(field_names) in (43, 45)`). Defer any user-facing config/CLI toggles to Phase 22 `CLI-04`. |
| `waitForDebuggerOnStart: False` (default) | `waitForDebuggerOnStart: True` | `True` risks permanent worker/page hang if attach fails or detaches before `Runtime.runIfWaitingForDebugger` runs; explicitly listed as Future Requirement in `REQUIREMENTS.md`. |

**Installation:** No new packages. Existing runtime (`requirements.lock`) and dev (`requirements-dev.txt`) manifests remain unchanged.

## Package Legitimacy Audit

> No external packages are added or installed in Phase 19. All code uses Python stdlib and existing locked `playwright==1.65.2`.

**Packages removed due to [SLOP] verdict:** none
**Packages flagged as suspicious [SUS]:** none

## Architecture Patterns

### System Architecture Diagram

```text
  [isolated (launch or launch_persistent_context) / main_chrome]
        │
        ├── main_chrome_cdp? ──YES──► PureCDPClient (WorkerCDPRouter NOT created; NO Runtime.enable)
        │
        ▼ (NO, and cfg.enable_worker_capture == True)
  ┌─────────────────────────────────────────────────────────────────────┐
  │                 BrowserManager (Playwright Thread)                  │
  │  _browser_cdp_session (UNTOUCHED — downloads only)                  │
  │                                                                     │
  │  page_cdp (per page)                    _worker_browser_cdp         │
  │   ├─ Network/Page/SSE (page only)        (dedicated browser session │
  │   └─ Target.setAutoAttach(               via self.browser or        │
  │        flatten=False,                    self.context.browser)      │
  │        filter=[worker only])              ├─ Target.setDiscoverTargets
  │         │                                 ├─ Target.getTargets()    │
  │         │                                 └─ Target.attachToTarget( │
  │         │                                      flatten=False)       │
  └─────────┼─────────────────────────────────────────┼─────────────────┘
            │ Target.attachedToTarget                 │ targetCreated /
            │ Target.receivedMessageFromTarget        │ targetInfoChanged /
            │ Target.detachedFromTarget               │ receivedMessageFromTarget /
            ▼                                         ▼ targetDestroyed / detached
  ┌─────────────────────────────────────────────────────────────────────┐
  │                    WorkerCDPRouter (worker_cdp.py)                  │
  │  • _attaching_target_ids (in-flight sentinel vs greenlet race!)     │
  │  • _sessions: sid -> WorkerSession (capped max_worker_sessions=64)  │
  │  • _target_to_session: target_id -> sid (global cross-tier dedup)   │
  │  • _pending_requests: (sid, req_id) -> dict (bounded FIFO 256/sid)  │
  │  • _pending_rpc: cmd_id -> meta (bounded FIFO, purged on detach)    │
  │  • Degradation: if non-flat attach rejected -> mode="lifecycle_only"│
  │  • Never calls NetworkRecorder.attach_cdp_* (ZERO pending_cdp leak) │
  └───────────────────────────────────┬─────────────────────────────────┘
                                      │ emit_event(page_id, record)
                                      │ gated by recorder.can_admit_new()
                                      ▼
                    BrowserManager._emit_worker_event()
                                      │ WriteTask(kind="stream_jsonl",
                                      │   ("workers", "workers.jsonl", rec),
                                      │   required=False)
                                      ▼
                             PersistenceWorker ──► workers.jsonl
```

### Empirical Verification Matrix (Playwright `1.65.2` / Chromium `1255` on Windows)

All rows verified live against isolated headless Chromium in this session:

| Operation Tested | `launch()` Result | `launch_persistent_context()` Result | Key Detail |
|------------------|-------------------|--------------------------------------|------------|
| `ctx.browser` & `new_browser_cdp_session()` | Available (`self.browser`) | **Available via `ctx.browser`** (`self.browser` is `None` in `browser_manager.py:1099`!) | Always resolve `self.browser or getattr(self.context, "browser", None)`. |
| Page `Target.setAutoAttach(autoAttach=True, waitForDebuggerOnStart=False, flatten=False)` | **OK** — receives `worker` **AND `service_worker`** | **OK** — receives `worker` **AND `service_worker`** | Without `filter`, page session also attaches to `service_worker` (causes duplication with browser session!). |
| Page `Target.setAutoAttach(..., flatten=False, filter=[{"type": "worker", "exclude": False}, {"exclude": True}])` | **ACCEPTED** — receives **only** `type == "worker"` | *(same Chromium build)* | Eliminates `service_worker` overlap at CDP layer; keep Python-side `targetId` dedup as fallback. |
| Browser `Target.setDiscoverTargets(discover=True, filter=[service_worker, shared_worker])` + `Target.attachToTarget(targetId, flatten=False)` | **OK** — attaches both `service_worker` & `shared_worker` | **OK** — attaches both `service_worker` & `shared_worker` | **Race reproduced:** `targetCreated` + `targetInfoChanged` double-attached same SW `targetId` without in-flight sentinel! |
| `Target.sendMessageToTarget` for `Network.enable` & `Runtime.enable` | **OK** — JSON-RPC `{"id": n, "result": {}}` | **OK** | Delivers `Network.requestWillBeSent`, `Network.responseReceived`, `Network.loadingFinished`, `Network.requestWillBeSentExtraInfo`, `Network.responseReceivedExtraInfo`, `Runtime.consoleAPICalled`, `Runtime.exceptionThrown`. |
| Page-level `Network.requestWillBeSent` leakage check | **Zero leakage** — only saw `/`, `/ded.js`, `/shared.js` | **Zero leakage** — only saw `/`, `/ded.js`, `/shared.js` | Worker fetches (`/ded-api`, `/sw-api`, `/shared-api`) appear **only** in `Target.receivedMessageFromTarget`. |
| `Target.sendMessageToTarget` after `Target.detachFromTarget` | Throws `Protocol error (Target.sendMessageToTarget): No session with given id` | Same | Catch exceptions on every send and evict the dead session cleanly. |
| Teardown (`setAutoAttach(false)`, `detachFromTarget(sid)`, `setDiscoverTargets(false)`, `browser_cdp.detach()`) | **OK** (all clean, zero hangs) | **OK** (all clean, zero hangs) | Run idempotently on Stop (`detach_all`) and browser close (`close`). |

*(Also previously verified in `.planning/research/ARCHITECTURE.md` / `STACK.md`: `CDPSession.send()` lacks `sessionId`; `flatten=True` rejects `Target.sendMessageToTarget`; browser-level `Target.setAutoAttach(flatten=False)` is rejected with `Only flatten protocol is supported with browser level auto-attach`.)*

### Recommended Module Structure

```text
worker_cdp.py         # NEW: WorkerSession dataclass, bounds constants, WorkerCDPRouter
browser_manager.py    # Minimal integration hooks:
                      #   - __init__: self._worker_cdp = WorkerCDPRouter(...)
                      #   - _attach_cdp_session: delegate page setAutoAttach + target/message events
                      #   - _on_page_close: self._worker_cdp.detach_page(page_id)
                      #   - _collect_final_state_now: self._worker_cdp.detach_all(emit_events=True)
                      #   - run() shutdown (next to _disable_cdp_downloads): self._worker_cdp.close()
                      #   - apply_capabilities / command_queue: support re-attach on Start after Stop
                      #   - keep _on_cdp_target_attached / _on_cdp_target_detached working for unit tests
```

### Pattern 1: Exact Provenance & Record Schema (`workers.jsonl`)

Every record emitted via `BrowserManager._emit_worker_event(page_id, fields)` already receives:
- `event_id`: `"wrk-000001"` [VERIFIED: `browser_manager.py:3267-3270`]
- `page_id`: `"page-001"` (or `"browser"` for browser-level `service_worker` / `shared_worker`)
- `timestamp`: ISO-8601 string

Add explicit, consistent provenance across all `WorkerCDPRouter` records (meeting Success Criterion #2 while preserving existing `test_sse_and_workers.py` keys `event`, `session_id`, `target_id`, `target_type`, `url`, `source`, `kind`):

- `worker_id`: stable ID per attached target — prefer `target_id` when non-empty, else `session_id`, else `event_id` (ensures attach/network/console/exception/detach correlate by `worker_id`).
- `target_type`: `"worker"` | `"service_worker"` | `"shared_worker"` | `"auto_attach"` (on attach error).
- `target_id`: CDP `targetId` (or `None`).
- `session_id`: CDP `sessionId` (or `None`).
- `source`: `"cdp_worker_router"` (or `"cdp_target"` for direct legacy `_on_cdp_target_attached` calls).

Record `kind` shapes:
1. **`kind: "lifecycle"`**: `event` in `("attached", "detached", "attach_error", "degraded")`, `url`, optional `error`, optional `fallback: "lifecycle_only"`.
2. **`kind: "network"`**:
   - Request (`event: "request"`): `request_id`, `url`, `method`, `resource_type`, `headers` (unredacted, capped entry count/value len only if absurdly large or leave standard headers intact), optional `has_post_data`, `initiator_type`.
   - Response (`event: "response"`): `request_id`, `url`, `status`, `status_text`, `mime_type`, `headers` (unredacted), `from_disk_cache`, `from_service_worker`, `protocol`, `remote_ip`.
   - Finished (`event: "loading_finished"`): `request_id`, `encoded_data_length`.
   - Failed (`event: "loading_failed"`): `request_id`, `error_text`, `canceled`.
   - *(Keep `extra_info` optional or compact: worker `requestWillBeSentExtraInfo`/`responseReceivedExtraInfo` fire too — either merge non-destructively into bounded pending request metadata or emit compactly; never block teardown waiting for them.)*
3. **`kind: "console"`**: `type` (e.g. `"log"`, `"warn"`, `"error"`), `text` (formatted summary truncated at `_MAX_CONSOLE_TEXT_LEN = 16384`), `args` (capped `_MAX_CONSOLE_ARGS = 20`, each capped `_MAX_CONSOLE_ARG_LEN = 4096`), `stack_trace` (compact top frames if present), `truncated`.
4. **`kind: "exception"`**: `name` / `text`, `message`, `url`, `line_number`, `column_number`, `stack` (truncated at `_MAX_CONSOLE_STACK_LEN = 16384`), `truncated`.

### Pattern 2: In-Flight Sentinel & Cross-Tier Dedup

```python
# Inside WorkerCDPRouter (Playwright thread only; no lock needed, or guard read/reset cleanly):
def _attach_browser_target(self, target_info: dict) -> None:
    if not self._enabled or self._mode == "lifecycle_only":
        return
    if not isinstance(target_info, dict):
        return
    ttype = str(target_info.get("type", "") or "").lower()
    tid = target_info.get("targetId")
    if ttype not in ("service_worker", "shared_worker") or not tid:
        return
    if tid in self._target_to_session or tid in self._attaching_target_ids:
        return
    if len(self._sessions) >= self.max_worker_sessions:
        return
    self._attaching_target_ids.add(tid)
    try:
        res = self._browser_cdp.send(
            "Target.attachToTarget",
            {"targetId": tid, "flatten": False},
        )
        sid = res.get("sessionId") if isinstance(res, dict) else None
        if not sid:
            return
        # Register BEFORE sending child enables (in case events arrive during enable RPC).
        self._register_session(
            session_id=sid,
            target_id=tid,
            target_type=ttype,
            page_id="browser",
            url=target_info.get("url", ""),
            parent_kind="browser",
            parent_cdp=self._browser_cdp,
        )
        self._enable_worker_domains(self._browser_cdp, sid, ttype, tid)
    except Exception as exc:
        self._handle_non_flat_error("browser", "attach_to_target", ttype, tid, exc)
    finally:
        self._attaching_target_ids.discard(tid)
```

### Pattern 3: Graceful `lifecycle_only` Degradation

When Chromium rejects `Target.setAutoAttach(..., flatten=False)`, `Target.attachToTarget(..., flatten=False)`, or `Target.sendMessageToTarget` with a flat/non-flat protocol error (e.g. `"Only flatten protocol"`, `"When using flat protocol"`, `"deprecated"`, or `"not allowed"`):
1. Transition `self._mode = "lifecycle_only"` (avoid noisy repeated failures on every subsequent worker).
2. Retry page-level `Target.setAutoAttach(..., flatten=True)` if the `flatten=False` call itself failed so lifecycle `attached`/`detached` events still fire!
3. Emit a single `{"kind": "lifecycle", "event": "degraded", "target_type": target_type, "target_id": tid, "fallback": "lifecycle_only", "error": str(exc)}` row into `workers.jsonl`.
4. Update `storage.set_capabilities({"workers": "lifecycle_only"})` on the active session storage (leaving pre-run `apply_capabilities()` returning `"supported"` when `enable_worker_capture=True`, which preserves `test_sse_and_workers.py:99-100`).
5. Continue logging `Target.attachedToTarget` / `Target.detachedFromTarget` lifecycle records (and Playwright `page.on("worker")` `created`/`closed` records).

### Pattern 4: Stop vs Close vs Start-Again Lifecycle

Look closely at `finalize_capture_session()` (`network_recorder.py:3184-3255`) and `BrowserManager`:
- **On `page` close (`_on_page_close(page_id)` at `browser_manager.py:3074`):** Call `self._worker_cdp.detach_page(page_id)` to detach/evict all dedicated worker sessions owned by `page_id` and purge their pending requests/RPCs. Do **not** detach browser-level Service/Shared Workers on a single tab close.
- **On Stop (`_collect_final_state_now()` at `browser_manager.py:782`):** Runs on the Playwright thread *while `RECORDING`*, right before `begin_drain()`. Call `self._worker_cdp.detach_all(emit_events=True)` so attached workers emit `detached` inside the Stop interval and all pending worker maps are cleared. *(Note: mirrors `_disable_cdp_downloads()` at line 797!)*
- **On Start again (same live browser, `gui.py` Stop → Start):** `apply_capabilities(storage)` already enqueues `{"action": "enable_cdp_downloads", "storage": storage}` on the Playwright thread (`browser_manager.py:1049-1059`). Mirror that exact pattern if `self._worker_cdp` was detached on Stop (`{"action": "enable_worker_cdp", "storage": storage}`): re-send `Target.setAutoAttach(autoAttach=True, ...)` on live `self.cdp_sessions` and ensure `_worker_browser_cdp` calls `Target.setDiscoverTargets(discover=True, ...)` + `Target.getTargets()`.
- **On browser close (`run()` shutdown at `browser_manager.py:1918`):** Call `self._worker_cdp.close()`, which idempotently detaches any remaining worker sessions, sends `Target.setDiscoverTargets(discover=False)`, removes event listeners from `_worker_browser_cdp`, and calls `_worker_browser_cdp.detach()`.
- **Note on `targetInfoChanged` / `targetDestroyed`:** When `Target.targetDestroyed` fires for a browser-level worker, clean up `_target_to_session` and `_sessions` (emitting `detached` if still registered). Keep `Target.detachedFromTarget` cleanup symmetrical (only emit `detached` once per session using `.pop()`).

### Anti-Patterns to Avoid
- **Reusing `BrowserManager._browser_cdp_session`:** `_disable_cdp_downloads()` nulls it out on every Stop (`browser_manager.py:3879`). Always call `new_browser_cdp_session()` into a separate attribute owned by `WorkerCDPRouter`.
- **Forwarding worker `Network.*` events to `NetworkRecorder`:** Worker `requestId` values collide with page `requestId`s and break page correlation / leak into `pending_cdp`.
- **Using `self.browser` without falling back to `self.context.browser`:** Silently disables Service/Shared Worker capture in default `isolated` mode (Cookie-Editor persistent context).
- **Skipping the `_attaching_target_ids` sentinel:** Guarantees duplicate Service Worker attachments and 2× events in Chromium.
- **Unbounded `pending_requests` / `pending_rpc` dicts:** Short-lived workers or polling SWs leak memory without FIFO caps and detach cleanup.
- **Calling `Runtime.enable` in `main_chrome_cdp`:** Violates core mode contract (`test_pure_cdp_mode.py:27`).
- **Calling `Target.sendMessageToTarget` with `flatten=True`:** Always fails with CDP protocol error in Playwright `1.65.2`.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Async bounded JSONL persistence | Direct `open(..., "a")` in `worker_cdp.py` | `BrowserManager._emit_worker_event()` → `PersistenceWorker` `WriteTask(kind="stream_jsonl", required=False)` | Reuses backpressure, Windows path validation, lazy file creation, handle cleanup, and `dropped_stream_events` metrics. |
| Raw CDP WebSocket client | Custom RFC-6455 client or runtime `websockets` import | Playwright `CDPSession` with `flatten=False` + `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` | Zero new runtime dependencies, works in both `isolated` and `main_chrome` modes, empirically verified on Playwright `1.65.2`. |
| Console/stack truncation | Custom unguarded serialization | Reuse `_truncate_str` (`browser_manager.py:48`) + `_MAX_CONSOLE_*` constants (or pass limits into `WorkerCDPRouter`) | Consistent bounded sizes across page `console.jsonl` and worker `workers.jsonl`. |
| Global config changes | New `AppConfig` fields in Phase 19 | Reuse `cfg.enable_worker_capture` + constructor-injectable defaults in `worker_cdp.py` | Avoids breaking `test_config_honesty.py:124-131` (locked count `43`/`45`). |

**Key insight:** The non-flat message router in `worker_cdp.py` only needs ~250–350 lines of clean Python using stdlib `json` and existing `CDPSession` methods — no async loop, no extra threads, no external deps.

## Common Pitfalls

### Pitfall 1: Duplicate Service Worker Events (Two Independent Causes)
**What goes wrong:** Every Service Worker request/console/exception appears 2× or (N+1)× in `workers.jsonl`.
**Why it happens:**
1. Page `Target.setAutoAttach(flatten=False)` *without* `filter` attaches to `service_worker` targets in addition to `worker` targets.
2. On browser-level `Target.setDiscoverTargets`, `Target.targetCreated` triggers `browser_cdp.send("Target.attachToTarget")`, which yields the Playwright greenlet; `Target.targetInfoChanged` fires mid-RPC and triggers a second `attachToTarget` for the exact same `targetId` (reproduced empirically in BOTH `launch` and `persistent` modes!).
**How to avoid:** Pass `filter: [{"type": "worker", "exclude": False}, {"exclude": True}]` on page `setAutoAttach` (with fallback retry without `filter` if rejected), maintain a global `_target_to_session` map across page + browser tiers, and reserve `tid` in `_attaching_target_ids` *before* calling `send("Target.attachToTarget")`.
**Warning signs:** Two `attached` rows with the same `target_id` and different `session_id` values.

### Pitfall 2: `self.browser` is `None` in Default `isolated` Mode
**What goes wrong:** Service Workers and Shared Workers are silently never captured when Cookie-Editor extension is enabled (default `AppConfig`).
**Why it happens:** `browser_manager.py:1099` explicitly sets `self.browser = None` when calling `launch_persistent_context(...)`.
**How to avoid:** Resolve browser via `self.browser or getattr(self.context, "browser", None)` and call `new_browser_cdp_session()` on it (guarding missing callable cleanly for fake/no-default browsers like `main_chrome`).
**Warning signs:** Dedicated workers record fine, but `workers.jsonl` has zero `service_worker` or `shared_worker` rows in default `isolated` mode.

### Pitfall 3: `test_config_honesty.py` & `test_sse_and_workers.py` Contract Regressions
**What goes wrong:** Existing repo tests fail immediately after wiring `worker_cdp.py`.
**Why it happens:**
- `test_config_honesty.py:124-131` enforces exact `AppConfig` field names and `len(field_names) in (43, 45)`.
- `test_sse_and_workers.py:99-136` calls `bm1.apply_capabilities(s1)` expecting `capabilities["workers"] == "supported"` (and `"disabled"` / `"not_implemented"`), then calls `bm1._on_cdp_target_attached()` / `bm1._on_cdp_target_detached()` directly without running `bm1.run()`.
- `test_phase5_repo_gates.py` enforces LF endings and strict `requirements.txt`/`requirements.lock` contents.
**How to avoid:** Do not add fields to `AppConfig` in Phase 19; keep `apply_capabilities()` returning `"supported"` / `"disabled"` / `"not_implemented"` pre-run (only downgrading dynamically to `"lifecycle_only"` upon actual runtime CDP rejection); keep `BrowserManager._on_cdp_target_attached()` and `_on_cdp_target_detached()` working directly when `page_cdp` is uninitialized.
**Warning signs:** Failures in `test_config_honesty.py`, `test_sse_and_workers.py`, or `test_phase5_repo_gates.py`.

### Pitfall 4: Detached Session Exceptions & Uncaught Listener Errors
**What goes wrong:** Calling `Target.sendMessageToTarget` on a worker that terminates between `attachedToTarget` and `Network.enable` raises `Protocol error (Target.sendMessageToTarget): No session with given id`, or teardown throws on already-closed `page_cdp` / `_worker_browser_cdp`.
**Why it happens:** Dedicated workers and Service Workers can terminate asynchronously at any moment.
**How to avoid:** Wrap every `sendMessageToTarget`, `detachFromTarget`, `setAutoAttach(False)`, `setDiscoverTargets(False)`, and `detach()` call in `try/except Exception` (distinguishing `"No session with given id"` / target-closed errors from non-flat protocol rejection errors so a racing worker close does **NOT** wrongly degrade the entire router to `lifecycle_only`!).
**Warning signs:** Router permanently drops to `lifecycle_only` after a short-lived blob worker terminates immediately!

### Pitfall 5: `main_chrome` Pre-existing Extension / Background Service Workers
**What goes wrong:** In `main_chrome`, `Target.getTargets()` returns Service Workers from extensions (`chrome-extension://...`) or unrelated tabs.
**Why it happens:** Browser-level `Target.setDiscoverTargets` sees all targets in the attached Chrome instance.
**How to avoid:** Cap `max_worker_sessions` (e.g., `64`), cap `max_worker_inflight_per_session` (e.g., `256`), gate emission strictly on `recorder.can_admit_new()`, and consider documenting/tagging `url` honestly (note project policy is full unredacted capture of all tabs — do NOT filter out normal web origins; if skipping anything, be explicit and truthful). Keep `main_chrome` attachment safe when `new_browser_cdp_session()` is absent or raises.

### Pitfall 6: `Network.enable` vs Line-1 Race (`waitForDebuggerOnStart: False`)
**What goes wrong:** An ultra-fast worker that calls `fetch()` synchronously at top-level startup can fire its first request before `sendMessageToTarget("Network.enable")` completes.
**Why it happens:** `waitForDebuggerOnStart` is `False` by default to prevent deadlocks (Future Requirement in `REQUIREMENTS.md`).
**How to avoid:** In tests and docs, wait briefly after worker creation or trigger work via `postMessage` after attach/ready; note the `waitForDebuggerOnStart: False` tradeoff truthfully. Do not flip `waitForDebuggerOnStart` to `True` in Phase 19.

### Pitfall 7: Removing Listeners on `CDPSession`
**What goes wrong:** Re-attaching or closing `_worker_browser_cdp` leaks handlers or raises `AttributeError` on fake sessions lacking `remove_listener` / `off`.
**How to avoid:** Reuse the exact pattern from `browser_manager.py:3912-3924` (check `remove_listener`, then `off`, wrapped in `try/except`).

## Code Examples

### 1. Resolving Dedicated Browser CDP Session (Works in `launch`, `persistent`, and `main_chrome`)
```python
# Pattern verified empirically on Playwright 1.65.2 + browser_manager.py:1099,3503
browser_obj = self._get_browser()  # self.browser or getattr(self.context, "browser", None)
new_session_fn = getattr(browser_obj, "new_browser_cdp_session", None) if browser_obj is not None else None
if callable(new_session_fn):
    self._browser_cdp = new_session_fn()
```

### 2. Sending Child Command via Non-Flat Envelope
```python
# Verified empirically on Playwright 1.65.2 + Chromium 1255
self._next_cmd_id += 1
cmd_id = self._next_cmd_id
parent_cdp.send(
    "Target.sendMessageToTarget",
    {
        "sessionId": session_id,
        "message": json.dumps({"id": cmd_id, "method": method, "params": params or {}}),
    },
)
```

### 3. Safe Protocol-Rejection Classifier (Distinguish Non-Flat Rejection vs Closed Target)
```python
def _is_non_flat_rejection(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in (
            "only flatten protocol",
            "when using flat protocol",
            "not allowed",
            "unsupported",
            "deprecated",
            "invalid parameters",
            "target.sendmessagetotarget",
            "target.attachtotarget",
        )
    ) and "no session with given id" not in msg and "target closed" not in msg
```
*(Wait: double-check error strings — e.g., `"Target.sendMessageToTarget): No session with given id"` contains `"target.sendmessagetotarget"`, which is why checking `"no session with given id" not in msg` and `"no target with given id" not in msg` FIRST is crucial! Even better: match specific protocol phrases `"only flatten protocol"`, `"when using flat protocol"`, `"method wasn't found"`, `"failed to deserialize"` instead of matching method names.)*

### 4. Extracting Compact Console Text & Exception Details from CDP `Runtime.*`
```python
# CDP Runtime.consoleAPICalled arg extraction (unredacted, bounded)
def _format_remote_object(obj: dict, max_len: int) -> tuple[Any, bool]:
    if not isinstance(obj, dict):
        return _truncate_str(str(obj), max_len)
    if "value" in obj:
        val = obj["value"]
        if isinstance(val, str):
            return _truncate_str(val, max_len)
        try:
            encoded = json.dumps(val, ensure_ascii=False, default=str)
        except Exception:
            encoded = str(val)
        if len(encoded) > max_len:
            return encoded[:max_len], True
        return val, False
    # unserializableValue / description (e.g. Error, Object, undefined, NaN)
    raw = obj.get("unserializableValue") or obj.get("description") or obj.get("type", "unknown")
    return _truncate_str(str(raw), max_len)
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|--------------|--------|
| `Target.setAutoAttach(flatten=True)` on page CDP session (`browser_manager.py:2145-2149`) | Page `setAutoAttach(flatten=False, filter=[worker])` + dedicated browser `setDiscoverTargets` + `attachToTarget(flatten=False)` | v4.0 Phase 19 | Captures actual worker `fetch`/XHR requests, responses, console logs, and exceptions instead of lifecycle-only rows. |
| Single `_attached_worker_sessions: set` in `BrowserManager` | Dedicated `WorkerCDPRouter` in `worker_cdp.py` with bounded maps, cross-tier `targetId` dedup, in-flight sentinel, and `lifecycle_only` degradation | v4.0 Phase 19 | Clean isolation, zero `pending_cdp` / `_browser_cdp_session` coupling, race-free Service Worker attachment. |

**Deprecated/outdated:**
- Upstream CDP marks `Target.sendMessageToTarget` / `Target.receivedMessageFromTarget` deprecated in favor of flattened `sessionId` multiplexing, but Playwright Python `1.65.2` does not expose `sessionId` on `CDPSession.send()` or child events [VERIFIED: empirical probe + `.planning/research/PITFALLS.md`]. Therefore `worker_cdp.py` must include clean `lifecycle_only` degradation if a future Chromium build removes non-flat attach.

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | Real `main_chrome` (`connect_over_cdp(no_defaults=True)` against Google Chrome 136+) permits `new_browser_cdp_session()` + `Target.setDiscoverTargets` + `Target.attachToTarget(flatten=False)` identically to isolated Chromium. | Architecture / Empirical Matrix | If Chrome `136+` restricts non-flat attach on `connect_over_cdp`, `WorkerCDPRouter` degrades cleanly to `lifecycle_only` — mitigated by design. |
| A2 | `Target.setAutoAttach(..., filter=[{"type": "worker", "exclude": False}, {"exclude": True}])` is accepted in `launch_persistent_context` and older Chromium 136+ versions (only empirically tested in `launch()` on Chromium 1255). | Empirical Matrix | Mitigated by retrying `setAutoAttach` without `filter` on error and deduplicating by `target_id` in Python. |
| A3 | `worker_id` using `target_id` (falling back to `session_id` / `event_id`) meets Phase 21 Web UI Streams view expectations. | Pattern 1 | Low risk — `target_id` is stable across worker lifecycle and `session_id` is always included separately. |

## Open Questions (RESOLVED)

1. **Worker response bodies (`Network.getResponseBody`)** — **RESOLVED**
   - What we know: Phase 19 goal & WRK-02 specify *"record bounded `fetch`/XHR requests, responses, console logs, and exceptions into `workers.jsonl`"* — response bodies are **not** required by WRK-01/02/03.
   - Decision: Do **not** call `Network.getResponseBody` on worker sessions in Phase 19 (avoids async RPC timeout/teardown hangs on short-lived workers and keeps `workers.jsonl` fast and strictly bounded). Documented as an explicit boundary in `19-01-PLAN.md`.
2. **Worker `extraInfo` wire headers** — **RESOLVED**
   - What we know: Our probe showed `service_worker` emits `Network.requestWillBeSentExtraInfo` / `Network.responseReceivedExtraInfo` via `Target.receivedMessageFromTarget`.
   - Decision: Emit compact unredacted `request_extra` / `response_extra` only for tracked bounded `(sid, requestId)` entries while preserving all base `Network.requestWillBeSent` / `Network.responseReceived` headers unredacted (`19-01-PLAN.md`).
3. **Should `test_sse_and_workers.py` keep testing `bm._on_cdp_target_attached()` directly?** — **RESOLVED**
   - What we know: Lines 125–137 call `_on_cdp_target_attached` and `_on_cdp_target_detached` directly on an unstarted `BrowserManager`.
   - Decision: Yes — keep those two methods intact and callable directly without running `BrowserManager.run()` so all existing tests stay green without weakening coverage (`19-02-PLAN.md`).

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All runtime & tests | ✓ | `3.12.10` | — |
| Playwright for Python | WRK-01, WRK-02, WRK-03 | ✓ | `1.65.2` | — |
| Playwright Chromium binary | WRK-03 integration test | ✓ | `chromium-1255` (`159.0.8154.6`) | — |
| `pytest` + `pytest-timeout` | Verification | ✓ | `9.2.0` / `2.4.0` | — |

**Missing dependencies with no fallback:** None.
**Missing dependencies with fallback:** None.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest 9.2.0` with `pytest-timeout 2.4.0` (`timeout = 60`, `timeout_method = thread`) |
| Config file | `pytest-recorder.ini` (`testpaths = recorder_tests`, markers: `unit`, `integration`) |
| Quick run command | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py -q` |
| Full suite command | `python -m pytest -c pytest-recorder.ini -q` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| WRK-01 | `worker_cdp.py` routes dedicated Workers via page `Target.setAutoAttach(flatten=False, filter=...)` and Service/Shared Workers via dedicated browser CDP `Target.setDiscoverTargets` + `Target.getTargets` + `Target.attachToTarget(flatten=False)` using `Target.sendMessageToTarget`/`Target.receivedMessageFromTarget`; in-flight sentinel prevents double attach; `ctx.browser` fallback works for persistent contexts; zero writes to `BrowserManager._browser_cdp_session` or `NetworkRecorder.pending_cdp` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -q` | ❌ Wave 0 |
| WRK-02 | `Network.enable` + `Runtime.enable` record bounded unredacted `fetch`/XHR requests, responses, console logs, and exceptions into `workers.jsonl` with explicit `worker_id`, `target_type`, `session_id`; `main_chrome_cdp` leaves `Runtime.enable` strictly disabled; rejected non-flat attach degrades cleanly to `lifecycle_only` (without false downgrade on `"No session with given id"`); bounded caps enforce max sessions/in-flight requests/RPC/console text/args | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -q` | ❌ Wave 0 |
| WRK-03 | Isolated headless Chromium (ephemeral `127.0.0.1:0` server, temp `output_dir`/`user_data_dir`) captures dedicated Worker (`fetch` + XHR + `console.*` + thrown error) AND Service Worker (`fetch` + `console.*` + thrown error) into `workers.jsonl` with `worker_id`/`target_type`/`session_id`, zero duplicate SW attach, clean Stop/teardown `detached` emission, and zero worker URL leakage into `NetworkRecorder.pending_cdp` or `manifest.jsonl` | integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m integration -q` | ❌ Wave 0 |

**Additional Regression Gate (must stay green):**
```powershell
python -m pytest -c pytest-recorder.ini recorder_tests/test_sse_and_workers.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_main_chrome_cdp_downloads.py recorder_tests/test_config_honesty.py recorder_tests/test_phase5_repo_gates.py recorder_tests/test_schema_v3_foundation.py -q
```

### Sampling Rate
- **Per task commit:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -q`
- **Per wave merge:** Quick run + regression gate command above
- **Phase gate:** Full suite (`python -m pytest -c pytest-recorder.ini -q`) green before `/gsd-verify-work`

### Wave 0 Gaps
- [ ] `recorder_tests/test_worker_cdp.py` — covers WRK-01 (unit), WRK-02 (unit), and WRK-03 (live isolated headless Chromium integration, ephemeral `127.0.0.1:0` server, verifying both dedicated Worker + Service Worker + Shared Worker if clean, Stop/teardown detachment, `launch_persistent_context` compatibility, and zero `pending_cdp` leakage).
- Framework install: None (`pytest 9.2.0` and Playwright `1.65.2` Chromium already installed).

*(Baseline confirmed: `recorder_tests/test_sse_and_workers.py` passed `2 passed in 10.05s`.)*

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | Local recorder process; no new auth endpoint introduced in Phase 19. |
| V3 Session Management | no | CDP `sessionId` is internal browser protocol state, never exposed as an HTTP session cookie. |
| V4 Access Control | yes | Pure-CDP (`main_chrome_cdp`) exclusion enforced in both `BrowserManager` and `WorkerCDPRouter`; no access to real user profiles during tests. |
| V5 Input Validation | yes | Validate incoming CDP dicts/JSON messages (`json.loads` wrapped in `try/except`, type-check `sessionId`/`targetId`/`method`), validate stream filenames via existing `StorageManager.append_stream_jsonl()` (`workers.jsonl`). |
| V6 Cryptography | no | No crypto operations added. |

### Known Threat Patterns for CDP Worker Routing

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Malformed/huge JSON payload inside `Target.receivedMessageFromTarget` | Denial of Service | Wrap `json.loads` in `try/except`; cap max sessions (`64`), in-flight requests per session (`256`), RPC entries, console args (`20` × `4096`), console text/stack (`16384`), and route through bounded `PersistenceWorker` (`required=False`). |
| Runaway worker creation / SW churn exhausting memory | Denial of Service | Enforce `max_worker_sessions` cap and evict session + pending requests/RPC maps immediately on `Target.detachedFromTarget`, `Target.targetDestroyed`, page close, Stop, and browser close. |
| Path traversal via worker URL or filename | Tampering | Worker records always append to fixed literal `"workers.jsonl"` validated by `StorageManager.append_stream_jsonl()`. |
| Accidental redaction of captured worker headers/tokens | Policy violation | Preserve `headers`, `console` args, and `exception` strings verbatim unredacted (bounded only by explicit length caps with `truncated: true`). |
| Deadlocking browser/worker via `waitForDebuggerOnStart: True` | Availability | Keep `waitForDebuggerOnStart: False` strictly hardcoded in Phase 19. |

## Sources

### Primary (HIGH confidence)
- Direct codebase inspection this session:
  - `browser_manager.py` (lines 1–120, 420–560, 750–860, 940–1160, 1680–1810, 1900–1960, 2095–2270, 2870–2960, 3070–3115, 3220–3370, 3440–3560, 3860–3960)
  - `network_recorder.py` (lines 100–150, 635, 3184–3255)
  - `storage.py` (lines 1–180, 815–875, 920–1050)
  - `models.py` (lines 1–100)
  - `config.py` (lines 100–183)
  - `pytest-recorder.ini`
  - `recorder_tests/test_sse_and_workers.py`, `recorder_tests/test_pure_cdp_mode.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_phase5_repo_gates.py`, `recorder_tests/test_network_provenance_extrainfo.py`, `recorder_tests/test_main_chrome_cdp_downloads.py`
- Empirical runtime probes executed this session on Python `3.12.10` / Playwright `1.65.2` / Chromium `1255` (`159.0.8154.6`), testing both `launch()` and `launch_persistent_context()`, dedicated Workers, Service Workers, Shared Workers, `filter`, duplicate-attach greenlet race, detached-session send error, and teardown.
- Baseline test execution: `python -m pytest -c pytest-recorder.ini recorder_tests/test_sse_and_workers.py -q` → `2 passed in 10.05s`.

### Secondary (MEDIUM confidence)
- `.planning/research/ARCHITECTURE.md`, `.planning/research/PITFALLS.md`, `.planning/research/STACK.md`, `.planning/research/FEATURES.md` (prior v4.0 milestone research corroborated against live files and probes).

### Tertiary (LOW confidence)
- Real `main_chrome` Chrome 136+ `connect_over_cdp(no_defaults=True)` non-flat attach behavior (logged in Assumptions Log as A1; mitigated by `lifecycle_only` fallback).

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH - verified installed versions, zero new deps, repo gates read verbatim.
- Architecture: HIGH - empirically verified against real Playwright `1.65.2` / Chromium `1255` in both `launch` and `launch_persistent_context` modes.
- Pitfalls: HIGH - greenlet duplicate-attach race, `self.browser = None`, `test_config_honesty.py` field lock, `test_sse_and_workers.py` direct-method contracts, and detached-session error text all observed directly.

**Research date:** 2026-12-25
**Valid until:** 2027-01-24 (stable within pinned Playwright `1.65.2`; re-verify if Playwright/Chromium is upgraded)
