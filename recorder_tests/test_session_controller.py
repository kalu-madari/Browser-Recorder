"""Unit tests for Phase 21 Plan 01: PersistenceWorker hook, InspectorRingBuffer, SessionController."""

from __future__ import annotations

import logging
import pathlib
import sys
import threading
import time
from typing import Any, Dict, List

import pytest

from models import BodyStatus, ResourceRecord, TransactionState
from persistence_worker import PersistenceWorker, WriteTask
from session_controller import (
    TERMINAL_CONTROL_STATES,
    InspectorRingBuffer,
    _put_control,
)
from storage import StorageManager


def _make_txn(seq: int, **overrides: Any) -> TransactionState:
    base: Dict[str, Any] = {
        "id": f"tx-{seq}",
        "sequence": seq,
        "url": f"https://example.com/api/item/{seq}",
        "method": "GET",
        "request_headers": {"Accept": "application/json"},
        "request_time": "2026-12-25T12:00:00.000",
        "resource_type": "xhr",
        "page_id": "page-001",
        "frame_id": "main",
        "frame_url": "https://example.com/",
        "status": 200,
        "status_text": "OK",
        "content_type": "application/json",
        "completed": True,
        "completion_time": "2026-12-25T12:00:00.250",
    }
    base.update(overrides)
    return TransactionState(**base)


def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


@pytest.mark.unit
def test_no_tkinter_import():
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-c", "import sys, session_controller; assert 'tkinter' not in sys.modules"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.unit
def test_ring_buffer_strips_post_data_and_preserves_phase18_fields():
    ring = InspectorRingBuffer(maxlen=2000)
    raw_secret = "password=super-secret-payload" * 50
    txn = _make_txn(
        1,
        method="POST",
        post_data=raw_secret,
        post_data_file="request_bodies/tx-1.bin",
        post_data_sha256="abc123",
        post_data_truncated=False,
        request_body_status=BodyStatus.SAVED.value,
        tls_security_details={"protocol": "TLS 1.3", "cipher": "AES_256_GCM"},
        extra_request_headers={"X-Extra-Req": "1"},
        extra_response_headers={"X-Extra-Resp": "2"},
        extra_response_status_code=200,
        extra_response_headers_text="HTTP/1.1 200 OK\r\n",
        extra_request_metadata={"cookie_count": 1},
        extra_response_metadata={"blocked_cookies": []},
        response_provenance={
            "protocol": "h2",
            "remote_ip": "127.0.0.1",
            "timing": {"receiveHeadersEnd": 42.5},
        },
    )

    stored = ring.upsert("COMPLETED", txn)
    assert "post_data" not in stored
    assert stored["has_post_data"] is True
    assert stored["post_data_file"] == "request_bodies/tx-1.bin"
    assert stored["post_data_sha256"] == "abc123"
    assert stored["request_body_status"] == BodyStatus.SAVED.value
    assert stored["tls_security_details"] == {"protocol": "TLS 1.3", "cipher": "AES_256_GCM"}
    assert stored["extra_request_headers"] == {"X-Extra-Req": "1"}
    assert stored["extra_response_headers"] == {"X-Extra-Resp": "2"}
    assert stored["extra_response_status_code"] == 200
    assert stored["extra_response_headers_text"] == "HTTP/1.1 200 OK\r\n"
    assert stored["extra_request_metadata"] == {"cookie_count": 1}
    assert stored["extra_response_metadata"] == {"blocked_cookies": []}
    assert stored["response_provenance"]["protocol"] == "h2"
    assert stored["duration_ms"] == 42.5

    # Dict ingress containing post_data must also drop raw payload.
    stored_dict = ring.upsert("STARTED", {"sequence": 2, "url": "https://a.test", "post_data": "raw"})
    assert "post_data" not in stored_dict
    assert stored_dict["has_post_data"] is True


