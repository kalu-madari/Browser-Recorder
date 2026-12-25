"""Lazy, bounded, read-only capture inspector for the Browser Recorder Web UI.

Reads transaction bodies, artifacts, and optional JSONL streams strictly through
``RecordingLoader`` and ``resolve_capture_artifact_path()``:
    - Exact 14-stream allowlist for ``/api/streams/<name>``.
    - 1 MiB inline preview cap with ``download=1`` full streaming support.
    - Returns ``("pending", ...)`` (HTTP 202) for unfinalized live transactions
      missing their response or request body file on disk.
    - Opens, reads, and immediately closes every file handle for Windows
      ``os.replace()`` safety.
    - Preserves full unredacted header, cookie, token, and body values.
"""

from __future__ import annotations

import base64
import os
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from replay.loader import RecordingLoader
from resource_classifier import sanitize_filename_component
from web_ui.security import resolve_capture_artifact_path

PREVIEW_MAX_BYTES = 1_048_576
ARTIFACT_MAX_BYTES = 10_485_760
DEFAULT_STREAM_LIMIT = 200
MAX_STREAM_LIMIT = 1000

ALLOWED_STREAMS: Tuple[str, ...] = (
    "websocket",
    "sse",
    "workers",
    "messaging",
    "webrtc",
    "cookies",
    "web_storage",
    "indexeddb",
    "cache_storage",
    "console",
    "dialogs",
    "screenshots",
    "screencast",
    "timing",
)
_ALLOWED_STREAMS_SET = frozenset(ALLOWED_STREAMS)

SAFE_INLINE_ARTIFACT_MIMES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "image/bmp",
    }
)

_TEXT_MIME_SUBSTRINGS = (
    "text/",
    "json",
    "xml",
    "javascript",
    "ecmascript",
    "css",
    "html",
    "svg",
    "x-www-form-urlencoded",
)

# Explicit static extension -> MIME table avoids Windows registry quirks.
_ARTIFACT_EXT_MIMES: Dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".svg": "image/svg+xml",
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".xhtml": "application/xhtml+xml; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".log": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
}


def _is_text_mime(content_type: str) -> bool:
    low = (content_type or "").lower()
    return any(tok in low for tok in _TEXT_MIME_SUBSTRINGS)


