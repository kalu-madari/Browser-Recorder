"""Bounded per-client Server-Sent Events (SSE) fan-out hub.

Isolates slow or disconnected browser tabs from ``SessionController`` and
``NetworkRecorder.lock``:
    - Each subscriber owns a bounded ``queue.Queue(maxsize=512)``.
    - ``publish()`` snapshots the subscriber list under lock and releases the
      lock before calling ``put_nowait()`` (zero locks held during socket I/O).
    - On overflow, the oldest event is dropped and a ``resync`` sentinel is
      enqueued so the client re-hydrates via REST.
"""

from __future__ import annotations

import json
import queue
import threading
from typing import Any, List, Optional, Tuple

PING_INTERVAL_SEC = 15.0
DEFAULT_CLIENT_QUEUE_SIZE = 512

CONTRACTED_SSE_EVENTS: Tuple[str, ...] = (
    "state",
    "txn",
    "txn_finalized",
    "stats",
    "counters",
    "resync",
    "har_done",
    "har_error",
)


def format_sse_message(event_name: str, data: str) -> bytes:
    """Format an SSE frame safely handling multi-line payloads."""
    safe_event = str(event_name).replace("\r", "").replace("\n", "")
    lines = str(data).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    parts = [f"event: {safe_event}"]
    for line in lines:
        parts.append(f"data: {line}")
    return ("\n".join(parts) + "\n\n").encode("utf-8")


class SSEHub:
    """Thread-safe bounded SSE broadcaster with drop-oldest overflow recovery."""

    def __init__(self, *, max_queue_size: int = DEFAULT_CLIENT_QUEUE_SIZE):
        if isinstance(max_queue_size, bool) or not isinstance(max_queue_size, int) or max_queue_size < 1:
            raise ValueError(f"max_queue_size must be a positive int, got {max_queue_size!r}")
        self._max_queue_size = max_queue_size
        self._lock = threading.Lock()
        self._clients: List[queue.Queue] = []
        self._closed = False

    def subscribe(self) -> queue.Queue:
        """Register and return a new bounded per-client event queue."""
        q: queue.Queue = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            if self._closed:
                q.put_nowait(None)
            else:
                self._clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        """Remove a client queue from active subscribers."""
        with self._lock:
            try:
                self._clients.remove(q)
            except ValueError:
                pass

    def client_count(self) -> int:
        """Return the number of currently subscribed clients."""
        with self._lock:
            return len(self._clients)

    def publish(self, event_name: str, payload: Any) -> None:
        """Publish an event to all subscribers without holding locks during I/O."""
        if isinstance(payload, str):
            data = payload
        else:
            data = json.dumps(payload, ensure_ascii=False, default=str)
        msg = (str(event_name), data)

        with self._lock:
            queues = list(self._clients)

        for q in queues:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(("resync", "{}"))
                except queue.Full:
                    pass

    def shutdown(self) -> None:
        """Wake and detach all active subscriber queues."""
        with self._lock:
            self._closed = True
            queues = list(self._clients)
            self._clients.clear()

        for q in queues:
            try:
                q.put_nowait(None)
            except queue.Full:
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(None)
                except queue.Full:
                    pass
