"""Zero-``Runtime.enable`` pure-CDP client for attaching to ``main_chrome``.

Playwright unconditionally sends ``Runtime.enable`` and ``Log.enable`` on every
attached page and worker, which forces Chromium to eagerly serialize
``console.table`` previews and can trip ``disable-devtool`` ``Performance``
checks on sites such as university/ERP portals.

This client connects directly to Chrome's ``DevToolsActivePort`` WebSocket over
``websockets.sync.client`` and enables only ``Network.enable`` and
``Page.enable`` on page targets. It structurally forbids ``Runtime.*`` and
``Log.enable`` commands.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from config import AppConfig
from models import (
    SCHEMA_VERSION,
    BodyStatus,
    GUIEvent,
    NavigationRecord,
    TransactionState,
)
from network_recorder import NetworkRecorder, _should_expect_body
from persistence_worker import WriteTask
from resource_classifier import determine_extension

logger = logging.getLogger(__name__)

_FORBIDDEN_METHOD_PREFIXES = ("Runtime.",)
_FORBIDDEN_EXACT_METHODS = frozenset({"Log.enable", "Debugger.enable"})

_SKIPPED_URL_PREFIXES = ("devtools://", "chrome-extension://")


def _cookie_matches_hosts(cookie_domain: str, hosts: Set[str]) -> bool:
    dom = (cookie_domain or "").lstrip(".").lower()
    if not dom:
        return False
    for host in hosts:
        h = host.lower()
        if h == dom or h.endswith("." + dom):
            return True
    return False


def _header_value(headers: Dict[str, Any], name: str) -> str:
    target = name.lower()
    for k, v in (headers or {}).items():
        if str(k).lower() == target:
            return str(v)
    return ""


def _parse_int_status(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


@dataclass
class _PureCDPRequest:
    key: Tuple[str, str]
    session_id: str
    request_id: str
    sequence: int
    url: str
    method: str
    request_headers: Dict[str, str]
    request_time: str
    resource_type: str
    page_id: str
    frame_id: str
    initiator: Optional[Dict[str, Any]] = None
    loader_id: Optional[str] = None
    post_data: Optional[str] = None
    post_data_bytes: Optional[bytes] = None
    post_data_pending: bool = False
    has_post_data: bool = False
    response_time: Optional[str] = None
    status: Optional[int] = None
    status_text: Optional[str] = None
    response_headers: Dict[str, str] = field(default_factory=dict)
    content_type: str = ""
    mime_type: str = ""
    encoded_data_length: Optional[int] = None
    loading_finished: bool = False
    loading_error: Optional[str] = None
    body_requested: bool = False
    body_received: bool = False
    body_bytes: Optional[bytes] = None
    body_status_override: Optional[str] = None
    finalized: bool = False


class PureCDPClient:
    """Minimal-privilege CDP attach client that never sends ``Runtime.enable``."""

    def __init__(
        self,
        endpoint: str,
        recorder: NetworkRecorder,
        cfg: AppConfig,
        *,
        start_url: Optional[str] = None,
        on_ready: Optional[Callable[[], None]] = None,
    ) -> None:
        self.endpoint = endpoint
        self.recorder = recorder
        self.cfg = cfg
        self.start_url = start_url
        self.on_ready = on_ready

        self._lock = threading.RLock()
        self._running = True
        self._ws: Any = None
        self._next_id = 0
        self._pending_rpcs: Dict[int, Tuple[str, Any]] = {}
        self._sync_waiters: Dict[int, Tuple[threading.Event, Dict[str, Any]]] = {}
        self._sessions: Dict[str, str] = {}  # cdp sessionId -> page_id
        self._page_counter = 0
        self._requests: Dict[Tuple[str, str], _PureCDPRequest] = {}
        self._frame_urls: Dict[str, str] = {}
        self._nav_counter = 0
        self._loader_to_seq: Dict[str, int] = {}
        self._ws_url_keys: Dict[Tuple[str, str], str] = {}
        self._sent_methods: List[str] = []

    def stop(self) -> None:
        """Signal the reader loop to stop promptly."""
        self._running = False

    def _assert_method_allowed(self, method: str) -> None:
        if method in _FORBIDDEN_EXACT_METHODS or any(
            method.startswith(prefix) for prefix in _FORBIDDEN_METHOD_PREFIXES
        ):
            raise RuntimeError(
                f"PureCDPClient forbids CDP method {method!r} to avoid triggering "
                "Runtime.enable / console inspector side effects."
            )

    def _send_async(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        session_id: Optional[str] = None,
        tag: Optional[Tuple[str, Any]] = None,
    ) -> Optional[int]:
        self._assert_method_allowed(method)
        with self._lock:
            ws = self._ws
            if ws is None:
                return None
            self._next_id += 1
            msg_id = self._next_id
            payload: Dict[str, Any] = {"id": msg_id, "method": method}
            if params:
                payload["params"] = params
            if session_id:
                payload["sessionId"] = session_id
            if tag is not None:
                self._pending_rpcs[msg_id] = tag
            self._sent_methods.append(method)
        try:
            ws.send(json.dumps(payload))
            return msg_id
        except Exception as exc:
            with self._lock:
                self._pending_rpcs.pop(msg_id, None)
            logger.debug("PureCDP send failed for %s: %s", method, exc)
            return None

    def _send_sync(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        session_id: Optional[str] = None,
        timeout: float = 5.0,
    ) -> Optional[Dict[str, Any]]:
        self._assert_method_allowed(method)
        ev = threading.Event()
        box: Dict[str, Any] = {}
        with self._lock:
            ws = self._ws
            if ws is None:
                return None
            self._next_id += 1
            msg_id = self._next_id
            self._sync_waiters[msg_id] = (ev, box)
            payload: Dict[str, Any] = {"id": msg_id, "method": method}
            if params:
                payload["params"] = params
            if session_id:
                payload["sessionId"] = session_id
            self._sent_methods.append(method)
        try:
            ws.send(json.dumps(payload))
        except Exception as exc:
            with self._lock:
                self._sync_waiters.pop(msg_id, None)
            logger.debug("PureCDP sync send failed for %s: %s", method, exc)
            return None
        if not ev.wait(timeout=timeout):
            with self._lock:
                self._sync_waiters.pop(msg_id, None)
            logger.warning("PureCDP timed out waiting for %s", method)
            return None
        return box.get("response")

    def snapshot_cookies(self, timeout: float = 3.0) -> bool:
        """Fetch browser cookies via Storage.getCookies (no Runtime.enable)."""
        if not getattr(self.cfg, "save_cookies", True):
            return True
        storage = getattr(self.recorder, "storage", None)
        if storage is None:
            return False
        resp = self._send_sync("Storage.getCookies", timeout=timeout)
        if not resp or "error" in resp:
            return False
        cookies = resp.get("result", {}).get("cookies", [])
        with self.recorder.lock:
            recorded_hosts = set(getattr(self.recorder, "recorded_hosts", set()))
        if recorded_hosts:
            filtered = [
                c for c in cookies if _cookie_matches_hosts(c.get("domain", ""), recorded_hosts)
            ]
        else:
            filtered = []
        with storage.lock:
            storage.final_cookies = filtered
        return True

    def run(self) -> None:
        """Connect, attach to page targets with Network+Page only, and pump events."""
        try:
            from websockets.sync.client import connect as ws_connect
        except ImportError as exc:
            raise RuntimeError(
                "Pure CDP mode requires the 'websockets' package. "
                "Install it with: pip install websockets==15.0.1"
            ) from exc

        max_size = max(16 * 1024 * 1024, int(self.cfg.max_resource_size * 1.5))
        logger.warning(
            "Connected in main_chrome_cdp mode (Pure CDP, zero Runtime.enable): "
            "DOM snapshots, interactions, mutations, and download capture are disabled."
        )
        with ws_connect(self.endpoint, max_size=max_size, open_timeout=15) as ws:
            with self._lock:
                self._ws = ws
            try:
                self._send_async(
                    "Target.setAutoAttach",
                    {
                        "autoAttach": True,
                        "waitForDebuggerOnStart": False,
                        "flatten": True,
                    },
                )
                self._send_async("Target.setDiscoverTargets", {"discover": True})
                if self.start_url:
                    self._send_async("Target.createTarget", {"url": self.start_url})

                if self.on_ready is not None:
                    self.on_ready()

                while self._running:
                    try:
                        raw = ws.recv(timeout=0.25)
                    except TimeoutError:
                        continue
                    except Exception as exc:
                        if self._running:
                            logger.warning("PureCDP WebSocket closed: %s", exc)
                        break
                    if not raw:
                        continue
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    self._dispatch_message(msg)

                self._flush_inflight_requests()
            finally:
                # Wake any blocked synchronous waiters immediately.
                with self._lock:
                    waiters = list(self._sync_waiters.values())
                    self._sync_waiters.clear()
                    self._pending_rpcs.clear()
                    self._ws = None
                for ev, box in waiters:
                    box.setdefault("response", None)
                    ev.set()

    def _dispatch_message(self, msg: Dict[str, Any]) -> None:
        if "id" in msg:
            msg_id = msg["id"]
            with self._lock:
                waiter = self._sync_waiters.pop(msg_id, None)
                tag = self._pending_rpcs.pop(msg_id, None)
            if waiter is not None:
                ev, box = waiter
                box["response"] = msg
                ev.set()
                return
            if tag is not None:
                self._handle_rpc_response(tag, msg)
            return

        method = msg.get("method", "")
        params = msg.get("params") or {}
        session_id = msg.get("sessionId") or ""

        if method == "Target.attachedToTarget":
            self._on_target_attached(params)
        elif method == "Target.detachedFromTarget":
            detached_sid = params.get("sessionId", "")
            if detached_sid:
                with self._lock:
                    self._sessions.pop(detached_sid, None)
        elif method == "Network.requestWillBeSent":
            self._on_request_will_be_sent(session_id, params)
        elif method == "Network.responseReceived":
            self._on_response_received(session_id, params)
        elif method == "Network.loadingFinished":
            self._on_loading_finished(session_id, params)
        elif method == "Network.loadingFailed":
            self._on_loading_failed(session_id, params)
        elif method == "Network.webSocketCreated":
            self._on_ws_created(session_id, params)
        elif method == "Network.webSocketWillSendHandshakeRequest":
            ws_id = self._ws_key(session_id, params.get("requestId", ""))
            self.recorder.attach_cdp_websocket_handshake(
                ws_id, True, params.get("request", {}).get("headers", {})
            )
        elif method == "Network.webSocketHandshakeResponseReceived":
            ws_id = self._ws_key(session_id, params.get("requestId", ""))
            resp = params.get("response", {})
            self.recorder.attach_cdp_websocket_handshake(
                ws_id,
                False,
                resp.get("headers", {}),
                resp.get("status"),
                resp.get("statusText"),
            )
        elif method == "Network.webSocketClosed":
            ws_id = self._ws_key(session_id, params.get("requestId", ""))
            self.recorder.attach_cdp_websocket_close(
                ws_id,
                datetime.now().isoformat(),
                params.get("reason"),
                params.get("code"),
            )
        elif method == "Network.webSocketFrameSent":
            ws_id = self._ws_key(session_id, params.get("requestId", ""))
            self.recorder.attach_cdp_websocket_frame(
                ws_id, "SENT", params.get("response", {})
            )
        elif method == "Network.webSocketFrameReceived":
            ws_id = self._ws_key(session_id, params.get("requestId", ""))
            self.recorder.attach_cdp_websocket_frame(
                ws_id, "RECEIVED", params.get("response", {})
            )
        elif method == "Page.frameNavigated":
            self._on_frame_navigated(session_id, params, within_document=False)
        elif method == "Page.navigatedWithinDocument":
            self._on_frame_navigated(session_id, params, within_document=True)

    def _on_target_attached(self, params: Dict[str, Any]) -> None:
        session_id = params.get("sessionId", "")
        info = params.get("targetInfo") or {}
        if not session_id or info.get("type") != "page":
            return
        url = str(info.get("url") or "")
        if url.startswith(_SKIPPED_URL_PREFIXES):
            return
        with self._lock:
            self._page_counter += 1
            page_id = f"page-{self._page_counter:03d}"
            self._sessions[session_id] = page_id
        if self.cfg.enable_cdp:
            self._send_async("Network.enable", session_id=session_id)
            self._send_async("Page.enable", session_id=session_id)

    def _page_id_for_session(self, session_id: str) -> str:
        with self._lock:
            return self._sessions.get(session_id, "page-000")

    def _ws_key(self, session_id: str, request_id: str) -> str:
        key = (session_id, request_id)
        with self._lock:
            if key not in self._ws_url_keys:
                self._ws_url_keys[key] = f"{session_id}:{request_id}" if session_id else request_id
            return self._ws_url_keys[key]

    def _on_ws_created(self, session_id: str, params: Dict[str, Any]) -> None:
        ws_id = self._ws_key(session_id, params.get("requestId", ""))
        page_id = self._page_id_for_session(session_id)
        self.recorder.attach_cdp_websocket(params.get("url", ""), ws_id, page_id, params)

    def _on_request_will_be_sent(self, session_id: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        if not request_id:
            return
        key = (session_id, request_id)

        # CDP reuses requestId across redirect hops; finalize the previous hop first.
        redirect_resp = params.get("redirectResponse")
        if redirect_resp:
            with self._lock:
                prev = self._requests.pop(key, None)
            if prev is not None and not prev.finalized:
                prev.status = _parse_int_status(redirect_resp.get("status"))
                prev.status_text = redirect_resp.get("statusText")
                prev.response_headers = dict(redirect_resp.get("headers") or {})
                prev.mime_type = str(redirect_resp.get("mimeType") or "")
                prev.content_type = _header_value(prev.response_headers, "content-type") or prev.mime_type
                prev.response_time = datetime.now().isoformat()
                prev.loading_finished = True
                prev.body_status_override = BodyStatus.NOT_APPLICABLE.value
                self._finalize_req(prev)

        if not self.recorder.can_admit_new():
            return

        req_data = params.get("request") or {}
        url = str(req_data.get("url") or "")
        method = str(req_data.get("method") or "GET")
        headers = dict(req_data.get("headers") or {})
        resource_type = str(params.get("type") or "Fetch")
        frame_id = str(params.get("frameId") or "unknown")
        loader_id = params.get("loaderId")
        initiator = params.get("initiator")
        page_id = self._page_id_for_session(session_id)
        ts = datetime.now().isoformat()

        raw_post = req_data.get("postData")
        has_post = bool(req_data.get("hasPostData"))
        post_bytes: Optional[bytes] = None
        if raw_post is not None:
            post_bytes = str(raw_post).encode("utf-8", errors="replace")

        with self.recorder.lock:
            self.recorder.seq_counter += 1
            seq = self.recorder.seq_counter
            host = urlparse(url).hostname if url else None
            if host:
                self.recorder.recorded_hosts.add(host.lower())

        rec = _PureCDPRequest(
            key=key,
            session_id=session_id,
            request_id=request_id,
            sequence=seq,
            url=url,
            method=method,
            request_headers=headers,
            request_time=ts,
            resource_type=resource_type,
            page_id=page_id,
            frame_id=frame_id,
            initiator=copy.deepcopy(initiator) if initiator is not None else None,
            loader_id=loader_id,
            post_data=raw_post if isinstance(raw_post, str) else None,
            post_data_bytes=post_bytes,
            has_post_data=has_post,
            post_data_pending=bool(has_post and raw_post is None),
        )
        with self._lock:
            self._requests[key] = rec
            if loader_id and resource_type == "Document":
                self._loader_to_seq[loader_id] = seq

        if rec.post_data_pending:
            self._send_async(
                "Network.getRequestPostData",
                {"requestId": request_id},
                session_id=session_id,
                tag=("getRequestPostData", key),
            )

        if self.recorder.gui_queue is not None:
            self.recorder._emit_ui_event(
                lambda: GUIEvent(
                    type="STARTED",
                    transaction=TransactionState(
                        id=request_id,
                        sequence=seq,
                        url=url,
                        method=method,
                        request_headers=dict(headers),
                        request_time=ts,
                        resource_type=resource_type,
                        page_id=page_id,
                        frame_id=frame_id,
                        frame_url="",
                        initiator=copy.deepcopy(initiator) if initiator is not None else None,
                        correlation_state="PURE_CDP",
                    ),
                )
            )

    def _on_response_received(self, session_id: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        if not request_id:
            return
        resp = params.get("response") or {}
        key = (session_id, request_id)
        with self._lock:
            rec = self._requests.get(key)
            if rec is None:
                return
            rec.status = _parse_int_status(resp.get("status"))
            rec.status_text = resp.get("statusText")
            rec.response_headers = dict(resp.get("headers") or {})
            rec.mime_type = str(resp.get("mimeType") or "")
            rec.content_type = _header_value(rec.response_headers, "content-type") or rec.mime_type
            rec.response_time = datetime.now().isoformat()
            rec_url = rec.url

        if rec_url:
            host = urlparse(rec_url).hostname
            if host:
                with self.recorder.lock:
                    self.recorder.recorded_hosts.add(host.lower())

    def _on_loading_finished(self, session_id: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        if not request_id:
            return
        key = (session_id, request_id)
        need_body = False
        wait_post = False
        with self._lock:
            rec = self._requests.get(key)
            if rec is None or rec.finalized:
                return
            rec.loading_finished = True
            enc_len = params.get("encodedDataLength")
            if enc_len is not None and not isinstance(enc_len, bool):
                try:
                    rec.encoded_data_length = int(enc_len)
                except (ValueError, TypeError):
                    pass

            if not getattr(self.cfg, "save_response_bodies", True):
                rec.body_status_override = BodyStatus.NOT_APPLICABLE.value
            elif not _should_expect_body(rec.method, rec.status):
                rec.body_status_override = BodyStatus.NOT_APPLICABLE.value
            elif (
                rec.encoded_data_length is not None
                and rec.encoded_data_length > self.cfg.max_resource_size
            ):
                rec.body_status_override = BodyStatus.SKIPPED_TOO_LARGE.value
            elif not rec.body_requested:
                rec.body_requested = True
                need_body = True
            wait_post = rec.post_data_pending

        if need_body:
            self._send_async(
                "Network.getResponseBody",
                {"requestId": request_id},
                session_id=session_id,
                tag=("getResponseBody", key),
            )
            return
        if not wait_post:
            self._pop_and_finalize(key)

    def _on_loading_failed(self, session_id: str, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId", "")
        if not request_id:
            return
        key = (session_id, request_id)
        with self._lock:
            rec = self._requests.get(key)
            if rec is None or rec.finalized:
                return
            rec.loading_error = str(params.get("errorText") or "FAILED")
            rec.body_status_override = BodyStatus.UNAVAILABLE.value
            wait_post = rec.post_data_pending
        if not wait_post:
            self._pop_and_finalize(key)

    def _handle_rpc_response(self, tag: Tuple[str, Any], msg: Dict[str, Any]) -> None:
        kind, key = tag
        if kind == "getRequestPostData":
            with self._lock:
                rec = self._requests.get(key)
                if rec is None or rec.finalized:
                    return
                rec.post_data_pending = False
                if "result" in msg and isinstance(msg["result"], dict):
                    post_str = msg["result"].get("postData")
                    if isinstance(post_str, str):
                        rec.post_data = post_str
                        rec.post_data_bytes = post_str.encode("utf-8", errors="replace")
                ready = (
                    (rec.loading_error is not None)
                    or (rec.loading_finished and (not rec.body_requested or rec.body_received))
                )
            if ready:
                self._pop_and_finalize(key)
            return

        if kind == "getResponseBody":
            raw_bytes: Optional[bytes] = None
            status_override: Optional[str] = None
            if "error" in msg or "result" not in msg:
                status_override = BodyStatus.UNAVAILABLE.value
            else:
                res = msg["result"] or {}
                body_str = res.get("body", "")
                if res.get("base64Encoded"):
                    try:
                        raw_bytes = base64.b64decode(body_str)
                    except Exception:
                        status_override = BodyStatus.UNAVAILABLE.value
                else:
                    raw_bytes = str(body_str).encode("utf-8")
                if raw_bytes is not None:
                    if len(raw_bytes) > self.cfg.max_resource_size:
                        raw_bytes = None
                        status_override = BodyStatus.SKIPPED_TOO_LARGE.value
                    elif len(raw_bytes) == 0:
                        raw_bytes = b""
                        status_override = BodyStatus.EMPTY.value

            with self._lock:
                rec = self._requests.get(key)
                if rec is None or rec.finalized:
                    return
                rec.body_received = True
                rec.body_bytes = raw_bytes
                if status_override is not None:
                    rec.body_status_override = status_override
                ready = not rec.post_data_pending
            if ready:
                self._pop_and_finalize(key)

    def _pop_and_finalize(self, key: Tuple[str, str]) -> None:
        with self._lock:
            rec = self._requests.pop(key, None)
        if rec is not None and not rec.finalized:
            self._finalize_req(rec)

    def _flush_inflight_requests(self) -> None:
        with self._lock:
            remaining = list(self._requests.values())
            self._requests.clear()
        for rec in remaining:
            if not rec.finalized:
                if rec.body_status_override is None:
                    rec.body_status_override = BodyStatus.UNAVAILABLE.value
                self._finalize_req(rec)

    def _finalize_req(self, rec: _PureCDPRequest) -> None:
        rec.finalized = True
        storage = self.recorder.storage
        post_data_out: Optional[str] = None
        post_data_file: Optional[str] = None
        post_data_truncated = False
        post_data_sha256: Optional[str] = None
        request_body_status: Optional[str] = None

        raw_post = rec.post_data_bytes
        if raw_post is not None:
            if len(raw_post) <= self.cfg.max_request_body_size:
                post_data_sha256 = hashlib.sha256(raw_post).hexdigest()
            else:
                post_data_truncated = True
                request_body_status = BodyStatus.SKIPPED_TOO_LARGE.value
            if getattr(self.cfg, "save_request_bodies", True) and storage is not None:
                if len(raw_post) <= self.cfg.max_request_body_size:
                    if rec.post_data is not None and len(raw_post) <= 65536:
                        post_data_out = rec.post_data
                        request_body_status = BodyStatus.SAVED.value
                    else:
                        rel_path = storage.predict_request_body_path(
                            f"{rec.session_id}_{rec.request_id}" if rec.session_id else rec.request_id
                        )
                        submit_res = self.recorder.submit_storage_task(
                            WriteTask(
                                kind="request_body",
                                payload=(
                                    f"{rec.session_id}_{rec.request_id}"
                                    if rec.session_id
                                    else rec.request_id,
                                    raw_post,
                                    rel_path,
                                ),
                                estimated_bytes=len(raw_post),
                                required=True,
                                seq=rec.sequence,
                            )
                        )
                        if submit_res.accepted:
                            post_data_file = rel_path
                            request_body_status = BodyStatus.SAVED.value
                        else:
                            post_data_truncated = True
                            request_body_status = BodyStatus.SKIPPED_QUEUE_OVERFLOW.value
            elif raw_post is not None and request_body_status is None:
                request_body_status = BodyStatus.NOT_APPLICABLE.value

        body_status = rec.body_status_override or BodyStatus.PENDING.value
        body_size: Optional[int] = None
        if rec.body_bytes is not None and len(rec.body_bytes) > 0 and storage is not None:
            ext = determine_extension(rec.content_type, rec.url, rec.resource_type)
            submit_res = self.recorder.submit_storage_task(
                WriteTask(
                    kind="stage_resource",
                    payload=(
                        rec.sequence,
                        rec.body_bytes,
                        ext,
                        rec.content_type or rec.mime_type or "application/octet-stream",
                    ),
                    estimated_bytes=len(rec.body_bytes),
                    required=True,
                    seq=rec.sequence,
                )
            )
            if submit_res.accepted:
                body_size = len(rec.body_bytes)
            else:
                body_status = BodyStatus.SKIPPED_QUEUE_OVERFLOW.value
        elif body_status == BodyStatus.PENDING.value:
            body_status = BodyStatus.UNAVAILABLE.value

        txn = TransactionState(
            id=rec.request_id,
            sequence=rec.sequence,
            url=rec.url,
            method=rec.method,
            request_headers=dict(rec.request_headers),
            request_time=rec.request_time,
            resource_type=rec.resource_type,
            page_id=rec.page_id,
            frame_id=rec.frame_id,
            frame_url="",
            post_data=post_data_out,
            post_data_file=post_data_file,
            post_data_truncated=post_data_truncated,
            request_body_status=request_body_status,
            initiator=rec.initiator,
            response_time=rec.response_time,
            status=rec.status,
            status_text=rec.status_text,
            response_headers=dict(rec.response_headers),
            content_type=rec.content_type,
            error=rec.loading_error,
            completed=rec.loading_error is None,
            completion_time=datetime.now().isoformat(),
            finalized=False,
            correlation_state="PURE_CDP_FAILED" if rec.loading_error else "PURE_CDP",
            schema_version=SCHEMA_VERSION,
            body_status=body_status,
            post_data_sha256=post_data_sha256,
        )
        if body_size is not None:
            with self.recorder.lock:
                self.recorder._response_body_sizes[rec.sequence] = body_size
        self.recorder._finalize_txn(txn)

    def _on_frame_navigated(
        self,
        session_id: str,
        params: Dict[str, Any],
        *,
        within_document: bool,
    ) -> None:
        if not self.recorder.can_admit_new():
            return
        if within_document:
            frame_id = str(params.get("frameId") or "unknown")
            to_url = str(params.get("url") or "")
            nav_type = "SAME_DOCUMENT"
            loader_id = None
        else:
            frame = params.get("frame") or {}
            frame_id = str(frame.get("id") or "unknown")
            to_url = str(frame.get("url") or "")
            nav_type = "FULL_NAVIGATION"
            loader_id = frame.get("loaderId")
        with self._lock:
            from_url = self._frame_urls.get(frame_id)
            self._frame_urls[frame_id] = to_url
            self._nav_counter += 1
            nav_id = f"nav-{self._nav_counter:06d}"
            doc_seq = self._loader_to_seq.get(loader_id) if loader_id else None
        page_id = self._page_id_for_session(session_id)
        record = NavigationRecord(
            navigation_id=nav_id,
            page_id=page_id,
            frame_id=frame_id,
            timestamp=datetime.now().isoformat(),
            from_url=from_url,
            to_url=to_url,
            type=nav_type,
            reason="pure_cdp",
            status=None,
            success=True,
            document_request_sequence=doc_seq,
            dom_snapshot_id=None,
        )
        if self.recorder.storage is not None:
            self.recorder.submit_storage_task(
                WriteTask(
                    kind="navigation",
                    payload=record,
                    estimated_bytes=512,
                    required=True,
                )
            )
