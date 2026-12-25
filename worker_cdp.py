"""Isolated non-flattened CDP router for dedicated, Service, and Shared Workers.

Playwright Python ``1.65.2`` strips flattened child ``sessionId`` frames and
exposes no ``sessionId`` argument on ``CDPSession.send()``. This module routes
all child worker commands and events over the non-flattened CDP envelope
(``Target.sendMessageToTarget`` / ``Target.receivedMessageFromTarget``):

- Dedicated Workers (``type == "worker"``) attach via page-level
  ``Target.setAutoAttach(autoAttach=True, waitForDebuggerOnStart=False,
  flatten=False, filter=[...])`` with a single retry without ``filter``.
- Service Workers and Shared Workers (``service_worker``, ``shared_worker``)
  attach via a dedicated browser-level CDP session (resolved through
  ``get_browser()``, supporting ``browser or getattr(context, "browser", None)``)
  using ``Target.setDiscoverTargets`` + ``Target.getTargets`` +
  ``Target.attachToTarget(flatten=False)``.

Explicit boundaries:
- Single-threaded (owned by the Playwright thread).
- Python stdlib only; zero runtime dependencies and zero direct disk I/O.
- Never touches ``BrowserManager._browser_cdp_session`` or
  ``NetworkRecorder.pending_cdp``.
- Hard-disabled when ``browser_mode == "main_chrome_cdp"`` (no attach, no
  ``Runtime.enable``).
- ``waitForDebuggerOnStart`` is hardcoded ``False`` to avoid worker deadlocks.
- ``Network.getResponseBody`` is never sent on worker sessions in Phase 19.
- Unredacted capture: headers, cookies, tokens, console args, and exceptions
  are preserved verbatim within explicit bounded caps.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

WORKER_TARGET_TYPES: Tuple[str, ...] = ("worker", "service_worker", "shared_worker")
BROWSER_WORKER_TARGET_TYPES: Tuple[str, ...] = ("service_worker", "shared_worker")
_PAGE_AUTO_ATTACH_FILTER: List[Dict[str, Any]] = [
    {"type": "worker", "exclude": False},
    {"exclude": True},
]
_BROWSER_DISCOVER_FILTER: List[Dict[str, Any]] = [
    {"type": "service_worker", "exclude": False},
    {"type": "shared_worker", "exclude": False},
    {"exclude": True},
]

DEFAULT_MAX_WORKER_SESSIONS = 64
DEFAULT_MAX_INFLIGHT_PER_SESSION = 256
DEFAULT_MAX_PENDING_RPC = 512
DEFAULT_MAX_CONSOLE_ARGS = 20
DEFAULT_MAX_CONSOLE_ARG_LEN = 4096
DEFAULT_MAX_CONSOLE_TEXT_LEN = 16384
DEFAULT_MAX_CONSOLE_STACK_LEN = 16384
WORKER_SOURCE = "cdp_worker_router"

_CLOSED_SESSION_PHRASES: Tuple[str, ...] = (
    "no session with given id",
    "no target with given id",
    "target closed",
    "session closed",
    "has been closed",
    "detached",
)
_NON_FLAT_REJECTION_PHRASES: Tuple[str, ...] = (
    "only flatten protocol",
    "when using flat protocol",
    "flatten",
    "method wasn't found",
    "failed to deserialize",
    "invalid parameters",
    "not allowed",
    "unsupported",
    "deprecated",
)


def _truncate_str(value: Any, max_len: int) -> Tuple[str, bool]:
    s = "" if value is None else str(value)
    if len(s) > max_len:
        return s[:max_len], True
    return s, False


def _format_remote_object(obj: Any, max_len: int) -> Tuple[Any, bool]:
    """Extract an unredacted bounded value from a CDP RemoteObject."""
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
    raw = obj.get("unserializableValue")
    if raw is None:
        raw = obj.get("description")
    if raw is None:
        raw = obj.get("type", "unknown")
    return _truncate_str(str(raw), max_len)


def _format_stack_trace(stack_trace: Any, max_len: int) -> Tuple[Optional[str], bool]:
    """Format a CDP StackTrace callFrames list compactly with a length cap."""
    if not isinstance(stack_trace, dict):
        return None, False
    frames = stack_trace.get("callFrames")
    if not isinstance(frames, list) or not frames:
        return None, False
    lines: List[str] = []
    for frame in frames:
        if not isinstance(frame, dict):
            continue
        func = frame.get("functionName") or "<anonymous>"
        url = frame.get("url") or ""
        line = frame.get("lineNumber", "")
        col = frame.get("columnNumber", "")
        lines.append(f"{func} @ {url}:{line}:{col}")
    if not lines:
        return None, False
    return _truncate_str("\n".join(lines), max_len)


_EXPLICIT_FLATTEN_PHRASES: Tuple[str, ...] = (
    "only flatten protocol",
    "when using flat protocol",
    "flatten",
)


def _is_non_flat_rejection(exc: Exception) -> bool:
    """Return True only when an exception indicates non-flat CDP rejection.

    Closed/missing session and target phrases are checked FIRST so a racing
    short-lived worker closing never falsely downgrades the router.
    """
    msg = str(exc).lower()
    if any(phrase in msg for phrase in _CLOSED_SESSION_PHRASES):
        return False
    return any(phrase in msg for phrase in _NON_FLAT_REJECTION_PHRASES)


def _is_explicit_flatten_rejection(exc: Exception) -> bool:
    """Return True when an error explicitly rejects non-flat ``flatten=False``.

    Used on filtered ``setAutoAttach`` / ``setDiscoverTargets`` calls so a
    filter-only error (e.g. ``Invalid parameters: filter``) retries cleanly
    without ``filter`` before degrading the router.
    """
    msg = str(exc).lower()
    if any(phrase in msg for phrase in _CLOSED_SESSION_PHRASES):
        return False
    return any(phrase in msg for phrase in _EXPLICIT_FLATTEN_PHRASES)


def _remove_listener_safe(session: Any, event_name: str, handler: Any) -> None:
    """Detach an event handler using ``remove_listener`` or ``off`` fallback."""
    for method_name in ("remove_listener", "off"):
        fn = getattr(session, method_name, None)
        if callable(fn):
            try:
                fn(event_name, handler)
            except Exception:
                pass
            break


def _safe_dict(value: Any) -> Dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


@dataclass
class WorkerSession:
    """Tracked state for a single attached worker CDP target session."""

    session_id: str
    target_id: Optional[str]
    worker_id: str
    target_type: str
    page_id: str
    url: str
    parent_kind: str
    parent_cdp: Any
    pending_requests: Dict[str, Dict[str, Any]] = field(default_factory=dict)


class WorkerCDPRouter:
    """Single-threaded non-flat CDP router for worker and service-worker capture."""

    def __init__(
        self,
        *,
        emit_event: Callable[[str, Dict[str, Any]], None],
        get_browser: Callable[[], Any],
        browser_mode: str = "isolated",
        enabled: bool = True,
        can_emit: Optional[Callable[[], bool]] = None,
        on_degrade: Optional[Callable[[Dict[str, Any]], None]] = None,
        max_worker_sessions: int = DEFAULT_MAX_WORKER_SESSIONS,
        max_worker_inflight_per_session: int = DEFAULT_MAX_INFLIGHT_PER_SESSION,
        max_pending_rpc: int = DEFAULT_MAX_PENDING_RPC,
    ) -> None:
        self._emit_event = emit_event
        self._get_browser = get_browser
        self._browser_mode = str(browser_mode or "isolated")
        self._can_emit = can_emit
        self._on_degrade = on_degrade
        self._max_worker_sessions = max(1, int(max_worker_sessions))
        self._max_worker_inflight_per_session = max(1, int(max_worker_inflight_per_session))
        self._max_pending_rpc = max(1, int(max_pending_rpc))

        if self._browser_mode == "main_chrome_cdp" or not enabled:
            self._enabled = False
            self._mode = "disabled"
        else:
            self._enabled = True
            self._mode = "full"

        self._sessions: Dict[str, WorkerSession] = {}
        self._target_to_session: Dict[str, str] = {}
        self._attaching_target_ids: Set[str] = set()
        self._page_cdps: Dict[str, Any] = {}
        self._page_handlers: Dict[str, List[Tuple[str, Any]]] = {}
        self._browser_cdp: Any = None
        self._browser_handlers: List[Tuple[str, Any]] = []
        self._browser_discover_active = False
        self._pending_rpc: Dict[int, Dict[str, Any]] = {}
        self._next_cmd_id = 0
        self._degraded_emitted = False
        self._paused = False
        self._closed = False

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def active_session_count(self) -> int:
        return len(self._sessions)

    @property
    def browser_cdp_attached(self) -> bool:
        return self._browser_cdp is not None

    def is_session_tracked(self, session_id: str) -> bool:
        return session_id in self._sessions

    # ------------------------------------------------------------------
    # Emission helpers
    # ------------------------------------------------------------------

    def _emit(self, page_id: str, fields: Dict[str, Any]) -> None:
        if self._can_emit is not None:
            try:
                if not self._can_emit():
                    return
            except Exception:
                return
        try:
            self._emit_event(page_id, dict(fields))
        except Exception as exc:
            logger.debug("WorkerCDPRouter emit_event failed: %s", exc)

    def _emit_session_event(self, session: WorkerSession, fields: Dict[str, Any]) -> None:
        payload = dict(fields)
        payload["worker_id"] = session.worker_id
        payload["target_type"] = session.target_type
        payload["target_id"] = session.target_id
        payload["session_id"] = session.session_id
        payload["source"] = WORKER_SOURCE
        self._emit(session.page_id, payload)

    # ------------------------------------------------------------------
    # Public lifecycle
    # ------------------------------------------------------------------

    def attach_page(self, page_id: str, cdp: Any) -> None:
        """Attach dedicated-worker auto-attach to a page CDP session."""
        if not self._enabled or self._closed or cdp is None:
            return
        if self._page_cdps.get(page_id) is not cdp:
            self._cleanup_page_listeners(page_id)
            self._page_cdps[page_id] = cdp
            self._register_page_listeners(page_id, cdp)
        if self._paused:
            return
        self._enable_page_auto_attach(page_id, cdp)
        self.ensure_browser_discovery()

    def ensure_browser_discovery(self) -> bool:
        """Open a dedicated browser CDP session and discover Service/Shared Workers."""
        if (
            not self._enabled
            or self._paused
            or self._closed
            or self._mode != "full"
            or self._browser_mode == "main_chrome_cdp"
        ):
            return False
        if self._browser_discover_active and self._browser_cdp is not None:
            return True

        if self._browser_cdp is None:
            try:
                browser_obj = self._get_browser()
            except Exception as exc:
                logger.debug("WorkerCDPRouter get_browser failed: %s", exc)
                return False
            new_session_fn = (
                getattr(browser_obj, "new_browser_cdp_session", None)
                if browser_obj is not None
                else None
            )
            if not callable(new_session_fn):
                return False
            try:
                session = new_session_fn()
            except Exception as exc:
                logger.debug("WorkerCDPRouter new_browser_cdp_session failed: %s", exc)
                return False
            if session is None:
                return False
            self._browser_cdp = session
            self._register_browser_listeners(session)

        if not self._enable_browser_discover():
            return False

        try:
            res = self._browser_cdp.send("Target.getTargets", {})
        except Exception as exc:
            logger.debug("WorkerCDPRouter Target.getTargets failed: %s", exc)
            return True

        infos = res.get("targetInfos") if isinstance(res, dict) else None
        if isinstance(infos, list):
            for info in infos:
                self._attach_browser_target(info)
        return True

    def re_enable(self, live_page_cdps: Optional[Dict[str, Any]] = None) -> None:
        """Clear Stop pause and re-enable page auto-attach and browser discovery."""
        if not self._enabled or self._closed:
            return
        self._paused = False
        if live_page_cdps is not None:
            for pid in list(self._page_cdps.keys()):
                if pid not in live_page_cdps:
                    self._cleanup_page_listeners(pid)
                    self._page_cdps.pop(pid, None)
            for pid, cdp in list(live_page_cdps.items()):
                if cdp is None:
                    continue
                if self._page_cdps.get(pid) is not cdp:
                    self._cleanup_page_listeners(pid)
                    self._page_cdps[pid] = cdp
                    self._register_page_listeners(pid, cdp)
                self._enable_page_auto_attach(pid, cdp)
        else:
            for pid, cdp in list(self._page_cdps.items()):
                if cdp is not None:
                    self._enable_page_auto_attach(pid, cdp)
        self.ensure_browser_discovery()

    def detach_page(self, page_id: str, *, emit_events: bool = True) -> None:
        """Detach only dedicated worker sessions owned by ``page_id``."""
        to_detach = [
            sid
            for sid, sess in self._sessions.items()
            if sess.parent_kind == "page" and sess.page_id == page_id
        ]
        for sid in to_detach:
            self._detach_and_evict_session(sid, emit_event=emit_events)
        self._cleanup_page_listeners(page_id)
        self._page_cdps.pop(page_id, None)

    def detach_all(self, *, emit_events: bool = True) -> None:
        """Pause routing, disable live auto-attach/discovery, and detach all sessions."""
        self._paused = True
        flatten = self._mode == "lifecycle_only"
        for pid, p_cdp in list(self._page_cdps.items()):
            if p_cdp is None:
                continue
            try:
                p_cdp.send(
                    "Target.setAutoAttach",
                    {
                        "autoAttach": False,
                        "waitForDebuggerOnStart": False,
                        "flatten": flatten,
                    },
                )
            except Exception as exc:
                logger.debug("Target.setAutoAttach(False) failed for %s: %s", pid, exc)

        if self._browser_cdp is not None and self._browser_discover_active:
            try:
                self._browser_cdp.send("Target.setDiscoverTargets", {"discover": False})
            except Exception as exc:
                logger.debug("Target.setDiscoverTargets(False) failed: %s", exc)
        self._browser_discover_active = False

        for sid in list(self._sessions.keys()):
            self._detach_and_evict_session(sid, emit_event=emit_events)

        self._sessions.clear()
        self._target_to_session.clear()
        self._attaching_target_ids.clear()
        self._pending_rpc.clear()

    def close(self) -> None:
        """Idempotently detach all workers, remove listeners, and detach browser CDP."""
        if self._closed:
            return
        self.detach_all(emit_events=True)
        for pid in list(self._page_cdps.keys()):
            self._cleanup_page_listeners(pid)
        self._page_cdps.clear()
        self._page_handlers.clear()

        browser_cdp = self._browser_cdp
        self._browser_cdp = None
        if browser_cdp is not None:
            for ev_name, handler in list(self._browser_handlers):
                _remove_listener_safe(browser_cdp, ev_name, handler)
            self._browser_handlers.clear()
            detach_fn = getattr(browser_cdp, "detach", None)
            if callable(detach_fn):
                try:
                    detach_fn()
                except Exception as exc:
                    logger.debug("Worker browser CDP session detach failed: %s", exc)
        self._browser_discover_active = False
        self._closed = True

    # ------------------------------------------------------------------
    # Page-tier handlers
    # ------------------------------------------------------------------

    def _register_page_listeners(self, page_id: str, cdp: Any) -> None:
        handlers = [
            (
                "Target.attachedToTarget",
                lambda event, _pid=page_id: self.handle_page_target_attached(_pid, event),
            ),
            (
                "Target.detachedFromTarget",
                lambda event, _pid=page_id: self.handle_page_target_detached(_pid, event),
            ),
            (
                "Target.receivedMessageFromTarget",
                lambda event, _pid=page_id: self._on_message_from_target("page", _pid, event),
            ),
        ]
        for ev_name, handler in handlers:
            cdp.on(ev_name, handler)
        self._page_handlers[page_id] = handlers

    def _cleanup_page_listeners(self, page_id: str) -> None:
        cdp = self._page_cdps.get(page_id)
        handlers = self._page_handlers.pop(page_id, [])
        if cdp is not None:
            for ev_name, handler in handlers:
                _remove_listener_safe(cdp, ev_name, handler)

    def _enable_page_auto_attach(self, page_id: str, cdp: Any) -> None:
        if not self._enabled or self._paused or self._closed or self._browser_mode == "main_chrome_cdp":
            return
        flatten = self._mode == "lifecycle_only"
        try:
            cdp.send(
                "Target.setAutoAttach",
                {
                    "autoAttach": True,
                    "waitForDebuggerOnStart": False,
                    "flatten": flatten,
                    "filter": list(_PAGE_AUTO_ATTACH_FILTER),
                },
            )
            return
        except Exception as exc:
            if not flatten and _is_explicit_flatten_rejection(exc):
                self._enter_lifecycle_only(
                    page_id,
                    "set_auto_attach",
                    "auto_attach",
                    None,
                    exc,
                    retry_page_cdps=False,
                )
                self._retry_page_auto_attach_flat(page_id, cdp)
                return

        # Fallback: retry once without filter (for older Chromium builds).
        try:
            cdp.send(
                "Target.setAutoAttach",
                {
                    "autoAttach": True,
                    "waitForDebuggerOnStart": False,
                    "flatten": flatten,
                },
            )
        except Exception as exc2:
            if not flatten and _is_non_flat_rejection(exc2):
                self._enter_lifecycle_only(
                    page_id,
                    "set_auto_attach",
                    "auto_attach",
                    None,
                    exc2,
                    retry_page_cdps=False,
                )
                self._retry_page_auto_attach_flat(page_id, cdp)
                return
            self._emit(
                page_id,
                {
                    "kind": "lifecycle",
                    "event": "attach_error",
                    "worker_id": "auto_attach",
                    "target_type": "auto_attach",
                    "target_id": None,
                    "session_id": None,
                    "source": WORKER_SOURCE,
                    "error": str(exc2),
                },
            )

    def _retry_page_auto_attach_flat(self, page_id: str, cdp: Any) -> None:
        try:
            cdp.send(
                "Target.setAutoAttach",
                {
                    "autoAttach": True,
                    "waitForDebuggerOnStart": False,
                    "flatten": True,
                    "filter": list(_PAGE_AUTO_ATTACH_FILTER),
                },
            )
            return
        except Exception:
            pass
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
            logger.debug("Flat Target.setAutoAttach fallback failed for %s: %s", page_id, exc)

    def handle_page_target_attached(self, page_id: str, event: dict) -> bool:
        """Handle page-level ``Target.attachedToTarget`` for worker targets."""
        if not self._enabled or self._paused or self._closed or not isinstance(event, dict):
            return False
        sid = event.get("sessionId")
        info = event.get("targetInfo")
        if not isinstance(sid, str) or not sid or not isinstance(info, dict):
            return False
        ttype = str(info.get("type", "") or "").lower()
        if ttype not in WORKER_TARGET_TYPES:
            return False
        tid_raw = info.get("targetId")
        tid = tid_raw if isinstance(tid_raw, str) and tid_raw else None
        if sid in self._sessions:
            return False
        if tid and (tid in self._target_to_session or tid in self._attaching_target_ids):
            return False
        if len(self._sessions) >= self._max_worker_sessions:
            return False

        parent_cdp = self._page_cdps.get(page_id)
        session = self._register_session(
            session_id=sid,
            target_id=tid,
            target_type=ttype,
            page_id=page_id,
            url=str(info.get("url", "") or ""),
            parent_kind="page",
            parent_cdp=parent_cdp,
        )
        if session is not None and self._mode == "full" and session.parent_cdp is not None:
            self._enable_worker_domains(session)
        return session is not None

    def handle_page_target_detached(self, page_id: str, event: dict) -> bool:
        """Handle page-level ``Target.detachedFromTarget``."""
        if not isinstance(event, dict):
            return False
        sid = event.get("sessionId")
        if not isinstance(sid, str) or not sid:
            return False
        sess = self._sessions.get(sid)
        if sess is None:
            return False
        if sess.parent_kind == "page" and sess.page_id != page_id:
            return False
        return self._evict_session(sid, emit_event=True)

    # ------------------------------------------------------------------
    # Browser-tier handlers (Service Workers & Shared Workers)
    # ------------------------------------------------------------------

    def _register_browser_listeners(self, session: Any) -> None:
        handlers = [
            ("Target.targetCreated", self._on_browser_target_created),
            ("Target.targetInfoChanged", self._on_browser_target_info_changed),
            ("Target.targetDestroyed", self._on_browser_target_destroyed),
            ("Target.detachedFromTarget", self._on_browser_target_detached),
            ("Target.receivedMessageFromTarget", self._on_browser_message_from_target),
        ]
        for ev_name, handler in handlers:
            session.on(ev_name, handler)
        self._browser_handlers = handlers

    def _enable_browser_discover(self) -> bool:
        if self._browser_cdp is None:
            return False
        try:
            self._browser_cdp.send(
                "Target.setDiscoverTargets",
                {"discover": True, "filter": list(_BROWSER_DISCOVER_FILTER)},
            )
            self._browser_discover_active = True
            return True
        except Exception as exc:
            if _is_explicit_flatten_rejection(exc):
                self._enter_lifecycle_only(
                    "browser", "set_discover_targets", "service_worker", None, exc
                )
                return False
        try:
            self._browser_cdp.send("Target.setDiscoverTargets", {"discover": True})
            self._browser_discover_active = True
            return True
        except Exception as exc2:
            if _is_non_flat_rejection(exc2):
                self._enter_lifecycle_only(
                    "browser", "set_discover_targets", "service_worker", None, exc2
                )
            else:
                logger.debug("Target.setDiscoverTargets failed: %s", exc2)
            return False

    def _on_browser_target_created(self, event: dict) -> None:
        if isinstance(event, dict):
            self._attach_browser_target(event.get("targetInfo") or {})

    def _on_browser_target_info_changed(self, event: dict) -> None:
        if isinstance(event, dict):
            self._attach_browser_target(event.get("targetInfo") or {})

    def _on_browser_target_destroyed(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        tid = event.get("targetId")
        if not isinstance(tid, str) or not tid:
            return
        sid = self._target_to_session.get(tid)
        if sid is not None:
            self._evict_session(sid, emit_event=True)

    def _on_browser_target_detached(self, event: dict) -> None:
        if not isinstance(event, dict):
            return
        sid = event.get("sessionId")
        if isinstance(sid, str) and sid in self._sessions:
            self._evict_session(sid, emit_event=True)

    def _on_browser_message_from_target(self, event: dict) -> None:
        self._on_message_from_target("browser", "browser", event)

    def _attach_browser_target(self, target_info: Any) -> bool:
        if (
            not self._enabled
            or self._paused
            or self._closed
            or self._mode != "full"
            or self._browser_cdp is None
            or not isinstance(target_info, dict)
        ):
            return False
        ttype = str(target_info.get("type", "") or "").lower()
        tid = target_info.get("targetId")
        if ttype not in BROWSER_WORKER_TARGET_TYPES or not isinstance(tid, str) or not tid:
            return False
        if tid in self._target_to_session or tid in self._attaching_target_ids:
            return False
        if len(self._sessions) >= self._max_worker_sessions:
            return False

        # Reserve targetId BEFORE calling attachToTarget to guard Playwright
        # greenlet yields (e.g., targetInfoChanged firing mid-attach).
        self._attaching_target_ids.add(tid)
        try:
            res = self._browser_cdp.send(
                "Target.attachToTarget",
                {"targetId": tid, "flatten": False},
            )
            sid = res.get("sessionId") if isinstance(res, dict) else None
            if not isinstance(sid, str) or not sid:
                return False
            if self._paused or self._closed or len(self._sessions) >= self._max_worker_sessions:
                self._best_effort_detach_target(self._browser_cdp, sid)
                return False
            if sid in self._sessions or tid in self._target_to_session:
                return False
            session = self._register_session(
                session_id=sid,
                target_id=tid,
                target_type=ttype,
                page_id="browser",
                url=str(target_info.get("url", "") or ""),
                parent_kind="browser",
                parent_cdp=self._browser_cdp,
            )
            if session is not None and self._mode == "full":
                self._enable_worker_domains(session)
            return session is not None
        except Exception as exc:
            if _is_non_flat_rejection(exc):
                self._enter_lifecycle_only("browser", "attach_to_target", ttype, tid, exc)
            else:
                logger.debug("Target.attachToTarget failed for %s (%s): %s", tid, ttype, exc)
            return False
        finally:
            self._attaching_target_ids.discard(tid)

    # ------------------------------------------------------------------
    # Session management & degradation
    # ------------------------------------------------------------------

    def _register_session(
        self,
        *,
        session_id: str,
        target_id: Optional[str],
        target_type: str,
        page_id: str,
        url: str,
        parent_kind: str,
        parent_cdp: Any,
    ) -> Optional[WorkerSession]:
        if len(self._sessions) >= self._max_worker_sessions:
            return None
        if session_id in self._sessions:
            return None
        if target_id and target_id in self._target_to_session:
            return None
        worker_id = target_id or session_id
        session = WorkerSession(
            session_id=session_id,
            target_id=target_id,
            worker_id=worker_id,
            target_type=target_type,
            page_id=page_id,
            url=url,
            parent_kind=parent_kind,
            parent_cdp=parent_cdp,
        )
        self._sessions[session_id] = session
        if target_id:
            self._target_to_session[target_id] = session_id
        self._emit_session_event(
            session,
            {
                "kind": "lifecycle",
                "event": "attached",
                "url": url,
                "parent_kind": parent_kind,
            },
        )
        return session

    def _best_effort_detach_target(self, parent_cdp: Any, session_id: str) -> None:
        if parent_cdp is None:
            return
        try:
            parent_cdp.send("Target.detachFromTarget", {"sessionId": session_id})
        except Exception as exc:
            logger.debug("Target.detachFromTarget failed for %s: %s", session_id, exc)

    def _detach_and_evict_session(self, session_id: str, *, emit_event: bool) -> bool:
        session = self._sessions.get(session_id)
        if session is None:
            return False
        self._best_effort_detach_target(session.parent_cdp, session_id)
        return self._evict_session(session_id, emit_event=emit_event)

    def _evict_session(self, session_id: str, *, emit_event: bool) -> bool:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        if session.target_id and self._target_to_session.get(session.target_id) == session_id:
            self._target_to_session.pop(session.target_id, None)
        session.pending_requests.clear()
        stale_rpcs = [
            cmd_id
            for cmd_id, meta in self._pending_rpc.items()
            if meta.get("session_id") == session_id
        ]
        for cmd_id in stale_rpcs:
            self._pending_rpc.pop(cmd_id, None)
        if emit_event:
            self._emit_session_event(
                session,
                {
                    "kind": "lifecycle",
                    "event": "detached",
                    "url": session.url,
                    "parent_kind": session.parent_kind,
                },
            )
        return True

    def _enter_lifecycle_only(
        self,
        page_id: str,
        stage: str,
        target_type: str,
        target_id: Optional[str],
        exc: Exception,
        *,
        retry_page_cdps: bool = True,
    ) -> None:
        if self._mode == "disabled":
            return
        already_degraded = self._mode == "lifecycle_only"
        self._mode = "lifecycle_only"
        if not self._degraded_emitted:
            self._degraded_emitted = True
            payload: Dict[str, Any] = {
                "kind": "lifecycle",
                "event": "degraded",
                "worker_id": target_id or "router",
                "target_type": target_type,
                "target_id": target_id,
                "session_id": None,
                "source": WORKER_SOURCE,
                "stage": stage,
                "fallback": "lifecycle_only",
                "error": str(exc),
            }
            self._emit(page_id, payload)
            if self._on_degrade is not None:
                try:
                    self._on_degrade(dict(payload))
                except Exception as cb_exc:
                    logger.debug("WorkerCDPRouter on_degrade callback failed: %s", cb_exc)

        if not already_degraded and retry_page_cdps and not self._paused:
            for pid, p_cdp in list(self._page_cdps.items()):
                if p_cdp is not None:
                    self._retry_page_auto_attach_flat(pid, p_cdp)

    # ------------------------------------------------------------------
    # Child JSON-RPC command dispatch & event decoding
    # ------------------------------------------------------------------

    def _enable_worker_domains(self, session: WorkerSession) -> None:
        if self._browser_mode == "main_chrome_cdp" or self._mode != "full":
            return
        # Enable Network then Runtime; never emit Network.getResponseBody.
        if self._send_child_command(session, "Network.enable") is None:
            return
        self._send_child_command(session, "Runtime.enable")

    def _send_child_command(
        self,
        session: WorkerSession,
        method: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> Optional[int]:
        if method.startswith("Runtime.") and self._browser_mode == "main_chrome_cdp":
            raise RuntimeError("WorkerCDPRouter forbids Runtime.* commands in main_chrome_cdp mode")
        if method == "Network.getResponseBody":
            raise RuntimeError("WorkerCDPRouter forbids Network.getResponseBody in Phase 19")
        if session.parent_cdp is None or self._mode != "full" or self._paused or self._closed:
            return None

        self._next_cmd_id += 1
        cmd_id = self._next_cmd_id
        while len(self._pending_rpc) >= self._max_pending_rpc:
            oldest_id = next(iter(self._pending_rpc))
            self._pending_rpc.pop(oldest_id, None)
        self._pending_rpc[cmd_id] = {
            "session_id": session.session_id,
            "method": method,
        }

        envelope = json.dumps({"id": cmd_id, "method": method, "params": params or {}})
        try:
            session.parent_cdp.send(
                "Target.sendMessageToTarget",
                {"sessionId": session.session_id, "message": envelope},
            )
            return cmd_id
        except Exception as exc:
            self._pending_rpc.pop(cmd_id, None)
            if _is_non_flat_rejection(exc):
                self._enter_lifecycle_only(
                    session.page_id,
                    "send_message_to_target",
                    session.target_type,
                    session.target_id,
                    exc,
                )
            else:
                logger.debug(
                    "Target.sendMessageToTarget(%s) failed for %s: %s",
                    method,
                    session.session_id,
                    exc,
                )
                self._evict_session(session.session_id, emit_event=True)
            return None

    def _on_message_from_target(self, parent_kind: str, page_id: str, event: Any) -> None:
        if not isinstance(event, dict):
            return
        sid = event.get("sessionId")
        raw_message = event.get("message")
        if not isinstance(sid, str) or not sid or not isinstance(raw_message, str):
            return
        session = self._sessions.get(sid)
        if session is None:
            return
        if session.parent_kind != parent_kind:
            return
        if parent_kind == "page" and session.page_id != page_id:
            return

        try:
            msg = json.loads(raw_message)
        except (ValueError, TypeError):
            return
        if not isinstance(msg, dict):
            return

        if "id" in msg:
            msg_id = msg.get("id")
            rpc_meta = self._pending_rpc.pop(msg_id, None) if isinstance(msg_id, int) else None
            if msg.get("error"):
                logger.debug(
                    "Worker CDP RPC error for %s (%s): %s",
                    sid,
                    rpc_meta,
                    msg.get("error"),
                )
            return

        method = msg.get("method")
        params = msg.get("params")
        if not isinstance(method, str) or not isinstance(params, dict):
            return

        if method == "Network.requestWillBeSent":
            self._handle_request_will_be_sent(session, params)
        elif method == "Network.requestWillBeSentExtraInfo":
            self._handle_request_extra_info(session, params)
        elif method == "Network.responseReceived":
            self._handle_response_received(session, params)
        elif method == "Network.responseReceivedExtraInfo":
            self._handle_response_extra_info(session, params)
        elif method == "Network.loadingFinished":
            self._handle_loading_finished(session, params)
        elif method == "Network.loadingFailed":
            self._handle_loading_failed(session, params)
        elif method == "Runtime.consoleAPICalled":
            self._handle_console_api_called(session, params)
        elif method == "Runtime.exceptionThrown":
            self._handle_exception_thrown(session, params)

    def _handle_request_will_be_sent(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or not request_id:
            return
        request = _safe_dict(params.get("request"))
        url = str(request.get("url") or "")
        method = str(request.get("method") or "")
        headers = _safe_dict(request.get("headers"))
        resource_type = str(params.get("type") or "")
        initiator = _safe_dict(params.get("initiator"))

        while len(session.pending_requests) >= self._max_worker_inflight_per_session:
            oldest_req = next(iter(session.pending_requests))
            session.pending_requests.pop(oldest_req, None)
        session.pending_requests[request_id] = {
            "url": url,
            "method": method,
        }

        self._emit_session_event(
            session,
            {
                "kind": "network",
                "event": "request",
                "request_id": request_id,
                "url": url,
                "method": method,
                "resource_type": resource_type,
                "headers": headers,
                "has_post_data": bool(request.get("hasPostData", False)),
                "initiator_type": str(initiator.get("type") or ""),
            },
        )

    def _handle_request_extra_info(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or request_id not in session.pending_requests:
            return
        payload: Dict[str, Any] = {
            "kind": "network",
            "event": "request_extra",
            "request_id": request_id,
            "headers": _safe_dict(params.get("headers")),
        }
        if "associatedCookies" in params:
            payload["associated_cookies"] = params["associatedCookies"]
        self._emit_session_event(session, payload)

    def _handle_response_received(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or not request_id:
            return
        response = _safe_dict(params.get("response"))
        self._emit_session_event(
            session,
            {
                "kind": "network",
                "event": "response",
                "request_id": request_id,
                "url": str(response.get("url") or ""),
                "status": response.get("status"),
                "status_text": str(response.get("statusText") or ""),
                "mime_type": str(response.get("mimeType") or ""),
                "headers": _safe_dict(response.get("headers")),
                "from_disk_cache": bool(response.get("fromDiskCache", False)),
                "from_service_worker": bool(response.get("fromServiceWorker", False)),
                "protocol": str(response.get("protocol") or ""),
                "remote_ip": str(response.get("remoteIPAddress") or ""),
                "remote_port": response.get("remotePort"),
            },
        )

    def _handle_response_extra_info(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or request_id not in session.pending_requests:
            return
        payload: Dict[str, Any] = {
            "kind": "network",
            "event": "response_extra",
            "request_id": request_id,
            "headers": _safe_dict(params.get("headers")),
        }
        if "blockedCookies" in params:
            payload["blocked_cookies"] = params["blockedCookies"]
        if "statusCode" in params:
            payload["status_code"] = params["statusCode"]
        self._emit_session_event(session, payload)

    def _handle_loading_finished(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or not request_id:
            return
        session.pending_requests.pop(request_id, None)
        self._emit_session_event(
            session,
            {
                "kind": "network",
                "event": "loading_finished",
                "request_id": request_id,
                "encoded_data_length": params.get("encodedDataLength"),
            },
        )

    def _handle_loading_failed(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if not isinstance(request_id, str) or not request_id:
            return
        session.pending_requests.pop(request_id, None)
        self._emit_session_event(
            session,
            {
                "kind": "network",
                "event": "loading_failed",
                "request_id": request_id,
                "error_text": str(params.get("errorText") or ""),
                "canceled": bool(params.get("canceled", False)),
            },
        )

    def _handle_console_api_called(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        raw_args = params.get("args")
        truncated = False
        formatted_args: List[Any] = []
        text_parts: List[str] = []
        if isinstance(raw_args, list):
            if len(raw_args) > DEFAULT_MAX_CONSOLE_ARGS:
                truncated = True
                raw_args = raw_args[:DEFAULT_MAX_CONSOLE_ARGS]
            for arg in raw_args:
                val, arg_trunc = _format_remote_object(arg, DEFAULT_MAX_CONSOLE_ARG_LEN)
                truncated = truncated or arg_trunc
                formatted_args.append(val)
                if isinstance(val, str):
                    text_parts.append(val)
                else:
                    try:
                        text_parts.append(json.dumps(val, ensure_ascii=False, default=str))
                    except Exception:
                        text_parts.append(str(val))

        text, text_trunc = _truncate_str(" ".join(text_parts), DEFAULT_MAX_CONSOLE_TEXT_LEN)
        stack_trace, stack_trunc = _format_stack_trace(
            params.get("stackTrace"), DEFAULT_MAX_CONSOLE_STACK_LEN
        )
        truncated = truncated or text_trunc or stack_trunc

        self._emit_session_event(
            session,
            {
                "kind": "console",
                "type": str(params.get("type") or "log"),
                "text": text,
                "args": formatted_args,
                "stack_trace": stack_trace,
                "truncated": truncated,
            },
        )

    def _handle_exception_thrown(self, session: WorkerSession, params: Dict[str, Any]) -> None:
        details = _safe_dict(params.get("exceptionDetails"))
        exc_obj = _safe_dict(details.get("exception"))
        name = str(exc_obj.get("className") or details.get("text") or "Error")
        raw_msg = exc_obj.get("description")
        if raw_msg is None:
            raw_msg = details.get("text", "")
        message, msg_trunc = _truncate_str(str(raw_msg or ""), DEFAULT_MAX_CONSOLE_TEXT_LEN)
        text, text_trunc = _truncate_str(str(details.get("text") or ""), DEFAULT_MAX_CONSOLE_TEXT_LEN)
        stack, stack_trunc = _format_stack_trace(
            details.get("stackTrace"), DEFAULT_MAX_CONSOLE_STACK_LEN
        )
        self._emit_session_event(
            session,
            {
                "kind": "exception",
                "name": name,
                "text": text,
                "message": message,
                "url": str(details.get("url") or ""),
                "line_number": details.get("lineNumber"),
                "column_number": details.get("columnNumber"),
                "stack": stack,
                "truncated": msg_trunc or text_trunc or stack_trunc,
            },
        )
