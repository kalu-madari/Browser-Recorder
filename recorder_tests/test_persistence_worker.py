"""Unit tests for PersistenceWorker causal ordering, backpressure, crash latching, and storage chunking."""

import hashlib
import json
from pathlib import Path

import pytest

from config import AppConfig
from models import BodyStatus, TransactionState
from persistence_worker import PersistenceWorker, WriteTask
from storage import StorageManager


pytestmark = pytest.mark.unit


def _make_txn(seq: int = 1, *, body_status: str = BodyStatus.PENDING.value, post_data_file=None, post_data_sha256=None) -> TransactionState:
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
