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

from dataclasses import asdict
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

from config import AppConfig
from replay.errors import RecordingCorruption
from session_controller import SessionBusyError
from web_ui.inspector import CaptureInspector, DEFAULT_STREAM_LIMIT
import web_ui.security as security_mod
from web_ui.security import (
    SECURITY_HEADERS,
    SecurityPolicy,
    resolve_har_output_path,
    resolve_open_folder_target,
)
from web_ui.sse import PING_INTERVAL_SEC, SSEHub, format_sse_message

logger = logging.getLogger(__name__)

MAX_JSON_BODY_BYTES = 1_048_576
STATIC_DIR = Path(__file__).resolve().parent / "static"

_BOOL_SETTINGS_FIELDS = frozenset(
    {
        "save_response_bodies",
        "save_request_bodies",
        "save_cookies",
        "enable_dedup",
        "enable_cdp",
        "enable_dom_snapshots",
        "enable_interactions",
        "enable_console_capture",
        "enable_dialog_capture",
        "enable_web_storage_capture",
        "enable_indexeddb_capture",
        "enable_indexeddb_mutations",
        "enable_cache_storage_capture",
        "enable_cache_storage_bodies",
        "enable_live_cookies",
        "enable_sse_capture",
        "enable_worker_capture",
        "enable_messaging_capture",
        "enable_webrtc_capture",
        "enable_screencast",
        "enable_timing_capture",
        "enable_env_metadata",
        "enable_stealth_mode",
        "headless",
    }
)

_INT_SETTINGS_BOUNDS: Dict[str, Tuple[int, Optional[int]]] = {
    "max_resource_size": (0, None),
    "max_dom_snapshot_size": (0, None),
    "max_request_body_size": (0, None),
    "max_ws_frame_size": (0, None),
    "max_persist_queue_items": (1, None),
    "max_persist_queue_bytes": (1, None),
    "max_indexeddb_size": (0, None),
    "max_idb_binary_bytes": (0, None),
    "max_idb_mutations": (0, None),
    "max_cache_storage_body_size": (0, None),
    "max_cache_storage_bytes": (0, None),
    "screenshot_interval_ms": (100, None),
    "max_screenshots": (0, None),
    "max_screenshot_bytes": (0, None),
    "screencast_quality": (0, 100),
    "screencast_every_nth_frame": (1, None),
    "max_screencast_frames": (0, None),
    "max_screencast_bytes": (0, None),
}

_ENUM_SETTINGS_FIELDS: Dict[str, frozenset] = {
    "browser_mode": frozenset({"main_chrome", "isolated", "main_chrome_cdp"}),
    "chrome_channel": frozenset(
        {"chrome", "chrome-beta", "chrome-dev", "chrome-canary", "msedge"}
    ),
    "dialog_policy": frozenset(
        {"auto", "observe_cdp", "auto_safe", "accept", "dismiss"}
    ),
    "screenshot_mode": frozenset({"off", "navigation", "interaction", "interval"}),
    "screenshot_format": frozenset({"jpeg", "png"}),
    "screencast_format": frozenset({"jpeg", "png"}),
}

_STR_SETTINGS_FIELDS = frozenset({"output_dir", "extension_path", "user_data_dir"})

ALL_SETTINGS_FIELDS = (
    _BOOL_SETTINGS_FIELDS
    | frozenset(_INT_SETTINGS_BOUNDS.keys())
    | frozenset(_ENUM_SETTINGS_FIELDS.keys())
    | _STR_SETTINGS_FIELDS
)


