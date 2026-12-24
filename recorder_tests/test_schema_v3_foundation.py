"""Phase 6 tests: Schema v3 contract, v2.0 capability defaults, lazy creation,
and generic PersistenceWorker stream_jsonl / stream_artifact helpers.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import pytest

from config import AppConfig
from models import (
    SCHEMA_VERSION,
    TransactionState,
    validate_schema_version,
)
from persistence_worker import PersistenceWorker, WriteTask
from storage import StorageManager


_EXPECTED_V2_CAPABILITY_KEYS = (
    "console",
    "dialogs",
    "web_storage",
    "indexeddb",
    "cache_storage",
    "cookies_live",
    "sse",
    "workers",
    "messaging",
    "webrtc",
    "screenshots",
    "timing",
    "env_metadata",
    "tls_security",
)

_V2_MANIFEST_FILES = (
    "console.jsonl",
    "dialogs.jsonl",
    "web_storage.jsonl",
    "indexeddb.jsonl",
    "cache_storage.jsonl",
    "cookies.jsonl",
    "sse.jsonl",
    "messaging.jsonl",
    "webrtc.jsonl",
    "screenshots.jsonl",
    "timing.jsonl",
    "workers.jsonl",
)


def _make_txn(seq: int = 1) -> TransactionState:
    return TransactionState(
        id=f"tx-{seq}",
        sequence=seq,
        url=f"http://example.test/{seq}",
        method="GET",
        request_headers={},
        request_time="2026-12-24T12:00:00.000",
        resource_type="document",
        page_id="page-001",
        frame_id="main",
        frame_url=f"http://example.test/{seq}",
        status=200,
        completed=True,
    )


@pytest.mark.unit
def test_schema_version_3_emitted_and_validation_range() -> None:
    assert SCHEMA_VERSION == 3
    assert validate_schema_version({})[0] == 1
    assert validate_schema_version({"schema_version": None})[0] == 1
    assert validate_schema_version({"schema_version": 1}) == (1, None)
    assert validate_schema_version({"schema_version": 2}) == (2, None)
    assert validate_schema_version({"schema_version": 3}) == (3, None)
    for bad in (0, -1, 4, 99, "3", True, False, 3.0):
        with pytest.raises(ValueError):
            validate_schema_version({"schema_version": bad})


@pytest.mark.unit
def test_session_capabilities_and_lazy_creation(isolated_capture_dir: str) -> None:
    storage = StorageManager(isolated_capture_dir)
    try:
        session = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))
        assert session["schema_version"] == 3
        caps = session["capabilities"]
        for key in _EXPECTED_V2_CAPABILITY_KEYS:
            assert key in caps
            assert caps[key] == "not_implemented"

        # Lazy creation: no v2.0 JSONL files or subdirs exist before first write
        cap_path = Path(storage.capture_dir)
        for name in _V2_MANIFEST_FILES:
            assert not (cap_path / name).exists(), f"{name} should be created lazily"
        assert not (cap_path / "screenshots").exists()
        assert not (cap_path / "indexeddb").exists()

        res = storage.finalize_transaction(_make_txn(1))
        assert res.ok is True
        storage.flush_handles()
        row = json.loads(Path(storage.manifest_path).read_text(encoding="utf-8").strip())
        assert row["schema_version"] == 3
    finally:
        storage.close_handles()


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_name",
    ["", "../evil.jsonl", "sub/file.jsonl", "sub\\file.jsonl", "console.txt", "a\x00.jsonl", ".."],
)
def test_append_stream_jsonl_rejects_unsafe_filenames(
    isolated_capture_dir: str,
    bad_name: str,
) -> None:
    storage = StorageManager(isolated_capture_dir)
    try:
        res = storage.append_stream_jsonl("console", bad_name, {"sequence": 1}, required=False)
        assert res.ok is False
        assert storage.has_required_write_failure is False
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_save_stream_artifact_writes_atomically_with_sha256(isolated_capture_dir: str) -> None:
    storage = StorageManager(isolated_capture_dir)
    try:
        payload = b"\x89PNG\r\n\x1a\nfake-shot"
        res = storage.save_stream_artifact("screenshots", "shot_001.png", payload, required=False)
        assert res.ok is True
        assert res.path == "screenshots/shot_001.png"
        assert res.bytes_written == len(payload)
        assert res.sha256 == hashlib.sha256(payload).hexdigest()

        saved = Path(storage.capture_dir) / "screenshots" / "shot_001.png"
        assert saved.read_bytes() == payload
        assert not saved.with_suffix(".png.tmp").exists()
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_worker_stream_artifact_causal_and_failure_never_dangles(
    isolated_capture_dir: str,
    monkeypatch,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    # Successful artifact writes file before manifest row with populated path_field
    ok_task = WriteTask(
        kind="stream_artifact",
        payload=(
            "screenshots",
            "screenshots",
            "000001.png",
            b"PNGOK",
            "screenshots.jsonl",
            {"sequence": 1, "file_path": "pending"},
            "file_path",
        ),
        estimated_bytes=5,
        required=False,
    )
    assert worker.submit(ok_task).accepted is True
    assert worker.flush(timeout=5.0) is True

    # Failing artifact clears path_field so manifest row never dangles
    def _boom(subdir: str, artifact_name: str, raw_bytes: bytes, *, required: bool = True):
        raise OSError("simulated disk error")

    monkeypatch.setattr(storage, "save_stream_artifact", _boom)
    fail_task = WriteTask(
        kind="stream_artifact",
        payload=(
            "screenshots",
            "screenshots",
            "000002.png",
            b"PNGFAIL",
            "screenshots.jsonl",
            {"sequence": 2, "file_path": "should-clear"},
            "file_path",
        ),
        estimated_bytes=7,
        required=False,
    )
    assert worker.submit(fail_task).accepted is True

    assert worker.drain_and_stop(timeout=5.0) is True
    assert storage.has_required_write_failure is False

    rows = [
        json.loads(line)
        for line in (Path(storage.capture_dir) / "screenshots.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 2
    assert rows[0]["file_path"] == "screenshots/000001.png"
    assert (Path(storage.capture_dir) / rows[0]["file_path"]).read_bytes() == b"PNGOK"
    assert rows[1]["file_path"] is None


@pytest.mark.unit
def test_worker_non_required_stream_drop_counters_protect_required_status(
    isolated_capture_dir: str,
) -> None:
    cfg = AppConfig(max_persist_queue_items=2, max_persist_queue_bytes=8)
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    # Do NOT start worker so TOO_LARGE triggers cleanly via submit()
    res = worker.submit(
        WriteTask(
            kind="stream_artifact",
            payload=(
                "screenshots",
                "screenshots",
                "huge.png",
                b"0123456789ABCDEF",
                "screenshots.jsonl",
                {"sequence": 1, "file_path": None},
                "file_path",
            ),
            estimated_bytes=16,
            required=False,
        ),
        block_timeout=0.0,
    )
    assert res.accepted is False
    assert res.reason == "TOO_LARGE"
    metrics = worker.get_metrics()
    assert metrics["dropped_stream_events"] == {"screenshots": 1}
    assert storage.has_required_write_failure is False

    worker.drain_and_stop(timeout=2.0)
    storage.write_session_info()
    session = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))
    assert session["runtime_metrics"]["dropped_stream_events"] == {"screenshots": 1}
    storage.close_handles()


@pytest.mark.unit
def test_worker_required_stream_jsonl_failure_flips_finalize_error(
    isolated_capture_dir: str,
) -> None:
    cfg = AppConfig()
    storage = StorageManager(isolated_capture_dir, cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()

    bad_task = WriteTask(
        kind="stream_jsonl",
        payload=("sse", "../escape.jsonl", {"sequence": 1}),
        estimated_bytes=32,
        required=True,
    )
    assert worker.submit(bad_task).accepted is True
    assert worker.drain_and_stop(timeout=5.0) is True
    assert storage.has_required_write_failure is True
    res = storage.finalize()
    assert res.ok is False
    assert res.session_status == "FAILED_STORAGE"
