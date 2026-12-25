"""Unit tests for PersistenceWorker causal ordering, backpressure, crash latching, and storage chunking."""

import hashlib
import json
from pathlib import Path
import threading
import time

import pytest

from config import AppConfig
from models import (
    BodyStatus,
    StorageWriteResult,
    TransactionState,
    WebSocketFrame,
    WebSocketState,
)
from persistence_worker import PersistenceWorker, WriteTask
from replay.loader import RecordingLoader
from storage import StorageManager, _write_bytes_atomic_chunked


pytestmark = pytest.mark.unit


def _make_txn(
    seq: int = 1,
    *,
    body_status: str = BodyStatus.PENDING.value,
    post_data_file=None,
    post_data_sha256=None,
) -> TransactionState:
    return TransactionState(
        id=f"req-{seq}",
        sequence=seq,
        url=f"http://example.com/item/{seq}",
        method="POST" if post_data_file or post_data_sha256 else "GET",
        request_headers={"accept": "*/*"},
        request_time="2026-01-01T00:00:00Z",
        resource_type="fetch",
        page_id="page-1",
        frame_id="frame-1",
        frame_url="http://example.com/",
        response_time="2026-01-01T00:00:01Z",
        status=200,
        status_text="OK",
        content_type="application/octet-stream",
        completed=True,
        completion_time="2026-01-01T00:00:01Z",
        body_status=body_status,
        post_data_file=post_data_file,
        post_data_sha256=post_data_sha256,
    )


def _make_ws_state(ws_id: str = "ws-1") -> WebSocketState:
    return WebSocketState(
        id=ws_id,
        page_id="page-1",
        url="ws://example.com/socket",
        created_time="2026-01-01T00:00:00Z",
    )


def _make_ws_frame(ws_id: str = "ws-1", seq: int = 1, *, payload=None, payload_size: int = 4) -> WebSocketFrame:
    return WebSocketFrame(
        sequence=seq,
        websocket_id=ws_id,
        timestamp="2026-01-01T00:00:01Z",
        direction="received",
        payload_type="binary",
        payload_size=payload_size,
        payload=payload,
    )


def test_causal_resource_before_manifest(isolated_capture_dir: str) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    body = b"hello async persistence world!" * 10
    expected_sha = hashlib.sha256(body).hexdigest()

    r1 = worker.submit(
        WriteTask(
            kind="stage_resource",
            payload=(1, body, ".bin", "application/custom"),
            estimated_bytes=len(body),
            required=False,
            seq=1,
        )
    )
    assert r1.accepted is True

    txn = _make_txn(seq=1)
    r2 = worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn,
            estimated_bytes=512,
            required=True,
            seq=1,
        )
    )
    assert r2.accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    fin = storage.finalize()
    assert fin.ok is True

    res_path = Path(storage.capture_dir) / "resources" / "000001.bin"
    assert res_path.is_file()
    assert res_path.read_bytes() == body

    lines = Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["body_status"] == BodyStatus.SAVED.value
    assert rec["resource"] is not None
    assert rec["resource"]["file_path"] == "resources/000001.bin"
    assert rec["resource"]["size"] == len(body)
    assert rec["resource"]["sha256"] == expected_sha
    assert rec["resource"]["mime_type"] == "application/custom"


