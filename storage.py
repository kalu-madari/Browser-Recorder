import os
import re
import json
import hashlib
import threading
import uuid
from datetime import datetime
from typing import Optional, List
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
from resource_classifier import _sanitize_extension, sanitize_filename_component

logger = logging.getLogger(__name__)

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
        
        self.lock = threading.RLock()
        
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
        
    def save_resource(self, seq: int, body: bytes, ext: str) -> StorageWriteResult:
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
        temp_path = filepath + ".tmp"
        try:
            with open(temp_path, "wb") as f:
                f.write(body)
            os.replace(temp_path, filepath)
            sha256 = hashlib.sha256(body).hexdigest()
            size = len(body)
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
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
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
        safe_req_id = sanitize_filename_component(req_id, fallback="req")
        filename = f"{safe_req_id}_request.bin"
        rel_path = f"request_bodies/{filename}"
        filepath = os.path.join(self.request_bodies_dir, filename)
        temp_path = filepath + ".tmp"
        try:
            with open(temp_path, "wb") as f:
                f.write(body)
            os.replace(temp_path, filepath)
            sha256 = hashlib.sha256(body).hexdigest()
            size = len(body)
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
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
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
                temp_path = filepath + ".tmp"
                
                try:
                    os.makedirs(page_dir, exist_ok=True)
                    with open(temp_path, "wb") as f:
                        f.write(html_bytes)
                    os.replace(temp_path, filepath)
                    record.html_path = os.path.relpath(filepath, self.capture_dir).replace('\\', '/')
                    record.html_sha256 = hashlib.sha256(html_bytes).hexdigest()
                    record.html_size = len(html_bytes)
                except Exception as e:
                    try:
                        if os.path.exists(temp_path):
                            os.remove(temp_path)
                    except OSError:
                        pass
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
                with open(self.dom_manifest_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record.to_dict()) + "\n")
            except Exception as e:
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
                with open(self.navigation_manifest_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record.to_dict()) + "\n")
                manifest_res = self._record_write_result(
                    StorageWriteResult(ok=True, path="navigation.jsonl", required=True)
                )
            except Exception as e:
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
                with open(self.navigation_log_path, "a", encoding="utf-8") as f:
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
                mutation_manifest_path = os.path.join(self.capture_dir, "mutations.jsonl")
                with open(mutation_manifest_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record.to_dict()) + "\n")
                return self._record_write_result(
                    StorageWriteResult(ok=True, path="mutations.jsonl", required=True)
                )
            except Exception as e:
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
                download_manifest_path = os.path.join(self.capture_dir, "downloads.jsonl")
                with open(download_manifest_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record.to_dict()) + "\n")
                return self._record_write_result(
                    StorageWriteResult(ok=True, path="downloads.jsonl", required=True)
                )
            except Exception as e:
                logger.error(f"Failed to save download: {e}")
                return self._record_write_result(
                    StorageWriteResult(
                        ok=False,
                        path="downloads.jsonl",
                        error=f"Failed to save download: {e}",
                        required=True,
                    )
                )

    def save_interaction_record(self, record) -> StorageWriteResult:
        with self.lock:
            try:
                with open(self.interaction_manifest_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record.to_dict()) + "\n")
                manifest_res = self._record_write_result(
                    StorageWriteResult(ok=True, path="interaction.jsonl", required=True)
                )
            except Exception as e:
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
                with open(self.interaction_log_path, "a", encoding="utf-8") as f:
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
            with open(self.manifest_path, "a", encoding="utf-8") as f:
                json_str = json.dumps(txn.to_dict())
                f.write(json_str + "\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="manifest.jsonl", required=True)
            )
        except Exception as e:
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
            with open(self.network_log_path, "a", encoding="utf-8") as f:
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
            logger.error(f"Log write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="network_log.txt",
                    error=f"Log write error: {e}",
                    required=False,
                )
            )
            
    def write_session_info(self, session_status_override: Optional[str] = None) -> StorageWriteResult:
        with self.lock:
            temp_path = self.session_path + ".tmp"
            status = (
                "FAILED_STORAGE"
                if self.has_required_write_failure
                else (session_status_override or "OK")
            )
            try:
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
                    "context_cookies": self.final_cookies,
                }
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
        safe_ws_id = sanitize_filename_component(ws_id, fallback="ws")
        ws_dir = os.path.join(self.websocket_dir, safe_ws_id)
        ext = ".txt" if is_text else ".bin"
        filename = f"{sequence:06d}{ext}"
        rel_path = f"websocket/{safe_ws_id}/{filename}"
        filepath = os.path.join(ws_dir, filename)
        temp_path = filepath + ".tmp"
        try:
            os.makedirs(ws_dir, exist_ok=True)
            with open(temp_path, "wb") as f:
                f.write(payload)
            os.replace(temp_path, filepath)
            sha256 = hashlib.sha256(payload).hexdigest()
            with self.lock:
                return self._record_write_result(
                    StorageWriteResult(
                        ok=True,
                        path=rel_path,
                        required=True,
                        bytes_written=len(payload),
                        sha256=sha256,
                    )
                )
        except Exception as e:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except OSError:
                pass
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
            with open(self.websocket_jsonl_path, "a", encoding="utf-8") as f:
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
            with open(self.websocket_log_path, "a", encoding="utf-8") as f:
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
            return self._record_write_result(
                StorageWriteResult(ok=True, path="websocket_log.txt", required=False)
            )
        except Exception as e:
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
            with open(self.websocket_log_path, "a", encoding="utf-8") as f:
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
            self._write_session_summary()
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
            with open(self.network_log_path, "a", encoding="utf-8") as f:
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
                f.write(f"{'='*60}\n")
            return self._record_write_result(
                StorageWriteResult(ok=True, path="network_log.txt", required=False)
            )
        except Exception as e:
            logger.error(f"Summary write error: {e}")
            return self._record_write_result(
                StorageWriteResult(
                    ok=False,
                    path="network_log.txt",
                    error=f"Summary write error: {e}",
                    required=False,
                )
            )
