"""UI-agnostic session controller and bounded metadata ring buffer.

Extracts the lifecycle invariants proven in ``gui.py`` without importing
``tkinter``, so the hardened local Web UI can orchestrate browser sessions
while keeping ``gui.py``, ``network_recorder.py``, and ``browser_manager.py``
untouched.

Memory and lock invariants:
    - ``InspectorRingBuffer`` stores at most ``maxlen`` (default 2,000)
      metadata-only transaction entries and strips raw ``post_data`` bytes on
      ingress.
    - ``on_event`` callbacks are invoked strictly outside internal locks.
    - ``BrowserManager.get_stream_counters()`` is polled lock-free (exact
      12-key contract preserved; ``screencast_count`` is read separately).
"""

from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import asdict, is_dataclass, replace
from datetime import datetime
import json
import logging
import os
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from browser_manager import BrowserManager
from config import AppConfig, config
from har_exporter import export_capture_to_har
from models import CaptureState, GUIEvent
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager

logger = logging.getLogger(__name__)

TERMINAL_CONTROL_STATES = (
    "ERROR",
    "CLOSED",
    "RECORDING_STOPPED",
    "NEW_SESSION_READY",
    "READY_TO_DESTROY",
    "HAR_EXPORT_DONE",
    "HAR_EXPORT_ERROR",
)

_CONTROL_LOCKS: Dict[int, threading.Lock] = {}
_CONTROL_LOCKS_GUARD = threading.Lock()


def _get_control_lock(control_q: queue.Queue) -> threading.Lock:
    qid = id(control_q)
    with _CONTROL_LOCKS_GUARD:
        lock = _CONTROL_LOCKS.get(qid)
        if lock is None:
            lock = threading.Lock()
            _CONTROL_LOCKS[qid] = lock
        return lock


def _put_control(
    control_q: Optional[queue.Queue],
    msg: dict,
    *,
    fallback_deque: Optional[deque] = None,
    fallback_lock: Optional[threading.Lock] = None,
    control_lock: Optional[threading.Lock] = None,
) -> bool:
    """Non-blocking emit onto bounded control queue; preserves terminal states."""
    if control_q is None:
        return False
    try:
        control_q.put_nowait(msg)
        return True
    except queue.Full:
        lock = control_lock if control_lock is not None else _get_control_lock(control_q)
        overflow_terminals: List[dict] = []
        sent = False
        with lock:
            existing: List[Any] = []
            while True:
                try:
                    existing.append(control_q.get_nowait())
                except queue.Empty:
                    break
            # Drop the oldest non-terminal item while keeping FIFO order of everything else.
            dropped_idx = next(
                (
                    i
                    for i, item in enumerate(existing)
                    if isinstance(item, dict)
                    and item.get("state") not in TERMINAL_CONTROL_STATES
                ),
                None,
            )
            if dropped_idx is not None:
                del existing[dropped_idx]
            for item in existing:
                try:
                    control_q.put_nowait(item)
                except queue.Full:
                    if (
                        isinstance(item, dict)
                        and item.get("state") in TERMINAL_CONTROL_STATES
                    ):
                        overflow_terminals.append(item)
            try:
                control_q.put_nowait(msg)
                sent = True
            except queue.Full:
                if (
                    isinstance(msg, dict)
                    and msg.get("state") in TERMINAL_CONTROL_STATES
                ):
                    overflow_terminals.append(msg)
        if overflow_terminals:
            if fallback_deque is not None and fallback_lock is not None:
                with fallback_lock:
                    fallback_deque.extend(overflow_terminals)
                logger.warning(
                    "control_queue full; latched %d terminal state(s) (latest=%s)",
                    len(overflow_terminals),
                    overflow_terminals[-1].get("state"),
                )
            else:
                logger.warning(
                    "control_queue full; could not enqueue state %s",
                    overflow_terminals[-1].get("state")
                    if isinstance(overflow_terminals[-1], dict)
                    else type(overflow_terminals[-1]).__name__,
                )
        return sent


def _txn_get(txn: Any, key: str, default: Any = None) -> Any:
    if isinstance(txn, dict):
        return txn.get(key, default)
    return getattr(txn, key, default)


def _to_resource_dict(resource: Any) -> Optional[dict]:
    if resource is None:
        return None
    if is_dataclass(resource) and not isinstance(resource, type):
        return asdict(resource)
    if isinstance(resource, dict):
        return dict(resource)
    return None


def _copy_dict_or_none(value: Any) -> Optional[dict]:
    if isinstance(value, dict):
        return dict(value)
    return None


def _copy_list_or_empty(value: Any) -> list:
    if isinstance(value, list):
        return [dict(item) if isinstance(item, dict) else item for item in value]
    return []


def _copy_list_or_none(value: Any) -> Optional[list]:
    if isinstance(value, list):
        return list(value)
    return None


def _parse_iso_ts(raw: Any) -> Optional[datetime]:
    if not isinstance(raw, str) or not raw:
        return None
    text = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _compute_duration_ms(
    response_provenance: Optional[dict],
    request_time: Any,
    response_time: Any,
    completion_time: Any,
) -> Optional[float]:
    if isinstance(response_provenance, dict):
        timing = response_provenance.get("timing")
        if isinstance(timing, dict):
            for key in ("receiveHeadersEnd", "receiveHeadersStart", "sendEnd"):
                val = timing.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0:
                    return round(float(val), 2)

    start_dt = _parse_iso_ts(request_time)
    end_dt = _parse_iso_ts(completion_time) or _parse_iso_ts(response_time)
    if start_dt is not None and end_dt is not None:
        if (start_dt.tzinfo is None) != (end_dt.tzinfo is None):
            return None
        delta_ms = (end_dt - start_dt).total_seconds() * 1000.0
        return round(max(0.0, delta_ms), 2)
    return None