@pytest.mark.unit
def test_ring_buffer_is_error_rules_and_filters():
    ring = InspectorRingBuffer(maxlen=2000)
    ring.upsert("COMPLETED", _make_txn(1, status=200, error=None, resource_type="xhr"))
    ring.upsert("COMPLETED", _make_txn(2, status=500, error=None, resource_type="fetch"))
    ring.upsert("COMPLETED", _make_txn(3, status=200, error="net::ERR_FAILED", resource_type="document"))
    ring.upsert("FAILED", _make_txn(4, status=None, error=None, resource_type="document"))
    ring.upsert("COMPLETED", _make_txn(5, status=101, error=None, resource_type="websocket", url="wss://example.com/ws"))
    ring.upsert("COMPLETED", _make_txn(6, status=200, error=None, resource_type="other", content_type="text/event-stream"))

    assert ring.get(1)["is_error"] is False
    assert ring.get(2)["is_error"] is True
    assert ring.get(3)["is_error"] is True
    assert ring.get(4)["is_error"] is True

    assert [x["sequence"] for x in ring.list_items(filter_kind="errors")["items"]] == [2, 3, 4]
    assert [x["sequence"] for x in ring.list_items(filter_kind="fetch")["items"]] == [1, 2]
    assert [x["sequence"] for x in ring.list_items(filter_kind="doc")["items"]] == [3, 4]
    assert [x["sequence"] for x in ring.list_items(filter_kind="ws")["items"]] == [5, 6]
    assert [x["sequence"] for x in ring.list_items(query="wss://")["items"]] == [5]
    assert ring.stats_snapshot()["failed"] == 3


@pytest.mark.unit
def test_ring_buffer_eviction_and_no_resurrection():
    ring = InspectorRingBuffer(maxlen=2000)
    for seq in range(1, 2006):
        ring.upsert("COMPLETED", _make_txn(seq, status=500 if seq <= 3 else 200))

    stats = ring.stats_snapshot()
    assert stats["retained"] == 2000
    assert stats["evicted_count"] == 5
    assert stats["requests"] == 2005
    assert stats["failed"] == 3
    assert ring.get(1) is None
    assert ring.get(5) is None
    assert ring.get(6) is not None
    assert ring.get(2005) is not None

    # Evicted entry must never be resurrected by late finalization metadata.
    assert ring.apply_finalized_meta({"sequence": 1, "body_status": "SAVED"}) is None
    assert ring.get(1) is None
    assert ring.apply_finalized_meta({"sequence": 999999, "body_status": "SAVED"}) is None


@pytest.mark.unit
def test_ring_buffer_duration_ms_iso_fallback():
    ring = InspectorRingBuffer(maxlen=10)
    txn = _make_txn(
        1,
        request_time="2026-12-25T12:00:00.000",
        response_time="2026-12-25T12:00:00.120",
        completion_time="2026-12-25T12:00:00.350",
        response_provenance=None,
    )
    assert ring.upsert("COMPLETED", txn)["duration_ms"] == 350.0


