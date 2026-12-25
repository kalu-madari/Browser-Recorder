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