def _clone_entry(entry: dict) -> dict:
    cloned = dict(entry)
    for key in (
        "request_headers",
        "response_headers",
        "extra_request_headers",
        "extra_response_headers",
    ):
        val = cloned.get(key)
        if isinstance(val, dict):
            cloned[key] = dict(val)
    for key in (
        "initiator",
        "resource",
        "tls_security_details",
        "extra_request_metadata",
        "extra_response_metadata",
        "response_provenance",
    ):
        val = cloned.get(key)
        if isinstance(val, dict):
            cloned[key] = dict(val)
    if isinstance(cloned.get("request_cookies"), list):
        cloned["request_cookies"] = [
            dict(item) if isinstance(item, dict) else item
            for item in cloned["request_cookies"]
        ]
    if isinstance(cloned.get("collision_candidates"), list):
        cloned["collision_candidates"] = list(cloned["collision_candidates"])
    return cloned


class InspectorRingBuffer:
    """Bounded metadata-only ordered ring buffer for live network inspection.

    Retains at most ``maxlen`` entries keyed by transaction ``sequence`` with
    O(1) eviction of the oldest entry. Raw ``post_data`` payloads are never
    stored in RAM.
    """

    def __init__(self, maxlen: int = 2000):
        if isinstance(maxlen, bool) or not isinstance(maxlen, int) or maxlen < 1:
            raise ValueError(f"maxlen must be a positive int, got {maxlen!r}")
        self.maxlen = maxlen
        self._lock = threading.Lock()
        self._items: "OrderedDict[int, dict]" = OrderedDict()
        self.evicted_count: int = 0
        self._evicted_failed_count: int = 0
        self.ws_active_count: int = 0

    def upsert(
        self,
        event_type: str,
        txn: Any,
        *,
        body_size: Optional[int] = None,
    ) -> dict:
        raw_seq = _txn_get(txn, "sequence")
        if raw_seq is None or isinstance(raw_seq, bool):
            raise ValueError(f"Transaction missing integer sequence: {raw_seq!r}")
        seq = int(raw_seq)

        status_raw = _txn_get(txn, "status")
        status = (
            int(status_raw)
            if isinstance(status_raw, (int, float)) and not isinstance(status_raw, bool)
            else None
        )
        error = _txn_get(txn, "error")
        is_error = (event_type == "FAILED") or bool(error) or (
            status is not None and status >= 400
        )

        # Strip raw post_data bytes/string on ingress; retain presence flag only.
        raw_post_data = _txn_get(txn, "post_data")
        post_data_file = _txn_get(txn, "post_data_file")
        has_post_data = bool(raw_post_data or post_data_file)

        resource = _to_resource_dict(_txn_get(txn, "resource"))
        response_provenance = _copy_dict_or_none(_txn_get(txn, "response_provenance"))
        request_time = _txn_get(txn, "request_time")
        response_time = _txn_get(txn, "response_time")
        completion_time = _txn_get(txn, "completion_time")

        computed_body_size: Optional[int] = None
        if body_size is not None and not isinstance(body_size, bool):
            computed_body_size = int(body_size)
        elif resource is not None and resource.get("size") is not None and not isinstance(
            resource.get("size"), bool
        ):
            computed_body_size = int(resource["size"])

        entry: dict = {
            "sequence": seq,
            "id": _txn_get(txn, "id"),
            "url": _txn_get(txn, "url") or "",
            "method": _txn_get(txn, "method") or "",
            "status": status,
            "status_text": _txn_get(txn, "status_text"),
            "content_type": _txn_get(txn, "content_type") or "",
            "resource_type": _txn_get(txn, "resource_type") or "",
            "page_id": _txn_get(txn, "page_id") or "",
            "frame_id": _txn_get(txn, "frame_id") or "",
            "frame_url": _txn_get(txn, "frame_url") or "",
            "request_time": request_time,
            "response_time": response_time,
            "completion_time": completion_time,
            "request_headers": dict(_txn_get(txn, "request_headers") or {}),
            "response_headers": dict(_txn_get(txn, "response_headers") or {}),
            "request_cookies": _copy_list_or_empty(_txn_get(txn, "request_cookies")),
            "initiator": _copy_dict_or_none(_txn_get(txn, "initiator")),
            "has_post_data": has_post_data,
            "post_data_file": post_data_file,
            "post_data_truncated": bool(_txn_get(txn, "post_data_truncated", False)),
            "post_data_sha256": _txn_get(txn, "post_data_sha256"),
            "request_body_status": _txn_get(txn, "request_body_status"),
            "resource": resource,
            "error": error,
            "completed": bool(_txn_get(txn, "completed", False)),
            "finalized": bool(_txn_get(txn, "finalized", False)),
            "correlation_state": _txn_get(txn, "correlation_state") or "UNKNOWN",
            "schema_version": _txn_get(txn, "schema_version"),
            "body_status": _txn_get(txn, "body_status") or "PENDING",
            "failure_group_id": _txn_get(txn, "failure_group_id"),
            "failure_ambiguity": bool(_txn_get(txn, "failure_ambiguity", False)),
            "collision_candidates": _copy_list_or_none(
                _txn_get(txn, "collision_candidates")
            ),
            "tls_security_details": _copy_dict_or_none(
                _txn_get(txn, "tls_security_details")
            ),
            "extra_request_headers": dict(
                _txn_get(txn, "extra_request_headers") or {}
            ),
            "extra_response_headers": dict(
                _txn_get(txn, "extra_response_headers") or {}
            ),
            "extra_response_status_code": _txn_get(txn, "extra_response_status_code"),
            "extra_response_headers_text": _txn_get(
                txn, "extra_response_headers_text"
            ),
            "extra_request_metadata": _copy_dict_or_none(
                _txn_get(txn, "extra_request_metadata")
            ),
            "extra_response_metadata": _copy_dict_or_none(
                _txn_get(txn, "extra_response_metadata")
            ),
            "response_provenance": response_provenance,
            "body_size": computed_body_size,
            "is_error": is_error,
            "duration_ms": _compute_duration_ms(
                response_provenance, request_time, response_time, completion_time
            ),
            "event_type": str(event_type or ""),
        }

        with self._lock:
            existing = self._items.get(seq)
            if existing is not None:
                # Preserve finalized disk metadata if a late UI event lacks it.
                if existing.get("finalized") and not entry["finalized"]:
                    entry["finalized"] = True
                    if entry["resource"] is None and existing.get("resource") is not None:
                        entry["resource"] = dict(existing["resource"])
                    if (
                        entry["body_status"] == "PENDING"
                        and existing.get("body_status")
                    ):
                        entry["body_status"] = existing["body_status"]
                    if (
                        entry["post_data_file"] is None
                        and existing.get("post_data_file") is not None
                        and existing.get("request_body_status") not in (
                            "FAILED_WRITE",
                            "SKIPPED_QUEUE_OVERFLOW",
                            "SKIPPED_TOO_LARGE",
                        )
                    ):
                        entry["post_data_file"] = existing["post_data_file"]
                    if (
                        entry["request_body_status"] is None
                        and existing.get("request_body_status") is not None
                    ):
                        entry["request_body_status"] = existing["request_body_status"]
                if existing.get("has_post_data") and not entry["has_post_data"]:
                    entry["has_post_data"] = True
                if entry["body_size"] is None and existing.get("body_size") is not None:
                    entry["body_size"] = existing["body_size"]
                if entry["body_size"] is None and entry["resource"] is not None:
                    rsize = entry["resource"].get("size")
                    if rsize is not None and not isinstance(rsize, bool):
                        entry["body_size"] = int(rsize)
                self._items[seq] = entry
            else:
                self._items[seq] = entry
                while len(self._items) > self.maxlen:
                    _, evicted = self._items.popitem(last=False)
                    self.evicted_count += 1
                    if evicted.get("is_error"):
                        self._evicted_failed_count += 1
            return _clone_entry(entry)

    def apply_finalized_meta(self, meta: dict) -> Optional[dict]:
        """Apply PersistenceWorker finalization metadata to an existing entry.

        Never resurrects evicted entries and never stores raw body bytes.
        """
        if not isinstance(meta, dict):
            return None
        raw_seq = meta.get("sequence")
        if raw_seq is None or isinstance(raw_seq, bool):
            return None
        seq = int(raw_seq)

        resource = _to_resource_dict(meta.get("resource"))
        with self._lock:
            entry = self._items.get(seq)
            if entry is None:
                return None
            entry["resource"] = resource
            if "body_status" in meta and meta["body_status"] is not None:
                entry["body_status"] = meta["body_status"]
            if "post_data_file" in meta:
                entry["post_data_file"] = meta["post_data_file"]
                if meta["post_data_file"]:
                    entry["has_post_data"] = True
            if "request_body_status" in meta:
                entry["request_body_status"] = meta["request_body_status"]
            entry["finalized"] = True
            if resource is not None and resource.get("size") is not None and not isinstance(
                resource.get("size"), bool
            ):
                entry["body_size"] = int(resource["size"])
            return _clone_entry(entry)

    def set_ws_active_count(self, count: int) -> None:
        if isinstance(count, bool) or not isinstance(count, int):
            return
        with self._lock:
            self.ws_active_count = max(0, count)

    def get(self, sequence: int) -> Optional[dict]:
        if isinstance(sequence, bool):
            return None
        with self._lock:
            entry = self._items.get(int(sequence))
            return _clone_entry(entry) if entry is not None else None

    def list_items(
        self,
        *,
        offset: int = 0,
        limit: int = 2000,
        filter_kind: str = "all",
        query: str = "",
    ) -> dict:
        safe_offset = max(0, int(offset))
        safe_limit = max(0, min(int(limit), self.maxlen))
        kind = (filter_kind or "all").strip().lower()
        q = (query or "").strip().lower()

        with self._lock:
            values = list(self._items.values())
            evicted = self.evicted_count

        matched: List[dict] = []
        for item in values:
            if not _matches_filter(item, kind):
                continue
            if q and not _matches_query(item, q):
                continue
            matched.append(item)

        page = matched[safe_offset : safe_offset + safe_limit]
        return {
            "items": [_clone_entry(it) for it in page],
            "total": len(matched),
            "offset": safe_offset,
            "limit": safe_limit,
            "evicted_count": evicted,
        }

    def stats_snapshot(self) -> dict:
        with self._lock:
            retained = len(self._items)
            failed_retained = sum(
                1 for item in self._items.values() if item.get("is_error")
            )
            evicted = self.evicted_count
            evicted_failed = self._evicted_failed_count
            ws_active = self.ws_active_count
        return {
            "requests": retained + evicted,
            "retained": retained,
            "failed": failed_retained + evicted_failed,
            "ws_active_count": ws_active,
            "evicted_count": evicted,
        }

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.evicted_count = 0
            self._evicted_failed_count = 0
            self.ws_active_count = 0


