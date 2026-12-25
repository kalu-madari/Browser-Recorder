"""Loopback security controls for the Browser Recorder local Web UI.

Enforces ASVS Level 1 protections for an unredacted session inspector:
    - Per-launch token exchange via ``POST /api/auth`` (never query string)
      using ``hmac.compare_digest`` and ``HttpOnly; SameSite=Strict`` cookie.
    - Exact ``Host`` header validation (HTTP 421) against DNS rebinding.
    - Exact ``Origin``, ``Sec-Fetch-Site``, and JSON ``Content-Type`` checks
      on all ``POST`` / ``PUT`` / ``DELETE`` mutations (HTTP 403).
    - Strict Content Security Policy and anti-sniffing headers.
    - Capture-root containment via ``RecordingLoader.resolve_path()`` plus an
      explicit artifact subdirectory allowlist.
    - Server-only open-folder containment and sanitized HAR output paths.
"""

from __future__ import annotations

from collections import deque
import hmac
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
from typing import Any, Deque, Dict, Optional, Tuple

from replay.errors import RecordingCorruption
from replay.loader import RecordingLoader
from resource_classifier import sanitize_filename_component

COOKIE_NAME = "br_session"
_MAX_ACTIVE_SESSIONS = 16

ALLOWED_ARTIFACT_SUBDIRS: Tuple[str, ...] = (
    "resources",
    "request_bodies",
    "websocket",
    "screenshots",
    "screencast",
    "indexeddb",
    "cache_storage_bodies",
)
_ALLOWED_ARTIFACT_SUBDIRS_SET = frozenset(ALLOWED_ARTIFACT_SUBDIRS)

CSP_HEADER_VALUE = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'none'"
)

