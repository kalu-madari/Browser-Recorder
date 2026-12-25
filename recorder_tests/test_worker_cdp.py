"""Unit tests for WorkerCDPRouter non-flattened CDP routing (WRK-01, WRK-02)."""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

from worker_cdp import (
    DEFAULT_MAX_CONSOLE_ARG_LEN,
    DEFAULT_MAX_CONSOLE_ARGS,
    DEFAULT_MAX_CONSOLE_STACK_LEN,
    DEFAULT_MAX_CONSOLE_TEXT_LEN,
    DEFAULT_MAX_INFLIGHT_PER_SESSION,
    DEFAULT_MAX_PENDING_RPC,
    DEFAULT_MAX_WORKER_SESSIONS,
    WORKER_SOURCE,
    WorkerCDPRouter,
)


class _FakeCDPSession:
    def __init__(
        self,
        *,
        on_send: Optional[Callable[[str, Dict[str, Any], "_FakeCDPSession"], Any]] = None,
        fail_detach: Optional[Exception] = None,
        use_off_only: bool = False,
    ) -> None:
        self.commands: List[Tuple[str, Dict[str, Any]]] = []
        self.listeners: Dict[str, List[Callable[[Dict[str, Any]], None]]] = {}
        self.removed: List[Tuple[str, Any]] = []
        self.detached = False
        self._on_send = on_send
        self._fail_detach = fail_detach
        if use_off_only:
            self.off = self._remove_impl
        else:
            self.remove_listener = self._remove_impl

    def on(self, event_name: str, handler: Callable[[Dict[str, Any]], None]) -> None:
        self.listeners.setdefault(event_name, []).append(handler)

    def _remove_impl(self, event_name: str, handler: Any) -> None:
        self.removed.append((event_name, handler))
        handlers = self.listeners.get(event_name, [])
        if handler in handlers:
            handlers.remove(handler)

    def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        payload = dict(params or {})
        self.commands.append((method, payload))
        if self._on_send is not None:
            return self._on_send(method, payload, self)
        return {}

    def detach(self) -> None:
        self.detached = True
        if self._fail_detach is not None:
            raise self._fail_detach

    def emit(self, event_name: str, payload: Dict[str, Any]) -> None:
        for handler in list(self.listeners.get(event_name, [])):
            handler(payload)

    def child_messages(self, session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for method, params in self.commands:
            if method != "Target.sendMessageToTarget":
                continue
            if session_id is not None and params.get("sessionId") != session_id:
                continue
            out.append(json.loads(params["message"]))
        return out


class _FakeBrowser:
    def __init__(self, session: Optional[_FakeCDPSession], *, expose_session: bool = True) -> None:
        self._session = session
        if expose_session:
            self.new_browser_cdp_session = self._new_browser_cdp_session

    def _new_browser_cdp_session(self) -> Optional[_FakeCDPSession]:
        return self._session


class _FakeContext:
    def __init__(self, browser: Optional[_FakeBrowser]) -> None:
        self.browser = browser


def _emit_child(
    cdp: _FakeCDPSession,
    session_id: str,
    method: str,
    params: Dict[str, Any],
) -> None:
    cdp.emit(
        "Target.receivedMessageFromTarget",
        {
            "sessionId": session_id,
            "message": json.dumps({"method": method, "params": params}),
        },
    )


def _assert_provenance(
    record: Dict[str, Any],
    *,
    worker_id: str,
    target_type: str,
    target_id: Optional[str],
    session_id: Optional[str],
) -> None:
    assert record["worker_id"] == worker_id
    assert record["target_type"] == target_type
    assert record["target_id"] == target_id
    assert record["session_id"] == session_id
    assert record["source"] == WORKER_SOURCE


@pytest.mark.unit
def test_worker_router_tracer_dedicated_and_service_worker_end_to_end() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    page_cdp = _FakeCDPSession()

    def _browser_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.getTargets":
            return {
                "targetInfos": [
                    {
                        "targetId": "sw-target-1",
                        "type": "service_worker",
                        "url": "http://127.0.0.1/sw.js",
                    },
                    {
                        "targetId": "page-target-1",
                        "type": "page",
                        "url": "http://127.0.0.1/",
                    },
                ]
            }
        if method == "Target.attachToTarget":
            assert params == {"targetId": "sw-target-1", "flatten": False}
            return {"sessionId": "sw-sess-1"}
        return {}

    browser_cdp = _FakeCDPSession(on_send=_browser_on_send)
    fake_ctx = _FakeContext(_FakeBrowser(browser_cdp))

    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: fake_ctx.browser,
        browser_mode="isolated",
        enabled=True,
    )

    assert router.mode == "full"
    assert router.enabled is True

    # Attach page -> configures dedicated worker auto-attach AND starts browser discovery.
    router.attach_page("page-001", page_cdp)

    assert page_cdp.commands == [
        (
            "Target.setAutoAttach",
            {
                "autoAttach": True,
                "waitForDebuggerOnStart": False,
                "flatten": False,
                "filter": [{"type": "worker", "exclude": False}, {"exclude": True}],
            },
        )
    ]
    assert router.browser_cdp_attached is True
    assert browser_cdp.commands[0] == (
        "Target.setDiscoverTargets",
        {
            "discover": True,
            "filter": [
                {"type": "service_worker", "exclude": False},
                {"type": "shared_worker", "exclude": False},
                {"exclude": True},
            ],
        },
    )
    assert browser_cdp.commands[1] == ("Target.getTargets", {})
    assert browser_cdp.commands[2] == (
        "Target.attachToTarget",
        {"targetId": "sw-target-1", "flatten": False},
    )

    sw_cmds = [m["method"] for m in browser_cdp.child_messages("sw-sess-1")]
    assert sw_cmds == ["Network.enable", "Runtime.enable"]

    # Dedicated worker attaches via page CDP session.
    page_cdp.emit(
        "Target.attachedToTarget",
        {
            "sessionId": "ded-sess-1",
            "targetInfo": {
                "targetId": "ded-target-1",
                "type": "worker",
                "url": "http://127.0.0.1/worker.js",
            },
            "waitingForDebugger": False,
        },
    )
    ded_cmds = [m["method"] for m in page_cdp.child_messages("ded-sess-1")]
    assert ded_cmds == ["Network.enable", "Runtime.enable"]
    assert router.active_session_count == 2
    assert router.is_session_tracked("ded-sess-1") is True
    assert router.is_session_tracked("sw-sess-1") is True

    # Emit network lifecycle, console, and exception for dedicated worker.
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Network.requestWillBeSent",
        {
            "requestId": "req-1",
            "request": {
                "url": "http://127.0.0.1/ded-api",
                "method": "POST",
                "headers": {"Authorization": "Bearer secret-tok"},
                "hasPostData": True,
            },
            "type": "Fetch",
            "initiator": {"type": "script"},
        },
    )
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Network.requestWillBeSentExtraInfo",
        {
            "requestId": "req-1",
            "headers": {"Cookie": "sid=abc123"},
            "associatedCookies": [{"cookie": {"name": "sid", "value": "abc123"}}],
        },
    )
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Network.responseReceived",
        {
            "requestId": "req-1",
            "response": {
                "url": "http://127.0.0.1/ded-api",
                "status": 200,
                "statusText": "OK",
                "mimeType": "application/json",
                "headers": {"Set-Cookie": "sid=xyz789"},
                "fromDiskCache": False,
                "fromServiceWorker": False,
                "protocol": "http/1.1",
                "remoteIPAddress": "127.0.0.1",
                "remotePort": 8080,
            },
        },
    )
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Network.responseReceivedExtraInfo",
        {
            "requestId": "req-1",
            "statusCode": 200,
            "headers": {"X-Wire": "yes"},
            "blockedCookies": [],
        },
    )
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Network.loadingFinished",
        {"requestId": "req-1", "encodedDataLength": 42},
    )
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Runtime.consoleAPICalled",
        {
            "type": "log",
            "args": [{"type": "string", "value": "ded-hello"}, {"type": "number", "value": 7}],
            "stackTrace": {
                "callFrames": [
                    {
                        "functionName": "run",
                        "url": "http://127.0.0.1/worker.js",
                        "lineNumber": 10,
                        "columnNumber": 2,
                    }
                ]
            },
        },
    )
    _emit_child(
        page_cdp,
        "ded-sess-1",
        "Runtime.exceptionThrown",
        {
            "exceptionDetails": {
                "text": "Uncaught Error: ded boom",
                "url": "http://127.0.0.1/worker.js",
                "lineNumber": 15,
                "columnNumber": 4,
                "exception": {
                    "className": "Error",
                    "description": "Error: ded boom\n    at worker.js:15:4",
                },
            }
        },
    )

    # Emit service worker network request and loading failure.
    _emit_child(
        browser_cdp,
        "sw-sess-1",
        "Network.requestWillBeSent",
        {
            "requestId": "sw-req-1",
            "request": {
                "url": "http://127.0.0.1/sw-api",
                "method": "GET",
                "headers": {"X-SW": "1"},
            },
            "type": "Fetch",
        },
    )
    _emit_child(
        browser_cdp,
        "sw-sess-1",
        "Network.loadingFailed",
        {"requestId": "sw-req-1", "errorText": "net::ERR_FAILED", "canceled": True},
    )

    # Clean detach_all and close.
    router.detach_all(emit_events=True)
    assert router.active_session_count == 0
    assert (
        "Target.setAutoAttach",
        {"autoAttach": False, "waitForDebuggerOnStart": False, "flatten": False},
    ) in page_cdp.commands
    assert ("Target.setDiscoverTargets", {"discover": False}) in browser_cdp.commands

    router.close()
    assert browser_cdp.detached is True
    assert browser_cdp.listeners == {
        k: [] for k in browser_cdp.listeners
    }
    assert page_cdp.listeners == {
        k: [] for k in page_cdp.listeners
    }

    # Verify records and provenance.
    ded_events = [rec for pid, rec in events if pid == "page-001"]
    sw_events = [rec for pid, rec in events if pid == "browser"]
    for rec in ded_events:
        _assert_provenance(
            rec,
            worker_id="ded-target-1",
            target_type="worker",
            target_id="ded-target-1",
            session_id="ded-sess-1",
        )
    for rec in sw_events:
        _assert_provenance(
            rec,
            worker_id="sw-target-1",
            target_type="service_worker",
            target_id="sw-target-1",
            session_id="sw-sess-1",
        )

    assert [r["event"] for r in ded_events if r["kind"] == "lifecycle"] == ["attached", "detached"]
    assert [r["event"] for r in ded_events if r["kind"] == "network"] == [
        "request",
        "request_extra",
        "response",
        "response_extra",
        "loading_finished",
    ]
    req_rec = next(r for r in ded_events if r.get("event") == "request")
    assert req_rec["headers"]["Authorization"] == "Bearer secret-tok"
    resp_rec = next(r for r in ded_events if r.get("event") == "response")
    assert resp_rec["headers"]["Set-Cookie"] == "sid=xyz789"
    assert resp_rec["remote_ip"] == "127.0.0.1"
    console_rec = next(r for r in ded_events if r["kind"] == "console")
    assert console_rec["type"] == "log"
    assert console_rec["text"] == "ded-hello 7"
    assert console_rec["truncated"] is False
    exc_rec = next(r for r in ded_events if r["kind"] == "exception")
    assert exc_rec["name"] == "Error"
    assert "ded boom" in exc_rec["message"]

    assert [r["event"] for r in sw_events if r["kind"] == "lifecycle"] == ["attached", "detached"]
    assert [r["event"] for r in sw_events if r["kind"] == "network"] == [
        "request",
        "loading_failed",
    ]
    failed_rec = next(r for r in sw_events if r.get("event") == "loading_failed")
    assert failed_rec["error_text"] == "net::ERR_FAILED"
    assert failed_rec["canceled"] is True

    # Never call Network.getResponseBody or waitForDebuggerOnStart=True.
    all_child_methods = [
        m["method"]
        for m in page_cdp.child_messages() + browser_cdp.child_messages()
    ]
    assert "Network.getResponseBody" not in all_child_methods
    for method, params in page_cdp.commands:
        if method == "Target.setAutoAttach":
            assert params["waitForDebuggerOnStart"] is False