@pytest.mark.unit
def test_persistence_worker_on_txn_finalized_runs_outside_cond_and_updates_ring(
    tmp_path: pathlib.Path,
):
    storage = StorageManager(str(tmp_path / "captures"))
    ring = InspectorRingBuffer(maxlen=2000)
    received: List[dict] = []
    cond_held_in_cb: List[bool] = []
    worker_holder: Dict[str, PersistenceWorker] = {}

    def _on_finalized(meta: dict) -> None:
        w = worker_holder["worker"]
        # acquire(blocking=False) succeeds iff _cond's underlying lock is NOT held.
        acquired = w._cond.acquire(blocking=False)
        if acquired:
            w._cond.release()
        cond_held_in_cb.append(not acquired)
        received.append(meta)
        ring.apply_finalized_meta(meta)

    worker = PersistenceWorker(storage, on_txn_finalized=_on_finalized)
    worker_holder["worker"] = worker
    worker.start()
    try:
        txn_body = b'{"ok":true}'
        req_body = b'{"a":1}'
        pred_1 = storage.predict_request_body_path("pw-1")
        pred_2 = storage.predict_request_body_path("pw-2")
        txn1 = _make_txn(1, method="POST", post_data='{"a":1}', post_data_file=pred_1)
        txn2 = _make_txn(2, method="POST", post_data='{"a":1}', post_data_file=pred_2)
        ring.upsert("COMPLETED", txn1)
        ring.upsert("COMPLETED", txn2)

        assert worker.submit(
            WriteTask(kind="request_body", payload=("pw-1", req_body, pred_1), estimated_bytes=len(req_body), seq=1)
        ).accepted
        assert worker.submit(
            WriteTask(kind="stage_resource", payload=(1, txn_body, ".json", "application/json"), estimated_bytes=len(txn_body), seq=1)
        ).accepted
        assert worker.submit(
            WriteTask(kind="finalize_transaction", payload=txn1, estimated_bytes=256, seq=1)
        ).accepted

        # Deduplicated second request body resolves to txn1's canonical path.
        assert worker.submit(
            WriteTask(kind="request_body", payload=("pw-2", req_body, pred_2), estimated_bytes=len(req_body), seq=2)
        ).accepted
        assert worker.submit(
            WriteTask(kind="stage_resource", payload=(2, txn_body, ".json", "application/json"), estimated_bytes=len(txn_body), seq=2)
        ).accepted
        assert worker.submit(
            WriteTask(kind="finalize_transaction", payload=txn2, estimated_bytes=256, seq=2)
        ).accepted

        assert _wait_until(lambda: len(received) == 2)
    finally:
        worker.drain_and_stop(timeout=3.0)
        storage.close_handles()

    assert cond_held_in_cb == [False, False]
    expected_keys = {"sequence", "resource", "body_status", "post_data_file", "request_body_status"}
    assert set(received[0].keys()) == expected_keys
    assert set(received[1].keys()) == expected_keys
    assert "post_data" not in received[0]

    entry1 = ring.get(1)
    entry2 = ring.get(2)
    assert entry1["finalized"] is True
    assert entry1["body_status"] == BodyStatus.SAVED.value
    assert entry1["resource"]["size"] == len(txn_body)
    assert entry1["body_size"] == len(txn_body)
    assert "post_data" not in entry1
    assert entry2["post_data_file"] == entry1["post_data_file"]


@pytest.mark.unit
def test_persistence_worker_callback_exception_does_not_kill_worker(
    tmp_path: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
):
    storage = StorageManager(str(tmp_path / "captures"))
    calls: List[int] = []

    def _boom_then_ok(meta: dict) -> None:
        calls.append(meta["sequence"])
        if meta["sequence"] == 1:
            raise RuntimeError("boom callback")

    worker = PersistenceWorker(storage, on_txn_finalized=_boom_then_ok)
    worker.start()
    try:
        with caplog.at_level(logging.DEBUG, logger="persistence_worker"):
            assert worker.submit(
                WriteTask(kind="finalize_transaction", payload=_make_txn(1), estimated_bytes=128, seq=1)
            ).accepted
            assert worker.submit(
                WriteTask(kind="finalize_transaction", payload=_make_txn(2), estimated_bytes=128, seq=2)
            ).accepted
            assert _wait_until(lambda: calls == [1, 2])
            assert worker.is_alive()
    finally:
        worker.drain_and_stop(timeout=3.0)
        storage.close_handles()

    assert "boom callback" in caplog.text
    assert storage.has_required_write_failure is False


@pytest.mark.unit
def test_put_control_preserves_terminal_states():
    import queue

    q: queue.Queue = queue.Queue(maxsize=2)
    _put_control(q, {"type": "STATE", "state": "STARTING"})
    _put_control(q, {"type": "STATE", "state": "READY"})
    _put_control(q, {"type": "STATE", "state": "RECORDING_STOPPED"})

    items = [q.get_nowait()["state"], q.get_nowait()["state"]]
    assert "RECORDING_STOPPED" in items
    assert "RECORDING_STOPPED" in TERMINAL_CONTROL_STATES
