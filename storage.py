import os
import re
import json
import hashlib
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from models import (
    TransactionState,
    DOMSnapshotRecord,
    InteractionRecord,
    SCHEMA_VERSION,
    StorageWriteResult,
    SessionFinalizeResult,
)
import logging
from config import AppConfig, config
from resource_classifier import _sanitize_extension, determine_extension, sanitize_filename_component

logger = logging.getLogger(__name__)

_DEDUP_STREAM_SUBDIRS = frozenset(
    {"screenshots", "screencast", "indexeddb", "cache_storage_bodies"}
)


def _hash_file_chunked(filepath: str, *, chunk_size: int = 65536) -> Tuple[int, str]:
    """Stream file bytes in fixed chunks and return (total_bytes, hex_sha256)."""
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError(f"chunk_size must be a positive int, got {chunk_size!r}")
    hasher = hashlib.sha256()
    total = 0
    with open(filepath, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            hasher.update(chunk)
    return total, hasher.hexdigest()


def _write_bytes_atomic_chunked(
    filepath: str,
    data: bytes,
    *,
    chunk_size: int = 65536,
) -> Tuple[int, str]:
    """Stream bytes in fixed chunks with incremental SHA-256 and atomic os.replace()."""
    if isinstance(chunk_size, bool) or not isinstance(chunk_size, int) or chunk_size <= 0:
        raise ValueError(f"chunk_size must be a positive int, got {chunk_size!r}")
    temp_path = filepath + ".tmp"
    hasher = hashlib.sha256()
    view = memoryview(data)
    total = len(view)
    try:
        with open(temp_path, "wb") as f:
            for offset in range(0, total, chunk_size):
                chunk = view[offset:offset + chunk_size]
                f.write(chunk)
                hasher.update(chunk)
        os.replace(temp_path, filepath)
        return total, hasher.hexdigest()
    except Exception:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass
        raise

class StorageManager:
    def __init__(self, base_dir: str, cfg: Optional[AppConfig] = None):
        self.cfg = cfg if cfg is not None else config
        self.session_id = f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S_%f')}_{uuid.uuid4().hex[:8]}"
        self.capture_dir = os.path.join(base_dir, self.session_id)
        self.resources_dir = os.path.join(self.capture_dir, "resources")
        self.request_bodies_dir = os.path.join(self.capture_dir, "request_bodies")
        self.websocket_dir = os.path.join(self.capture_dir, "websocket")
        
        os.makedirs(self.capture_dir, exist_ok=False)
        os.makedirs(self.resources_dir, exist_ok=False)
        os.makedirs(self.request_bodies_dir, exist_ok=False)
        os.makedirs(self.websocket_dir, exist_ok=False)
        
        self.dom_dir = os.path.join(self.capture_dir, "dom")
        os.makedirs(self.dom_dir, exist_ok=False)

        # Create downloads/ directory eagerly; keep downloads.jsonl lazy until first download.
        self.downloads_dir = os.path.join(self.capture_dir, "downloads")
        os.makedirs(self.downloads_dir, exist_ok=False)

        
        self.network_log_path = os.path.join(self.capture_dir, "network_log.txt")
        self.manifest_path = os.path.join(self.capture_dir, "manifest.jsonl")
        self.session_path = os.path.join(self.capture_dir, "session.json")
        self.websocket_log_path = os.path.join(self.capture_dir, "websocket_log.txt")
        self.websocket_jsonl_path = os.path.join(self.capture_dir, "websocket.jsonl")
        self.dom_manifest_path = os.path.join(self.capture_dir, "dom.jsonl")
        
        self.navigation_manifest_path = os.path.join(self.capture_dir, "navigation.jsonl")
        self.navigation_log_path = os.path.join(self.capture_dir, "navigation_log.txt")
        
        self.interaction_manifest_path = os.path.join(self.capture_dir, "interaction.jsonl")
        self.interaction_log_path = os.path.join(self.capture_dir, "interaction_log.txt")
        self.mutation_manifest_path = os.path.join(self.capture_dir, "mutations.jsonl")
        self.download_manifest_path = os.path.join(self.capture_dir, "downloads.jsonl")
        
        self.lock = threading.RLock()
        self._open_handles: Dict[str, Any] = {}
        self.runtime_metrics: Dict[str, Any] = {}
        self._dedup_resources: Dict[str, str] = {}
        self._dedup_request_bodies: Dict[str, str] = {}
        self._dedup_websocket: Dict[str, str] = {}
        self._dedup_stream_artifacts: Dict[str, Dict[str, str]] = {}
        self.dedup_hits: int = 0
        self.dedup_bytes_saved: int = 0
        self.pages_metadata: Dict[str, Dict[str, Any]] = {}
        self.environment: Optional[Dict[str, Any]] = None
        self.capabilities: Dict[str, str] = {
            "downloads": "supported",
            "shadow_dom": "open_and_new_closed",
            "console": "not_implemented",
            "dialogs": "not_implemented",
            "web_storage": "not_implemented",
            "indexeddb": "not_implemented",
            "cache_storage": "not_implemented",
            "cookies_live": "not_implemented",
            "sse": "not_implemented",
            "workers": "not_implemented",
            "messaging": "not_implemented",
            "webrtc": "not_implemented",
            "screenshots": "not_implemented",
            "timing": "not_implemented",
            "env_metadata": "not_implemented",
            "tls_security": "not_implemented",
        }
        
        # Completed transactions are written immediately to disk as they arrive.
        # Sequence numbers are embedded in every record for post-hoc ordering.
        # (old strict-sequential buffer removed — it caused permanent write blockage
        #  when any single request never finalized, e.g. aborted or long-polling.)
        
        self.dom_sequence = {} # (page_id, frame_id) -> int

        
        self.stats = {
            "requests": 0, "responses": 0, "failed": 0,
            "html": 0, "js": 0, "css": 0, "json": 0, "images": 0, "fonts": 0, "media": 0, "other": 0,
            "bytes_saved": 0
        }
        self.final_cookies = []
        
        self.storage_errors: List[str] = []
        self.has_required_write_failure: bool = False
        self.required_failure_count: int = 0
        self.last_write_result: Optional[StorageWriteResult] = None
        self._finalized: bool = False
        self._finalize_result: Optional[SessionFinalizeResult] = None
        
        self.session_start = datetime.now()
        self.init_files()
        
    def _record_write_result(self, result: StorageWriteResult) -> StorageWriteResult:
        """Record write outcome under self.lock; required failures are sticky."""
        self.last_write_result = result
        if not result.ok:
            msg = result.error or f"Storage write failed: {result.path}"
            self.storage_errors.append(msg)
            if result.required:
                self.has_required_write_failure = True
                self.required_failure_count += 1
        return result

    def init_files(self):
        with open(self.network_log_path, "x", encoding="utf-8") as f:
            f.write(f"SESSION START: {self.session_id}\n")
        
        # Initialize an empty manifest jsonl file
        with open(self.manifest_path, "x", encoding="utf-8") as f:
            pass
            
        with open(self.dom_manifest_path, "x", encoding="utf-8") as f:
            pass
            
        with open(self.navigation_manifest_path, "x", encoding="utf-8") as f:
            pass
            
        with open(self.navigation_log_path, "x", encoding="utf-8") as f:
            f.write(f"NAVIGATION HISTORY: {self.session_id}\n")
            
        with open(self.interaction_manifest_path, "x", encoding="utf-8") as f:
            pass
            
        with open(self.interaction_log_path, "x", encoding="utf-8") as f:
            f.write(f"INTERACTION LOG: {self.session_id}\n")
            
        self.write_session_info()
        
    def _get_append_handle(self, path: str):
        """Return a lazily opened, 64 KiB buffered UTF-8 append handle."""
        handle = self._open_handles.get(path)
        if handle is None or handle.closed:
            handle = open(path, "a", encoding="utf-8", buffering=65536)
            self._open_handles[path] = handle
        return handle

    def _discard_handle(self, path: str) -> None:
        """Close and evict a poisoned cached handle so future writes can retry."""
        handle = self._open_handles.pop(path, None)
        if handle is not None:
            try:
                handle.close()
            except OSError:
                pass

    def flush_handles(self) -> StorageWriteResult:
        """Flush all lazily opened append handles under self.lock."""
        with self.lock:
            first_required_err: Optional[str] = None
            first_required_path: str = ""
            first_err: Optional[str] = None
            first_path: str = ""
            for path, handle in list(self._open_handles.items()):
                if handle is None or handle.closed:
                    self._open_handles.pop(path, None)
                    continue
                try:
                    handle.flush()
                except Exception as e:
                    rel_path = os.path.basename(path)
                    required = rel_path.endswith(".jsonl")
                    msg = f"Handle flush error ({rel_path}): {e}"
                    logger.error(msg)
                    self._discard_handle(path)
                    self._record_write_result(
                        StorageWriteResult(
                            ok=False,
                            path=rel_path,
                            error=msg,
                            required=required,
                        )
                    )
                    if first_err is None:
                        first_err = msg
                        first_path = rel_path
                    if required and first_required_err is None:
                        first_required_err = msg
                        first_required_path = rel_path
            if first_required_err is not None:
                return StorageWriteResult(
                    ok=False,
                    path=first_required_path,
                    error=first_required_err,
                    required=True,
                )
            if first_err is not None:
                return StorageWriteResult(
                    ok=False,
                    path=first_path,
                    error=first_err,
                    required=False,
                )
            return StorageWriteResult(ok=True, path="", required=False)

    def close_handles(self) -> StorageWriteResult:
        """Flush and close all lazily opened append handles under self.lock."""
        with self.lock:
            flush_res = StorageWriteResult(ok=True, path="", required=False)
            first_close_err: Optional[str] = None
            first_close_path: str = ""
            first_close_required: bool = False
            try:
                flush_res = self.flush_handles()
            finally:
                for path, handle in list(self._open_handles.items()):
                    if handle is None or handle.closed:
                        continue
                    try:
                        handle.close()
                    except Exception as e:
                        rel_path = os.path.basename(path)
                        required = rel_path.endswith(".jsonl")
                        msg = f"Handle close error ({rel_path}): {e}"
                        logger.error(msg)
                        self._record_write_result(
                            StorageWriteResult(
                                ok=False,
                                path=rel_path,
                                error=msg,
                                required=required,
                            )
                        )
                        if required and not first_close_required:
                            first_close_err = msg
                            first_close_path = rel_path
                            first_close_required = True
                        elif first_close_err is None:
                            first_close_err = msg
                            first_close_path = rel_path
                self._open_handles.clear()
            if not flush_res.ok and flush_res.required:
                return flush_res
            if first_close_err is not None:
                return StorageWriteResult(
                    ok=False,
                    path=first_close_path,
                    error=first_close_err,
                    required=first_close_required,
                )
            return flush_res

    def record_write_failure(
        self,
        message: str,
        *,
        path: str = "persistence_worker",
        required: bool = True,
    ) -> StorageWriteResult:
        """Record an external/worker write failure under self.lock."""
        with self.lock:
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path=path,
                    error=message,
                    required=required,
                )
            )

    def update_runtime_metrics(self, metrics: Dict[str, Any]) -> None:
        """Merge runtime/worker metrics included in session.json and summary."""
        with self.lock:
            self.runtime_metrics.update(metrics)

    def set_capabilities(self, updates: Dict[str, str]) -> None:
        """Merge runtime capability flags included in session.json."""
        if not updates:
            return
        with self.lock:
            self.capabilities.update(updates)

    def predict_download_path(self, dl_id: str, suggested_filename: str, url: str) -> str:
        """Return synthetic relative download path without using suggested_filename stem."""
        safe_id = sanitize_filename_component(dl_id, fallback="dl")
        safe_ext = _sanitize_extension(os.path.splitext(suggested_filename or "")[1])
        if not safe_ext:
            safe_ext = _sanitize_extension(determine_extension(url or "", "", ""))
        if not safe_ext:
            safe_ext = ".bin"
        return f"downloads/{safe_id}{safe_ext}"

    def finalize_download_file(self, record, temp_path: str, rel_path: str) -> StorageWriteResult:
        """Validate, chunk-hash, atomically move temp download file, and append downloads.jsonl."""
        final_abs = os.path.join(self.capture_dir, *rel_path.split("/"))
        try:
            file_size = os.path.getsize(temp_path)
            if file_size > self.cfg.max_resource_size:
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                record.success = False
                record.path = None
                record.size = file_size
                record.sha256 = None
                record.status = "SKIPPED_TOO_LARGE"
                record.truncated = True
                record.error = (
                    f"exceeded max_resource_size ({file_size} > {self.cfg.max_resource_size})"
                )
                return self.save_download_record(record)

            size, sha256 = _hash_file_chunked(temp_path)
            os.replace(temp_path, final_abs)
            record.path = rel_path
            record.size = size
            record.sha256 = sha256
            record.success = True
            record.status = "COMPLETED"
            record.error = None
            return self.save_download_record(record)
        except Exception as exc:
            try:
                if temp_path and os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
            record.success = False
            record.path = None
            record.size = 0
            record.sha256 = None
            record.status = "FAILED"
            record.error = f"Failed to finalize download {rel_path}: {exc}"
            fail_res = self.record_write_failure(record.error, path=rel_path, required=True)
            try:
                self.save_download_record(record)
            except Exception as manifest_exc:
                logger.error(f"Failed to record failed download metadata: {manifest_exc}")
            return fail_res

    def predict_request_body_path(self, req_id: str) -> str:
        """Return deterministic relative path for a request body without touching disk."""
        safe_req_id = sanitize_filename_component(req_id, fallback="req")
        return f"request_bodies/{safe_req_id}_request.bin"

    def _resolve_dedup_hit(
        self,
        dedup_map: Dict[str, str],
        digest: str,
        logical_size: int,
        *,
        expected_prefix: Optional[str] = None,
    ) -> Optional[str]:
        """Validate a cached dedup target under self.lock; evict if missing/unsafe."""
        cached_rel = dedup_map.get(digest)
        if not cached_rel or not isinstance(cached_rel, str):
            dedup_map.pop(digest, None)
            return None
        if expected_prefix and not cached_rel.startswith(expected_prefix):
            dedup_map.pop(digest, None)
            return None
        if (
            "\x00" in cached_rel
            or "\\" in cached_rel
            or cached_rel.startswith("/")
            or ".." in cached_rel.split("/")
        ):
            dedup_map.pop(digest, None)
            return None
        cached_abs = os.path.normpath(os.path.join(self.capture_dir, *cached_rel.split("/")))
        try:
            if os.path.islink(cached_abs):
                dedup_map.pop(digest, None)
                return None
            capture_real = os.path.realpath(self.capture_dir)
            cached_real = os.path.realpath(cached_abs)
            if os.path.commonpath([capture_real, cached_real]) != capture_real or cached_real == capture_real:
                dedup_map.pop(digest, None)
                return None
            if not os.path.isfile(cached_abs):
                dedup_map.pop(digest, None)
                return None
        except (OSError, ValueError):
            dedup_map.pop(digest, None)
            return None
        self.dedup_hits += 1
        self.dedup_bytes_saved += logical_size
        return cached_rel

    def save_resource(self, seq: int, body: bytes, ext: str) -> StorageWriteResult:
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            logger.error(f"Invalid resource sequence {seq!r}")
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="resources/",
                        error=f"Invalid resource sequence {seq!r}: must be a positive integer",
                        required=True,
                    )
                )
        if len(body) > self.cfg.max_resource_size:
            logger.warning(f"Resource {seq} exceeded maximum size: {len(body)} bytes")
            return StorageWriteResult(
                ok=False,
                error="exceeded max_resource_size",
                required=False,
            )

        safe_ext = _sanitize_extension(ext) or ".bin"
        filename = f"{seq:06d}{safe_ext}"
        rel_path = f"resources/{filename}"
        filepath = os.path.join(self.resources_dir, filename)

        if self.cfg.enable_dedup:
            digest = hashlib.sha256(body).hexdigest()
            with self.lock:
                hit_rel = self._resolve_dedup_hit(
                    self._dedup_resources,
                    digest,
                    len(body),
                    expected_prefix="resources/",
                )
                if hit_rel is not None:
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=hit_rel,
                            required=True,
                            bytes_written=len(body),
                            sha256=digest,
                        )
                    )
                try:
                    size, sha256 = _write_bytes_atomic_chunked(filepath, body)
                    self._dedup_resources[digest] = rel_path
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=rel_path,
                            required=True,
                            bytes_written=size,
                            sha256=sha256,
                        )
                    )
                except Exception as e:
                    logger.error(f"Failed to save resource {filename}: {e}")
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=False,
                            path=rel_path,
                            error=f"Failed to save resource {filename}: {e}",
                            required=True,
                        )
                    )

        try:
            size, sha256 = _write_bytes_atomic_chunked(filepath, body)
            res = StorageWriteResult(
                ok=True,
                path=rel_path,
                required=True,
                bytes_written=size,
                sha256=sha256,
            )
            with self.lock:
                return self._record_write_result(res)
        except Exception as e:
            logger.error(f"Failed to save resource {filename}: {e}")
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=rel_path,
                        error=f"Failed to save resource {filename}: {e}",
                        required=True,
                    )
                )

    def save_request_body(self, req_id: str, body: bytes) -> StorageWriteResult:
        if len(body) > self.cfg.max_request_body_size:
            logger.warning(f"Request body for {req_id} exceeded maximum size: {len(body)} bytes")
            return StorageWriteResult(
                ok=False,
                error="exceeded max_request_body_size",
                required=False,
            )
        rel_path = self.predict_request_body_path(req_id)
        filename = os.path.basename(rel_path)
        filepath = os.path.join(self.request_bodies_dir, filename)
        if self.cfg.enable_dedup:
            digest = hashlib.sha256(body).hexdigest()
            with self.lock:
                hit_rel = self._resolve_dedup_hit(
                    self._dedup_request_bodies,
                    digest,
                    len(body),
                    expected_prefix="request_bodies/",
                )
                if hit_rel is not None:
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=hit_rel,
                            required=True,
                            bytes_written=len(body),
                            sha256=digest,
                        )
                    )
                try:
                    size, sha256 = _write_bytes_atomic_chunked(filepath, body)
                    self._dedup_request_bodies[digest] = rel_path
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=rel_path,
                            required=True,
                            bytes_written=size,
                            sha256=sha256,
                        )
                    )
                except Exception as e:
                    logger.error(f"Failed to save request body {filename}: {e}")
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=False,
                            path=rel_path,
                            error=f"Failed to save request body {filename}: {e}",
                            required=True,
                        )
                    )
        try:
            size, sha256 = _write_bytes_atomic_chunked(filepath, body)
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=True,
                        path=rel_path,
                        required=True,
                        bytes_written=size,
                        sha256=sha256,
                    )
                )
        except Exception as e:
            logger.error(f"Failed to save request body {filename}: {e}")
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=rel_path,
                        error=f"Failed to save request body {filename}: {e}",
                        required=True,
                    )
                )

    def _dom_sequence_key(self, page_id, frame_id):
        safe_page_id = sanitize_filename_component(page_id, fallback="page")
        safe_frame_id = (
            sanitize_filename_component(frame_id, fallback="frame") if frame_id else ""
        )
        return (safe_page_id, safe_frame_id)

    def get_next_dom_snapshot_id(self, page_id, frame_id):
        with self.lock:
            key = self._dom_sequence_key(page_id, frame_id)
            if key not in self.dom_sequence:
                self.dom_sequence[key] = 1
            seq = self.dom_sequence[key]
            self.dom_sequence[key] += 1
            return f"{seq:06d}"

    def save_dom_snapshot(self, record: 'DOMSnapshotRecord', html_bytes: bytes) -> StorageWriteResult:
        with self.lock:
            if record.snapshot_id is None or record.snapshot_id == "":
                record.snapshot_id = self.get_next_dom_snapshot_id(record.page_id, record.frame_id)
            if (
                not isinstance(record.snapshot_id, str)
                or re.fullmatch(r"[0-9]+", record.snapshot_id) is None
                or int(record.snapshot_id) < 1
            ):
                logger.error(f"Invalid DOM snapshot_id {record.snapshot_id!r}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="dom.jsonl",
                        error=f"Invalid DOM snapshot_id {record.snapshot_id!r}: must be a positive ASCII digit string",
                        required=True,
                    )
                )
            seq = int(record.snapshot_id)

            if len(html_bytes) > self.cfg.max_dom_snapshot_size:
                logger.warning(f"DOM snapshot exceeded max size: {len(html_bytes)} bytes")
                record.truncated = True
                html_bytes = b""
            
            if not record.truncated:
                safe_page_id = sanitize_filename_component(record.page_id, fallback="page")
                page_dir = os.path.join(self.dom_dir, safe_page_id)
                if record.frame_id:
                    safe_frame_id = sanitize_filename_component(record.frame_id, fallback="frame")
                    page_dir = os.path.join(page_dir, safe_frame_id)
                    
                filename = f"{seq:06d}.html"
                filepath = os.path.join(page_dir, filename)
                
                try:
                    os.makedirs(page_dir, exist_ok=True)
                    html_size, html_sha256 = _write_bytes_atomic_chunked(filepath, html_bytes)
                    record.html_path = os.path.relpath(filepath, self.capture_dir).replace('\\', '/')
                    record.html_sha256 = html_sha256
                    record.html_size = html_size
                except Exception as e:
                    logger.error(f"Failed to save DOM snapshot {filename}: {e}")
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=False,
                            path=os.path.relpath(filepath, self.capture_dir).replace('\\', '/'),
                            error=f"Failed to save DOM snapshot {filename}: {e}",
                            required=True,
                        )
                    )
            else:
                record.html_path = ""
                record.html_sha256 = ""
                record.html_size = 0
            
            try:
                f = self._get_append_handle(self.dom_manifest_path)
                f.write(json.dumps(record.to_dict()) + "\n")
            except Exception as e:
                self._discard_handle(self.dom_manifest_path)
                logger.error(f"DOM Manifest write error: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="dom.jsonl",
                        error=f"DOM Manifest write error: {e}",
                        required=True,
                    )
                )
                
            return self._record_write_result(
                StorageWriteResult(
                    ok=True,
                    path=record.html_path or "dom.jsonl",
                    required=True,
                    bytes_written=record.html_size,
                    sha256=record.html_sha256 or None,
                )
            )

    def save_navigation_record(self, record) -> StorageWriteResult:
        with self.lock:
            try:
                f = self._get_append_handle(self.navigation_manifest_path)
                f.write(json.dumps(record.to_dict()) + "\n")
                manifest_res = self._record_write_result(
                    StorageWriteResult(ok=True, path="navigation.jsonl", required=True)
                )
            except Exception as e:
                self._discard_handle(self.navigation_manifest_path)
                logger.error(f"Navigation Manifest write error: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="navigation.jsonl",
                        error=f"Navigation Manifest write error: {e}",
                        required=True,
                    )
                )

            try:
                f = self._get_append_handle(self.navigation_log_path)
                f.write(f"\n{'='*60}\n")
                f.write(f"NAVIGATION {record.navigation_id}\n")
                f.write(f"{'='*60}\n\n")
                f.write(f"PAGE: {record.page_id}\n")
                f.write(f"FRAME: {record.frame_id}\n")
                f.write(f"TIME: {record.timestamp}\n\n")
                f.write(f"FROM:\n{record.from_url if record.from_url else '-'}\n\n")
                f.write(f"TO:\n{record.to_url}\n\n")
                f.write(f"TYPE:\n{record.type}\n\n")
                f.write(f"REASON:\n{record.reason}\n\n")
                f.write(f"STATUS:\n{record.status if record.status is not None else '-'}\n\n")
                f.write(f"SUCCESS:\n{str(record.success).lower()}\n\n")
                if record.error:
                    f.write(f"ERROR:\n{record.error}\n\n")
                if record.document_request_sequence is not None:
                    f.write(f"DOCUMENT REQUEST:\n{record.document_request_sequence:06d}\n\n")
                if record.dom_snapshot_id:
                    f.write(f"DOM SNAPSHOT:\n{record.dom_snapshot_id}\n\n")
                f.write(f"{'-'*60}\n")
            except Exception as e:
                self._discard_handle(self.navigation_log_path)
                logger.error(f"Navigation log write error: {e}")
                self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="navigation_log.txt",
                        error=f"Navigation log write error: {e}",
                        required=False,
                    )
                )
        return manifest_res

    def save_mutation_record(self, record) -> StorageWriteResult:
        with self.lock:
            try:
                f = self._get_append_handle(self.mutation_manifest_path)
                f.write(json.dumps(record.to_dict()) + "\n")
                return self._record_write_result(
                    StorageWriteResult(ok=True, path="mutations.jsonl", required=True)
                )
            except Exception as e:
                self._discard_handle(self.mutation_manifest_path)
                logger.error(f"Failed to save mutation: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="mutations.jsonl",
                        error=f"Failed to save mutation: {e}",
                        required=True,
                    )
                )

    def save_download_record(self, record) -> StorageWriteResult:
        with self.lock:
            try:
                f = self._get_append_handle(self.download_manifest_path)
                f.write(json.dumps(record.to_dict()) + "\n")
                return self._record_write_result(
                    StorageWriteResult(ok=True, path="downloads.jsonl", required=True)
                )
            except Exception as e:
                self._discard_handle(self.download_manifest_path)
                logger.error(f"Failed to save download: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="downloads.jsonl",
                        error=f"Failed to save download: {e}",
                        required=True,
                    )
                )

    def append_stream_jsonl(
        self,
        stream_name: str,
        filename: str,
        record_dict: dict,
        *,
        required: bool = True,
    ) -> StorageWriteResult:
        """Lazily create and append one JSONL record for a v2.0 capture stream.

        Rejects path separators, traversal segments, empty names, and non-``.jsonl``
        filenames to preserve Windows and capture-root safety.
        """
        if (
            not isinstance(filename, str)
            or not filename
            or "\x00" in filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or not filename.endswith(".jsonl")
        ):
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=str(filename),
                        error=f"Invalid stream JSONL filename for {stream_name}: {filename!r}",
                        required=required,
                    )
                )
        stem = filename[:-6]
        safe_stem = sanitize_filename_component(stem)
        if not safe_stem or safe_stem != stem:
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=filename,
                        error=f"Unsafe stream JSONL filename for {stream_name}: {filename!r}",
                        required=required,
                    )
                )
        safe_name = f"{safe_stem}.jsonl"
        target_path = os.path.join(self.capture_dir, safe_name)
        with self.lock:
            try:
                encoded = json.dumps(record_dict, ensure_ascii=False) + "\n"
                encoded_bytes = encoded.encode("utf-8")
                f = self._get_append_handle(target_path)
                f.write(encoded)
                return self._record_write_result(
                    StorageWriteResult(
                        ok=True,
                        path=safe_name,
                        required=required,
                        bytes_written=len(encoded_bytes),
                        sha256=hashlib.sha256(encoded_bytes).hexdigest(),
                    )
                )
            except Exception as e:
                self._discard_handle(target_path)
                logger.error(f"Stream JSONL write error ({stream_name}/{safe_name}): {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=safe_name,
                        error=f"Stream JSONL write error ({stream_name}/{safe_name}): {e}",
                        required=required,
                    )
                )

    def save_stream_artifact(
        self,
        subdir: str,
        artifact_name: str,
        raw_bytes: bytes,
        *,
        required: bool = True,
    ) -> StorageWriteResult:
        """Lazily create ``<subdir>`` and write a v2.0 binary artifact atomically."""
        if (
            not isinstance(subdir, str)
            or not subdir
            or "\x00" in subdir
            or "/" in subdir
            or "\\" in subdir
            or ".." in subdir
        ):
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=str(subdir),
                        error=f"Invalid stream artifact subdir: {subdir!r}",
                        required=required,
                    )
                )
        if (
            not isinstance(artifact_name, str)
            or not artifact_name
            or "\x00" in artifact_name
            or "/" in artifact_name
            or "\\" in artifact_name
            or ".." in artifact_name
        ):
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=str(artifact_name),
                        error=f"Invalid stream artifact filename: {artifact_name!r}",
                        required=required,
                    )
                )
        safe_subdir = sanitize_filename_component(subdir)
        safe_name = sanitize_filename_component(artifact_name)
        if not safe_subdir or not safe_name:
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=f"{subdir}/{artifact_name}",
                        error=f"Unsafe stream artifact path: {subdir!r}/{artifact_name!r}",
                        required=required,
                    )
                )
        rel_path = f"{safe_subdir}/{safe_name}"
        dir_path = os.path.join(self.capture_dir, safe_subdir)
        filepath = os.path.join(dir_path, safe_name)
        dedup_enabled = bool(self.cfg.enable_dedup) and (safe_subdir in _DEDUP_STREAM_SUBDIRS)
        if dedup_enabled:
            digest = hashlib.sha256(raw_bytes).hexdigest()
            with self.lock:
                dedup_map = self._dedup_stream_artifacts.setdefault(safe_subdir, {})
                hit_rel = self._resolve_dedup_hit(
                    dedup_map,
                    digest,
                    len(raw_bytes),
                    expected_prefix=f"{safe_subdir}/",
                )
                if hit_rel is not None:
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=hit_rel,
                            required=required,
                            bytes_written=len(raw_bytes),
                            sha256=digest,
                        )
                    )
                try:
                    os.makedirs(dir_path, exist_ok=True)
                    total_bytes, written_digest = _write_bytes_atomic_chunked(filepath, raw_bytes)
                    dedup_map[digest] = rel_path
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=rel_path,
                            required=required,
                            bytes_written=total_bytes,
                            sha256=written_digest,
                        )
                    )
                except Exception as e:
                    logger.error(f"Stream artifact write error ({rel_path}): {e}")
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=False,
                            path=rel_path,
                            error=f"Stream artifact write error ({rel_path}): {e}",
                            required=required,
                        )
                    )
        with self.lock:
            try:
                os.makedirs(dir_path, exist_ok=True)
                total_bytes, digest = _write_bytes_atomic_chunked(filepath, raw_bytes)
                return self._record_write_result(
                    StorageWriteResult(
                        ok=True,
                        path=rel_path,
                        required=required,
                        bytes_written=total_bytes,
                        sha256=digest,
                    )
                )
            except Exception as e:
                logger.error(f"Stream artifact write error ({rel_path}): {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=rel_path,
                        error=f"Stream artifact write error ({rel_path}): {e}",
                        required=required,
                    )
                )

    def save_interaction_record(self, record) -> StorageWriteResult:
        with self.lock:
            try:
                f = self._get_append_handle(self.interaction_manifest_path)
                f.write(json.dumps(record.to_dict()) + "\n")
                manifest_res = self._record_write_result(
                    StorageWriteResult(ok=True, path="interaction.jsonl", required=True)
                )
            except Exception as e:
                self._discard_handle(self.interaction_manifest_path)
                logger.error(f"Interaction Manifest write error: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="interaction.jsonl",
                        error=f"Interaction Manifest write error: {e}",
                        required=True,
                    )
                )

            try:
                f = self._get_append_handle(self.interaction_log_path)
                f.write(f"\n{'='*60}\n")
                f.write(f"INTERACTION {record.interaction_id}\n")
                f.write(f"{'='*60}\n\n")
                f.write(f"PAGE: {record.page_id}\n")
                f.write(f"FRAME: {record.frame_id}\n")
                f.write(f"TIME: {record.timestamp}\n")
                f.write(f"TYPE: {record.event_type}\n")
                f.write(f"TARGET TAG: {record.target_tag}\n")
                f.write(f"TARGET SELECTOR: {record.target_selector}\n")
                if record.target_text:
                    f.write(f"TARGET TEXT: {record.target_text}\n")
                if record.value_recorded and record.target_value is not None:
                    f.write(f"TARGET VALUE: {record.target_value}\n")
                if record.coordinates:
                    f.write(f"COORDINATES: x={record.coordinates['x']}, y={record.coordinates['y']}\n")
                if record.key:
                    f.write(f"KEY: {record.key}\n")
                f.write(f"DOM SNAPSHOT: {record.dom_snapshot_id or 'none'}\n")
                f.write(f"NAVIGATION: {record.navigation_id or 'none'}\n")
                f.write(f"IS TRUSTED: {str(record.is_trusted).lower()}\n")
                f.write(f"{'-'*60}\n")
            except Exception as e:
                self._discard_handle(self.interaction_log_path)
                logger.error(f"Interaction log write error: {e}")
                self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="interaction_log.txt",
                        error=f"Interaction log write error: {e}",
                        required=False,
                    )
                )
        return manifest_res

    def _update_stats(self, txn: TransactionState):
        self.stats["requests"] += 1
        if txn.error:
            self.stats["failed"] += 1
        elif txn.response_time:
            self.stats["responses"] += 1
            if txn.resource:
                self.stats["bytes_saved"] += txn.resource.size
                ext = txn.resource.extension
                if ext in ['.html', '.htm']: self.stats["html"] += 1
                elif ext == '.js': self.stats["js"] += 1
                elif ext == '.css': self.stats["css"] += 1
                elif ext in ['.json', '.webmanifest']: self.stats["json"] += 1
                elif ext in ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ico']: self.stats["images"] += 1
                elif ext in ['.woff', '.woff2', '.ttf', '.otf', '.eot', '.ttc']: self.stats["fonts"] += 1
                elif ext in ['.mp4', '.mp3', '.webm', '.ogg']: self.stats["media"] += 1
                else: self.stats["other"] += 1
            
    def finalize_transaction(self, txn: TransactionState) -> StorageWriteResult:
        with self.lock:
            self._update_stats(txn)
            # Write immediately — no sequential buffering
            self._write_to_log(txn)
            return self._write_to_manifest(txn)

    def _write_to_manifest(self, txn: TransactionState) -> StorageWriteResult:
        try:
            f = self._get_append_handle(self.manifest_path)
            json_str = json.dumps(txn.to_dict())
            f.write(json_str + "\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="manifest.jsonl", required=True)
            )
        except Exception as e:
            self._discard_handle(self.manifest_path)
            logger.error(f"Manifest write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="manifest.jsonl",
                    error=f"Manifest write error: {e}",
                    required=True,
                )
            )

    def _write_to_log(self, txn: TransactionState) -> StorageWriteResult:
        try:
            f = self._get_append_handle(self.network_log_path)
            f.write(f"\n{'='*60}\n")
            f.write(f"[{txn.sequence:06d}]\n")
            f.write(f"REQUEST TIME: {txn.request_time}\n")
            if txn.completion_time:
                f.write(f"COMPLETION TIME: {txn.completion_time}\n")
            f.write(f"TYPE: {txn.resource_type}\n")
            f.write(f"METHOD: {txn.method}\n")
            f.write(f"URL: {txn.url}\n")
            
            # Initiator
            if txn.initiator:
                f.write(f"{'-'*60}\nINITIATOR\n")
                f.write(json.dumps(txn.initiator, indent=2) + "\n")
            
            # Request headers
            f.write(f"{'-'*60}\nREQUEST HEADERS\n")
            for k, v in txn.request_headers.items():
                f.write(f"{k}: {v}\n")
                
            # Request cookies
            if txn.request_cookies:
                f.write(f"{'-'*60}\nREQUEST COOKIES\n")
                for c in txn.request_cookies:
                    f.write(f"{c}\n")
                    
            # Request body
            if txn.post_data:
                f.write(f"{'-'*60}\nREQUEST BODY\n{txn.post_data}\n")
            elif txn.post_data_file:
                f.write(f"{'-'*60}\nREQUEST BODY SAVED: {txn.post_data_file}\n")
                
            # Response
            if txn.error:
                f.write(f"{'-'*60}\nFAILED\n")
                f.write(f"ERROR: {txn.error}\n")
            else:
                f.write(f"{'-'*60}\nRESPONSE\n")
                f.write(f"STATUS: {txn.status} {txn.status_text or ''}\n")
                f.write(f"RESPONSE TIME: {txn.response_time}\n")
                
                f.write(f"{'-'*60}\nRESPONSE HEADERS\n")
                for k, v in txn.response_headers.items():
                    f.write(f"{k}: {v}\n")
                    
                if txn.resource:
                    f.write(f"{'-'*60}\nBODY\n")
                    f.write(f"Saved to: {txn.resource.file_path}\n")
                    f.write(f"Size: {txn.resource.size} bytes\n")
                    f.write(f"SHA256: {txn.resource.sha256}\n")
                else:
                    f.write(f"{'-'*60}\nBODY\n")
                    f.write("NOT SAVED - body unavailable or exceeded maximum configured size\n")
                    
            f.write(f"{'='*60}\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="network_log.txt", required=False)
            )
        except Exception as e:
            self._discard_handle(self.network_log_path)
            logger.error(f"Log write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="network_log.txt",
                    error=f"Log write error: {e}",
                    required=False,
                )
            )
            
    def record_page_metadata(
        self,
        page_id: str,
        *,
        opener_page_id: Optional[str] = None,
        initial_url: Optional[str] = None,
        created_time: Optional[str] = None,
    ) -> None:
        if not page_id:
            return
        with self.lock:
            entry = self.pages_metadata.setdefault(page_id, {})
            if opener_page_id is not None or "opener_page_id" not in entry:
                entry["opener_page_id"] = opener_page_id
            if initial_url is not None and not entry.get("initial_url"):
                entry["initial_url"] = initial_url
            if created_time is not None and not entry.get("created_time"):
                entry["created_time"] = created_time

    def set_environment(self, env: Dict[str, Any]) -> None:
        if not isinstance(env, dict):
            return
        with self.lock:
            self.environment = dict(env)

    def mark_page_closed(self, page_id: str, *, closed_time: Optional[str] = None) -> None:
        if not page_id:
            return
        with self.lock:
            entry = self.pages_metadata.get(page_id)
            if entry is not None:
                entry["closed_time"] = closed_time or datetime.now().isoformat()

    def write_session_info(self, session_status_override: Optional[str] = None) -> StorageWriteResult:
        with self.lock:
            temp_path = self.session_path + ".tmp"
            status = (
                "FAILED_STORAGE"
                if self.has_required_write_failure
                else (session_status_override or "OK")
            )
            try:
                metrics = dict(self.runtime_metrics)
                metrics["dedup_hits"] = int(self.dedup_hits)
                metrics["dedup_bytes_saved"] = int(self.dedup_bytes_saved)
                data = {
                    "schema_version": SCHEMA_VERSION,
                    "session_id": self.session_id,
                    "start_time": self.session_start.isoformat(),
                    "end_time": datetime.now().isoformat(),
                    "browser": "Chromium",
                    "playwright": True,
                    "session_status": status,
                    "storage_errors": list(self.storage_errors),
                    "has_required_write_failure": self.has_required_write_failure,
                    "stats": self.stats,
                    "capabilities": dict(self.capabilities),
                    "runtime_metrics": metrics,
                    "pages": {k: dict(v) for k, v in self.pages_metadata.items()},
                    "context_cookies": self.final_cookies,
                }
                if self.environment is not None:
                    data["environment"] = dict(self.environment)
                encoded = json.dumps(data, indent=2).encode("utf-8")
                with open(temp_path, "wb") as f:
                    f.write(encoded)
                os.replace(temp_path, self.session_path)
                return self._record_write_result(
                    StorageWriteResult(
                        ok=True,
                        path="session.json",
                        required=True,
                        bytes_written=len(encoded),
                        sha256=hashlib.sha256(encoded).hexdigest(),
                    )
                )
            except Exception as e:
                try:
                    if os.path.exists(temp_path):
                        os.remove(temp_path)
                except OSError:
                    pass
                logger.error(f"Session info write error: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="session.json",
                        error=f"Session info write error: {e}",
                        required=True,
                    )
                )

    def save_websocket_frame(self, ws_id: str, sequence: int, payload: bytes, is_text: bool) -> StorageWriteResult:
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
            logger.error(f"Invalid WS frame sequence {sequence!r}")
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="websocket/",
                        error=f"Invalid WS frame sequence {sequence!r}: must be a positive integer",
                        required=True,
                    )
                )
        if len(payload) > self.cfg.max_ws_frame_size:
            logger.warning(f"WS frame {ws_id}/{sequence} exceeded maximum size: {len(payload)} bytes")
            return StorageWriteResult(
                ok=False,
                error="exceeded max_ws_frame_size",
                required=False,
            )
        safe_ws_id = sanitize_filename_component(ws_id, fallback="ws", max_len=80)
        ws_dir = os.path.join(self.websocket_dir, safe_ws_id)
        ext = ".txt" if is_text else ".bin"
        filename = f"{sequence:06d}{ext}"
        rel_path = f"websocket/{safe_ws_id}/{filename}"
        filepath = os.path.join(ws_dir, filename)
        if self.cfg.enable_dedup:
            digest = hashlib.sha256(payload).hexdigest()
            kind_tag = "txt" if is_text else "bin"
            dedup_key = f"{digest}:{kind_tag}"
            with self.lock:
                hit_rel = self._resolve_dedup_hit(
                    self._dedup_websocket,
                    dedup_key,
                    len(payload),
                    expected_prefix="websocket/",
                )
                if hit_rel is not None:
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=hit_rel,
                            required=True,
                            bytes_written=len(payload),
                            sha256=digest,
                        )
                    )
                try:
                    os.makedirs(ws_dir, exist_ok=True)
                    size, sha256 = _write_bytes_atomic_chunked(filepath, payload)
                    self._dedup_websocket[dedup_key] = rel_path
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=True,
                            path=rel_path,
                            required=True,
                            bytes_written=size,
                            sha256=sha256,
                        )
                    )
                except Exception as e:
                    logger.error(f"Failed to save WS frame {filename}: {e}")
                    return self._record_write_result(
                        StorageWriteResult(
                            ok=False,
                            path=rel_path,
                            error=f"Failed to save WS frame {filename}: {e}",
                            required=True,
                        )
                    )
        try:
            os.makedirs(ws_dir, exist_ok=True)
            size, sha256 = _write_bytes_atomic_chunked(filepath, payload)
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=True,
                        path=rel_path,
                        required=True,
                        bytes_written=size,
                        sha256=sha256,
                    )
                )
        except Exception as e:
            logger.error(f"Failed to save WS frame {filename}: {e}")
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path=rel_path,
                        error=f"Failed to save WS frame {filename}: {e}",
                        required=True,
                    )
                )

    def write_websocket_state(self, ws_state) -> StorageWriteResult:
        with self.lock:
            manifest_res = self._write_websocket_to_manifest(ws_state)
            self._write_websocket_to_log(ws_state)
            return manifest_res

    def write_websocket_frame(self, ws_state, frame) -> StorageWriteResult:
        with self.lock:
            # Append frame to the jsonl and log incrementally
            manifest_res = self._write_websocket_to_manifest(ws_state, frame=frame)
            self._write_websocket_frame_to_log(ws_state, frame)
            return manifest_res

    def _write_websocket_to_manifest(self, ws_state, frame=None) -> StorageWriteResult:
        try:
            f = self._get_append_handle(self.websocket_jsonl_path)
            if frame is None:
                # Connection info
                d = ws_state.to_dict()
                d["type"] = "connection"
                d.pop("frames", None)
                f.write(json.dumps(d) + "\n")
            else:
                # Frame info
                d = frame.to_dict()
                d["type"] = "frame"
                f.write(json.dumps(d) + "\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="websocket.jsonl", required=True)
            )
        except Exception as e:
            self._discard_handle(self.websocket_jsonl_path)
            logger.error(f"WS Manifest write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="websocket.jsonl",
                    error=f"WS Manifest write error: {e}",
                    required=True,
                )
            )

    def _write_websocket_to_log(self, ws_state) -> StorageWriteResult:
        try:
            f = self._get_append_handle(self.websocket_log_path)
            f.write(f"\n{'='*60}\n")
            f.write(f"WEBSOCKET\n")
            f.write(f"{'='*60}\n")
            f.write(f"ID: {ws_state.id}\n")
            f.write(f"PAGE: {ws_state.page_id}\n")
            f.write(f"URL: {ws_state.url}\n")
            f.write(f"CREATED: {ws_state.created_time}\n")
            f.write(f"{'-'*60}\nHANDSHAKE\n")
            if ws_state.handshake_status:
                f.write(f"STATUS: {ws_state.handshake_status} {ws_state.handshake_status_text}\n")
            
            if ws_state.status != "OPEN":
                f.write(f"{'-'*60}\nCLOSED\n")
                f.write(f"TIME: {ws_state.closed_time}\n")
                if ws_state.close_code:
                    f.write(f"CODE: {ws_state.close_code}\n")
                    f.write(f"REASON: {ws_state.close_reason}\n")
                if ws_state.status != "CLOSED":
                    f.write(f"STATUS: {ws_state.status}\n")
                f.write(
                    f"FRAMES: {ws_state.frame_count} "
                    f"(bytes={ws_state.total_bytes}, dropped={ws_state.dropped_frames})\n"
                )
            return self._record_write_result(
                StorageWriteResult(ok=True, path="websocket_log.txt", required=False)
            )
        except Exception as e:
            self._discard_handle(self.websocket_log_path)
            logger.error(f"WS Log write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="websocket_log.txt",
                    error=f"WS Log write error: {e}",
                    required=False,
                )
            )

    def _write_websocket_frame_to_log(self, ws_state, frame) -> StorageWriteResult:
        try:
            f = self._get_append_handle(self.websocket_log_path)
            f.write(f"\n{'-'*60}\n")
            f.write(f"FRAME {frame.sequence:06d} (WS: {frame.websocket_id})\n")
            f.write(f"TIME: {frame.timestamp}\n")
            f.write(f"DIRECTION: {frame.direction}\n")
            f.write(f"TYPE: {frame.payload_type.upper()}\n")
            f.write(f"SIZE: {frame.payload_size}\n")
            f.write("PAYLOAD:\n")
            if frame.payload:
                f.write(frame.payload[:1000] + ("...\n" if len(frame.payload)>1000 else "\n"))
            elif frame.payload_file:
                f.write(f"Saved to: {frame.payload_file}\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="websocket_log.txt", required=False)
            )
        except Exception as e:
            self._discard_handle(self.websocket_log_path)
            logger.error(f"WS Frame Log write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="websocket_log.txt",
                    error=f"WS Frame Log write error: {e}",
                    required=False,
                )
            )

    def finalize(self, session_status_override: Optional[str] = None) -> SessionFinalizeResult:
        with self.lock:
            if self._finalized and self._finalize_result is not None:
                return SessionFinalizeResult(
                    ok=self._finalize_result.ok,
                    capture_dir=self._finalize_result.capture_dir,
                    session_status=self._finalize_result.session_status,
                    storage_errors=list(self._finalize_result.storage_errors),
                    required_failures=self._finalize_result.required_failures,
                    already_finalized=True,
                )
            try:
                self._write_session_summary()
            finally:
                try:
                    self.flush_handles()
                finally:
                    self.close_handles()
            info_res = self.write_session_info(session_status_override=session_status_override)
            final_status = (
                "FAILED_STORAGE"
                if (self.has_required_write_failure or not info_res.ok)
                else (session_status_override or "OK")
            )
            self._finalize_result = SessionFinalizeResult(
                ok=(not self.has_required_write_failure) and info_res.ok,
                capture_dir=self.capture_dir,
                session_status=final_status,
                storage_errors=list(self.storage_errors),
                required_failures=self.required_failure_count,
                already_finalized=False,
            )
            self._finalized = True
            return SessionFinalizeResult(
                ok=self._finalize_result.ok,
                capture_dir=self._finalize_result.capture_dir,
                session_status=self._finalize_result.session_status,
                storage_errors=list(self._finalize_result.storage_errors),
                required_failures=self._finalize_result.required_failures,
                already_finalized=False,
            )

    def _write_session_summary(self) -> StorageWriteResult:
        duration = datetime.now() - self.session_start
        total_seconds = max(0, int(duration.total_seconds()))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        dur_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        
        try:
            f = self._get_append_handle(self.network_log_path)
            f.write(f"\n{'='*60}\n")
            f.write(f"SESSION SUMMARY\n")
            f.write(f"{'='*60}\n\n")
            f.write(f"Session:\n{self.session_id}\n\n")
            f.write(f"Duration:\n{dur_str}\n\n")
            f.write(f"Requests:\n{self.stats['requests']}\n\n")
            f.write(f"Responses:\n{self.stats['responses']}\n\n")
            f.write(f"Failed:\n{self.stats['failed']}\n\n")
            
            total_saved = sum([self.stats['html'], self.stats['js'], self.stats['css'], 
                               self.stats['json'], self.stats['images'], self.stats['fonts'], 
                               self.stats['media'], self.stats['other']])
            f.write(f"Resources Saved:\n{total_saved}\n\n")
            f.write(f"Bytes Saved:\n{self.stats['bytes_saved'] / (1024*1024):.1f} MB\n\n")
            f.write(f"HTML:\n{self.stats['html']}\n\n")
            f.write(f"JavaScript:\n{self.stats['js']}\n\n")
            f.write(f"CSS:\n{self.stats['css']}\n\n")
            f.write(f"JSON/API:\n{self.stats['json']}\n\n")
            f.write(f"Images:\n{self.stats['images']}\n\n")
            f.write(f"Fonts:\n{self.stats['fonts']}\n\n")
            f.write(f"Media:\n{self.stats['media']}\n\n")
            f.write(f"Other:\n{self.stats['other']}\n\n")
            non_zero_drops = {
                k: v
                for k, v in self.runtime_metrics.items()
                if k.startswith("dropped_")
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
                and v > 0
            }
            if non_zero_drops:
                f.write("Dropped Counters:\n")
                for k, v in sorted(non_zero_drops.items()):
                    f.write(f"  {k}: {v}\n")
                f.write("\n")
            f.write(f"{'='*60}\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="network_log.txt", required=False)
            )
        except Exception as e:
            self._discard_handle(self.network_log_path)
            logger.error(f"Summary write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="network_log.txt",
                    error=f"Summary write error: {e}",
                    required=False,
                )
            )
