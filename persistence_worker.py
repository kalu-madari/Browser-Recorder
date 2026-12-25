"""Bounded single-consumer async persistence worker for Browser Recorder.

Executes queued WriteTask entries strictly FIFO on a single daemon consumer thread
so disk I/O, chunked hashing, and JSON serialization stay off Playwright callbacks
and NetworkRecorder.lock.

Lock-ordering invariant:
    Never hold PersistenceWorker._cond while calling any StorageManager method.
"""

from collections import deque
from dataclasses import asdict, dataclass, is_dataclass
import logging
import os
import threading
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from config import AppConfig, config
from models import BodyStatus, ResourceRecord
from resource_classifier import _sanitize_extension
from storage import StorageManager

logger = logging.getLogger(__name__)

_EXPLICIT_TERMINAL_BODY_STATUSES = frozenset({
    BodyStatus.EMPTY.value,
    BodyStatus.NOT_APPLICABLE.value,
    BodyStatus.SKIPPED_DISABLED.value,
    BodyStatus.SKIPPED_TOO_LARGE.value,
    BodyStatus.SKIPPED_QUEUE_OVERFLOW.value,
    BodyStatus.UNAVAILABLE.value,
})
_FAILED_REQ_BODY_STATUSES = frozenset({
    BodyStatus.FAILED_WRITE.value,
    BodyStatus.SKIPPED_QUEUE_OVERFLOW.value,
    BodyStatus.SKIPPED_TOO_LARGE.value,
})
_FLUSH_EVERY_TASKS = 256


@dataclass(frozen=True)
class WriteTask:
    """Immutable persistence task submitted to PersistenceWorker.

    Canonical payload contract:
      - "stage_resource":       (seq: int, body_bytes: bytes, ext: str, mime_type: str)
      - "finalize_transaction": TransactionState snapshot
      - "request_body":         (pw_id: str, raw_post_bytes: bytes, rel_path: str)
      - "dom_snapshot":         (DOMSnapshotRecord snapshot, html_bytes: bytes)
      - "navigation":           NavigationRecord snapshot
      - "mutation":             MutationRecord snapshot
      - "download":             DownloadRecord snapshot
      - "download_finalize":    (DownloadRecord snapshot, temp_path: str, rel_path: str)
      - "interaction":          InteractionRecord snapshot
      - "ws_state":             WebSocketState snapshot (frames=[])
      - "ws_frame":             (ws_state_snap, frame_snap, raw_bytes_or_none, is_text)
      - "stream_jsonl":         (stream_name: str, filename: str, record_dict: dict)
      - "stream_artifact":      (stream_name: str, subdir: str, artifact_name: str, raw_bytes: bytes, manifest_filename: str, record_dict: dict, path_field: str)
      - "flush_barrier":        threading.Event
    """

    kind: str
    payload: Any
    estimated_bytes: int
    required: bool = True
    seq: Optional[int] = None


@dataclass(frozen=True)
class SubmitResult:
    accepted: bool
    reason: str = "OK"


