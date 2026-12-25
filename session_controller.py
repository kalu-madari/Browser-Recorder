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
from dataclasses import asdict, is_dataclass
from datetime import datetime
import logging
import queue
import threading
from typing import Any, Dict, List, Optional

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