def test_request_body_failure_clears_dangling_post_data_file(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    raw_post = b"binary-post-payload"
    post_sha = hashlib.sha256(raw_post).hexdigest()
    predicted_path = storage.predict_request_body_path("pw-1")

    def _failing_save_req_body(req_id: str, body: bytes) -> StorageWriteResult:
        return storage.record_write_failure(
            f"simulated disk error for {req_id}",
            path=predicted_path,
            required=True,
        )

    monkeypatch.setattr(storage, "save_request_body", _failing_save_req_body)

    assert worker.submit(
        WriteTask(
            kind="request_body",
            payload=("pw-1", raw_post, predicted_path),
            estimated_bytes=len(raw_post),
            required=False,
        )
    ).accepted is True

    txn = _make_txn(
        seq=1,
        body_status=BodyStatus.EMPTY.value,
        post_data_file=predicted_path,
        post_data_sha256=post_sha,
    )
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn,
            estimated_bytes=256,
            required=True,
            seq=1,
        )
    ).accepted is True

    # Also verify mark_req_body_overflow reconciles dangling post_data_file
    overflow_path = storage.predict_request_body_path("pw-2")
    worker.mark_req_body_overflow(overflow_path)
    txn2 = _make_txn(
        seq=2,
        body_status=BodyStatus.EMPTY.value,
        post_data_file=overflow_path,
        post_data_sha256="abc123",
    )
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn2,
            estimated_bytes=256,
            required=True,
            seq=2,
        )
    ).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    assert storage.has_required_write_failure is True

    lines = [json.loads(line) for line in Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2

    rec1 = lines[0]
    assert rec1["post_data_file"] is None
    assert rec1["post_data_truncated"] is True
    assert rec1["request_body_status"] == BodyStatus.FAILED_WRITE.value
    # Full bytes were hashed before write failure, so post_data_sha256 stays preserved
    assert rec1["post_data_sha256"] == post_sha

    rec2 = lines[1]
    assert rec2["post_data_file"] is None
    assert rec2["post_data_truncated"] is True
    assert rec2["request_body_status"] == BodyStatus.SKIPPED_QUEUE_OVERFLOW.value
    assert rec2["post_data_sha256"] == "abc123"


def test_ws_frame_atomic_payload_failure_never_dangles(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    def _failing_ws_frame(ws_id: str, seq: int, payload: bytes, is_text: bool) -> StorageWriteResult:
        return storage.record_write_failure(
            f"simulated ws frame write failure {ws_id}/{seq}",
            path=f"websocket/{ws_id}/{seq:06d}.bin",
            required=True,
        )

    monkeypatch.setattr(storage, "save_websocket_frame", _failing_ws_frame)

    ws_state = _make_ws_state("ws-fail")
    frame = _make_ws_frame("ws-fail", 1, payload="should-clear", payload_size=12)

    assert worker.submit(
        WriteTask(kind="ws_state", payload=ws_state, estimated_bytes=256, required=True)
    ).accepted is True
    assert worker.submit(
        WriteTask(
            kind="ws_frame",
            payload=(ws_state, frame, b"0123456789ab", False),
            estimated_bytes=12,
            required=False,
        )
    ).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    assert storage.has_required_write_failure is True

    rows = [json.loads(line) for line in Path(storage.websocket_jsonl_path).read_text(encoding="utf-8").splitlines()]
    frame_rows = [r for r in rows if r.get("type") == "frame"]
    assert len(frame_rows) == 1
    assert frame_rows[0]["payload_file"] is None
    assert frame_rows[0]["payload"] is None


@pytest.mark.parametrize(
    "terminal_status",
    [
        BodyStatus.EMPTY.value,
        BodyStatus.NOT_APPLICABLE.value,
        BodyStatus.SKIPPED_DISABLED.value,
        BodyStatus.SKIPPED_TOO_LARGE.value,
        BodyStatus.SKIPPED_QUEUE_OVERFLOW.value,
        BodyStatus.UNAVAILABLE.value,
    ],
)
def test_stage_resource_preserves_explicit_terminal_body_status(
    isolated_capture_dir: str,
    terminal_status: str,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    assert worker.submit(
        WriteTask(
            kind="stage_resource",
            payload=(1, b"ignored-by-explicit-status", ".bin", "application/octet-stream"),
            estimated_bytes=26,
            required=False,
            seq=1,
        )
    ).accepted is True
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=_make_txn(seq=1, body_status=terminal_status),
            estimated_bytes=256,
            required=True,
            seq=1,
        )
    ).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    rec = json.loads(Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()[0])
    assert rec["body_status"] == terminal_status
    assert rec["resource"] is None


def test_item_and_byte_budgets_reject_without_oom(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig(max_persist_queue_items=2, max_persist_queue_bytes=100)
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)

    entered = threading.Event()
    release = threading.Event()
    real_save_nav = storage.save_navigation_record

    def _blocking_nav(record):
        entered.set()
        release.wait(timeout=5.0)
        return real_save_nav(record)

    monkeypatch.setattr(storage, "save_navigation_record", _blocking_nav)
    worker.start()

    # 1. Single oversized binary payload rejected immediately without waiting
    t0 = time.monotonic()
    too_large = worker.submit(
        WriteTask(
            kind="stage_resource",
            payload=(99, b"x" * 101, ".bin", "application/octet-stream"),
            estimated_bytes=101,
            required=False,
            seq=99,
        ),
        block_timeout=2.0,
    )
    elapsed = time.monotonic() - t0
    assert too_large.accepted is False
    assert too_large.reason == "TOO_LARGE"
    assert elapsed < 0.5
    assert worker.get_metrics()["dropped_bodies"] == 1

    # 2. Block consumer on one navigation task
    from models import NavigationRecord

    nav = NavigationRecord(
        navigation_id="n1",
        page_id="p1",
        frame_id="f1",
        timestamp="2026-01-01T00:00:00Z",
        from_url=None,
        to_url="http://example.com/",
        type="main",
        reason="goto",
        status=200,
        success=True,
        document_request_sequence=None,
        dom_snapshot_id=None,
    )
    assert worker.submit(WriteTask(kind="navigation", payload=nav, estimated_bytes=10, required=True)).accepted is True
    assert entered.wait(timeout=2.0)

    # 3. Fill queue to max_items=2
    assert worker.submit(
        WriteTask(kind="stage_resource", payload=(1, b"a" * 20, ".bin", "text/plain"), estimated_bytes=20, required=False, seq=1)
    ).accepted is True
    assert worker.submit(
        WriteTask(kind="stage_resource", payload=(2, b"b" * 20, ".bin", "text/plain"), estimated_bytes=20, required=False, seq=2)
    ).accepted is True

    # 4. Binary overflow on item limit
    overflow_res = worker.submit(
        WriteTask(kind="stage_resource", payload=(3, b"c" * 20, ".bin", "text/plain"), estimated_bytes=20, required=False, seq=3),
        block_timeout=0.05,
    )
    assert overflow_res.accepted is False
    assert overflow_res.reason == "QUEUE_OVERFLOW"
    assert worker.get_metrics()["dropped_bodies"] == 2

    # 5. WS binary frame overflow increments dropped_ws_frames
    ws_state = _make_ws_state("ws-ovf")
    ws_frame = _make_ws_frame("ws-ovf", 1, payload_size=20)
    ws_overflow = worker.submit(
        WriteTask(kind="ws_frame", payload=(ws_state, ws_frame, b"w" * 20, False), estimated_bytes=20, required=False),
        block_timeout=0.05,
    )
    assert ws_overflow.accepted is False
    assert ws_overflow.reason == "QUEUE_OVERFLOW"
    assert worker.get_metrics()["dropped_ws_frames"] == 1

    # 6. Required metadata task overflow latches required failure outside _cond
    meta_overflow = worker.submit(
        WriteTask(kind="finalize_transaction", payload=_make_txn(seq=10), estimated_bytes=50, required=True, seq=10),
        block_timeout=0.05,
    )
    assert meta_overflow.accepted is False
    assert meta_overflow.reason == "QUEUE_OVERFLOW"
    assert worker.get_metrics()["dropped_tasks"] == 1
    assert storage.has_required_write_failure is True

    release.set()
    assert worker.drain_and_stop(timeout=5.0) is True


def test_worker_exception_continues_draining_and_latches_required_error(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    real_finalize = storage.finalize_transaction
    calls = []

    def _flaky_finalize(txn: TransactionState):
        calls.append(txn.sequence)
        if txn.sequence == 1:
            raise RuntimeError("boom on txn 1")
        return real_finalize(txn)

    monkeypatch.setattr(storage, "finalize_transaction", _flaky_finalize)
    worker.start()

    assert worker.submit(
        WriteTask(kind="finalize_transaction", payload=_make_txn(seq=1), estimated_bytes=128, required=True, seq=1)
    ).accepted is True
    assert worker.submit(
        WriteTask(kind="finalize_transaction", payload=_make_txn(seq=2), estimated_bytes=128, required=True, seq=2)
    ).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    assert calls == [1, 2]
    assert storage.has_required_write_failure is True
    assert any("boom on txn 1" in e for e in storage.storage_errors)

    lines = Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["sequence"] == 2


def test_worker_crash_and_drain_timeout_latch_failure_and_wake_flush(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    # Part A: fatal BaseException wakes waiting flush() and rejects future submits
    cfg = AppConfig()
    storage1 = StorageManager(isolated_capture_dir, cfg=cfg)
    worker1 = PersistenceWorker(storage1, cfg=cfg)
    real_execute = worker1._execute_task
    crash_gate = threading.Event()

    def _fatal_execute(task: WriteTask):
        if task.kind == "navigation":
            crash_gate.wait(timeout=2.0)
            raise SystemExit("simulated fatal crash")
        return real_execute(task)

    monkeypatch.setattr(worker1, "_execute_task", _fatal_execute)
    worker1.start()

    assert worker1.submit(
        WriteTask(kind="navigation", payload="dummy", estimated_bytes=16, required=True)
    ).accepted is True

    flush_result = []

    def _run_flush():
        flush_result.append(worker1.flush(timeout=5.0))

    flusher = threading.Thread(target=_run_flush)
    flusher.start()
    time.sleep(0.05)
    crash_gate.set()
    flusher.join(timeout=5.0)

    assert flusher.is_alive() is False
    assert flush_result == [False]
    assert storage1.has_required_write_failure is True
    assert any("fatal crash" in e for e in storage1.storage_errors)

    after_crash = worker1.submit(
        WriteTask(kind="finalize_transaction", payload=_make_txn(seq=1), estimated_bytes=64, required=True)
    )
    assert after_crash.accepted is False
    assert after_crash.reason == "WORKER_CRASHED"
    assert worker1.drain_and_stop(timeout=2.0) is False

    # Part B: wedged task triggers drain_and_stop(timeout=0.1) returning False and latching failure
    storage2 = StorageManager(isolated_capture_dir, cfg=cfg)
    worker2 = PersistenceWorker(storage2, cfg=cfg)
    wedge_release = threading.Event()
    entered = threading.Event()

    def _wedged_nav(record):
        entered.set()
        wedge_release.wait(timeout=5.0)
        return StorageWriteResult(ok=True, path="navigation.jsonl", required=True)

    monkeypatch.setattr(storage2, "save_navigation_record", _wedged_nav)
    worker2.start()

    assert worker2.submit(
        WriteTask(kind="navigation", payload="wedged", estimated_bytes=16, required=True)
    ).accepted is True
    assert entered.wait(timeout=2.0)

    assert worker2.drain_and_stop(timeout=0.1) is False
    assert storage2.has_required_write_failure is True
    assert any("did not drain" in e for e in storage2.storage_errors)

    wedge_release.set()
    assert worker2.drain_and_stop(timeout=5.0) is True


def test_chunked_atomic_write_and_lazy_handles(isolated_capture_dir: str) -> None:
    cfg = AppConfig(max_request_body_size=16, max_ws_frame_size=16)
    storage = StorageManager(isolated_capture_dir, cfg=cfg)

    # Lazy handles: nothing opened yet in init_files()
    assert storage._open_handles == {}

    # Multi-chunk (>200 KiB) atomic write matches hashlib.sha256 and leaves no .tmp files
    big_data = bytes((i * 37) % 256 for i in range(210 * 1024 + 13))
    target = Path(storage.resources_dir) / "chunked.bin"
    size, digest = _write_bytes_atomic_chunked(str(target), big_data, chunk_size=65536)
    assert size == len(big_data)
    assert digest == hashlib.sha256(big_data).hexdigest()
    assert target.read_bytes() == big_data
    assert list(Path(storage.resources_dir).glob("*.tmp")) == []

    # Policy size guards are non-required skips
    req_skip = storage.save_request_body("req-big", b"x" * 17)
    assert req_skip.ok is False
    assert req_skip.required is False
    assert req_skip.error == "exceeded max_request_body_size"

    ws_skip = storage.save_websocket_frame("ws-big", 1, b"y" * 17, False)
    assert ws_skip.ok is False
    assert ws_skip.required is False
    assert ws_skip.error == "exceeded max_ws_frame_size"
    assert storage.has_required_write_failure is False
    assert storage.storage_errors == []

    # Write buffered row, verify flush_handles & close_handles persist everything and runtime_metrics lands in session.json
    storage.finalize_transaction(_make_txn(seq=1, body_status=BodyStatus.EMPTY.value))
    assert storage.manifest_path in storage._open_handles
    assert storage.flush_handles().ok is True
    assert len(Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()) == 1

    storage.update_runtime_metrics({"dropped_bodies": 3, "completed_tasks": 7})
    fin = storage.finalize()
    assert fin.ok is True
    assert storage._open_handles == {}

    session_data = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))
    assert session_data["runtime_metrics"]["dropped_bodies"] == 3
    assert session_data["runtime_metrics"]["completed_tasks"] == 7
    log_text = Path(storage.network_log_path).read_text(encoding="utf-8")
    assert "dropped_bodies: 3" in log_text


def test_periodic_flush_and_self_deadlock_guard(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)

    guard_results = {}
    flush_calls = []
    real_flush_handles = storage.flush_handles

    def _counting_flush():
        flush_calls.append(time.monotonic())
        return real_flush_handles()

    def _self_calling_nav(record):
        guard_results["flush"] = worker.flush(timeout=1.0)
        guard_results["drain"] = worker.drain_and_stop(timeout=1.0)
        return StorageWriteResult(ok=True, path="navigation.jsonl", required=True)

    monkeypatch.setattr(storage, "flush_handles", _counting_flush)
    monkeypatch.setattr(storage, "save_navigation_record", _self_calling_nav)

    worker.start()
    assert worker.submit(
        WriteTask(kind="navigation", payload="self-check", estimated_bytes=16, required=True)
    ).accepted is True
    assert worker.flush(timeout=5.0) is True
    assert guard_results == {"flush": False, "drain": False}

    # Submit >256 tasks to verify periodic batch flush triggers before drain
    before = len(flush_calls)
    for i in range(1, 265):
        assert worker.submit(
            WriteTask(
                kind="finalize_transaction",
                payload=_make_txn(seq=i, body_status=BodyStatus.EMPTY.value),
                estimated_bytes=64,
                required=True,
                seq=i,
            )
        ).accepted is True
    assert worker.drain_and_stop(timeout=10.0) is True
    assert len(flush_calls) >= before + 2
    assert len(Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()) == 264


def test_request_body_dedup_rewrites_manifest_post_data_file(
    isolated_capture_dir: str,
) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    raw_post = b'{"action":"submit","token":"abc123"}' * 4
    post_sha = hashlib.sha256(raw_post).hexdigest()
    pred_1 = storage.predict_request_body_path("pw-1")
    pred_2 = storage.predict_request_body_path("pw-2")
    assert pred_1 != pred_2

    assert worker.submit(
        WriteTask(
            kind="request_body",
            payload=("pw-1", raw_post, pred_1),
            estimated_bytes=len(raw_post),
            required=False,
        )
    ).accepted is True
    txn1 = _make_txn(
        seq=1,
        body_status=BodyStatus.EMPTY.value,
        post_data_file=pred_1,
        post_data_sha256=post_sha,
    )
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn1,
            estimated_bytes=256,
            required=True,
            seq=1,
        )
    ).accepted is True

    assert worker.submit(
        WriteTask(
            kind="request_body",
            payload=("pw-2", raw_post, pred_2),
            estimated_bytes=len(raw_post),
            required=False,
        )
    ).accepted is True
    txn2 = _make_txn(
        seq=2,
        body_status=BodyStatus.EMPTY.value,
        post_data_file=pred_2,
        post_data_sha256=post_sha,
    )
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn2,
            estimated_bytes=256,
            required=True,
            seq=2,
        )
    ).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    assert worker._req_body_resolved_paths == {}
    assert storage.finalize().ok is True

    req_files = sorted(p.name for p in Path(storage.request_bodies_dir).iterdir() if p.is_file())
    assert len(req_files) == 1
    assert req_files == [Path(pred_1).name]

    manifest_rows = [
        json.loads(line)
        for line in Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(manifest_rows) == 2
    assert manifest_rows[0]["post_data_file"] == pred_1
    assert manifest_rows[1]["post_data_file"] == pred_1
    assert manifest_rows[0]["post_data_sha256"] == post_sha
    assert manifest_rows[1]["post_data_sha256"] == post_sha

    loader = RecordingLoader(storage.capture_dir)
    loaded_txns = list(loader.iter_transactions())
    assert len(loaded_txns) == 2
    assert loader.load_request_body(loaded_txns[0]) == raw_post
    assert loader.load_request_body(loaded_txns[1]) == raw_post

    session = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))
    metrics = session["runtime_metrics"]
    assert metrics["dedup_hits"] == 1
    assert metrics["dedup_bytes_saved"] == len(raw_post)