class PersistenceWorker:
    """Single-consumer FIFO worker with item and byte backpressure ceilings."""

    def __init__(
        self,
        storage: StorageManager,
        cfg: Optional[AppConfig] = None,
        *,
        name: str = "PersistenceWorker",
        on_txn_finalized: Optional[Callable[[dict], None]] = None,
    ):
        self.storage = storage
        self.cfg = cfg if cfg is not None else config
        self.max_items = int(self.cfg.max_persist_queue_items)
        self.max_bytes = int(self.cfg.max_persist_queue_bytes)
        self._name = name
        self.on_txn_finalized = on_txn_finalized

        self._cond = threading.Condition(threading.Lock())
        self._queue: Deque[WriteTask] = deque()
        self._queued_bytes: int = 0
        self._accepting: bool = True
        self._stop_requested: bool = False
        self._worker_error: Optional[str] = None
        self._thread: Optional[threading.Thread] = None

        # Worker-local causal cache: seq -> (ResourceRecord | None, body_status)
        self._staged_resources: Dict[int, Tuple[Optional[ResourceRecord], str]] = {}
        # Shared under self._cond: predicted rel_path -> failure/skip status string
        self._req_body_path_status: Dict[str, str] = {}
        # Shared under self._cond: predicted rel_path -> canonical deduplicated rel_path
        self._req_body_resolved_paths: Dict[str, str] = {}

        # Metrics (guarded by self._cond)
        self.dropped_bodies: int = 0
        self.dropped_ws_frames: int = 0
        self.dropped_tasks: int = 0
        self.dropped_stream_events: Dict[str, int] = {}
        self.completed_tasks: int = 0
        self.peak_queue_items: int = 0
        self.peak_queue_bytes: int = 0

        # Worker-local batch flush counter
        self._writes_since_flush: int = 0

    def start(self) -> None:
        with self._cond:
            if self._thread is not None and self._thread.is_alive():
                return
            self._accepting = True
            self._stop_requested = False
            self._worker_error = None
            self._thread = threading.Thread(
                target=self._run,
                name=self._name,
                daemon=True,
            )
            self._thread.start()

    def is_alive(self) -> bool:
        with self._cond:
            t = self._thread
        return t is not None and t.is_alive()

    def mark_req_body_status(self, rel_path: str, status: str) -> None:
        """Record a request-body drop or write-failure status for manifest reconciliation."""
        if not rel_path:
            return
        with self._cond:
            self._req_body_path_status[rel_path] = status

    def mark_req_body_overflow(self, rel_path: str) -> None:
        """Mark a predicted request-body path as dropped due to queue overflow."""
        self.mark_req_body_status(rel_path, BodyStatus.SKIPPED_QUEUE_OVERFLOW.value)

    def _increment_drop_locked(self, task: WriteTask) -> None:
        if task.kind in ("stage_resource", "request_body"):
            self.dropped_bodies += 1
        elif task.kind == "ws_frame":
            self.dropped_ws_frames += 1
        elif task.kind in ("stream_jsonl", "stream_artifact"):
            stream_name = str(task.payload[0])
            self.dropped_stream_events[stream_name] = (
                self.dropped_stream_events.get(stream_name, 0) + 1
            )
            self.dropped_tasks += 1
        else:
            self.dropped_tasks += 1

    def _is_large_binary_task(self, task: WriteTask) -> bool:
        if task.kind in ("stage_resource", "request_body", "stream_artifact"):
            return True
        if task.kind == "ws_frame":
            _, _, raw_bytes, _ = task.payload
            return raw_bytes is not None
        return False

    def submit(
        self,
        task: WriteTask,
        *,
        block_timeout: Optional[float] = None,
        record_drop: bool = True,
    ) -> SubmitResult:
        """Enqueue a WriteTask with bounded item and byte backpressure.

        Never holds self._cond while calling any StorageManager method.
        """
        task_bytes = max(0, int(task.estimated_bytes))
        is_binary = self._is_large_binary_task(task)
        if block_timeout is None:
            timeout = 2.0 if is_binary else 5.0
        else:
            timeout = max(0.0, float(block_timeout))
        deadline = time.monotonic() + timeout

        reject_reason: Optional[str] = None
        record_error_msg: Optional[str] = None
        record_error_required: bool = False

        with self._cond:
            on_worker_thread = threading.current_thread() is self._thread
            if self._worker_error is not None:
                reject_reason = "WORKER_CRASHED"
                if record_drop:
                    self._increment_drop_locked(task)
                if task.required:
                    record_error_msg = (
                        f"PersistenceWorker crashed before accepting {task.kind}: "
                        f"{self._worker_error}"
                    )
                    record_error_required = True
            elif not self._accepting:
                reject_reason = "CLOSED"
                if record_drop:
                    self._increment_drop_locked(task)
                if task.required:
                    record_error_msg = f"PersistenceWorker closed before accepting {task.kind}"
                    record_error_required = True
            elif is_binary and task_bytes > self.max_bytes:
                reject_reason = "TOO_LARGE"
                if record_drop:
                    self._increment_drop_locked(task)
            else:
                while (
                    self._accepting
                    and self._worker_error is None
                    and (
                        len(self._queue) >= self.max_items
                        or (self._queued_bytes + task_bytes > self.max_bytes and len(self._queue) > 0)
                    )
                ):
                    if on_worker_thread:
                        reject_reason = "QUEUE_OVERFLOW"
                        break
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        reject_reason = "QUEUE_OVERFLOW"
                        break
                    self._cond.wait(timeout=remaining)

                if reject_reason is None:
                    if self._worker_error is not None:
                        reject_reason = "WORKER_CRASHED"
                        if record_drop:
                            self._increment_drop_locked(task)
                        if task.required:
                            record_error_msg = (
                                f"PersistenceWorker crashed while waiting to accept {task.kind}: "
                                f"{self._worker_error}"
                            )
                            record_error_required = True
                    elif not self._accepting:
                        reject_reason = "CLOSED"
                        if record_drop:
                            self._increment_drop_locked(task)
                        if task.required:
                            record_error_msg = (
                                f"PersistenceWorker closed while waiting to accept {task.kind}"
                            )
                            record_error_required = True
                    else:
                        self._queue.append(task)
                        self._queued_bytes += task_bytes
                        q_len = len(self._queue)
                        if q_len > self.peak_queue_items:
                            self.peak_queue_items = q_len
                        if self._queued_bytes > self.peak_queue_bytes:
                            self.peak_queue_bytes = self._queued_bytes
                        self._cond.notify_all()
                else:
                    if record_drop:
                        self._increment_drop_locked(task)
                    if not is_binary and task.required:
                        record_error_msg = (
                            f"PersistenceWorker queue overflow dropping required task {task.kind}"
                        )
                        record_error_required = True

        # Strictly outside self._cond: latch sticky error on StorageManager if needed.
        if record_error_msg is not None:
            self.storage.record_write_failure(
                record_error_msg,
                path=task.kind,
                required=record_error_required,
            )

        if reject_reason is not None:
            return SubmitResult(accepted=False, reason=reject_reason)
        return SubmitResult(accepted=True, reason="OK")

    def flush(self, timeout: float = 10.0) -> bool:
        """Wait until all previously queued tasks have executed and handles are flushed."""
        with self._cond:
            thread = self._thread
        if threading.current_thread() is thread:
            logger.warning("PersistenceWorker.flush() called on worker thread; skipping to avoid self-deadlock")
            return False
        if not self.is_alive():
            return False

        event = threading.Event()
        res = self.submit(
            WriteTask(
                kind="flush_barrier",
                payload=event,
                estimated_bytes=0,
                required=False,
            ),
            block_timeout=timeout,
        )
        if not res.accepted:
            return False
        if not event.wait(timeout=timeout):
            return False
        with self._cond:
            return self._worker_error is None

    def drain_and_stop(self, timeout: float = 30.0) -> bool:
        """Stop accepting new tasks, drain queued tasks, flush handles, and join worker."""
        with self._cond:
            if threading.current_thread() is self._thread:
                logger.warning(
                    "PersistenceWorker.drain_and_stop() called on worker thread; skipping to avoid self-deadlock"
                )
                return False
            self._accepting = False
            self._stop_requested = True
            self._cond.notify_all()
            thread = self._thread

        timed_out = False
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                timed_out = True

        if timed_out:
            self.storage.record_write_failure(
                f"PersistenceWorker did not drain within {timeout}s timeout",
                path="persistence_worker",
                required=True,
            )
            return False

        with self._cond:
            self._staged_resources.clear()
            self._req_body_path_status.clear()
            self._req_body_resolved_paths.clear()
            worker_error = self._worker_error

        self.storage.update_runtime_metrics(self.get_metrics())
        self.storage.flush_handles()
        return worker_error is None

    def get_metrics(self) -> Dict[str, Any]:
        with self._cond:
            return {
                "dropped_bodies": self.dropped_bodies,
                "dropped_ws_frames": self.dropped_ws_frames,
                "dropped_tasks": self.dropped_tasks,
                "dropped_stream_events": dict(self.dropped_stream_events),
                "completed_tasks": self.completed_tasks,
                "peak_queue_items": self.peak_queue_items,
                "peak_queue_bytes": self.peak_queue_bytes,
                "queue_items": len(self._queue),
                "queue_bytes": self._queued_bytes,
                "worker_error": self._worker_error,
            }

    def _run(self) -> None:
        try:
            while True:
                with self._cond:
                    while not self._queue and not self._stop_requested:
                        self._cond.wait()
                    if not self._queue and self._stop_requested:
                        break
                    task = self._queue.popleft()
                    self._queued_bytes = max(0, self._queued_bytes - max(0, int(task.estimated_bytes)))
                    queue_empty_after_pop = len(self._queue) == 0
                    self._cond.notify_all()

                try:
                    self._execute_task(task)
                except Exception as exc:
                    if task.kind == "flush_barrier":
                        task.payload.set()
                    logger.error(f"PersistenceWorker task {task.kind} failed: {exc}")
                    self.storage.record_write_failure(
                        f"PersistenceWorker task {task.kind} failed: {exc}",
                        path=task.kind,
                        required=task.required,
                    )
                finally:
                    if task.kind != "flush_barrier":
                        with self._cond:
                            self.completed_tasks += 1
                        self._writes_since_flush += 1

                if task.kind != "flush_barrier" and (
                    self._writes_since_flush >= _FLUSH_EVERY_TASKS
                    or (queue_empty_after_pop and self._writes_since_flush > 0)
                ):
                    self.storage.flush_handles()
                    self._writes_since_flush = 0
        except BaseException as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            logger.error(f"PersistenceWorker crashed fatally: {err_msg}")
            barriers_to_wake = []
            with self._cond:
                self._worker_error = err_msg
                self._accepting = False
                for pending in self._queue:
                    if pending.kind == "flush_barrier":
                        barriers_to_wake.append(pending.payload)
                self._queue.clear()
                self._queued_bytes = 0
                self._cond.notify_all()
            for ev in barriers_to_wake:
                ev.set()
            self.storage.record_write_failure(
                f"PersistenceWorker fatal crash: {err_msg}",
                path="persistence_worker",
                required=True,
            )

    def _execute_task(self, task: WriteTask) -> None:
        kind = task.kind
        payload = task.payload

        if kind == "stage_resource":
            seq, body_bytes, ext, mime_type = payload
            try:
                res = self.storage.save_resource(seq, body_bytes, ext)
            except Exception:
                self._staged_resources[seq] = (None, BodyStatus.FAILED_WRITE.value)
                raise
            if res.ok:
                fallback_ext = os.path.splitext(res.path)[1] or ".bin"
                record_ext = _sanitize_extension(ext) or fallback_ext
                rec = ResourceRecord(
                    file_path=res.path,
                    size=res.bytes_written,
                    sha256=res.sha256 or "",
                    mime_type=mime_type or "application/octet-stream",
                    extension=record_ext,
                )
                self._staged_resources[seq] = (rec, BodyStatus.SAVED.value)
            elif not res.required:
                self._staged_resources[seq] = (None, BodyStatus.SKIPPED_TOO_LARGE.value)
            else:
                self._staged_resources[seq] = (None, BodyStatus.FAILED_WRITE.value)
            return

        if kind == "finalize_transaction":
            txn = payload
            staged = self._staged_resources.pop(txn.sequence, None)
            if staged is not None and txn.body_status not in _EXPLICIT_TERMINAL_BODY_STATUSES:
                rec, status = staged
                txn.resource = rec
                txn.body_status = status

            if txn.post_data_file:
                with self._cond:
                    req_status = self._req_body_path_status.pop(txn.post_data_file, None)
                    resolved_path = self._req_body_resolved_paths.pop(txn.post_data_file, None)
                if req_status in _FAILED_REQ_BODY_STATUSES:
                    txn.post_data_file = None
                    txn.post_data_truncated = True
                    txn.request_body_status = req_status
                elif resolved_path is not None:
                    txn.post_data_file = resolved_path

            self.storage.finalize_transaction(txn)
            callback = self.on_txn_finalized
            if callback is not None:
                res_obj = txn.resource
                if res_obj is None:
                    resource_dict = None
                elif is_dataclass(res_obj) and not isinstance(res_obj, type):
                    resource_dict = asdict(res_obj)
                elif isinstance(res_obj, dict):
                    resource_dict = dict(res_obj)
                else:
                    resource_dict = None
                meta = {
                    "sequence": txn.sequence,
                    "resource": resource_dict,
                    "body_status": txn.body_status,
                    "post_data_file": txn.post_data_file,
                    "request_body_status": txn.request_body_status,
                }
                try:
                    callback(meta)
                except Exception as exc:
                    logger.debug(
                        "on_txn_finalized callback failed for seq=%s: %s",
                        txn.sequence,
                        exc,
                    )
            return

        if kind == "request_body":
            pw_id, raw_post_bytes, rel_path = payload
            try:
                res = self.storage.save_request_body(pw_id, raw_post_bytes)
            except Exception:
                self.mark_req_body_status(rel_path, BodyStatus.FAILED_WRITE.value)
                raise
            if not res.ok:
                status = (
                    BodyStatus.SKIPPED_TOO_LARGE.value
                    if not res.required
                    else BodyStatus.FAILED_WRITE.value
                )
                self.mark_req_body_status(rel_path, status)
            elif res.path and res.path != rel_path:
                with self._cond:
                    self._req_body_resolved_paths[rel_path] = res.path
            return

        if kind == "dom_snapshot":
            record, html_bytes = payload
            self.storage.save_dom_snapshot(record, html_bytes)
            return

        if kind == "navigation":
            self.storage.save_navigation_record(payload)
            return

        if kind == "mutation":
            self.storage.save_mutation_record(payload)
            return

        if kind == "download":
            self.storage.save_download_record(payload)
            return

        if kind == "download_finalize":
            record, temp_path, rel_path = payload
            try:
                self.storage.finalize_download_file(record, temp_path, rel_path)
            except Exception:
                try:
                    if temp_path and os.path.exists(temp_path):
                        os.remove(temp_path)
                except OSError:
                    pass
                raise
            return

        if kind == "interaction":
            self.storage.save_interaction_record(payload)
            return

        if kind == "ws_state":
            self.storage.write_websocket_state(payload)
            return

        if kind == "ws_frame":
            ws_state_snap, frame_snap, raw_bytes, is_text = payload
            if raw_bytes is not None:
                try:
                    res = self.storage.save_websocket_frame(
                        frame_snap.websocket_id,
                        frame_snap.sequence,
                        raw_bytes,
                        is_text,
                    )
                except Exception as exc:
                    frame_snap.payload_file = None
                    frame_snap.payload = None
                    self.storage.record_write_failure(
                        f"PersistenceWorker task ws_frame payload failed: {exc}",
                        path="ws_frame",
                        required=True,
                    )
                    self.storage.write_websocket_frame(ws_state_snap, frame_snap)
                    return
                if res.ok:
                    frame_snap.payload_file = res.path
                    frame_snap.payload = None
                else:
                    frame_snap.payload_file = None
                    frame_snap.payload = None
                    if not res.required:
                        frame_snap.truncated = True
            self.storage.write_websocket_frame(ws_state_snap, frame_snap)
            return

        if kind == "stream_jsonl":
            stream_name, filename, record_dict = payload
            self.storage.append_stream_jsonl(
                stream_name,
                filename,
                record_dict,
                required=task.required,
            )
            return

        if kind == "stream_artifact":
            (
                stream_name,
                subdir,
                artifact_name,
                raw_bytes,
                manifest_filename,
                record_dict,
                path_field,
            ) = payload
            record = dict(record_dict)
            if raw_bytes is not None:
                try:
                    res = self.storage.save_stream_artifact(
                        subdir,
                        artifact_name,
                        raw_bytes,
                        required=task.required,
                    )
                except Exception as exc:
                    record[path_field] = None
                    self.storage.record_write_failure(
                        f"PersistenceWorker task stream_artifact ({stream_name}) failed: {exc}",
                        path=f"{subdir}/{artifact_name}",
                        required=task.required,
                    )
                    self.storage.append_stream_jsonl(
                        stream_name,
                        manifest_filename,
                        record,
                        required=task.required,
                    )
                    return
                if res.ok:
                    record[path_field] = res.path
                else:
                    record[path_field] = None
            else:
                record[path_field] = None
            self.storage.append_stream_jsonl(
                stream_name,
                manifest_filename,
                record,
                required=task.required,
            )
            return

        if kind == "flush_barrier":
            self.storage.flush_handles()
            self._writes_since_flush = 0
            payload.set()
            return

        raise ValueError(f"Unknown WriteTask kind: {kind!r}")