@pytest.mark.unit
def test_worker_router_greenlet_race_single_attach() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    attach_calls = 0

    def _browser_on_send(method: str, params: Dict[str, Any], sess: _FakeCDPSession) -> Any:
        nonlocal attach_calls
        if method == "Target.getTargets":
            return {"targetInfos": []}
        if method == "Target.attachToTarget":
            attach_calls += 1
            # Simulate Playwright greenlet yield: targetInfoChanged fires mid-attach.
            sess.emit(
                "Target.targetInfoChanged",
                {
                    "targetInfo": {
                        "targetId": params["targetId"],
                        "type": "service_worker",
                        "url": "http://127.0.0.1/sw.js",
                    }
                },
            )
            return {"sessionId": f"sw-sess-{attach_calls}"}
        return {}

    browser_cdp = _FakeCDPSession(on_send=_browser_on_send)
    fake_ctx = _FakeContext(_FakeBrowser(browser_cdp))
    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: fake_ctx.browser,
        browser_mode="isolated",
        enabled=True,
    )

    assert router.ensure_browser_discovery() is True
    browser_cdp.emit(
        "Target.targetCreated",
        {
            "targetInfo": {
                "targetId": "sw-race-1",
                "type": "service_worker",
                "url": "http://127.0.0.1/sw.js",
            }
        },
    )

    assert attach_calls == 1
    assert router.active_session_count == 1
    attached = [r for _p, r in events if r.get("event") == "attached"]
    assert len(attached) == 1
    assert attached[0]["target_id"] == "sw-race-1"
    assert attached[0]["session_id"] == "sw-sess-1"
    router.close()


@pytest.mark.unit
def test_worker_router_filter_fallback_and_cross_tier_dedup() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    degrades: List[Dict[str, Any]] = []

    def _page_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.setAutoAttach" and "filter" in params:
            raise RuntimeError("Protocol error (Target.setAutoAttach): Invalid parameters: filter")
        return {}

    def _browser_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.getTargets":
            return {
                "targetInfos": [
                    {
                        "targetId": "sw-shared-tid",
                        "type": "service_worker",
                        "url": "http://127.0.0.1/sw.js",
                    }
                ]
            }
        if method == "Target.attachToTarget":
            return {"sessionId": "sw-browser-sid"}
        return {}

    page_cdp = _FakeCDPSession(on_send=_page_on_send)
    browser_cdp = _FakeCDPSession(on_send=_browser_on_send)
    fake_ctx = _FakeContext(_FakeBrowser(browser_cdp))

    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: fake_ctx.browser,
        on_degrade=lambda info: degrades.append(info),
        browser_mode="isolated",
        enabled=True,
    )

    router.attach_page("page-001", page_cdp)

    assert router.mode == "full"
    assert degrades == []
    assert len(page_cdp.commands) == 2
    assert "filter" in page_cdp.commands[0][1]
    assert "filter" not in page_cdp.commands[1][1]
    assert page_cdp.commands[1][1]["flatten"] is False

    # Same service_worker arrives on page tier (since filter was unsupported).
    accepted = router.handle_page_target_attached(
        "page-001",
        {
            "sessionId": "sw-page-sid",
            "targetInfo": {
                "targetId": "sw-shared-tid",
                "type": "service_worker",
                "url": "http://127.0.0.1/sw.js",
            },
        },
    )
    assert accepted is False
    assert router.active_session_count == 1
    attached = [r for _p, r in events if r.get("event") == "attached"]
    assert len(attached) == 1
    assert attached[0]["session_id"] == "sw-browser-sid"
    router.close()