def _base_mime(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _header_value_ci(headers: Any, name: str) -> str:
    if not isinstance(headers, dict):
        return ""
    target = name.lower()
    for k, v in headers.items():
        if isinstance(k, str) and k.lower() == target and v is not None:
            return str(v)
    return ""


def _guess_artifact_mime(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return _ARTIFACT_EXT_MIMES.get(ext, "application/octet-stream")


def _infer_request_content_type(txn_meta: dict, sample: bytes) -> str:
    ct = _header_value_ci(txn_meta.get("extra_request_headers"), "content-type")
    if not ct:
        ct = _header_value_ci(txn_meta.get("request_headers"), "content-type")
    if ct:
        return ct
    if b"\x00" not in sample:
        try:
            sample.decode("utf-8")
            return "text/plain; charset=utf-8"
        except UnicodeDecodeError:
            pass
    return "application/octet-stream"


def _strip_inline_post_data(rec: dict) -> dict:
    """Return unredacted transaction metadata without retaining raw post_data bytes."""
    cleaned = dict(rec)
    raw_pd = cleaned.pop("post_data", None)
    if "has_post_data" not in cleaned:
        cleaned["has_post_data"] = bool(raw_pd or cleaned.get("post_data_file"))
    return cleaned


class CaptureInspector:
    """Stateless lazy reader for recorded captures (zero raw bodies cached)."""

    def read_stream(
        self,
        capture_dir: Optional[str],
        name: str,
        *,
        offset: int = 0,
        limit: int = DEFAULT_STREAM_LIMIT,
    ) -> dict:
        if name not in _ALLOWED_STREAMS_SET:
            raise KeyError(f"Unknown stream: {name}")
        safe_offset = max(0, int(offset))
        safe_limit = max(1, min(int(limit), MAX_STREAM_LIMIT))

        if not capture_dir or not os.path.isdir(capture_dir):
            return {
                "stream": name,
                "items": [],
                "offset": safe_offset,
                "limit": safe_limit,
                "has_more": False,
                "total_scanned": 0,
            }

        loader = RecordingLoader(capture_dir)
        filename = f"{name}.jsonl"
        items: List[dict] = []
        has_more = False
        scanned = 0
        stop_after = safe_offset + safe_limit

        for row in loader.iter_optional_jsonl(filename, label=filename):
            if scanned < safe_offset:
                scanned += 1
                continue
            if scanned < stop_after:
                items.append(row)
                scanned += 1
                continue
            has_more = True
            scanned += 1
            break

        return {
            "stream": name,
            "items": items,
            "offset": safe_offset,
            "limit": safe_limit,
            "has_more": has_more,
            "total_scanned": scanned,
        }

    def lookup_manifest_transaction(
        self,
        capture_dir: Optional[str],
        sequence: int,
    ) -> Optional[dict]:
        """Lazily scan ``manifest.jsonl`` for a single transaction sequence."""
        if not capture_dir or not os.path.isdir(capture_dir):
            return None
        if isinstance(sequence, bool):
            return None
        target = int(sequence)
        loader = RecordingLoader(capture_dir)
        for rec in loader.iter_optional_jsonl("manifest.jsonl", label="manifest.jsonl"):
            raw_seq = rec.get("sequence")
            if raw_seq is None or isinstance(raw_seq, bool):
                continue
            try:
                if int(raw_seq) == target:
                    return _strip_inline_post_data(rec)
            except (TypeError, ValueError):
                continue
        return None

    def read_transaction_body(
        self,
        txn_meta: dict,
        capture_dir: Optional[str],
        *,
        side: str = "response",
        is_sealed: bool = False,
        download: bool = False,
        max_preview_bytes: int = PREVIEW_MAX_BYTES,
    ) -> Tuple[str, dict]:
        """Read bounded preview or full download bytes for a transaction body."""
        if side not in ("response", "request"):
            raise ValueError(f"side must be 'response' or 'request', got {side!r}")

        raw_seq = txn_meta.get("sequence")
        seq = int(raw_seq) if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else None
        finalized = bool(txn_meta.get("finalized", False))

        if side == "response":
            resource = txn_meta.get("resource") if isinstance(txn_meta.get("resource"), dict) else None
            body_status = str(txn_meta.get("body_status") or "PENDING")
            if (resource is None or not resource.get("file_path")) and is_sealed and capture_dir and seq is not None:
                from_disk = self.lookup_manifest_transaction(capture_dir, seq)
                if isinstance(from_disk, dict):
                    txn_meta = from_disk
                    res_disk = from_disk.get("resource")
                    resource = res_disk if isinstance(res_disk, dict) else None
                    body_status = str(from_disk.get("body_status") or body_status)
                    finalized = bool(from_disk.get("finalized", True))

            rel_path = resource.get("file_path") if isinstance(resource, dict) else None
            if not rel_path:
                if body_status == "PENDING" and not is_sealed:
                    return "pending", {"status": "pending", "body_status": "PENDING"}
                return "unavailable", {"status": "unavailable", "body_status": body_status}

            if not capture_dir:
                return "unavailable", {"status": "unavailable", "body_status": "UNAVAILABLE"}

            resolved = resolve_capture_artifact_path(capture_dir, str(rel_path))
            if not os.path.isfile(resolved):
                if not is_sealed and (not finalized or body_status == "PENDING"):
                    return "pending", {"status": "pending", "body_status": "PENDING"}
                return "unavailable", {"status": "unavailable", "body_status": "UNAVAILABLE"}

            content_type = str(
                (resource.get("mime_type") if isinstance(resource, dict) else None)
                or txn_meta.get("content_type")
                or _guess_artifact_mime(resolved)
            )
            return self._read_body_file(
                resolved,
                rel_path=str(rel_path),
                side="response",
                content_type=content_type,
                body_status=body_status,
                sha256=(resource.get("sha256") if isinstance(resource, dict) else None),
                download=download,
                max_preview_bytes=max_preview_bytes,
                extra_meta={},
            )

        # side == "request"
        post_data_file = txn_meta.get("post_data_file")
        req_status = txn_meta.get("request_body_status")
        sha256 = txn_meta.get("post_data_sha256")

        if not post_data_file and is_sealed and capture_dir and seq is not None:
            from_disk = self.lookup_manifest_transaction(capture_dir, seq)
            if isinstance(from_disk, dict):
                txn_meta = from_disk
                post_data_file = from_disk.get("post_data_file")
                req_status = from_disk.get("request_body_status") or req_status
                sha256 = from_disk.get("post_data_sha256") or sha256
                finalized = bool(from_disk.get("finalized", True))

        if not post_data_file:
            if not is_sealed and not finalized and req_status in (None, "", "PENDING"):
                return "pending", {
                    "status": "pending",
                    "body_status": "PENDING",
                    "post_data_sha256": sha256,
                }
            return "unavailable", {
                "status": "unavailable",
                "body_status": str(req_status or "SKIPPED_DISABLED"),
                "post_data_sha256": sha256,
            }

        if not capture_dir:
            return "unavailable", {
                "status": "unavailable",
                "body_status": str(req_status or "UNAVAILABLE"),
                "post_data_sha256": sha256,
            }

        resolved = resolve_capture_artifact_path(capture_dir, str(post_data_file))
        if not os.path.isfile(resolved):
            if not is_sealed and not finalized:
                return "pending", {
                    "status": "pending",
                    "body_status": "PENDING",
                    "post_data_sha256": sha256,
                }
            return "unavailable", {
                "status": "unavailable",
                "body_status": str(req_status or "UNAVAILABLE"),
                "post_data_sha256": sha256,
            }

        return self._read_body_file(
            resolved,
            rel_path=str(post_data_file),
            side="request",
            content_type="",
            body_status=str(req_status or "SAVED"),
            sha256=sha256,
            download=download,
            max_preview_bytes=max_preview_bytes,
            extra_meta={
                "post_data_sha256": sha256,
                "post_data_truncated": bool(txn_meta.get("post_data_truncated", False)),
            },
            txn_meta_for_req_ct=txn_meta,
        )

    def _read_body_file(
        self,
        resolved: str,
        *,
        rel_path: str,
        side: str,
        content_type: str,
        body_status: str,
        sha256: Optional[str],
        download: bool,
        max_preview_bytes: int,
        extra_meta: dict,
        txn_meta_for_req_ct: Optional[dict] = None,
    ) -> Tuple[str, dict]:
        safe_filename = sanitize_filename_component(
            os.path.basename(resolved),
            fallback=f"{side}_body",
        )
        with open(resolved, "rb") as fh:
            total_bytes = int(os.fstat(fh.fileno()).st_size)
            if download:
                data = fh.read()
                resolved_ct = (
                    _infer_request_content_type(txn_meta_for_req_ct, data[:4096])
                    if (side == "request" and txn_meta_for_req_ct is not None)
                    else (content_type or "application/octet-stream")
                )
                return "download", {
                    "data": data,
                    "content_type": resolved_ct,
                    "filename": safe_filename,
                    "total_bytes": total_bytes,
                }
            chunk = fh.read(max(1, int(max_preview_bytes)))

        resolved_ct = (
            _infer_request_content_type(txn_meta_for_req_ct, chunk[:4096])
            if (side == "request" and txn_meta_for_req_ct is not None)
            else (content_type or "application/octet-stream")
        )
        truncated = total_bytes > len(chunk)
        mime_base = _base_mime(resolved_ct)

        payload: Dict[str, Any] = {
            "status": "ok",
            "side": side,
            "body_status": body_status,
            "content_type": resolved_ct,
            "file_path": rel_path,
            "size": total_bytes,
            "total_bytes": total_bytes,
            "preview_bytes": len(chunk),
            "truncated": truncated,
            "sha256": sha256,
            **extra_meta,
        }

        if _is_text_mime(resolved_ct):
            payload["encoding"] = "utf-8"
            payload["text"] = chunk.decode("utf-8", errors="replace")
        elif mime_base in SAFE_INLINE_ARTIFACT_MIMES:
            payload["encoding"] = "image"
            payload["artifact_url"] = f"/api/artifact?path={quote(rel_path, safe='/')}"
        else:
            payload["encoding"] = "base64"
            payload["data_b64"] = base64.b64encode(chunk).decode("ascii")

        return "ok", payload

    def read_artifact(
        self,
        capture_dir: Optional[str],
        rel_path: str,
        *,
        max_bytes: int = ARTIFACT_MAX_BYTES,
    ) -> Tuple[str, bytes, str, bool]:
        """Read a validated artifact file, flagging active non-raster MIME types.

        Returns ``(content_type, data, safe_filename, force_attachment)``.
        """
        if not capture_dir:
            raise FileNotFoundError("No active or completed capture directory")
        resolved = resolve_capture_artifact_path(capture_dir, rel_path)
        if not os.path.isfile(resolved):
            raise FileNotFoundError(f"Artifact not found: {rel_path}")
        with open(resolved, "rb") as fh:
            size = int(os.fstat(fh.fileno()).st_size)
            if size > max_bytes:
                raise OverflowError(f"Artifact exceeds {max_bytes} byte limit")
            data = fh.read()
        content_type = _guess_artifact_mime(resolved)
        force_attachment = _base_mime(content_type) not in SAFE_INLINE_ARTIFACT_MIMES
        safe_name = sanitize_filename_component(
            os.path.basename(resolved),
            fallback="artifact",
        )
        return content_type, data, safe_name, force_attachment