def validate_settings_patch(payload: Any, current_cfg: AppConfig) -> dict:
    """Strictly validate a partial update against all 51 ``AppConfig`` fields."""
    _ = current_cfg
    if not isinstance(payload, dict):
        raise ValueError("Settings patch must be a JSON object")

    validated: Dict[str, Any] = {}
    for key, value in payload.items():
        if key not in ALL_SETTINGS_FIELDS:
            raise ValueError(f"Unknown setting field: {key!r}")

        if key in _BOOL_SETTINGS_FIELDS:
            if not isinstance(value, bool):
                raise ValueError(f"Setting {key!r} must be a boolean")
            if key == "headless" and value is not False:
                raise ValueError("headless cannot be enabled in interactive Web UI")
            validated[key] = value
            continue

        if key in _INT_SETTINGS_BOUNDS:
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"Setting {key!r} must be an integer")
            min_val, max_val = _INT_SETTINGS_BOUNDS[key]
            if value < min_val:
                raise ValueError(f"Setting {key!r} must be >= {min_val}")
            if max_val is not None and value > max_val:
                raise ValueError(f"Setting {key!r} must be <= {max_val}")
            validated[key] = value
            continue

        if key in _ENUM_SETTINGS_FIELDS:
            if not isinstance(value, str):
                raise ValueError(f"Setting {key!r} must be a string")
            allowed = _ENUM_SETTINGS_FIELDS[key]
            if value not in allowed:
                raise ValueError(
                    f"Setting {key!r} must be one of {sorted(allowed)}"
                )
            validated[key] = value
            continue

        if key in _STR_SETTINGS_FIELDS:
            if not isinstance(value, str):
                raise ValueError(f"Setting {key!r} must be a string")
            if "\x00" in value:
                raise ValueError(f"Setting {key!r} must not contain null bytes")
            if key in ("output_dir", "user_data_dir") and not value.strip():
                raise ValueError(f"Setting {key!r} must not be empty")
            validated[key] = value.strip() if key != "extension_path" else value
            continue

    return validated