def _matches_filter(item: dict, kind: str) -> bool:
    if kind in ("", "all"):
        return True
    rtype = str(item.get("resource_type") or "").lower()
    ctype = str(item.get("content_type") or "").lower()
    url = str(item.get("url") or "").lower()
    if kind == "fetch":
        return rtype in ("xhr", "fetch")
    if kind == "doc":
        return rtype in ("document", "doc")
    if kind == "ws":
        return (
            rtype in ("websocket", "eventsource")
            or url.startswith(("ws://", "wss://"))
            or "text/event-stream" in ctype
        )
    if kind == "errors":
        return bool(item.get("is_error"))
    return True


def _matches_query(item: dict, query: str) -> bool:
    haystack = (
        f"{item.get('url', '')} {item.get('method', '')} {item.get('status', '')} "
        f"{item.get('content_type', '')} {item.get('resource_type', '')} "
        f"{item.get('error', '')} {item.get('page_id', '')}"
    ).lower()
    return query in haystack


class SessionBusyError(RuntimeError):
    """Raised when settings are mutated while recording/stopping/resetting."""


_STREAM_COUNTER_KEYS = (
    "console",
    "dialogs",
    "web_storage",
    "indexeddb",
    "cache_storage",
    "cookies",
    "sse",
    "workers",
    "messaging",
    "webrtc",
    "screenshots",
    "timing",
)

_ACTIVE_CAPTURE_STATES = (CaptureState.RECORDING, CaptureState.DRAINING)