@pytest.mark.unit
def test_worker_router_shared_worker_and_target_destroyed_single_detach() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []

    def _browser_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.getTargets":
            return {"targetInfos": []}
        if method == "Target.attachToTarget":
            return {"sessionId": "shw-sess-1"}
        return {}

    browser_cdp = _FakeCDPSession(on_send=_browser_on_send)
    # Persistent context fallback: bm.browser is None, ctx.browser has new_browser_cdp_session.
    persistent_ctx = _FakeContext(_FakeBrowser(browser_cdp))
    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: None or getattr(persistent_ctx, "browser", None),
        browser_mode="isolated",
        enabled=True,
    )

    assert router.ensure_browser_discovery() is True
    browser_cdp.emit(
        "Target.targetCreated",
        {
            "targetInfo": {
                "targetId": "shw-target-1",
                "type": "shared_worker",
                "url": "http://127.0.0.1/shared.js",
            }
        },
    )
    _emit_child(
        browser_cdp,
        "shw-sess-1",
        "Network.requestWillBeSent",
        {
            "requestId": "shw-r1",
            "request": {"url": "http://127.0.0.1/shared-api", "method": "GET", "headers": {}},
        },
    )
    _emit_child(
        browser_cdp,
        "shw-sess-1",
        "Runtime.consoleAPICalled",
        {"type": "warn", "args": [{"type": "string", "value": "shared-warn"}]},
    )
    _emit_child(
        browser_cdp,
        "shw-sess-1",
        "Runtime.exceptionThrown",
        {"exceptionDetails": {"text": "shared-err", "url": "http://127.0.0.1/shared.js"}},
    )

    # Both targetDestroyed and detachedFromTarget fire -> only ONE detached row emitted.
    browser_cdp.emit("Target.targetDestroyed", {"targetId": "shw-target-1"})
    browser_cdp.emit("Target.detachedFromTarget", {"sessionId": "shw-sess-1"})

    assert router.active_session_count == 0
    shw_events = [r for pid, r in events if pid == "browser"]
    assert all(r["target_type"] == "shared_worker" for r in shw_events)
    assert [r["event"] for r in shw_events if r["kind"] == "lifecycle"] == ["attached", "detached"]
    assert any(r["kind"] == "network" and r["event"] == "request" for r in shw_events)
    assert any(r["kind"] == "console" and r["text"] == "shared-warn" for r in shw_events)
    assert any(r["kind"] == "exception" and r["text"] == "shared-err" for r in shw_events)
    router.close()

    # Missing new_browser_cdp_session degrades gracefully without breaking dedicated workers.
    no_browser_page_cdp = _FakeCDPSession()
    no_browser_router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: _FakeBrowser(None, expose_session=False),
        browser_mode="isolated",
        enabled=True,
    )
    no_browser_router.attach_page("page-002", no_browser_page_cdp)
    assert no_browser_router.mode == "full"
    assert no_browser_router.browser_cdp_attached is False
    assert no_browser_router.handle_page_target_attached(
        "page-002",
        {
            "sessionId": "ded-only-1",
            "targetInfo": {"targetId": "ded-only-t1", "type": "worker", "url": "http://127.0.0.1/w.js"},
        },
    ) is True
    no_browser_router.close()


@pytest.mark.unit
def test_worker_router_pure_cdp_mode_strictly_disabled() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    page_cdp = _FakeCDPSession()
    browser_cdp = _FakeCDPSession()
    fake_ctx = _FakeContext(_FakeBrowser(browser_cdp))

    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: fake_ctx.browser,
        browser_mode="main_chrome_cdp",
        enabled=True,
    )

    assert router.mode == "disabled"
    assert router.enabled is False

    router.attach_page("page-001", page_cdp)
    assert router.ensure_browser_discovery() is False
    assert (
        router.handle_page_target_attached(
            "page-001",
            {
                "sessionId": "ded-1",
                "targetInfo": {"targetId": "t-1", "type": "worker", "url": "http://x/w.js"},
            },
        )
        is False
    )
    router.re_enable({"page-001": page_cdp})
    router.close()

    assert page_cdp.commands == []
    assert browser_cdp.commands == []
    assert events == []

    # Direct guard on _send_child_command forbids Runtime.* in main_chrome_cdp mode.
    from worker_cdp import WorkerSession

    dummy = WorkerSession(
        session_id="s",
        target_id="t",
        worker_id="t",
        target_type="worker",
        page_id="page-001",
        url="",
        parent_kind="page",
        parent_cdp=page_cdp,
    )
    with pytest.raises(RuntimeError, match="Runtime"):
        router._send_child_command(dummy, "Runtime.enable")


@pytest.mark.unit
def test_worker_router_lifecycle_only_degradation_vs_closed_session_race() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    degrades: List[Dict[str, Any]] = []
    fail_send_msg: Optional[Exception] = None

    def _page_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.sendMessageToTarget" and fail_send_msg is not None:
            raise fail_send_msg
        return {}

    page_cdp = _FakeCDPSession(on_send=_page_on_send)
    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: None,
        on_degrade=lambda info: degrades.append(info),
        browser_mode="isolated",
        enabled=True,
    )
    router.attach_page("page-001", page_cdp)

    # Closed/missing target errors must NOT degrade the router.
    for closed_err in (
        "Protocol error (Target.sendMessageToTarget): No session with given id",
        "No target with given id",
        "Target closed",
    ):
        fail_send_msg = RuntimeError(closed_err)
        sid = f"short-{abs(hash(closed_err))}"
        tid = f"tid-{abs(hash(closed_err))}"
        router.handle_page_target_attached(
            "page-001",
            {
                "sessionId": sid,
                "targetInfo": {"targetId": tid, "type": "worker", "url": "blob:http://127.0.0.1/short"},
            },
        )
        assert router.mode == "full"
        assert degrades == []
        assert router.is_session_tracked(sid) is False

    # Actual non-flat rejection MUST degrade once, retry flatten=True, and call on_degrade once.
    fail_send_msg = RuntimeError("When using flat protocol, Target.sendMessageToTarget is unsupported")
    router.handle_page_target_attached(
        "page-001",
        {
            "sessionId": "deg-sess-1",
            "targetInfo": {"targetId": "deg-tid-1", "type": "worker", "url": "http://127.0.0.1/w1.js"},
        },
    )
    # Second non-flat error must NOT emit duplicate degraded event / callback.
    router._enter_lifecycle_only(
        "page-001", "attach_to_target", "service_worker", "sw-x", RuntimeError("Only flatten protocol")
    )

    assert router.mode == "lifecycle_only"
    assert len(degrades) == 1
    assert degrades[0]["fallback"] == "lifecycle_only"
    degraded_rows = [r for _p, r in events if r.get("event") == "degraded"]
    assert len(degraded_rows) == 1
    assert degraded_rows[0]["fallback"] == "lifecycle_only"

    # Retried page setAutoAttach with flatten=True.
    auto_attach_cmds = [p for m, p in page_cdp.commands if m == "Target.setAutoAttach"]
    assert any(p.get("flatten") is True for p in auto_attach_cmds)

    # Lifecycle attach/detach still recorded in lifecycle_only mode (without Network/Runtime enable).
    fail_send_msg = None
    cmds_before = len(page_cdp.child_messages())
    router.handle_page_target_attached(
        "page-001",
        {
            "sessionId": "lc-sess-1",
            "targetInfo": {"targetId": "lc-tid-1", "type": "worker", "url": "http://127.0.0.1/w2.js"},
        },
    )
    router.handle_page_target_detached("page-001", {"sessionId": "lc-sess-1"})
    assert len(page_cdp.child_messages()) == cmds_before
    lc_events = [r["event"] for _p, r in events if r.get("session_id") == "lc-sess-1"]
    assert lc_events == ["attached", "detached"]
    router.close()