SECURITY_HEADERS: Dict[str, str] = {
    "Content-Security-Policy": CSP_HEADER_VALUE,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class SecurityPolicy:
    """Per-launch loopback security policy holding ephemeral auth material."""

    def __init__(self, bound_port: int, *, token: Optional[str] = None):
        if isinstance(bound_port, bool) or not isinstance(bound_port, int) or bound_port <= 0:
            raise ValueError(f"bound_port must be a positive int, got {bound_port!r}")
        if token is not None and (not isinstance(token, str) or not token):
            raise ValueError("token must be a non-empty string when provided")
        self.bound_port = bound_port
        self.allowed_host = f"127.0.0.1:{bound_port}"
        self.allowed_origin = f"http://{self.allowed_host}"
        self._token = token if token is not None else secrets.token_urlsafe(32)
        self._token_bytes = self._token.encode("utf-8")
        self._lock = threading.Lock()
        self._sessions: Deque[bytes] = deque(maxlen=_MAX_ACTIVE_SESSIONS)

    def __repr__(self) -> str:
        return f"SecurityPolicy(bound_port={self.bound_port}, token=<redacted>)"

    @property
    def token(self) -> str:
        """Return the per-launch fragment token (never log this value)."""
        return self._token

    def validate_host(self, host_header: Optional[str]) -> bool:
        """Return True iff Host matches ``127.0.0.1:<bound_port>`` exactly."""
        if not isinstance(host_header, str):
            return False
        return host_header == self.allowed_host

    def validate_mutation(
        self,
        *,
        origin: Optional[str],
        sec_fetch_site: Optional[str],
        content_type: Optional[str],
    ) -> Tuple[bool, str]:
        """Validate Origin, Sec-Fetch-Site, and JSON Content-Type for mutations."""
        if origin != self.allowed_origin:
            return False, "Invalid or missing Origin header"
        if sec_fetch_site is not None and sec_fetch_site.strip() != "":
            if sec_fetch_site.strip().lower() != "same-origin":
                return False, "Cross-site request rejected"
        if not isinstance(content_type, str):
            return False, "Content-Type must be application/json"
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            return False, "Content-Type must be application/json"
        return True, ""

    def verify_auth_token(self, candidate: Any) -> bool:
        """Constant-time verification of the launch fragment token."""
        if not isinstance(candidate, str) or not candidate:
            return False
        return hmac.compare_digest(candidate.encode("utf-8"), self._token_bytes)

    def issue_session_cookie(self) -> Tuple[str, str]:
        """Mint a random HttpOnly SameSite=Strict session cookie."""
        sid = secrets.token_urlsafe(32)
        sid_bytes = sid.encode("utf-8")
        with self._lock:
            self._sessions.append(sid_bytes)
        cookie_value = f"{COOKIE_NAME}={sid}; HttpOnly; SameSite=Strict; Path=/"
        return sid, cookie_value

    def extract_session_cookie(self, cookie_header: Optional[str]) -> Optional[str]:
        """Extract ``br_session`` value from a raw Cookie header safely."""
        if not isinstance(cookie_header, str) or not cookie_header:
            return None
        for part in cookie_header.split(";"):
            item = part.strip()
            if not item or "=" not in item:
                continue
            name, value = item.split("=", 1)
            if name.strip() == COOKIE_NAME:
                cleaned = value.strip()
                return cleaned if cleaned else None
        return None

    def verify_session_cookie(self, cookie_header: Optional[str]) -> bool:
        """Constant-time verification of the ``br_session`` cookie."""
        raw = self.extract_session_cookie(cookie_header)
        if not raw:
            return False
        candidate = raw.encode("utf-8")
        with self._lock:
            sessions = list(self._sessions)
        matched = False
        for known in sessions:
            if hmac.compare_digest(candidate, known):
                matched = True
        return matched


def resolve_capture_artifact_path(capture_dir: str, rel_path: str) -> str:
    """Resolve and validate a capture-relative artifact path.

    Delegates syntactic and canonical containment checks to
    ``RecordingLoader.resolve_path()`` and restricts access to
    ``ALLOWED_ARTIFACT_SUBDIRS``.
    """
    if not isinstance(capture_dir, str) or not capture_dir:
        raise ValueError("capture_dir must be a non-empty string")
    if not isinstance(rel_path, str) or not rel_path:
        raise RecordingCorruption(
            "Invalid empty or non-string artifact path",
            relative_path=rel_path,
        )

    loader = RecordingLoader(capture_dir)
    resolved = loader.resolve_path(rel_path)

    norm_parts = [part for part in rel_path.replace("\\", "/").split("/") if part and part != "."]
    if len(norm_parts) < 2 or norm_parts[0] not in _ALLOWED_ARTIFACT_SUBDIRS_SET:
        raise RecordingCorruption(
            "Artifact path is outside allowed subdirectories",
            relative_path=rel_path,
        )

    base_real = Path(os.path.realpath(capture_dir))
    resolved_path = Path(resolved)
    try:
        rel_resolved = resolved_path.relative_to(base_real)
    except ValueError as exc:
        raise RecordingCorruption(
            "Artifact path escapes capture directory",
            relative_path=rel_path,
            resolved=resolved,
        ) from exc

    if len(rel_resolved.parts) < 2 or rel_resolved.parts[0].lower() not in _ALLOWED_ARTIFACT_SUBDIRS_SET:
        raise RecordingCorruption(
            "Resolved artifact path is outside allowed subdirectories",
            relative_path=rel_path,
            resolved=resolved,
        )
    return resolved


def resolve_open_folder_target(output_dir: str, capture_dir: Optional[str]) -> str:
    """Validate the server-tracked folder to open inside ``output_dir``."""
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("output_dir is not configured")
    out_real = Path(os.path.realpath(output_dir))
    raw_target = capture_dir if (isinstance(capture_dir, str) and capture_dir.strip()) else output_dir

    if os.path.islink(raw_target):
        raise ValueError("Refusing to open symlink directory")

    target_real_str = os.path.realpath(raw_target)
    target_real = Path(target_real_str)
    try:
        contained = target_real.is_relative_to(out_real)
    except ValueError:
        contained = False
    if not contained:
        raise ValueError("Target folder escapes configured output_dir")
    if not os.path.isdir(target_real_str):
        raise FileNotFoundError(f"Target folder does not exist: {target_real_str}")
    return target_real_str


def resolve_har_output_path(
    output_dir: str,
    filename: Optional[str] = None,
    *,
    default_stem: str = "capture",
) -> str:
    """Build a sanitized ``.har`` destination path strictly inside ``output_dir``.

    Strips any trailing ``.har`` suffix (case-insensitive) before sanitizing the
    stem via ``sanitize_filename_component()`` so inputs like ``capture.har`` or
    ``CAPTURE.HAR`` never produce doubled ``.har.har`` extensions.
    """
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("output_dir is not configured")
    out_real_str = os.path.realpath(output_dir)
    out_real = Path(out_real_str)

    if filename is None or (isinstance(filename, str) and not filename.strip()):
        raw = default_stem
    elif isinstance(filename, str):
        if "\x00" in filename:
            raise ValueError("HAR filename must not contain null bytes")
        raw = filename.strip()
    else:
        raise ValueError("HAR filename must be a string")

    stem = raw
    while stem.lower().endswith(".har"):
        stem = stem[:-4]

    safe_stem = sanitize_filename_component(stem, fallback=default_stem, max_len=76)
    candidate = os.path.join(out_real_str, f"{safe_stem}.har")
    candidate_real = Path(os.path.realpath(candidate))
    try:
        contained = candidate_real.is_relative_to(out_real)
    except ValueError:
        contained = False
    if not contained:
        raise ValueError("HAR output path escapes output_dir")
    return str(candidate_real)


def open_directory_in_os(path: str) -> None:
    """Open a validated directory in the OS file manager without a shell."""
    if not os.path.isdir(path):
        raise FileNotFoundError(f"Directory does not exist: {path}")
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path], shell=False)
    else:
        subprocess.Popen(["xdg-open", path], shell=False)
