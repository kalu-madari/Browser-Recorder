"""Hardened stdlib loopback HTTP/SSE server for Browser Recorder Web UI.

Security posture:
    - Binds exclusively to ``127.0.0.1`` with ``allow_reuse_address = False``
      (blocks Win32 ``SO_REUSEADDR`` port hijacking), ``daemon_threads = True``,
      and ``request_queue_size = 64``.
    - Enforces exact ``Host`` (421), mutation ``Origin`` / ``Sec-Fetch-Site`` /
      ``Content-Type: application/json`` (403), and ``HttpOnly; SameSite=Strict``
      session cookie exchanged via ``POST /api/auth`` (401).
    - Serves static SPA assets solely through an explicit allowlist with pinned
      ``Content-Type`` headers (never ``SimpleHTTPRequestHandler`` or OS
      ``mimetypes.guess_type()``).
    - Suppresses ``BaseHTTPRequestHandler.log_message()`` to prevent token,
      cookie, or captured-path leakage.
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from web_ui.security import (
    SECURITY_HEADERS,
    SecurityPolicy,
)
from web_ui.sse import PING_INTERVAL_SEC, SSEHub, format_sse_message

logger = logging.getLogger(__name__)

MAX_JSON_BODY_BYTES = 1_048_576
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Explicit allowlist mapping URL paths to (filename, Content-Type).
# Avoids mimetypes.guess_type(), which can return text/plain for .js on Windows
# and break ES module loading under X-Content-Type-Options: nosniff.
STATIC_ALLOWLIST: Dict[str, Tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/theme-init.js": ("theme-init.js", "text/javascript; charset=utf-8"),
    "/static/theme.css": ("theme.css", "text/css; charset=utf-8"),
    "/static/app.css": ("app.css", "text/css; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/views.js": ("views.js", "text/javascript; charset=utf-8"),
    "/static/inspector.js": ("inspector.js", "text/javascript; charset=utf-8"),
}

_FORWARDED_EVENTS = frozenset(
    {
        "state",
        "txn",
        "txn_finalized",
        "stats",
        "counters",
        "har_done",
        "har_error",
    }
)


class _WebUIRequestHandler(BaseHTTPRequestHandler):
    """HTTP/SSE handler with strict loopback security gates."""

    protocol_version = "HTTP/1.1"
    server: "LocalWebUIServer"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress default stderr logging so tokens, cookies, and URLs never leak.
        return

    def _apply_security_headers(self) -> None:
        for header, value in SECURITY_HEADERS.items():
            self.send_header(header, value)

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        *,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self._apply_security_headers()
        self.send_header("Content-Type", content_type)
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        if data:
            self.wfile.write(data)
        self.close_connection = True

    def _send_json(
        self,
        status: int,
        payload: Any,
        *,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send_bytes(
            status,
            raw,
            "application/json; charset=utf-8",
            extra_headers=extra_headers,
        )

    def _send_error_json(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _check_host(self) -> bool:
        host = self.headers.get("Host")
        if not self.server.security.validate_host(host):
            self._send_error_json(421, "Misdirected Request: invalid Host header")
            return False
        return True

    def _check_auth(self) -> bool:
        cookie = self.headers.get("Cookie")
        if not self.server.security.verify_session_cookie(cookie):
            self._send_error_json(401, "Unauthorized")
            return False
        return True

    def _check_mutation_and_read_json(self) -> Tuple[bool, Optional[dict]]:
        ok, reason = self.server.security.validate_mutation(
            origin=self.headers.get("Origin"),
            sec_fetch_site=self.headers.get("Sec-Fetch-Site"),
            content_type=self.headers.get("Content-Type"),
        )
        if not ok:
            self._send_error_json(403, reason)
            return False, None

        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self._send_error_json(400, "Missing Content-Length header")
            return False, None
        try:
            length = int(raw_len)
        except ValueError:
            self._send_error_json(400, "Invalid Content-Length header")
            return False, None
        if length < 0:
            self._send_error_json(400, "Invalid Content-Length header")
            return False, None
        if length > MAX_JSON_BODY_BYTES:
            self._send_error_json(413, "Request body exceeds 1 MiB limit")
            return False, None
        if length == 0:
            self._send_error_json(400, "Expected JSON object body")
            return False, None

        raw_body = self.rfile.read(length)
        if len(raw_body) != length:
            self._send_error_json(400, "Incomplete request body")
            return False, None
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_error_json(400, "Malformed JSON body")
            return False, None
        if not isinstance(parsed, dict):
            self._send_error_json(400, "JSON body must be an object")
            return False, None
        return True, parsed

    def _serve_static(self, path: str) -> None:
        entry = STATIC_ALLOWLIST.get(path)
        if entry is None:
            self._send_error_json(404, "Not found")
            return
        filename, content_type = entry
        static_root = Path(os.path.realpath(self.server.static_dir))
        candidate = Path(os.path.realpath(static_root / filename))
        try:
            contained = candidate.is_relative_to(static_root)
        except ValueError:
            contained = False
        if not contained or not candidate.is_file():
            self._send_error_json(404, "Static asset not found")
            return
        try:
            with open(candidate, "rb") as fh:
                data = fh.read()
        except OSError:
            self._send_error_json(404, "Static asset unreadable")
            return
        self._send_bytes(200, data, content_type)

    def _serve_sse(self) -> None:
        self.send_response(200)
        self._apply_security_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        q = self.server.sse_hub.subscribe()
        last_ping = time.monotonic()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while not self.server.shutdown_event.is_set():
                timeout = max(0.05, min(0.5, self.server.ping_interval_sec))
                try:
                    item = q.get(timeout=timeout)
                except queue.Empty:
                    now = time.monotonic()
                    if (now - last_ping) >= self.server.ping_interval_sec:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        last_ping = now
                    continue
                if item is None:
                    break
                event_name, data = item
                self.wfile.write(format_sse_message(event_name, data))
                self.wfile.flush()
                last_ping = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.server.sse_hub.unsubscribe(q)

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        parsed = urlsplit(self.path)
        path = parsed.path

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        if not self._check_auth():
            return

        if path == "/api/state":
            self._send_json(200, self.server.controller.get_state_snapshot())
            return

        if path == "/api/events":
            self._serve_sse()
            return

        self._send_error_json(404, "API endpoint not found")

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        parsed = urlsplit(self.path)
        path = parsed.path

        if path == "/api/auth":
            ok, payload = self._check_mutation_and_read_json()
            if not ok or payload is None:
                return
            if not self.server.security.verify_auth_token(payload.get("token")):
                self._send_error_json(401, "Invalid authentication token")
                return
            _, cookie_header = self.server.security.issue_session_cookie()
            self._send_json(
                200,
                {"ok": True},
                extra_headers={"Set-Cookie": cookie_header},
            )
            return

        if not path.startswith("/api/"):
            self._send_error_json(404, "Not found")
            return

        ok, payload = self._check_mutation_and_read_json()
        if not ok or payload is None:
            return
        if not self._check_auth():
            return

        if path == "/api/shutdown":
            self._send_json(200, {"ok": True})
            self.server.request_shutdown()
            return

        self._send_error_json(404, "API endpoint not found")

    def do_PUT(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        parsed = urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            self._send_error_json(404, "Not found")
            return
        ok, payload = self._check_mutation_and_read_json()
        if not ok or payload is None:
            return
        if not self._check_auth():
            return
        self._send_error_json(404, "API endpoint not found")

    def do_DELETE(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        parsed = urlsplit(self.path)
        if not parsed.path.startswith("/api/"):
            self._send_error_json(404, "Not found")
            return
        ok, _ = self._check_mutation_and_read_json()
        if not ok:
            return
        if not self._check_auth():
            return
        self._send_error_json(404, "API endpoint not found")


class LocalWebUIServer(ThreadingHTTPServer):
    """Hardened loopback-only HTTP/SSE server for Browser Recorder."""

    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 64

    def __init__(
        self,
        server_address: Tuple[str, int],
        controller: Any,
        *,
        token: Optional[str] = None,
        static_dir: Optional[Path] = None,
        sse_hub: Optional[SSEHub] = None,
        shutdown_event: Optional[threading.Event] = None,
        ping_interval_sec: float = PING_INTERVAL_SEC,
    ):
        host, port = server_address
        if host != "127.0.0.1":
            raise ValueError(f"LocalWebUIServer must bind to 127.0.0.1, got {host!r}")
        super().__init__((host, port), _WebUIRequestHandler)
        bound_port = int(self.server_address[1])
        self.controller = controller
        self.security = SecurityPolicy(bound_port, token=token)
        self.sse_hub = sse_hub if sse_hub is not None else SSEHub()
        self.static_dir = Path(static_dir) if static_dir is not None else STATIC_DIR
        self.shutdown_event = (
            shutdown_event if shutdown_event is not None else threading.Event()
        )
        self.ping_interval_sec = float(ping_interval_sec)
        self._prev_on_event: Optional[Callable[[str, dict], None]] = getattr(
            controller, "_on_event", None
        )
        if hasattr(controller, "_on_event"):
            controller._on_event = self._forward_controller_event

    def _forward_controller_event(self, event_name: str, payload: dict) -> None:
        if event_name in _FORWARDED_EVENTS:
            self.sse_hub.publish(event_name, payload)
        prev = self._prev_on_event
        if prev is not None and prev is not self._forward_controller_event:
            prev(event_name, payload)

    def request_shutdown(self) -> None:
        """Signal SSE clients and run_web_ui loop to terminate cleanly."""
        self.shutdown_event.set()
        self.sse_hub.shutdown()

    def server_close(self) -> None:
        self.shutdown_event.set()
        self.sse_hub.shutdown()
        if hasattr(self.controller, "_on_event") and (
            self.controller._on_event == self._forward_controller_event
        ):
            self.controller._on_event = self._prev_on_event
        super().server_close()


def run_web_ui(
    *,
    port: int = 0,
    open_window: bool = True,
    controller: Optional[Any] = None,
    shutdown_event: Optional[threading.Event] = None,
) -> int:
    """Placeholder wired completely in Task 3."""
    raise NotImplementedError("run_web_ui is implemented in Task 3")