@pytest.mark.unit
def test_worker_router_bounds_malformed_json_and_unredacted_values() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    page_cdp = _FakeCDPSession()
    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: None,
        browser_mode="isolated",
        enabled=True,
    )
    router.attach_page("page-001", page_cdp)

    # Max worker sessions cap (64) rejects the 65th attach.
    for i in range(DEFAULT_MAX_WORKER_SESSIONS):
        assert (
            router.handle_page_target_attached(
                "page-001",
                {
                    "sessionId": f"ws-{i}",
                    "targetInfo": {"targetId": f"wt-{i}", "type": "worker", "url": f"http://x/{i}.js"},
                },
            )
            is True
        )
    assert router.active_session_count == DEFAULT_MAX_WORKER_SESSIONS
    child_count_at_cap = len(page_cdp.child_messages())
    assert (
        router.handle_page_target_attached(
            "page-001",
            {
                "sessionId": "ws-overflow",
                "targetInfo": {"targetId": "wt-overflow", "type": "worker", "url": "http://x/over.js"},
            },
        )
        is False
    )
    assert router.active_session_count == DEFAULT_MAX_WORKER_SESSIONS
    assert len(page_cdp.child_messages()) == child_count_at_cap
    assert not any(r.get("session_id") == "ws-overflow" for _p, r in events)

    # Malformed payloads safely ignored.
    page_cdp.emit("Target.receivedMessageFromTarget", {"sessionId": "ws-0", "message": "{not-json"})
    page_cdp.emit("Target.receivedMessageFromTarget", {"sessionId": "ws-0", "message": "[1,2,3]"})
    page_cdp.emit(
        "Target.receivedMessageFromTarget",
        {"sessionId": "ws-0", "message": json.dumps({"method": "Network.requestWillBeSent", "params": "bad"})},
    )
    page_cdp.emit("Target.receivedMessageFromTarget", {"sessionId": "ws-0", "message": 123})
    page_cdp.emit("Target.receivedMessageFromTarget", "not-a-dict")  # type: ignore[arg-type]

    # In-flight request FIFO cap (256) evicts oldest.
    sess0 = router._sessions["ws-0"]
    total_reqs = DEFAULT_MAX_INFLIGHT_PER_SESSION + 5
    for i in range(total_reqs):
        _emit_child(
            page_cdp,
            "ws-0",
            "Network.requestWillBeSent",
            {
                "requestId": f"req-{i}",
                "request": {
                    "url": f"http://x/api/{i}",
                    "method": "GET",
                    "headers": {
                        "Authorization": "Bearer unredacted-token-123",
                        "Cookie": "session=raw-cookie-val",
                    },
                },
            },
        )
    assert len(sess0.pending_requests) == DEFAULT_MAX_INFLIGHT_PER_SESSION
    assert "req-0" not in sess0.pending_requests
    assert f"req-{total_reqs - 1}" in sess0.pending_requests

    # Extra info ignored for evicted req-0, emitted verbatim for live latest req.
    _emit_child(
        page_cdp,
        "ws-0",
        "Network.requestWillBeSentExtraInfo",
        {"requestId": "req-0", "headers": {"Cookie": "dropped"}},
    )
    _emit_child(
        page_cdp,
        "ws-0",
        "Network.requestWillBeSentExtraInfo",
        {"requestId": f"req-{total_reqs - 1}", "headers": {"Cookie": "kept=raw-secret"}},
    )
    _emit_child(
        page_cdp,
        "ws-0",
        "Network.responseReceived",
        {
            "requestId": f"req-{total_reqs - 1}",
            "response": {
                "url": f"http://x/api/{total_reqs - 1}",
                "status": 200,
                "headers": {"Set-Cookie": "auth=raw-set-cookie; HttpOnly"},
            },
        },
    )
    extras = [r for _p, r in events if r.get("event") == "request_extra"]
    assert [e["request_id"] for e in extras] == [f"req-{total_reqs - 1}"]
    assert extras[0]["headers"]["Cookie"] == "kept=raw-secret"
    req_last = [r for _p, r in events if r.get("event") == "request"][-1]
    assert req_last["headers"]["Authorization"] == "Bearer unredacted-token-123"
    assert req_last["headers"]["Cookie"] == "session=raw-cookie-val"
    resp_last = [r for _p, r in events if r.get("event") == "response"][-1]
    assert resp_last["headers"]["Set-Cookie"] == "auth=raw-set-cookie; HttpOnly"

    # Console truncation caps: >20 args, >4096 arg len, >16384 text, >16384 stack.
    oversized_args = [
        {"type": "string", "value": f"tok-{i}-" + ("A" * (DEFAULT_MAX_CONSOLE_ARG_LEN + 50))}
        for i in range(DEFAULT_MAX_CONSOLE_ARGS + 3)
    ]
    huge_frames = [
        {
            "functionName": "fn" + ("x" * 200),
            "url": "http://127.0.0.1/worker.js",
            "lineNumber": i,
            "columnNumber": 1,
        }
        for i in range(120)
    ]
    _emit_child(
        page_cdp,
        "ws-0",
        "Runtime.consoleAPICalled",
        {"type": "log", "args": oversized_args, "stackTrace": {"callFrames": huge_frames}},
    )
    console_rec = next(r for _p, r in events if r["kind"] == "console")
    assert console_rec["truncated"] is True
    assert len(console_rec["args"]) == DEFAULT_MAX_CONSOLE_ARGS
    assert len(console_rec["args"][0]) == DEFAULT_MAX_CONSOLE_ARG_LEN
    assert console_rec["args"][0].startswith("tok-0-")
    assert len(console_rec["text"]) == DEFAULT_MAX_CONSOLE_TEXT_LEN
    assert len(console_rec["stack_trace"]) == DEFAULT_MAX_CONSOLE_STACK_LEN

    # Pending RPC FIFO cap (512) and purge on session detach.
    router._pending_rpc.clear()
    for _ in range(DEFAULT_MAX_PENDING_RPC + 4):
        router._send_child_command(sess0, "Network.setCacheDisabled", {"cacheDisabled": False})
    assert len(router._pending_rpc) == DEFAULT_MAX_PENDING_RPC
    router.handle_page_target_detached("page-001", {"sessionId": "ws-0"})
    assert len(router._pending_rpc) == 0

    router.close()