def _parse_int_query(qs: Dict[str, list], key: str, default: int, *, minimum: int = 0) -> int:
    raw_list = qs.get(key)
    if not raw_list:
        return default
    raw = raw_list[0]
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"Query parameter {key!r} must be an integer") from exc
    if value < minimum:
        raise ValueError(f"Query parameter {key!r} must be >= {minimum}")
    return value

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

    def _is_capture_sealed(self) -> bool:
        snapshot = self.server.controller.get_state_snapshot()
        return snapshot.get("capture_state") == "SEALED"

    def _get_txn_meta(self, sequence: int) -> Tuple[Optional[dict], Optional[str], bool]:
        capture_dir = self.server.controller.get_last_or_active_capture_dir()
        is_sealed = self._is_capture_sealed()
        entry = self.server.controller.ring.get(sequence)
        if entry is not None:
            return entry, capture_dir, is_sealed
        if capture_dir:
            from_disk = self.server.inspector.lookup_manifest_transaction(
                capture_dir, sequence
            )
            if from_disk is not None:
                return from_disk, capture_dir, True
        return None, capture_dir, is_sealed

    def _handle_get_transaction_body(self, sequence: int, qs: Dict[str, list]) -> None:
        side = (qs.get("side", ["response"])[0] or "response").strip().lower()
        download = (qs.get("download", ["0"])[0] or "0").strip() in ("1", "true", "yes")
        txn_meta, capture_dir, is_sealed = self._get_txn_meta(sequence)
        if txn_meta is None:
            self._send_error_json(404, "Transaction not found")
            return
        try:
            status_kind, payload = self.server.inspector.read_transaction_body(
                txn_meta,
                capture_dir,
                side=side,
                is_sealed=is_sealed,
                download=download,
            )
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        except RecordingCorruption as exc:
            self._send_error_json(403, str(exc))
            return
        except FileNotFoundError as exc:
            self._send_error_json(404, str(exc))
            return

        if status_kind == "pending":
            self._send_json(202, payload)
            return
        if status_kind == "unavailable":
            self._send_json(200, payload)
            return
        if status_kind == "download":
            filename = payload["filename"]
            self._send_bytes(
                200,
                payload["data"],
                payload["content_type"],
                extra_headers={
                    "Content-Disposition": f'attachment; filename="{filename}"',
                },
            )
            return
        self._send_json(200, payload)

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_host():
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query, keep_blank_values=True)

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

        if path == "/api/transactions":
            try:
                offset = _parse_int_query(qs, "offset", 0, minimum=0)
                limit = _parse_int_query(qs, "limit", 2000, minimum=0)
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            filter_kind = qs.get("filter", ["all"])[0] or "all"
            query = qs.get("q", [""])[0] or ""
            data = self.server.controller.ring.list_items(
                offset=offset,
                limit=limit,
                filter_kind=filter_kind,
                query=query,
            )
            self._send_json(200, data)
            return

        if path.startswith("/api/transactions/"):
            rest = path[len("/api/transactions/"):]
            parts = rest.split("/")
            if not parts or not parts[0]:
                self._send_error_json(404, "API endpoint not found")
                return
            try:
                seq = int(parts[0])
            except ValueError:
                self._send_error_json(400, "Transaction sequence must be an integer")
                return
            if seq < 0:
                self._send_error_json(400, "Transaction sequence must be non-negative")
                return
            if len(parts) == 1:
                txn_meta, _, _ = self._get_txn_meta(seq)
                if txn_meta is None:
                    self._send_error_json(404, "Transaction not found")
                    return
                self._send_json(200, txn_meta)
                return
            if len(parts) == 2 and parts[1] == "body":
                self._handle_get_transaction_body(seq, qs)
                return
            self._send_error_json(404, "API endpoint not found")
            return

        if path.startswith("/api/streams/"):
            name = path[len("/api/streams/"):]
            if not name or "/" in name:
                self._send_error_json(404, "Stream not found")
                return
            try:
                offset = _parse_int_query(qs, "offset", 0, minimum=0)
                limit = _parse_int_query(qs, "limit", DEFAULT_STREAM_LIMIT, minimum=1)
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            capture_dir = self.server.controller.get_last_or_active_capture_dir()
            try:
                result = self.server.inspector.read_stream(
                    capture_dir, name, offset=offset, limit=limit
                )
            except KeyError:
                self._send_error_json(404, "Stream not found")
                return
            except RecordingCorruption as exc:
                self._send_error_json(403, str(exc))
                return
            self._send_json(200, result)
            return

        if path == "/api/artifact":
            rel_path = (qs.get("path", [""])[0] or "")
            if not rel_path:
                self._send_error_json(400, "Missing path query parameter")
                return
            capture_dir = self.server.controller.get_last_or_active_capture_dir()
            try:
                content_type, data, filename, force_attachment = (
                    self.server.inspector.read_artifact(capture_dir, rel_path)
                )
            except RecordingCorruption as exc:
                self._send_error_json(403, str(exc))
                return
            except FileNotFoundError as exc:
                self._send_error_json(404, str(exc))
                return
            except OverflowError as exc:
                self._send_error_json(413, str(exc))
                return
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            extra = (
                {"Content-Disposition": f'attachment; filename="{filename}"'}
                if force_attachment
                else None
            )
            self._send_bytes(200, data, content_type, extra_headers=extra)
            return

        if path == "/api/settings":
            snapshot = self.server.controller.get_state_snapshot()
            self._send_json(
                200,
                {
                    "settings": asdict(self.server.controller.cfg),
                    "editable": bool(snapshot.get("can_edit_settings", False)),
                },
            )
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

        if path == "/api/session/launch":
            mode = payload.get("browser_mode")
            if mode is not None:
                if not isinstance(mode, str) or mode not in _ENUM_SETTINGS_FIELDS["browser_mode"]:
                    self._send_error_json(400, "Invalid browser_mode")
                    return
            self.server.controller.launch_browser(mode=mode)
            self._send_json(
                200, {"ok": True, "state": self.server.controller.get_state_snapshot()}
            )
            return

        if path == "/api/session/start":
            self.server.controller.start_recording()
            self._send_json(
                200, {"ok": True, "state": self.server.controller.get_state_snapshot()}
            )
            return

        if path == "/api/session/stop":
            self.server.controller.stop_recording()
            self._send_json(
                200, {"ok": True, "state": self.server.controller.get_state_snapshot()}
            )
            return

        if path == "/api/session/new":
            self.server.controller.new_session()
            self._send_json(
                200, {"ok": True, "state": self.server.controller.get_state_snapshot()}
            )
            return

        if path == "/api/session/open-folder":
            if "path" in payload:
                self._send_error_json(
                    400, "Client-supplied path is not permitted on open-folder"
                )
                return
            try:
                target = resolve_open_folder_target(
                    self.server.controller.cfg.output_dir,
                    self.server.controller.get_last_or_active_capture_dir(),
                )
                security_mod.open_directory_in_os(target)
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            except FileNotFoundError as exc:
                self._send_error_json(404, str(exc))
                return
            except OSError as exc:
                self._send_error_json(500, f"Failed to open folder: {exc}")
                return
            self._send_json(200, {"ok": True, "opened": target})
            return

        if path == "/api/session/export-har":
            raw_filename = payload.get("filename")
            try:
                out_path = resolve_har_output_path(
                    self.server.controller.cfg.output_dir,
                    raw_filename,
                )
                self.server.controller.export_har(out_path)
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            except OSError as exc:
                self._send_error_json(500, f"Failed to start HAR export: {exc}")
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "output_path": out_path,
                    "state": self.server.controller.get_state_snapshot(),
                },
            )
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

        if parsed.path == "/api/settings":
            try:
                validated = validate_settings_patch(
                    payload, self.server.controller.cfg
                )
                new_cfg = self.server.controller.update_settings(validated)
            except SessionBusyError as exc:
                self._send_error_json(409, str(exc))
                return
            except ValueError as exc:
                self._send_error_json(400, str(exc))
                return
            self._send_json(
                200,
                {
                    "settings": asdict(new_cfg),
                    "editable": True,
                },
            )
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
        self.inspector = CaptureInspector()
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
    """Run the hardened local Web UI server until explicit shutdown or signal.

    Never ties server exit to the launched ``--app=`` child process exiting,
    because Windows Chrome/Edge may hand off the window and exit ``0`` promptly.
    """
    import signal

    from session_controller import SessionController
    import web_ui.launcher as launcher_mod

    stop_event = shutdown_event if shutdown_event is not None else threading.Event()
    owns_controller = controller is None
    ctrl = controller if controller is not None else SessionController()
    ctrl.start_pump()

    server = LocalWebUIServer(
        ("127.0.0.1", int(port)),
        ctrl,
        shutdown_event=stop_event,
    )
    bound_port = int(server.server_address[1])
    srv_thread = threading.Thread(
        target=server.serve_forever,
        name="WebUIServerThread",
        daemon=True,
    )
    srv_thread.start()

    installed_signals: Dict[int, Any] = {}
    if threading.current_thread() is threading.main_thread():
        def _handle_signal(_signum: int, _frame: Any) -> None:
            stop_event.set()
            server.sse_hub.shutdown()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                installed_signals[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass

    launch_result = None
    url = f"http://127.0.0.1:{bound_port}/#token={server.security.token}"
    try:
        if open_window:
            print(
                f"Browser Recorder Web UI running at http://127.0.0.1:{bound_port}/ (Ctrl+C to stop)",
                flush=True,
            )
            launch_result = launcher_mod.launch_app_window(url)
            if launch_result.mode == "none":
                print(
                    "Could not open a browser window automatically; re-run with --tk for Tkinter UI.",
                    flush=True,
                )
        else:
            print(f"http://127.0.0.1:{bound_port}/", flush=True)

        while not stop_event.is_set():
            stop_event.wait(timeout=0.2)
    except KeyboardInterrupt:
        stop_event.set()
    finally:
        server.request_shutdown()
        server.shutdown()
        server.server_close()
        srv_thread.join(timeout=2.0)
        if owns_controller:
            ctrl.shutdown(timeout=10.0)
        elif hasattr(ctrl, "stop_pump"):
            ctrl.stop_pump(timeout=2.0)
        if launch_result is not None and launch_result.profile_dir:
            launcher_mod.cleanup_ui_profile(launch_result.profile_dir)
        for sig, prev in installed_signals.items():
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError):
                pass
    return 0