def _read_session_json_metrics(capture_dir: Optional[str]) -> tuple[Dict[str, Any], int]:
    """Read runtime_metrics and stats.failed from session.json if present."""
    if not capture_dir:
        return {}, 0
    path = os.path.join(capture_dir, "session.json")
    if not os.path.isfile(path):
        return {}, 0
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, TypeError):
        return {}, 0
    if not isinstance(data, dict):
        return {}, 0
    rm = data.get("runtime_metrics")
    runtime_metrics = dict(rm) if isinstance(rm, dict) else {}
    stats = data.get("stats")
    failed = 0
    if isinstance(stats, dict):
        raw_failed = stats.get("failed", 0)
        if isinstance(raw_failed, (int, float)) and not isinstance(raw_failed, bool):
            failed = int(raw_failed)
    return runtime_metrics, failed


def _read_counters_lockfree(bm: Any) -> tuple[Dict[str, int], int]:
    """Return exact 12-key stream counter dict and separate screencast_count."""
    raw: Dict[str, Any] = {}
    if bm is not None and hasattr(bm, "get_stream_counters"):
        try:
            candidate = bm.get_stream_counters()
            if isinstance(candidate, dict):
                raw = candidate
        except Exception as exc:
            logger.debug("get_stream_counters() failed: %s", exc)
    counters = {
        key: int(raw.get(key, 0) or 0)
        if not isinstance(raw.get(key, 0), bool)
        else 0
        for key in _STREAM_COUNTER_KEYS
    }
    screencast_raw = getattr(bm, "_screencast_counter", 0) if bm is not None else 0
    screencast_count = (
        int(screencast_raw or 0) if not isinstance(screencast_raw, bool) else 0
    )
    return counters, screencast_count


def _drain_queue_nonblocking(q: queue.Queue) -> None:
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            break