@pytest.mark.unit
def test_worker_router_detach_all_and_re_enable_idempotent() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    page1_cdp = _FakeCDPSession()
    page2_cdp = _FakeCDPSession()

    def _browser_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.getTargets":
            return {"targetInfos": []}
        if method == "Target.attachToTarget":
            return {"sessionId": f"sw-for-{params['targetId']}"}
        return {}

    browser_cdp = _FakeCDPSession(on_send=_browser_on_send, fail_detach=RuntimeError("boom"), use_off_only=True)
    fake_ctx = _FakeContext(_FakeBrowser(browser_cdp))
    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: fake_ctx.browser,
        browser_mode="isolated",
        enabled=True,
    )

    router.attach_page("page-001", page1_cdp)
    router.attach_page("page-002", page2_cdp)
    assert router.active_session_count == 0
    assert len(browser_cdp.listeners["Target.targetCreated"]) == 1

    # Attach dedicated worker on page-001 and a service worker on browser.
    assert router.handle_page_target_attached(
        "page-001",
        {"sessionId": "p1-w1", "targetInfo": {"targetId": "p1-t1", "type": "worker", "url": "http://x/1.js"}},
    )
    browser_cdp.emit(
        "Target.targetCreated",
        {"targetInfo": {"targetId": "sw-t1", "type": "service_worker", "url": "http://x/sw1.js"}},
    )
    assert router.active_session_count == 2

    # detach_page only evicts page-001's dedicated workers, NOT browser service worker.
    router.detach_page("page-001")
    assert router.is_session_tracked("p1-w1") is False
    assert router.is_session_tracked("sw-for-sw-t1") is True

    # Stop -> detach_all pauses router and disables live auto-attach/discovery.
    router.detach_all(emit_events=True)
    assert router.active_session_count == 0
    assert (
        "Target.setAutoAttach",
        {"autoAttach": False, "waitForDebuggerOnStart": False, "flatten": False},
    ) in page2_cdp.commands
    assert ("Target.setDiscoverTargets", {"discover": False}) in browser_cdp.commands

    # While paused, incoming worker attaches and targetCreated events are ignored.
    count_before = len(events)
    assert (
        router.handle_page_target_attached(
            "page-002",
            {"sessionId": "paused-w", "targetInfo": {"targetId": "paused-t", "type": "worker", "url": "http://x/p.js"}},
        )
        is False
    )
    browser_cdp.emit(
        "Target.targetCreated",
        {"targetInfo": {"targetId": "paused-sw", "type": "service_worker", "url": "http://x/psw.js"}},
    )
    assert router.active_session_count == 0
    assert len(events) == count_before

    # Start again -> re_enable clears pause and re-enables without duplicating listeners.
    router.re_enable({"page-002": page2_cdp})
    assert len(page2_cdp.listeners["Target.attachedToTarget"]) == 1
    assert len(browser_cdp.listeners["Target.targetCreated"]) == 1
    assert page2_cdp.commands[-1][0] == "Target.setAutoAttach"
    assert page2_cdp.commands[-1][1]["autoAttach"] is True
    assert any(m == "Target.setDiscoverTargets" and p.get("discover") is True for m, p in browser_cdp.commands[-2:])
    assert browser_cdp.commands[-1] == ("Target.getTargets", {})

    # Close uses off() fallback and swallows detach errors cleanly.
    router.close()
    router.close()  # idempotent
    assert browser_cdp.detached is True
    assert all(len(hs) == 0 for hs in browser_cdp.listeners.values())


@pytest.mark.unit
def test_worker_router_rejects_wait_for_debugger_and_get_response_body() -> None:
    events: List[Tuple[str, Dict[str, Any]]] = []
    page_cdp = _FakeCDPSession()
    router = WorkerCDPRouter(
        emit_event=lambda pid, rec: events.append((pid, rec)),
        get_browser=lambda: None,
        browser_mode="isolated",
        enabled=True,
    )
    router.attach_page("page-001", page_cdp)
    router.handle_page_target_attached(
        "page-001",
        {"sessionId": "w-safe", "targetInfo": {"targetId": "t-safe", "type": "worker", "url": "http://x/w.js"}},
    )
    sess = router._sessions["w-safe"]
    with pytest.raises(RuntimeError, match="getResponseBody"):
        router._send_child_command(sess, "Network.getResponseBody", {"requestId": "r1"})

    for method, params in page_cdp.commands:
        if method == "Target.setAutoAttach":
            assert params["waitForDebuggerOnStart"] is False
    assert all(m["method"] != "Network.getResponseBody" for m in page_cdp.child_messages())
    router.close()


# ---------------------------------------------------------------------------
# BrowserManager wiring unit tests (Plan 19-02, Task 1)
# ---------------------------------------------------------------------------


def _read_jsonl(path: Any) -> List[Dict[str, Any]]:
    from pathlib import Path

    p = Path(path)
    if not p.exists():
        return []
    out: List[Dict[str, Any]] = []
    for raw in p.read_text(encoding="utf-8").splitlines():
        raw = raw.strip()
        if raw:
            out.append(json.loads(raw))
    return out


class _FakePage:
    def __init__(self, page_id: str) -> None:
        self._page_id = page_id
        self.url = f"http://127.0.0.1/{page_id}"
        self._closed = False

    def is_closed(self) -> bool:
        return self._closed


class _FakePWContext:
    def __init__(self, browser: Optional[_FakeBrowser], page_cdp: _FakeCDPSession) -> None:
        self.browser = browser
        self._page_cdp = page_cdp
        self.pages: List[_FakePage] = []

    def new_cdp_session(self, page: Any) -> _FakeCDPSession:
        return self._page_cdp

    def cookies(self) -> List[Dict[str, Any]]:
        return []