def test_request_body_dedup_failure_still_clears_post_data_file(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    raw_post = b"dedup-fail-payload"
    post_sha = hashlib.sha256(raw_post).hexdigest()
    predicted_path = storage.predict_request_body_path("pw-fail")

    def _failing_save_req_body(req_id: str, body: bytes) -> StorageWriteResult:
        return storage.record_write_failure(
            f"simulated disk error for {req_id}",
            path=predicted_path,
            required=True,
        )

    monkeypatch.setattr(storage, "save_request_body", _failing_save_req_body)

    assert worker.submit(
        WriteTask(
            kind="request_body",
            payload=("pw-fail", raw_post, predicted_path),
            estimated_bytes=len(raw_post),
            required=False,
        )
    ).accepted is True
    txn = _make_txn(
        seq=1,
        body_status=BodyStatus.EMPTY.value,
        post_data_file=predicted_path,
        post_data_sha256=post_sha,
    )
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn,
            estimated_bytes=256,
            required=True,
            seq=1,
        )
    ).accepted is True

    # Flush before restoring save_request_body and lowering max_request_body_size
    assert worker.flush(timeout=5.0) is True
    assert worker._req_body_resolved_paths == {}

    # Also test oversize (required=False) with enable_dedup=True clears post_data_file
    cfg.max_request_body_size = 4
    oversize_path = storage.predict_request_body_path("pw-big")
    monkeypatch.undo()
    assert worker.submit(
        WriteTask(
            kind="request_body",
            payload=("pw-big", b"12345678", oversize_path),
            estimated_bytes=8,
            required=False,
        )
    ).accepted is True
    txn2 = _make_txn(
        seq=2,
        body_status=BodyStatus.EMPTY.value,
        post_data_file=oversize_path,
        post_data_sha256=hashlib.sha256(b"12345678").hexdigest(),
    )
    assert worker.submit(
        WriteTask(
            kind="finalize_transaction",
            payload=txn2,
            estimated_bytes=256,
            required=True,
            seq=2,
        )
    ).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    assert worker._req_body_resolved_paths == {}
    assert storage.has_required_write_failure is True

    lines = [
        json.loads(line)
        for line in Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(lines) == 2
    assert lines[0]["post_data_file"] is None
    assert lines[0]["post_data_truncated"] is True
    assert lines[0]["request_body_status"] == BodyStatus.FAILED_WRITE.value
    assert lines[1]["post_data_file"] is None
    assert lines[1]["post_data_truncated"] is True
    assert lines[1]["request_body_status"] == BodyStatus.SKIPPED_TOO_LARGE.value