class SessionController:
    """UI-agnostic session lifecycle orchestrator and telemetry event pump."""

    def __init__(
        self,
        base_cfg: Optional[AppConfig] = None,
        *,
        on_event: Optional[Callable[[str, dict], None]] = None,
        browser_mode: Optional[str] = None,
        storage_factory: Callable[..., Any] = StorageManager,
        recorder_factory: Callable[..., Any] = NetworkRecorder,
        browser_manager_factory: Callable[..., Any] = BrowserManager,
        finalize_fn: Callable[..., Any] = finalize_capture_session,
        har_export_fn: Callable[..., Any] = export_capture_to_har,
        pump_interval_sec: float = 0.05,
        metrics_interval_sec: float = 0.25,
    ):
        source_cfg = base_cfg if base_cfg is not None else config
        self.cfg: AppConfig = replace(source_cfg, headless=False)
        self._on_event = on_event
        self.browser_mode: str = (
            browser_mode
            if browser_mode is not None
            else str(getattr(self.cfg, "browser_mode", "isolated") or "isolated")
        )
        self._storage_factory = storage_factory
        self._recorder_factory = recorder_factory
        self._browser_manager_factory = browser_manager_factory
        self._finalize_fn = finalize_fn
        self._har_export_fn = har_export_fn
        self._pump_interval_sec = max(0.01, float(pump_interval_sec))
        self._metrics_interval_sec = max(0.05, float(metrics_interval_sec))

        self.gui_queue: queue.Queue = queue.Queue(maxsize=4096)
        self.gui_msg_queue: queue.Queue = queue.Queue(maxsize=256)
        self.ring = InspectorRingBuffer(maxlen=2000)

        self._lock = threading.RLock()
        self._session_gen: int = 0
        self._stopping: bool = False
        self._resetting_session: bool = False
        self._closing: bool = False
        self._har_exporting: bool = False
        self._browser_state: str = "IDLE"
        self._onboarding_info: Optional[dict] = None
        self._last_capture_dir: Optional[str] = None
        self._recording_started_at: Optional[float] = None
        self._last_error: Optional[str] = None
        self._cached_runtime_metrics: Dict[str, Any] = {}
        self._cached_storage_failed: int = 0
        self._metrics_cached_for_dir: Optional[str] = None

        self._pending_terminal_msgs: deque = deque()
        self._terminal_control_lock = threading.Lock()
        self._control_queue_lock = threading.Lock()

        self.storage: Optional[Any] = None
        self.recorder: Optional[Any] = None
        self.browser_manager: Optional[Any] = None
        self._stop_thread: Optional[threading.Thread] = None
        self._new_session_thread: Optional[threading.Thread] = None
        self._har_thread: Optional[threading.Thread] = None

        self._pump_stop = threading.Event()
        self._pump_thread: Optional[threading.Thread] = None
        self._last_stats_emit_mono: float = 0.0
        self._last_emitted_stats: Optional[dict] = None
        self._last_emitted_counters_payload: Optional[dict] = None

    def _emit_event(self, event_name: str, payload: dict) -> None:
        cb = self._on_event
        if cb is None:
            return
        try:
            cb(event_name, payload)
        except Exception as exc:
            logger.debug("SessionController on_event(%s) failed: %s", event_name, exc)

    def _emit_control(self, control_q: queue.Queue, msg: dict) -> bool:
        return _put_control(
            control_q,
            msg,
            fallback_deque=self._pending_terminal_msgs,
            fallback_lock=self._terminal_control_lock,
            control_lock=self._control_queue_lock,
        )

    def _attach_finalized_hook(self, recorder: Any) -> None:
        worker = getattr(recorder, "persistence_worker", None)
        if worker is not None:
            worker.on_txn_finalized = self._on_txn_finalized

    def _on_txn_finalized(self, meta: dict) -> None:
        updated = self.ring.apply_finalized_meta(meta)
        if updated is not None:
            self._emit_event("txn_finalized", updated)

    def _drain_pending_control_msgs(self) -> List[dict]:
        msgs: List[dict] = []
        with self._terminal_control_lock:
            while self._pending_terminal_msgs:
                msgs.append(self._pending_terminal_msgs.popleft())
        return msgs

    def _capture_state_value(self, recorder: Any) -> str:
        if recorder is None:
            return CaptureState.IDLE.value
        state = getattr(recorder, "state", CaptureState.IDLE)
        return state.value if isinstance(state, CaptureState) else str(state)

    def _refresh_sealed_cache(self, capture_dir: Optional[str]) -> None:
        if not capture_dir:
            return
        rm, failed = _read_session_json_metrics(capture_dir)
        with self._lock:
            self._cached_runtime_metrics = rm
            self._cached_storage_failed = failed
            self._metrics_cached_for_dir = capture_dir

    def get_last_or_active_capture_dir(self) -> Optional[str]:
        with self._lock:
            if self.storage is not None:
                cdir = getattr(self.storage, "capture_dir", None)
                if cdir:
                    return str(cdir)
            return self._last_capture_dir

    def _build_snapshot_and_counters(self) -> tuple[dict, Dict[str, int], int]:
        with self._lock:
            bm = self.browser_manager
            recorder = self.recorder
            storage = self.storage
            browser_state = self._browser_state
            stopping = self._stopping
            resetting = self._resetting_session
            closing = self._closing
            har_exporting = self._har_exporting
            session_gen = self._session_gen
            browser_mode = self.browser_mode
            last_capture_dir = self._last_capture_dir
            output_dir = self.cfg.output_dir
            recording_started_at = self._recording_started_at
            onboarding = dict(self._onboarding_info) if self._onboarding_info else None
            last_error = self._last_error
            cached_rm = dict(self._cached_runtime_metrics)
            cached_failed = self._cached_storage_failed
            cached_dir = self._metrics_cached_for_dir

        bm_alive = bool(bm is not None and bm.is_alive())
        capture_state = self._capture_state_value(recorder)
        recording = capture_state in (
            CaptureState.RECORDING.value,
            CaptureState.DRAINING.value,
        )
        busy = stopping or resetting or closing
        active_capture_dir = (
            str(getattr(storage, "capture_dir", "") or "") or None
            if storage is not None
            else None
        )
        effective_dir = active_capture_dir or last_capture_dir

        counters, screencast_count = _read_counters_lockfree(bm)
        ring_stats = self.ring.stats_snapshot()

        dedup_hits = 0
        dedup_bytes_saved = 0
        storage_failed = 0
        if storage is not None:
            raw_hits = getattr(storage, "dedup_hits", 0)
            raw_saved = getattr(storage, "dedup_bytes_saved", 0)
            dedup_hits = int(raw_hits or 0) if not isinstance(raw_hits, bool) else 0
            dedup_bytes_saved = (
                int(raw_saved or 0) if not isinstance(raw_saved, bool) else 0
            )
            if capture_state == CaptureState.SEALED.value:
                s_stats = getattr(storage, "stats", None)
                if isinstance(s_stats, dict):
                    rf = s_stats.get("failed", 0)
                    if isinstance(rf, (int, float)) and not isinstance(rf, bool):
                        storage_failed = int(rf)

        if (
            storage is None or capture_state == CaptureState.SEALED.value
        ) and effective_dir:
            if cached_dir != effective_dir:
                rm, disk_failed = _read_session_json_metrics(effective_dir)
                with self._lock:
                    self._cached_runtime_metrics = rm
                    self._cached_storage_failed = disk_failed
                    self._metrics_cached_for_dir = effective_dir
                cached_rm = rm
                cached_failed = disk_failed
            if dedup_hits == 0 and dedup_bytes_saved == 0:
                rh = cached_rm.get("dedup_hits", 0)
                rs = cached_rm.get("dedup_bytes_saved", 0)
                dedup_hits = int(rh or 0) if not isinstance(rh, bool) else 0
                dedup_bytes_saved = int(rs or 0) if not isinstance(rs, bool) else 0
            storage_failed = max(storage_failed, cached_failed)

        failed_total = (
            max(ring_stats["failed"], storage_failed)
            if capture_state == CaptureState.SEALED.value
            else ring_stats["failed"]
        )
        stats = {
            "requests": ring_stats["requests"],
            "failed": failed_total,
            "ws_sse": ring_stats["ws_active_count"] + counters["sse"],
            "console": counters["console"],
            "storage": (
                counters["web_storage"]
                + counters["indexeddb"]
                + counters["cache_storage"]
                + counters["cookies"]
            ),
            "dedup_hits": dedup_hits,
            "dedup_bytes_saved": dedup_bytes_saved,
            "evicted_count": ring_stats["evicted_count"],
        }

        elapsed = (
            round(max(0.0, time.monotonic() - recording_started_at), 2)
            if (recording and recording_started_at is not None)
            else 0.0
        )

        snapshot = {
            "browser_state": browser_state,
            "capture_state": capture_state,
            "recording": recording,
            "stopping": stopping,
            "resetting": resetting,
            "session_gen": session_gen,
            "browser_mode": browser_mode,
            "capture_dir": active_capture_dir,
            "last_capture_dir": last_capture_dir,
            "output_dir": output_dir,
            "recording_elapsed_sec": elapsed,
            "onboarding": onboarding,
            "counters": counters,
            "screencast_count": screencast_count,
            "stats": stats,
            "can_start": bool(
                bm_alive
                and not busy
                and not recording
                and browser_state
                not in ("STARTING", "WAITING_FOR_CHROME_DEBUG", "CONNECTING_CHROME", "CLOSED", "ERROR")
            ),
            "can_stop": bool(recording and not busy),
            "can_launch": bool(not bm_alive and not busy),
            "can_new": bool(not busy),
            "can_export_har": bool(not har_exporting and not busy and bool(effective_dir)),
            "can_edit_settings": bool(not busy and not recording),
            "last_error": last_error,
        }
        return snapshot, counters, screencast_count

    def get_state_snapshot(self) -> dict:
        snapshot, _, _ = self._build_snapshot_and_counters()
        return snapshot

    def launch_browser(self, mode: Optional[str] = None) -> None:
        emit_state = False
        with self._lock:
            if self._stopping or self._resetting_session or self._closing:
                return
            if self.browser_manager is not None and self.browser_manager.is_alive():
                return
            selected_mode = mode if mode is not None else self.browser_mode
            self.browser_mode = selected_mode
            self._last_error = None
            self._onboarding_info = None
            self._cached_runtime_metrics = {}
            self._cached_storage_failed = 0
            self._metrics_cached_for_dir = None
            self._session_gen += 1
            self._browser_state = "STARTING"
            self._recording_started_at = None
            self._last_emitted_stats = None
            self._last_emitted_counters_payload = None
            with self._terminal_control_lock:
                self._pending_terminal_msgs.clear()
            _drain_queue_nonblocking(self.gui_msg_queue)
            _drain_queue_nonblocking(self.gui_queue)
            self.ring.clear()

            cfg_copy = replace(self.cfg, browser_mode=selected_mode, headless=False)
            try:
                storage = self._storage_factory(cfg_copy.output_dir, cfg=cfg_copy)
            except OSError as exc:
                self._last_error = f"Failed to initialize storage: {exc}"
                self._browser_state = "ERROR"
                emit_state = True
            else:
                recorder = self._recorder_factory(storage, self.gui_queue, cfg=cfg_copy)
                self._attach_finalized_hook(recorder)
                bm = self._browser_manager_factory(
                    recorder,
                    self.gui_msg_queue,
                    browser_mode=selected_mode,
                    cfg=cfg_copy,
                )
                self.storage = storage
                self.recorder = recorder
                self.browser_manager = bm
                bm.start()
                emit_state = True

        if emit_state:
            self._emit_event("state", self.get_state_snapshot())

    def start_recording(self) -> None:
        emit_state = False
        with self._lock:
            if self._stopping or self._resetting_session or self._closing:
                return
            if self.recorder is None:
                return
            cfg_copy = replace(self.cfg, browser_mode=self.browser_mode, headless=False)
            if self.recorder.state == CaptureState.SEALED:
                prev_worker = getattr(self.recorder, "persistence_worker", None)
                if prev_worker is not None and prev_worker.is_alive():
                    self._last_error = (
                        "Previous session is still flushing; please retry in a moment."
                    )
                    emit_state = True
                else:
                    try:
                        new_storage = self._storage_factory(
                            cfg_copy.output_dir, cfg=cfg_copy
                        )
                    except OSError as exc:
                        self._last_error = f"Failed to initialize storage: {exc}"
                        self._browser_state = "ERROR"
                        emit_state = True
                    else:
                        self._session_gen += 1
                        self._cached_runtime_metrics = {}
                        self._cached_storage_failed = 0
                        self._metrics_cached_for_dir = None
                        self.storage = new_storage
                        self.recorder.cfg = cfg_copy
                        self.recorder.prepare_next_session(new_storage)
                        self._attach_finalized_hook(self.recorder)
                        if self.browser_manager is not None:
                            self.browser_manager.cfg = cfg_copy
                            if hasattr(self.browser_manager, "apply_capabilities"):
                                self.browser_manager.apply_capabilities(new_storage)
                        self.ring.clear()
                        self._last_error = None
                        self._last_emitted_stats = None
                        self._recording_started_at = time.monotonic()
                        self.recorder.start_recording()
                        emit_state = True
            else:
                self.recorder.cfg = cfg_copy
                if self.storage is not None:
                    self.storage.cfg = cfg_copy
                if self.browser_manager is not None:
                    self.browser_manager.cfg = cfg_copy
                    if self.storage is not None and hasattr(
                        self.browser_manager, "apply_capabilities"
                    ):
                        self.browser_manager.apply_capabilities(self.storage)
                self._last_error = None
                self._last_emitted_stats = None
                self._recording_started_at = time.monotonic()
                self.recorder.start_recording()
                emit_state = True

        if emit_state:
            self._emit_event("state", self.get_state_snapshot())

    def stop_recording(self, from_browser_exit: bool = False) -> Optional[threading.Thread]:
        with self._lock:
            if self._stopping or self._resetting_session:
                return None
            if (
                self.recorder is None
                or self.recorder.state not in _ACTIVE_CAPTURE_STATES
            ):
                return None
            self._stopping = True
            recorder = self.recorder
            browser_manager = self.browser_manager
            storage = self.storage
            control_q = self.gui_msg_queue
            session_gen = self._session_gen
            finalize_fn = self._finalize_fn

            def _stop_worker() -> None:
                res = None
                error_text = None
                try:
                    res = finalize_fn(
                        recorder,
                        browser_manager,
                        storage,
                        stop_browser=False,
                    )
                except Exception as exc:
                    error_text = str(exc)
                    logger.exception("Async stop_recording failed: %s", exc)
                self._emit_control(
                    control_q,
                    {
                        "type": "STATE",
                        "state": "RECORDING_STOPPED",
                        "finalize_result": res,
                        "from_browser_exit": from_browser_exit,
                        "error": error_text,
                        "session_gen": session_gen,
                        "storage": storage,
                    },
                )

            stop_thread = threading.Thread(
                target=_stop_worker, name="SessionControllerStop", daemon=True
            )
            self._stop_thread = stop_thread
            stop_thread.start()

        self._emit_event("state", self.get_state_snapshot())
        return stop_thread

    def new_session(self) -> Optional[threading.Thread]:
        with self._lock:
            if self._resetting_session or self._closing:
                return None
            self._resetting_session = True
            stop_thread = self._stop_thread
            recorder = self.recorder
            browser_manager = self.browser_manager
            storage = self.storage
            control_q = self.gui_msg_queue
            finalize_fn = self._finalize_fn

            def _new_session_worker() -> None:
                if stop_thread is not None and stop_thread.is_alive():
                    stop_thread.join(timeout=35.0)
                finalize_res = None
                error_text = None
                if recorder is not None:
                    try:
                        finalize_res = finalize_fn(
                            recorder,
                            browser_manager,
                            storage,
                            stop_browser=True,
                            join_timeout=30.0,
                        )
                    except Exception as exc:
                        error_text = str(exc)
                        logger.exception("New session finalization failed: %s", exc)
                elif browser_manager is not None and browser_manager.is_alive():
                    browser_manager.stop()
                    browser_manager.join(timeout=30.0)
                prev_worker = getattr(recorder, "persistence_worker", None)
                self._emit_control(
                    control_q,
                    {
                        "type": "STATE",
                        "state": "NEW_SESSION_READY",
                        "finalize_result": finalize_res,
                        "error": error_text,
                        "prev_bm": browser_manager,
                        "prev_worker": prev_worker,
                        "stop_thread": stop_thread,
                    },
                )

            t = threading.Thread(
                target=_new_session_worker, name="SessionControllerNew", daemon=True
            )
            self._new_session_thread = t
            t.start()

        self._emit_event("state", self.get_state_snapshot())
        return t

    def export_har(self, output_path: str) -> threading.Thread:
        if not isinstance(output_path, str) or not output_path.strip():
            raise ValueError("output_path must be a non-empty string")
        src_dir = self.get_last_or_active_capture_dir()
        if not src_dir:
            raise ValueError("No active or completed capture directory available for HAR export")

        with self._lock:
            self._har_exporting = True
            control_q = self.gui_msg_queue
            har_export_fn = self._har_export_fn

            def _har_export_worker() -> None:
                try:
                    summary = har_export_fn(src_dir, output_path)
                except Exception as exc:
                    logger.exception("HAR export failed: %s", exc)
                    self._emit_control(
                        control_q,
                        {
                            "type": "STATE",
                            "state": "HAR_EXPORT_ERROR",
                            "error": str(exc),
                            "src_dir": src_dir,
                            "output_path": output_path,
                        },
                    )
                    return
                self._emit_control(
                    control_q,
                    {
                        "type": "STATE",
                        "state": "HAR_EXPORT_DONE",
                        "summary": summary,
                        "src_dir": src_dir,
                        "output_path": output_path,
                    },
                )

            t = threading.Thread(
                target=_har_export_worker, name="SessionControllerHar", daemon=True
            )
            self._har_thread = t
            t.start()

        self._emit_event("state", self.get_state_snapshot())
        return t

    def update_settings(self, updates: dict) -> AppConfig:
        if not isinstance(updates, dict):
            raise ValueError("Settings updates must be a dict")
        with self._lock:
            recording = (
                self.recorder is not None
                and self.recorder.state in _ACTIVE_CAPTURE_STATES
            )
            if recording or self._stopping or self._resetting_session or self._closing:
                raise SessionBusyError(
                    "Cannot update settings while recording, stopping, or resetting"
                )
            new_cfg = replace(self.cfg, **updates)
            self.cfg = new_cfg
            if "browser_mode" in updates and updates["browser_mode"] is not None:
                self.browser_mode = str(updates["browser_mode"])

        self._emit_event("state", self.get_state_snapshot())
        return new_cfg

    def _handle_control_msg(self, msg: dict) -> None:
        if not isinstance(msg, dict) or msg.get("type") != "STATE":
            return
        state = msg.get("state")

        if state == "HAR_EXPORT_DONE":
            with self._lock:
                self._har_exporting = False
            summary = msg.get("summary") or {}
            out_path = msg.get("output_path") or summary.get("output_path", "")
            src_dir = msg.get("src_dir") or ""
            self._emit_event(
                "har_done",
                {"summary": summary, "src_dir": src_dir, "output_path": out_path},
            )
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "HAR_EXPORT_ERROR":
            with self._lock:
                self._har_exporting = False
            err = msg.get("error") or "Unknown HAR export error"
            src_dir = msg.get("src_dir") or ""
            out_path = msg.get("output_path") or ""
            self._emit_event(
                "har_error",
                {"error": err, "src_dir": src_dir, "output_path": out_path},
            )
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "RECORDING_STOPPED":
            res = msg.get("finalize_result")
            from_browser_exit = bool(msg.get("from_browser_exit", False))
            worker_error = msg.get("error")
            final_dir = ""
            with self._lock:
                msg_gen = msg.get("session_gen")
                msg_storage = msg.get("storage")
                if (msg_gen is not None and msg_gen != self._session_gen) or (
                    msg_storage is not None and msg_storage is not self.storage
                ):
                    logger.debug(
                        "Ignoring stale RECORDING_STOPPED (msg_gen=%s, current=%s)",
                        msg_gen,
                        self._session_gen,
                    )
                    return
                self._stopping = False
                self._stop_thread = None
                self._recording_started_at = None
                if self._closing or self._resetting_session:
                    return
                if res is not None and getattr(res, "capture_dir", ""):
                    final_dir = str(res.capture_dir)
                elif msg_storage is not None:
                    final_dir = str(getattr(msg_storage, "capture_dir", "") or "")
                elif self.storage is not None:
                    final_dir = str(getattr(self.storage, "capture_dir", "") or "")
                if final_dir:
                    self._last_capture_dir = final_dir
                is_alive = (
                    bool(self.browser_manager and self.browser_manager.is_alive())
                    and not from_browser_exit
                )
                if res is not None and not res.ok:
                    err_msg = "; ".join(res.storage_errors) or "Storage finalization failed"
                    self._last_error = (
                        f"{self._last_error} | Storage error: {err_msg}"
                        if self._last_error
                        else err_msg
                    )
                    self._browser_state = "ERROR"
                elif worker_error:
                    self._last_error = (
                        f"{self._last_error} | Storage error: {worker_error}"
                        if self._last_error
                        else str(worker_error)
                    )
                    self._browser_state = "ERROR"
                elif not self._last_error:
                    self._browser_state = "READY" if is_alive else "CLOSED"

            if final_dir:
                self._refresh_sealed_cache(final_dir)
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "NEW_SESSION_READY":
            finalize_res = msg.get("finalize_result")
            msg_error = msg.get("error")
            prev_bm = msg.get("prev_bm")
            prev_worker = msg.get("prev_worker")
            stop_thread = msg.get("stop_thread")
            final_dir = ""
            with self._lock:
                self._resetting_session = False
                if self._closing:
                    return
                if self.storage is not None:
                    cdir = getattr(self.storage, "capture_dir", None)
                    if cdir:
                        self._last_capture_dir = str(cdir)
                        final_dir = str(cdir)
                if finalize_res is not None and getattr(finalize_res, "capture_dir", ""):
                    final_dir = str(finalize_res.capture_dir)
                    self._last_capture_dir = final_dir

                if (finalize_res is not None and not finalize_res.ok) or msg_error:
                    err_msg = (
                        "; ".join(finalize_res.storage_errors)
                        if (finalize_res is not None and finalize_res.storage_errors)
                        else (msg_error or "Storage finalization failed")
                    )
                    self._last_error = err_msg
                    self._browser_state = "ERROR"
                elif (
                    (prev_bm is not None and prev_bm.is_alive())
                    or (prev_worker is not None and prev_worker.is_alive())
                    or (stop_thread is not None and stop_thread.is_alive())
                ):
                    self._last_error = (
                        "Previous browser did not exit in time; close it and retry."
                    )
                    self._browser_state = "ERROR"
                else:
                    self._stopping = False
                    self._stop_thread = None
                    self._recording_started_at = None
                    self._onboarding_info = None
                    self._last_error = None
                    self.storage = None
                    self.recorder = None
                    self.browser_manager = None
                    self._browser_state = "IDLE"
                    self.ring.clear()

            if final_dir:
                self._refresh_sealed_cache(final_dir)
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "WAITING_FOR_CHROME_DEBUG":
            with self._lock:
                if self._closing or self._resetting_session:
                    return
                self._browser_state = "WAITING_FOR_CHROME_DEBUG"
                self._onboarding_info = {
                    "url": msg.get("url") or "chrome://inspect/#remote-debugging",
                    "user_data_dir": msg.get("user_data_dir") or "",
                }
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "CONNECTING_CHROME":
            with self._lock:
                if self._closing or self._resetting_session:
                    return
                self._browser_state = "CONNECTING_CHROME"
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "READY":
            with self._lock:
                if self._closing or self._resetting_session:
                    return
                self._last_error = None
                self._onboarding_info = None
                self._browser_state = "READY"
            self._emit_event("state", self.get_state_snapshot())
            return

        if state == "STARTING":
            with self._lock:
                if self._closing or self._resetting_session:
                    return
                self._browser_state = "STARTING"
            self._emit_event("state", self.get_state_snapshot())
            return

        if state in ("ERROR", "CLOSED"):
            should_stop = False
            with self._lock:
                self._onboarding_info = None
                if self._closing:
                    return
                if state == "ERROR":
                    self._last_error = msg.get("error") or "Browser error"
                    self._browser_state = "ERROR"
                elif not self._last_error:
                    self._browser_state = "CLOSED"
                if self._resetting_session:
                    return
                if (
                    self.recorder is not None
                    and self.recorder.state in _ACTIVE_CAPTURE_STATES
                    and not self._stopping
                ):
                    should_stop = True

            self._emit_event("state", self.get_state_snapshot())
            if should_stop:
                self.stop_recording(from_browser_exit=True)

    def drain_once(self, *, force_metrics: bool = False) -> None:
        """Drain control messages, up to 100 network events, and emit coalesced metrics."""
        control_msgs = self._drain_pending_control_msgs()
        while True:
            try:
                control_msgs.append(self.gui_msg_queue.get_nowait())
            except queue.Empty:
                break

        for msg in control_msgs:
            self._handle_control_msg(msg)

        for _ in range(100):
            try:
                item = self.gui_queue.get_nowait()
            except queue.Empty:
                break
            if isinstance(item, dict) and item.get("type") == "WS_UPDATED":
                raw_count = item.get("stats", 0)
                if not isinstance(raw_count, bool):
                    self.ring.set_ws_active_count(int(raw_count or 0))
            elif isinstance(item, GUIEvent) or (
                hasattr(item, "type") and hasattr(item, "transaction")
            ):
                entry = self.ring.upsert(
                    item.type,
                    item.transaction,
                    body_size=getattr(item, "body_size", None),
                )
                self._emit_event("txn", entry)

        now = time.monotonic()
        if force_metrics or (now - self._last_stats_emit_mono) >= self._metrics_interval_sec:
            self._last_stats_emit_mono = now
            snapshot, counters, screencast_count = self._build_snapshot_and_counters()
            stats = snapshot["stats"]
            counters_payload = {
                "counters": counters,
                "screencast_count": screencast_count,
            }
            if force_metrics or stats != self._last_emitted_stats:
                self._last_emitted_stats = dict(stats)
                self._emit_event("stats", stats)
            if force_metrics or counters_payload != self._last_emitted_counters_payload:
                self._last_emitted_counters_payload = {
                    "counters": dict(counters),
                    "screencast_count": screencast_count,
                }
                self._emit_event("counters", counters_payload)

    def _pump_loop(self) -> None:
        while not self._pump_stop.is_set():
            try:
                self.drain_once()
            except Exception as exc:
                logger.debug("SessionController pump tick failed: %s", exc)
            self._pump_stop.wait(self._pump_interval_sec)

    def start_pump(self) -> None:
        with self._lock:
            if self._pump_thread is not None and self._pump_thread.is_alive():
                return
            self._pump_stop.clear()
            t = threading.Thread(
                target=self._pump_loop, name="SessionControllerPump", daemon=True
            )
            self._pump_thread = t
            t.start()

    def stop_pump(self, timeout: float = 2.0) -> None:
        self._pump_stop.set()
        with self._lock:
            t = self._pump_thread
            self._pump_thread = None
        if t is not None and t.is_alive():
            t.join(timeout=timeout)

    def shutdown(self, timeout: float = 10.0) -> None:
        with self._lock:
            self._closing = True
            if self.storage is not None:
                cdir = getattr(self.storage, "capture_dir", None)
                if cdir:
                    self._last_capture_dir = str(cdir)
            recorder = self.recorder
            bm = self.browser_manager
            storage = self.storage
            stop_thread = self._stop_thread
            new_thread = self._new_session_thread
            finalize_fn = self._finalize_fn

        self.stop_pump(timeout=2.0)

        for t in (stop_thread, new_thread):
            if t is not None and t.is_alive():
                t.join(timeout=timeout)

        if recorder is not None:
            try:
                finalize_fn(recorder, bm, storage, stop_browser=True, join_timeout=timeout)
            except Exception as exc:
                logger.warning("SessionController shutdown finalization error: %s", exc)
        elif bm is not None and bm.is_alive():
            bm.stop()
            bm.join(timeout=timeout)