@pytest.mark.unit
def test_browser_manager_worker_cdp_delegates_lifecycle_and_isolates_browser_cdp(tmp_path: Any) -> None:
    import queue

    import browser_manager as bm_mod
    from config import AppConfig
    from network_recorder import NetworkRecorder
    from storage import StorageManager

    cfg = AppConfig(
        output_dir=str(tmp_path / "bm_life"),
        enable_cdp=True,
        enable_worker_capture=True,
        enable_dom_snapshots=False,
        enable_web_storage_capture=False,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_timing_capture=False,
        enable_env_metadata=False,
        enable_screencast=False,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), browser_mode="isolated", cfg=cfg)
    bm.apply_capabilities(storage)

    def _browser_on_send(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.getTargets":
            return {
                "targetInfos": [
                    {
                        "targetId": "sw-t1",
                        "type": "service_worker",
                        "url": "http://127.0.0.1/sw.js",
                    }
                ]
            }
        if method == "Target.attachToTarget":
            return {"sessionId": "sw-sid-1"}
        return {}

    browser_cdp = _FakeCDPSession(on_send=_browser_on_send)
    page_cdp = _FakeCDPSession()
    fake_ctx = _FakePWContext(_FakeBrowser(browser_cdp), page_cdp)
    page = _FakePage("page-001")
    fake_ctx.pages.append(page)

    # Mimic launch_persistent_context(): bm.browser is None, ctx.browser is populated.
    bm.browser = None
    bm.context = fake_ctx
    bm.pages_by_id["page-001"] = page

    bm._attach_cdp_session(page, "page-001")

    # Isolated _browser_cdp_session untouched; non-flat setAutoAttach used.
    assert bm._browser_cdp_session is None
    assert bm._worker_cdp.browser_cdp_attached is True
    auto_attaches = [p for m, p in page_cdp.commands if m == "Target.setAutoAttach"]
    assert auto_attaches and auto_attaches[0]["flatten"] is False
    assert auto_attaches[0]["waitForDebuggerOnStart"] is False
    assert bm._worker_cdp.is_session_tracked("sw-sid-1") is True

    # Attach dedicated worker to page-001.
    assert bm._worker_cdp.handle_page_target_attached(
        "page-001",
        {"sessionId": "ded-sid-1", "targetInfo": {"targetId": "ded-t1", "type": "worker", "url": "http://127.0.0.1/w.js"}},
    )
    assert bm._worker_cdp.is_session_tracked("ded-sid-1") is True

    # _on_page_close detaches page-001's dedicated worker but leaves browser SW alive.
    bm._on_page_close("page-001")
    assert bm._worker_cdp.is_session_tracked("ded-sid-1") is False
    assert bm._worker_cdp.is_session_tracked("sw-sid-1") is True

    # _collect_final_state_now calls detach_all(emit_events=True) while RECORDING.
    bm._collect_final_state_now()
    assert bm._worker_cdp.active_session_count == 0
    assert bm._browser_cdp_session is None

    # Verify run() shutdown calls close().
    close_calls: List[bool] = []
    orig_close = bm._worker_cdp.close

    def _spy_close() -> None:
        close_calls.append(True)
        orig_close()

    bm._worker_cdp.close = _spy_close  # type: ignore[method-assign]
    bm._worker_cdp.close()
    assert close_calls == [True]
    assert browser_cdp.detached is True

    recorder.seal_and_flush()
    storage.finalize()
    rows = _read_jsonl(f"{storage.capture_dir}/workers.jsonl")
    detached_sids = {r.get("session_id") for r in rows if r.get("event") == "detached"}
    assert {"ded-sid-1", "sw-sid-1"}.issubset(detached_sids)
    with recorder.lock:
        assert not recorder.pending_cdp


@pytest.mark.unit
def test_browser_manager_pure_cdp_disables_worker_router(tmp_path: Any) -> None:
    import queue

    import browser_manager as bm_mod
    from config import AppConfig
    from network_recorder import NetworkRecorder
    from storage import StorageManager

    cfg = AppConfig(output_dir=str(tmp_path / "bm_pure"), enable_cdp=True, enable_worker_capture=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), browser_mode="main_chrome_cdp", cfg=cfg)
    bm.apply_capabilities(storage)

    assert bm._worker_cdp.enabled is False
    assert bm._worker_cdp.mode == "disabled"
    assert storage.capabilities["workers"] == "not_implemented"

    page_cdp = _FakeCDPSession()
    fake_ctx = _FakePWContext(_FakeBrowser(_FakeCDPSession()), page_cdp)
    page = _FakePage("page-001")
    bm.context = fake_ctx
    bm._attach_cdp_session(page, "page-001")

    assert all(m != "Target.setAutoAttach" for m, _p in page_cdp.commands)
    assert all(msg.get("method") != "Runtime.enable" for msg in page_cdp.child_messages())
    storage.finalize()


@pytest.mark.unit
def test_browser_manager_worker_cdp_degrade_updates_storage_capability(tmp_path: Any) -> None:
    import queue

    import browser_manager as bm_mod
    from config import AppConfig
    from network_recorder import NetworkRecorder
    from storage import StorageManager

    cfg = AppConfig(output_dir=str(tmp_path / "bm_deg"), enable_cdp=True, enable_worker_capture=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), browser_mode="isolated", cfg=cfg)

    bm.apply_capabilities(storage)
    assert storage.capabilities["workers"] == "supported"

    def _reject_non_flat(method: str, params: Dict[str, Any], _sess: _FakeCDPSession) -> Any:
        if method == "Target.setAutoAttach" and params.get("flatten") is False:
            raise RuntimeError("Protocol error: Only flatten protocol is supported")
        return {}

    page_cdp = _FakeCDPSession(on_send=_reject_non_flat)
    bm.context = _FakePWContext(None, page_cdp)
    bm._attach_cdp_session(_FakePage("page-001"), "page-001")

    assert bm._worker_cdp.mode == "lifecycle_only"
    assert storage.capabilities["workers"] == "lifecycle_only"

    # Subsequent apply_capabilities must preserve lifecycle_only, never revert to supported.
    bm.apply_capabilities(storage)
    assert storage.capabilities["workers"] == "lifecycle_only"

    recorder.seal_and_flush()
    storage.finalize()


@pytest.mark.unit
def test_browser_manager_apply_capabilities_enqueues_enable_worker_cdp_off_thread(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import queue

    import browser_manager as bm_mod
    from config import AppConfig
    from network_recorder import NetworkRecorder
    from storage import StorageManager

    cfg = AppConfig(output_dir=str(tmp_path / "bm_reenable"), enable_cdp=True, enable_worker_capture=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), browser_mode="isolated", cfg=cfg)

    page_cdp = _FakeCDPSession()
    bm.context = _FakePWContext(None, page_cdp)
    bm.cdp_sessions["page-001"] = page_cdp
    monkeypatch.setattr(bm, "is_alive", lambda: True)

    bm.apply_capabilities(storage)

    queued: List[Dict[str, Any]] = []
    while not bm.command_queue.empty():
        queued.append(bm.command_queue.get_nowait())
    assert len(queued) == 1
    assert queued[0] == {"action": "enable_worker_cdp", "storage": storage}

    # Re-enqueue and verify command dispatch calls re_enable with live cdp_sessions.
    reenable_calls: List[Dict[str, Any]] = []
    orig_re_enable = bm._worker_cdp.re_enable

    def _spy_re_enable(live_cdps: Any = None) -> None:
        reenable_calls.append(dict(live_cdps or {}))
        orig_re_enable(live_cdps)

    bm._worker_cdp.re_enable = _spy_re_enable  # type: ignore[method-assign]
    bm._enqueue_command(queued[0], critical=True)
    bm._drain_commands()

    assert len(reenable_calls) == 1
    assert "page-001" in reenable_calls[0]
    assert bm._worker_storage_ref is storage

    recorder.seal_and_flush()
    storage.finalize()


@pytest.mark.unit
def test_browser_manager_run_shutdown_calls_worker_cdp_close(
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import queue
    import sys
    import types

    import browser_manager as bm_mod
    from config import AppConfig
    from network_recorder import NetworkRecorder
    from storage import StorageManager

    cfg = AppConfig(
        output_dir=str(tmp_path / "bm_shutdown"),
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud_fake"),
        enable_cdp=True,
        enable_worker_capture=True,
        enable_dom_snapshots=False,
        enable_web_storage_capture=False,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_timing_capture=False,
        enable_env_metadata=False,
        enable_screencast=False,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    ctrl_q: queue.Queue = queue.Queue(maxsize=32)
    bm = bm_mod.BrowserManager(recorder, ctrl_q, browser_mode="isolated", cfg=cfg)

    class _MinContext:
        def __init__(self) -> None:
            self.pages: List[Any] = []
            self.browser = None

        def add_init_script(self, *_a: Any, **_kw: Any) -> None:
            pass

        def expose_binding(self, *_a: Any, **_kw: Any) -> None:
            pass

        def on(self, *_a: Any, **_kw: Any) -> None:
            pass

        def new_page(self) -> Any:
            return None

        def cookies(self) -> List[Dict[str, Any]]:
            return []

        def close(self) -> None:
            pass

    class _MinBrowser:
        def __init__(self) -> None:
            self.closed = False

        def new_context(self, *_a: Any, **_kw: Any) -> _MinContext:
            return _MinContext()

        def close(self) -> None:
            self.closed = True

    class _MinChromium:
        def launch(self, *_a: Any, **_kw: Any) -> _MinBrowser:
            return _MinBrowser()

        def launch_persistent_context(self, *_a: Any, **_kw: Any) -> _MinContext:
            return _MinContext()

    class _MinPW:
        def __init__(self) -> None:
            self.chromium = _MinChromium()

        def __enter__(self) -> "_MinPW":
            return self

        def __exit__(self, *_a: Any) -> None:
            pass

    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: _MinPW()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)

    closed = {"count": 0}
    orig_close = bm._worker_cdp.close

    def _spy_close() -> None:
        closed["count"] += 1
        orig_close()

    bm._worker_cdp.close = _spy_close  # type: ignore[method-assign]
    bm.running = False
    bm.run()

    assert closed["count"] == 1
    storage.finalize()


# ---------------------------------------------------------------------------
# Live isolated headless Chromium integration tests (Plan 19-02, Task 2)
# ---------------------------------------------------------------------------


_LIVE_WORKER_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Worker CDP Live Test</title></head>
<body>
<p>worker-cdp-test</p>
<script>
window.__done = { worker: false, sw: false };
window.__ready = { worker: false, sw: false };
window.__worker = new Worker('/worker.js');
window.__worker.onmessage = (ev) => {
  if (ev.data === 'ready') window.__ready.worker = true;
  if (ev.data === 'done') window.__done.worker = true;
};

navigator.serviceWorker.addEventListener('message', (ev) => {
  if (ev.data === 'sw-ready') window.__ready.sw = true;
  if (ev.data === 'sw-done') window.__done.sw = true;
});

window.__swRegPromise = navigator.serviceWorker.register('/sw.js').then(async (reg) => {
  await navigator.serviceWorker.ready;
  const sw = reg.active || navigator.serviceWorker.controller;
  if (sw) {
    sw.postMessage('ping');
  }
  return reg;
});

window.__triggerGo = async () => {
  window.__worker.postMessage('go');
  const reg = await window.__swRegPromise;
  const sw = reg.active || navigator.serviceWorker.controller;
  if (sw) {
    sw.postMessage('go');
  }
};
</script>
</body>
</html>
"""

_LIVE_DEDICATED_WORKER_JS = """
self.postMessage('ready');
self.onmessage = async (ev) => {
  if (ev.data !== 'go') return;
  console.log('ded-secret-token=tok_ded_12345');
  const f = fetch('/worker-api', {
    headers: { 'X-Worker-Auth': 'Bearer wrk-secret-1' }
  }).then((r) => r.text());
  const x = new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('GET', '/worker-xhr', true);
    xhr.onload = () => resolve(xhr.responseText);
    xhr.onerror = () => reject(new Error('xhr-failed'));
    xhr.send();
  });
  setTimeout(() => { throw new Error('ded-boom-xyz'); }, 50);
  await Promise.all([f, x]);
  self.postMessage('done');
};
"""

_LIVE_SW_JS = """
self.addEventListener('install', (e) => e.waitUntil(self.skipWaiting()));
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('message', (e) => {
  if (e.data === 'ping') {
    if (e.source) e.source.postMessage('sw-ready');
    return;
  }
  if (e.data === 'go') {
    console.log('sw-secret-token=tok_sw_67890');
    e.waitUntil(
      fetch('/sw-api', {
        headers: { 'X-SW-Auth': 'Bearer sw-secret-2' }
      })
        .then((r) => r.text())
        .then(() => {
          setTimeout(() => { throw new Error('sw-boom-xyz'); }, 50);
          if (e.source) e.source.postMessage('sw-done');
        })
    );
  }
});
"""


def _start_worker_test_server() -> Tuple[Any, int]:
    import http.server
    import socketserver
    import threading

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/worker.js":
                body = _LIVE_DEDICATED_WORKER_JS.encode("utf-8")
                ctype = "application/javascript; charset=utf-8"
                reply = None
            elif path == "/sw.js":
                body = _LIVE_SW_JS.encode("utf-8")
                ctype = "application/javascript; charset=utf-8"
                reply = None
            elif path in ("/worker-api", "/worker-xhr", "/sw-api"):
                name = path.lstrip("/")
                body = json.dumps({"ok": True, "endpoint": name}).encode("utf-8")
                ctype = "application/json"
                reply = f"from-{name}"
            else:
                body = _LIVE_WORKER_INDEX_HTML.encode("utf-8")
                ctype = "text/html; charset=utf-8"
                reply = None

            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if reply:
                self.send_header("X-Server-Reply", reply)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = _ThreadedServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _wait_bm_ready(ctrl_q: Any, timeout: float = 20.0) -> bool:
    import queue
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = ctrl_q.get(timeout=0.2)
            if msg.get("state") == "READY":
                return True
            if msg.get("state") == "ERROR":
                raise AssertionError(f"Browser error: {msg.get('error')}")
        except queue.Empty:
            pass
    return False


def _header_get_ci(headers: Any, name: str) -> Optional[str]:
    if not isinstance(headers, dict):
        return None
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v)
    return None


@pytest.mark.integration
def test_live_dedicated_and_service_worker_cdp_capture(tmp_path: Any) -> None:
    import queue
    import time
    from pathlib import Path

    import browser_manager as bm_mod
    from config import AppConfig
    from network_recorder import NetworkRecorder, finalize_capture_session
    from storage import StorageManager

    server, port = _start_worker_test_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
        enable_web_storage_capture=False,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_sse_capture=False,
        enable_worker_capture=True,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
        enable_timing_capture=False,
        enable_env_metadata=False,
        enable_screencast=False,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    ctrl_q: queue.Queue = queue.Queue(maxsize=64)
    bm = bm_mod.BrowserManager(
        recorder,
        ctrl_q,
        start_url=f"http://127.0.0.1:{port}/",
        browser_mode="isolated",
        cfg=cfg,
    )

    worker_api_paths = ("/worker-api", "/worker-xhr", "/sw-api")
    pending_before_stop_urls: List[str] = []

    def _collect_pending_urls() -> List[str]:
        urls: List[str] = []
        with recorder.lock:
            for item in recorder.pending_cdp.values():
                if isinstance(item, dict):
                    u = item.get("url")
                    if u:
                        urls.append(str(u))
        return urls

    try:
        bm.start()
        assert _wait_bm_ready(ctrl_q), "Browser did not reach READY state"
        workers_path = Path(storage.capture_dir) / "workers.jsonl"

        # Wait until BOTH dedicated worker and service worker have router-attached rows.
        attach_deadline = time.time() + 15.0
        while time.time() < attach_deadline:
            rows = _read_jsonl(workers_path)
            attached_types = {
                r.get("target_type")
                for r in rows
                if r.get("source") == WORKER_SOURCE and r.get("event") == "attached"
            }
            if {"worker", "service_worker"}.issubset(attached_types):
                break
            time.sleep(0.15)
        else:
            pytest.fail(f"Timed out waiting for worker+sw attach; rows={_read_jsonl(workers_path)}")

        # Allow child Network.enable / Runtime.enable RPCs to settle (waitForDebuggerOnStart=False).
        time.sleep(0.5)

        bm._enqueue_command(
            {"action": "evaluate", "js": "window.__triggerGo()"},
            critical=True,
        )

        # Wait until dedicated + SW network, console, and exception events are flushed.
        event_deadline = time.time() + 15.0
        while time.time() < event_deadline:
            pending_before_stop_urls.extend(_collect_pending_urls())
            rows = _read_jsonl(workers_path)
            router_rows = [r for r in rows if r.get("source") == WORKER_SOURCE]
            ded_rows = [r for r in router_rows if r.get("target_type") == "worker"]
            sw_rows = [r for r in router_rows if r.get("target_type") == "service_worker"]

            ded_ok = (
                any(r.get("event") == "response" and "/worker-api" in str(r.get("url", "")) for r in ded_rows)
                and any(r.get("event") == "response" and "/worker-xhr" in str(r.get("url", "")) for r in ded_rows)
                and any(r.get("kind") == "console" and "tok_ded_12345" in str(r.get("text", "")) for r in ded_rows)
                and any(r.get("kind") == "exception" and "ded-boom-xyz" in str(r.get("message", "")) for r in ded_rows)
            )
            sw_ok = (
                any(r.get("event") == "response" and "/sw-api" in str(r.get("url", "")) for r in sw_rows)
                and any(r.get("kind") == "console" and "tok_sw_67890" in str(r.get("text", "")) for r in sw_rows)
                and any(r.get("kind") == "exception" and "sw-boom-xyz" in str(r.get("message", "")) for r in sw_rows)
            )
            if ded_ok and sw_ok:
                break
            time.sleep(0.15)

        pending_before_stop_urls.extend(_collect_pending_urls())
        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
    assert bm._browser_cdp_session is None

    # Zero worker API leakage into pending_cdp or manifest.jsonl.
    with recorder.lock:
        assert not recorder.pending_cdp
    for u in pending_before_stop_urls:
        assert not any(ep in u for ep in worker_api_paths), f"Worker URL leaked into pending_cdp: {u}"

    # Zero WorkerCDPRouter / CDP leakage into manifest.jsonl:
    # - /sw-api must be completely absent from manifest.jsonl.
    # - Playwright's native page/context request listener may emit dedicated worker
    #   /worker-api and /worker-xhr as PLAYWRIGHT_ONLY (no CDP correlation or provenance).
    manifest_rows = _read_jsonl(Path(storage.capture_dir) / "manifest.jsonl")
    for mrow in manifest_rows:
        murl = str(mrow.get("url", ""))
        assert "/sw-api" not in murl, f"Service worker URL leaked into manifest.jsonl: {murl}"
        if any(ep in murl for ep in worker_api_paths):
            assert mrow.get("correlation_state") == "PLAYWRIGHT_ONLY", (
                f"Worker URL unexpectedly CDP-correlated in manifest.jsonl: {mrow}"
            )
            assert mrow.get("response_provenance") is None, (
                f"Worker URL unexpectedly carried CDP provenance in manifest.jsonl: {mrow}"
            )

    # Verify workers.jsonl router records.
    all_rows = _read_jsonl(Path(storage.capture_dir) / "workers.jsonl")
    router_rows = [r for r in all_rows if r.get("source") == WORKER_SOURCE]
    assert router_rows, "Expected cdp_worker_router records in workers.jsonl"

    for row in router_rows:
        assert row.get("worker_id"), f"Missing worker_id: {row}"
        assert row.get("target_type") in ("worker", "service_worker", "shared_worker"), f"Bad target_type: {row}"
        assert row.get("session_id"), f"Missing session_id: {row}"
        assert row.get("source") == WORKER_SOURCE

    # Zero duplicate attached rows for the same target_id.
    attached_rows = [r for r in router_rows if r.get("event") == "attached" and r.get("target_id")]
    attached_tids = [r["target_id"] for r in attached_rows]
    assert len(attached_tids) == len(set(attached_tids)), f"Duplicate target_id attaches: {attached_tids}"

    ded_rows = [r for r in router_rows if r.get("target_type") == "worker"]
    sw_rows = [r for r in router_rows if r.get("target_type") == "service_worker"]
    assert ded_rows, f"Missing dedicated worker rows: {router_rows}"
    assert sw_rows, f"Missing service worker rows: {router_rows}"

    # Dedicated Worker assertions (fetch, XHR, console, exception).
    ded_api_req = next(
        (r for r in ded_rows if r.get("event") == "request" and "/worker-api" in str(r.get("url", ""))),
        None,
    )
    assert ded_api_req is not None, f"Missing /worker-api request in {ded_rows}"
    assert _header_get_ci(ded_api_req.get("headers"), "X-Worker-Auth") == "Bearer wrk-secret-1"
    assert any(r.get("event") == "response" and "/worker-api" in str(r.get("url", "")) for r in ded_rows)
    assert any(r.get("event") == "request" and "/worker-xhr" in str(r.get("url", "")) for r in ded_rows)
    assert any(r.get("event") == "response" and "/worker-xhr" in str(r.get("url", "")) for r in ded_rows)
    assert any(r.get("kind") == "console" and "tok_ded_12345" in str(r.get("text", "")) for r in ded_rows)
    assert any(r.get("kind") == "exception" and "ded-boom-xyz" in str(r.get("message", "")) for r in ded_rows)

    # Service Worker assertions (fetch, console, exception).
    sw_api_req = next(
        (r for r in sw_rows if r.get("event") == "request" and "/sw-api" in str(r.get("url", ""))),
        None,
    )
    assert sw_api_req is not None, f"Missing /sw-api request in {sw_rows}"
    assert _header_get_ci(sw_api_req.get("headers"), "X-SW-Auth") == "Bearer sw-secret-2"
    assert any(r.get("event") == "response" and "/sw-api" in str(r.get("url", "")) for r in sw_rows)
    assert any(r.get("kind") == "console" and "tok_sw_67890" in str(r.get("text", "")) for r in sw_rows)
    assert any(r.get("kind") == "exception" and "sw-boom-xyz" in str(r.get("message", "")) for r in sw_rows)

    # Clean Stop/teardown detached lifecycle events for both worker and service_worker.
    assert any(r.get("event") == "detached" for r in ded_rows), f"Missing dedicated worker detach: {ded_rows}"
    assert any(r.get("event") == "detached" for r in sw_rows), f"Missing service worker detach: {sw_rows}"


@pytest.mark.integration
def test_live_persistent_context_browser_cdp_fallback(tmp_path: Any) -> None:
    import time

    from playwright.sync_api import sync_playwright

    server, port = _start_worker_test_server()
    events: List[Tuple[str, Dict[str, Any]]] = []
    router: Optional[WorkerCDPRouter] = None
    ctx = None

    try:
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(tmp_path / "_ud_persist"),
                headless=True,
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page_cdp = ctx.new_cdp_session(page)

            # Mimic BrowserManager.run() in persistent isolated mode where self.browser is None.
            router = WorkerCDPRouter(
                emit_event=lambda pid, rec: events.append((pid, rec)),
                get_browser=lambda: None or getattr(ctx, "browser", None),
                browser_mode="isolated",
                enabled=True,
            )
            router.attach_page("page-001", page_cdp)
            assert router.browser_cdp_attached is True

            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")

            attach_deadline = time.time() + 15.0
            while time.time() < attach_deadline:
                if any(
                    r.get("target_type") == "service_worker" and r.get("event") == "attached"
                    for _pid, r in events
                ):
                    break
                page.wait_for_timeout(150)
            else:
                pytest.fail(f"Service worker did not attach under persistent context; events={events}")

            page.wait_for_timeout(400)
            page.evaluate("() => window.__triggerGo()")

            req_deadline = time.time() + 15.0
            while time.time() < req_deadline:
                if any(
                    r.get("target_type") == "service_worker"
                    and r.get("event") == "request"
                    and "/sw-api" in str(r.get("url", ""))
                    for _pid, r in events
                ):
                    break
                page.wait_for_timeout(150)

            assert any(
                r.get("target_type") == "service_worker" and r.get("event") == "attached"
                for _pid, r in events
            )
            assert any(
                r.get("target_type") == "service_worker"
                and r.get("event") == "request"
                and "/sw-api" in str(r.get("url", ""))
                for _pid, r in events
            )

            router.detach_all(emit_events=True)
            router.close()
            ctx.close()
            ctx = None
    finally:
        if router is not None:
            try:
                router.close()
            except Exception:
                pass
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass
        server.shutdown()
        server.server_close()

