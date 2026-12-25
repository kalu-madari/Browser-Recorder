"""Unit and compatibility tests for Phase 14 content-addressed deduplication."""

import base64
import hashlib
import json
import os
from pathlib import Path
from unittest import mock

import pytest

import config as config_mod
from config import AppConfig
from har_exporter import build_har_dict, export_capture_to_har
from models import TransactionState, WebSocketFrame, WebSocketState
from persistence_worker import PersistenceWorker, WriteTask
from replay.loader import RecordingLoader
import storage as storage_mod
from storage import StorageManager


_REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_txn(seq: int, url: str, mime_type: str = "application/javascript") -> TransactionState:
    return TransactionState(
        id=f"req-{seq}",
        sequence=seq,
        url=url,
        method="GET",
        request_headers={"Accept": "*/*"},
        request_time=f"2026-12-24T10:00:0{seq}.000000",
        resource_type="script" if "javascript" in mime_type else "stylesheet",
        page_id="page-1",
        frame_id="frame-1",
        frame_url="https://example.test/",
        response_time=f"2026-12-24T10:00:0{seq}.100000",
        status=200,
        status_text="OK",
        response_headers={"Content-Type": mime_type},
        content_type=mime_type,
        completed=True,
        completion_time=f"2026-12-24T10:00:0{seq}.200000",
    )


def _snapshot_tree(root: Path) -> dict[str, tuple[int, str]]:
    snap: dict[str, tuple[int, str]] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            data = p.read_bytes()
            snap[p.relative_to(root).as_posix()] = (
                len(data),
                hashlib.sha256(data).hexdigest(),
            )
    return snap


@pytest.mark.unit
def test_resources_dedup_by_sha256_skips_disk_io_on_hit(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        payload = b"console.log('shared payload');" * 10
        expected_sha = hashlib.sha256(payload).hexdigest()

        r1 = storage.save_resource(1, payload, ".js")
        assert r1.ok and r1.path == "resources/000001.js"
        assert r1.bytes_written == len(payload)
        assert r1.sha256 == expected_sha

        with mock.patch.object(
            storage_mod,
            "_write_bytes_atomic_chunked",
            wraps=storage_mod._write_bytes_atomic_chunked,
        ) as spy_write:
            r2 = storage.save_resource(2, payload, ".css")
            assert spy_write.call_count == 0

        assert r2.ok
        assert r2.path == r1.path
        assert r2.bytes_written == len(payload)
        assert r2.sha256 == expected_sha
        assert os.listdir(storage.resources_dir) == ["000001.js"]
        assert not list(Path(storage.resources_dir).glob("*.tmp"))

        storage.write_session_info()
        session = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))
        metrics = session["runtime_metrics"]
        assert metrics["dedup_hits"] == 1
        assert metrics["dedup_bytes_saved"] == len(payload)
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_persistence_worker_preserves_sanitized_ext_and_logical_stats(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()
    try:
        body = b"/* shared text */" * 4

        t1 = _make_txn(1, "https://example.test/app.js", "application/javascript")
        t2 = _make_txn(2, "https://example.test/app.css", "text/css")
        t3 = _make_txn(3, "https://example.test/fallback.bin", "application/octet-stream")

        assert worker.submit(
            WriteTask("stage_resource", (1, body, ".js", "application/javascript"), len(body), seq=1)
        ).accepted
        assert worker.submit(WriteTask("finalize_transaction", t1, 0, seq=1)).accepted

        assert worker.submit(
            WriteTask("stage_resource", (2, body, ".css", "text/css"), len(body), seq=2)
        ).accepted
        assert worker.submit(WriteTask("finalize_transaction", t2, 0, seq=2)).accepted

        # Empty/unsafe extension falls back to saved path's extension (.js)
        assert worker.submit(
            WriteTask("stage_resource", (3, body, "../bad", "application/octet-stream"), len(body), seq=3)
        ).accepted
        assert worker.submit(WriteTask("finalize_transaction", t3, 0, seq=3)).accepted

        assert worker.drain_and_stop(timeout=5.0)
        storage.finalize()

        manifest_rows = [
            json.loads(line)
            for line in Path(storage.manifest_path).read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(manifest_rows) == 3
        assert manifest_rows[0]["resource"]["file_path"] == "resources/000001.js"
        assert manifest_rows[1]["resource"]["file_path"] == "resources/000001.js"
        assert manifest_rows[2]["resource"]["file_path"] == "resources/000001.js"

        assert manifest_rows[0]["resource"]["extension"] == ".js"
        assert manifest_rows[1]["resource"]["extension"] == ".css"
        assert manifest_rows[2]["resource"]["extension"] == ".js"

        assert os.listdir(storage.resources_dir) == ["000001.js"]

        session = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))
        assert session["stats"]["js"] == 2  # txn 1 + fallback txn 3
        assert session["stats"]["css"] == 1
        assert session["stats"]["bytes_saved"] == len(body) * 3
        assert session["runtime_metrics"]["dedup_hits"] == 2
        assert session["runtime_metrics"]["dedup_bytes_saved"] == len(body) * 2
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_zero_byte_resources_deduplicate_without_bytes_saved(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        empty_sha = hashlib.sha256(b"").hexdigest()
        r1 = storage.save_resource(1, b"", ".txt")
        r2 = storage.save_resource(2, b"", ".js")

        assert r1.ok and r2.ok
        assert r1.path == r2.path == "resources/000001.txt"
        assert r1.bytes_written == 0 and r2.bytes_written == 0
        assert r1.sha256 == empty_sha and r2.sha256 == empty_sha
        assert os.listdir(storage.resources_dir) == ["000001.txt"]

        storage.write_session_info()
        metrics = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))["runtime_metrics"]
        assert metrics["dedup_hits"] == 1
        assert metrics["dedup_bytes_saved"] == 0
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_stream_artifact_dedup_scoped_and_manifest_schema_preserved(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()
    try:
        frame = b"\xff\xd8\xff\xe0FAKEJPEG" * 8
        frame_sha = hashlib.sha256(frame).hexdigest()

        # Screenshots deduplicate within screenshots/
        assert worker.submit(
            WriteTask(
                "stream_artifact",
                (
                    "screenshots",
                    "screenshots",
                    "000001.jpg",
                    frame,
                    "screenshots.jsonl",
                    {"seq": 1, "timestamp": "2026-12-24T10:00:00"},
                    "path",
                ),
                len(frame),
            )
        ).accepted
        assert worker.submit(
            WriteTask(
                "stream_artifact",
                (
                    "screenshots",
                    "screenshots",
                    "000002.jpg",
                    frame,
                    "screenshots.jsonl",
                    {"seq": 2, "timestamp": "2026-12-24T10:00:01"},
                    "path",
                ),
                len(frame),
            )
        ).accepted

        # Screencast deduplicates independently within screencast/
        assert worker.submit(
            WriteTask(
                "stream_artifact",
                (
                    "screencast",
                    "screencast",
                    "000001.jpg",
                    frame,
                    "screencast.jsonl",
                    {"seq": 1, "timestamp": "2026-12-24T10:00:00"},
                    "path",
                ),
                len(frame),
            )
        ).accepted
        assert worker.submit(
            WriteTask(
                "stream_artifact",
                (
                    "screencast",
                    "screencast",
                    "000002.jpg",
                    frame,
                    "screencast.jsonl",
                    {"seq": 2, "timestamp": "2026-12-24T10:00:01"},
                    "path",
                ),
                len(frame),
            )
        ).accepted

        assert worker.drain_and_stop(timeout=5.0)

        # Direct save_stream_artifact return values keep full logical size & sha256
        hit = storage.save_stream_artifact("screenshots", "000003.jpg", frame)
        assert hit.ok and hit.path == "screenshots/000001.jpg"
        assert hit.bytes_written == len(frame)
        assert hit.sha256 == frame_sha

        # Extended stores deduplicate within isolated scopes (Phase 18 DED-04/05/06)
        idb1 = storage.save_stream_artifact("indexeddb", "000001.json", frame)
        idb2 = storage.save_stream_artifact("indexeddb", "000002.json", frame)
        assert idb1.ok and idb2.ok and idb1.path == idb2.path == "indexeddb/000001.json"

        cs1 = storage.save_stream_artifact("cache_storage_bodies", "000001.bin", frame)
        cs2 = storage.save_stream_artifact("cache_storage_bodies", "000002.bin", frame)
        assert cs1.ok and cs2.ok and cs1.path == cs2.path == "cache_storage_bodies/000001.bin"
        assert cs1.path != idb1.path

        req1 = storage.save_request_body("req-1", frame)
        req2 = storage.save_request_body("req-2", frame)
        assert req1.ok and req2.ok and req1.path == req2.path

        ws1 = storage.save_websocket_frame("ws-1", 1, frame, False)
        ws2 = storage.save_websocket_frame("ws-1", 2, frame, False)
        assert ws1.ok and ws2.ok and ws1.path == ws2.path

        assert os.listdir(Path(storage.capture_dir) / "screenshots") == ["000001.jpg"]
        assert os.listdir(Path(storage.capture_dir) / "screencast") == ["000001.jpg"]
        assert os.listdir(Path(storage.capture_dir) / "indexeddb") == ["000001.json"]
        assert os.listdir(Path(storage.capture_dir) / "cache_storage_bodies") == ["000001.bin"]
        assert os.listdir(Path(storage.capture_dir) / "request_bodies") == [Path(req1.path).name]
        assert os.listdir(Path(storage.capture_dir) / "websocket" / "ws-1") == ["000001.bin"]

        # Manifest rows must not contain a 'deduplicated' boolean field (D-08)
        for manifest_name in ("screenshots.jsonl", "screencast.jsonl"):
            rows = [
                json.loads(line)
                for line in (Path(storage.capture_dir) / manifest_name)
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip()
            ]
            assert len(rows) == 2
            assert rows[0]["path"] == rows[1]["path"]
            assert all("deduplicated" not in row for row in rows)

        storage.write_session_info()
        metrics = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))["runtime_metrics"]
        # 2 screenshot hits + 1 screencast + 1 indexeddb + 1 cache_storage_bodies + 1 req + 1 ws
        assert metrics["dedup_hits"] == 7
        assert metrics["dedup_bytes_saved"] == len(frame) * 7
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_missing_file_recovery_for_resources_and_screenshots(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        body = b"recoverable-resource-body"
        r1 = storage.save_resource(1, body, ".js")
        assert r1.ok and r1.path == "resources/000001.js"
        first_abs = Path(storage.capture_dir) / r1.path
        first_abs.unlink()

        r2 = storage.save_resource(2, body, ".js")
        assert r2.ok and r2.path == "resources/000002.js"
        assert (Path(storage.capture_dir) / r2.path).read_bytes() == body

        # Next duplicate reuses the newly recorded file (000002.js)
        r3 = storage.save_resource(3, body, ".js")
        assert r3.ok and r3.path == "resources/000002.js"

        # Screenshot missing-file recovery
        shot = b"recoverable-screenshot-bytes"
        s1 = storage.save_stream_artifact("screenshots", "000001.jpg", shot)
        assert s1.ok and s1.path == "screenshots/000001.jpg"
        (Path(storage.capture_dir) / s1.path).unlink()

        s2 = storage.save_stream_artifact("screenshots", "000002.jpg", shot)
        assert s2.ok and s2.path == "screenshots/000002.jpg"
        assert (Path(storage.capture_dir) / s2.path).read_bytes() == shot

        s3 = storage.save_stream_artifact("screenshots", "000003.jpg", shot)
        assert s3.ok and s3.path == "screenshots/000002.jpg"

        # Symlink target must be rejected and evicted (skip gracefully if OS disallows symlinks)
        outside_file = tmp_path / "outside.bin"
        outside_file.write_bytes(body)
        digest = hashlib.sha256(body).hexdigest()
        symlink_rel = "resources/symlink_target.js"
        symlink_abs = Path(storage.capture_dir) / symlink_rel
        try:
            os.symlink(str(outside_file), str(symlink_abs))
        except (OSError, NotImplementedError):
            pass
        else:
            with storage.lock:
                storage._dedup_resources[digest] = symlink_rel
            r4 = storage.save_resource(4, body, ".js")
            assert r4.ok and r4.path == "resources/000004.js"
            assert (Path(storage.capture_dir) / r4.path).read_bytes() == body

        # Traversal string manually poisoned in cache must be evicted safely
        with storage.lock:
            storage._dedup_resources[digest] = "../outside.bin"
        r5 = storage.save_resource(5, body, ".js")
        assert r5.ok and r5.path == "resources/000005.js"
        assert (Path(storage.capture_dir) / r5.path).read_bytes() == body
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_enable_dedup_false_and_metrics_cannot_be_clobbered(tmp_path: Path) -> None:
    assert config_mod.config.enable_dedup is True
    cfg = AppConfig(enable_dedup=False)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        # Instance config override must never mutate global config singleton
        assert config_mod.config.enable_dedup is True

        payload = b"duplicate-when-disabled"
        r1 = storage.save_resource(1, payload, ".js")
        r2 = storage.save_resource(2, payload, ".js")
        assert r1.ok and r2.ok and r1.path != r2.path
        assert sorted(os.listdir(storage.resources_dir)) == ["000001.js", "000002.js"]

        a1 = storage.save_stream_artifact("screenshots", "000001.jpg", payload)
        a2 = storage.save_stream_artifact("screenshots", "000002.jpg", payload)
        assert a1.ok and a2.ok and a1.path != a2.path

        storage.update_runtime_metrics({"dedup_hits": 999, "dedup_bytes_saved": 999, "other": 1})
        storage.write_session_info()
        metrics = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))["runtime_metrics"]
        assert metrics["dedup_hits"] == 0
        assert metrics["dedup_bytes_saved"] == 0
        assert metrics["other"] == 1
        assert set(metrics.keys()) == {"dedup_hits", "dedup_bytes_saved", "other"}
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_enable_dedup_is_config_only_no_cli_or_gui_surface() -> None:
    record_cli_src = (_REPO_ROOT / "record_cli.py").read_text(encoding="utf-8")
    gui_src = (_REPO_ROOT / "gui.py").read_text(encoding="utf-8")
    assert "--no-dedup" not in record_cli_src
    assert "enable_dedup" not in record_cli_src
    assert "enable_dedup" not in gui_src


@pytest.mark.unit
def test_replay_loader_and_har_exporter_read_deduplicated_capture_without_mutation(
    tmp_path: Path,
) -> None:
    capture_base = tmp_path / "cap"
    capture_base.mkdir()
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(capture_base), cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()
    try:
        shared_body = b"body { color: #0f0; } /* identical */"
        t1 = _make_txn(1, "https://example.test/one.js", "application/javascript")
        t2 = _make_txn(2, "https://example.test/two.css", "text/css")

        storage.record_page_metadata("page-1", initial_url="https://example.test/")
        assert worker.submit(
            WriteTask("stage_resource", (1, shared_body, ".js", "application/javascript"), len(shared_body), seq=1)
        ).accepted
        assert worker.submit(WriteTask("finalize_transaction", t1, 0, seq=1)).accepted
        assert worker.submit(
            WriteTask("stage_resource", (2, shared_body, ".css", "text/css"), len(shared_body), seq=2)
        ).accepted
        assert worker.submit(WriteTask("finalize_transaction", t2, 0, seq=2)).accepted

        assert worker.drain_and_stop(timeout=5.0)
        res = storage.finalize()
        assert res.ok
        cap_dir = Path(storage.capture_dir)
    finally:
        storage.close_handles()

    before = _snapshot_tree(cap_dir)

    loader = RecordingLoader(str(cap_dir))
    txns = list(loader.iter_transactions())
    assert len(txns) == 2
    assert txns[0]["resource"]["file_path"] == txns[1]["resource"]["file_path"] == "resources/000001.js"
    assert loader.load_response_body(txns[0]) == shared_body
    assert loader.load_response_body(txns[1]) == shared_body

    har = build_har_dict(str(cap_dir))
    entries = har["log"]["entries"]
    assert len(entries) == 2
    for entry in entries:
        content = entry["response"]["content"]
        if content.get("encoding") == "base64":
            decoded = base64.b64decode(content["text"])
        else:
            decoded = content["text"].encode("utf-8")
        assert decoded == shared_body

    har_out = tmp_path / "exported.har"
    summary = export_capture_to_har(str(cap_dir), str(har_out))
    assert summary["entries"] == 2
    assert har_out.is_file()

    # Source capture directory must be completely untouched by loader & HAR export
    assert _snapshot_tree(cap_dir) == before


@pytest.mark.unit
def test_websocket_dedup_global_and_kind_isolated(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        payload = b'{"ping":1}'
        digest = hashlib.sha256(payload).hexdigest()

        t1 = storage.save_websocket_frame("ws-1", 1, payload, True)
        b1 = storage.save_websocket_frame("ws-1", 2, payload, False)
        assert t1.ok and t1.path == "websocket/ws-1/000001.txt"
        assert b1.ok and b1.path == "websocket/ws-1/000002.bin"
        assert t1.path != b1.path

        with mock.patch.object(
            storage_mod,
            "_write_bytes_atomic_chunked",
            wraps=storage_mod._write_bytes_atomic_chunked,
        ) as spy_write:
            t2 = storage.save_websocket_frame("ws-2", 1, payload, True)
            b2 = storage.save_websocket_frame("ws-2", 2, payload, False)
            assert spy_write.call_count == 0

        assert t2.ok and t2.path == t1.path
        assert t2.bytes_written == len(payload) and t2.sha256 == digest
        assert b2.ok and b2.path == b1.path
        assert b2.bytes_written == len(payload) and b2.sha256 == digest
        assert not (Path(storage.websocket_dir) / "ws-2").exists()

        storage.write_session_info()
        metrics = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))["runtime_metrics"]
        assert metrics["dedup_hits"] == 2
        assert metrics["dedup_bytes_saved"] == len(payload) * 2
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_websocket_worker_roundtrip_and_metrics(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()
    try:
        storage.record_page_metadata("page-1", initial_url="https://example.test/")
        payload = b"heartbeat-frame-bytes"
        ws1 = WebSocketState(
            id="ws-1",
            page_id="page-1",
            url="wss://example.test/sock",
            created_time="2026-12-25T10:00:00",
        )
        ws2 = WebSocketState(
            id="ws-2",
            page_id="page-1",
            url="wss://example.test/sock",
            created_time="2026-12-25T10:00:05",
        )
        f1 = WebSocketFrame(
            sequence=1,
            websocket_id="ws-1",
            timestamp="2026-12-25T10:00:01",
            direction="received",
            payload_type="binary",
            payload_size=len(payload),
        )
        f2 = WebSocketFrame(
            sequence=1,
            websocket_id="ws-2",
            timestamp="2026-12-25T10:00:06",
            direction="received",
            payload_type="binary",
            payload_size=len(payload),
        )

        assert worker.submit(WriteTask("ws_state", ws1, 128, required=True)).accepted
        assert worker.submit(WriteTask("ws_frame", (ws1, f1, payload, False), len(payload), required=False)).accepted
        assert worker.submit(WriteTask("ws_state", ws2, 128, required=True)).accepted
        assert worker.submit(WriteTask("ws_frame", (ws2, f2, payload, False), len(payload), required=False)).accepted

        assert worker.drain_and_stop(timeout=5.0)
        assert storage.finalize().ok
        cap_dir = Path(storage.capture_dir)
    finally:
        storage.close_handles()

    ws_rows = [
        json.loads(line)
        for line in (cap_dir / "websocket.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    frame_rows = [r for r in ws_rows if r.get("event") == "frame" or "payload_file" in r]
    assert len(frame_rows) == 2
    assert frame_rows[0]["payload_file"] == frame_rows[1]["payload_file"] == "websocket/ws-1/000001.bin"
    assert frame_rows[0]["payload_size"] == frame_rows[1]["payload_size"] == len(payload)
    assert all("deduplicated" not in r for r in frame_rows)

    loader = RecordingLoader(str(cap_dir))
    resolved = loader.resolve_path(frame_rows[1]["payload_file"])
    assert Path(resolved).read_bytes() == payload

    metrics = json.loads((cap_dir / "session.json").read_text(encoding="utf-8"))["runtime_metrics"]
    assert metrics["dedup_hits"] == 1
    assert metrics["dedup_bytes_saved"] == len(payload)


@pytest.mark.unit
def test_zero_byte_extended_stores_dedup(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        idb1 = storage.save_stream_artifact("indexeddb", "000001.json", b"")
        idb2 = storage.save_stream_artifact("indexeddb", "000002.json", b"")
        assert idb1.ok and idb2.ok and idb1.path == idb2.path

        cs1 = storage.save_stream_artifact("cache_storage_bodies", "000001.bin", b"")
        cs2 = storage.save_stream_artifact("cache_storage_bodies", "000002.bin", b"")
        assert cs1.ok and cs2.ok and cs1.path == cs2.path and cs1.path != idb1.path

        req1 = storage.save_request_body("req-z1", b"")
        req2 = storage.save_request_body("req-z2", b"")
        assert req1.ok and req2.ok and req1.path == req2.path

        wt1 = storage.save_websocket_frame("ws-z1", 1, b"", True)
        wt2 = storage.save_websocket_frame("ws-z2", 1, b"", True)
        wb1 = storage.save_websocket_frame("ws-z1", 2, b"", False)
        wb2 = storage.save_websocket_frame("ws-z2", 2, b"", False)
        assert wt1.ok and wt2.ok and wt1.path == wt2.path
        assert wb1.ok and wb2.ok and wb1.path == wb2.path
        assert wt1.path != wb1.path

        storage.write_session_info()
        metrics = json.loads(Path(storage.session_path).read_text(encoding="utf-8"))["runtime_metrics"]
        assert metrics["dedup_hits"] == 5
        assert metrics["dedup_bytes_saved"] == 0
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_oversize_cap_enforced_before_hashing(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True, max_request_body_size=8, max_ws_frame_size=8)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        oversize = b"0123456789ABCDEF"
        with mock.patch.object(storage_mod.hashlib, "sha256") as spy_sha256:
            req_res = storage.save_request_body("req-big", oversize)
            ws_res = storage.save_websocket_frame("ws-big", 1, oversize, False)
            assert spy_sha256.call_count == 0

        assert not req_res.ok and not req_res.required
        assert not ws_res.ok and not ws_res.required
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_resolve_dedup_hit_rejects_wrong_prefix_and_symlink(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    try:
        body = b"prefix-isolation-payload"
        digest = hashlib.sha256(body).hexdigest()

        # Seed a real file inside resources/
        res = storage.save_resource(1, body, ".bin")
        assert res.ok and res.path == "resources/000001.bin"

        # Cross-subdir poisoned entries must be evicted and return None
        with storage.lock:
            storage._dedup_request_bodies[digest] = res.path
            hit_req = storage._resolve_dedup_hit(
                storage._dedup_request_bodies,
                digest,
                len(body),
                expected_prefix="request_bodies/",
            )
            assert hit_req is None
            assert digest not in storage._dedup_request_bodies

            storage._dedup_websocket[f"{digest}:bin"] = res.path
            hit_ws = storage._resolve_dedup_hit(
                storage._dedup_websocket,
                f"{digest}:bin",
                len(body),
                expected_prefix="websocket/",
            )
            assert hit_ws is None
            assert f"{digest}:bin" not in storage._dedup_websocket

            idb_map = storage._dedup_stream_artifacts.setdefault("indexeddb", {})
            idb_map[digest] = res.path
            hit_idb = storage._resolve_dedup_hit(
                idb_map,
                digest,
                len(body),
                expected_prefix="indexeddb/",
            )
            assert hit_idb is None
            assert digest not in idb_map

            # Traversal strings rejected
            storage._dedup_request_bodies[digest] = "request_bodies/../resources/000001.bin"
            assert (
                storage._resolve_dedup_hit(
                    storage._dedup_request_bodies,
                    digest,
                    len(body),
                    expected_prefix="request_bodies/",
                )
                is None
            )

        # Symlink target inside request_bodies/ must be rejected and evicted
        outside_file = tmp_path / "outside_req.bin"
        outside_file.write_bytes(body)
        symlink_rel = "request_bodies/symlink_req.bin"
        symlink_abs = Path(storage.capture_dir) / symlink_rel
        try:
            os.symlink(str(outside_file), str(symlink_abs))
        except (OSError, NotImplementedError):
            pytest.skip("OS does not allow creating symlinks in this environment")
        else:
            with storage.lock:
                storage._dedup_request_bodies[digest] = symlink_rel
                assert (
                    storage._resolve_dedup_hit(
                        storage._dedup_request_bodies,
                        digest,
                        len(body),
                        expected_prefix="request_bodies/",
                    )
                    is None
                )
                assert digest not in storage._dedup_request_bodies
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_request_body_dedup_manifest_and_loader_roundtrip(tmp_path: Path) -> None:
    cfg = AppConfig(enable_dedup=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    worker = PersistenceWorker(storage, cfg=cfg)
    worker.start()
    try:
        storage.record_page_metadata("page-1", initial_url="https://example.test/")
        body = b'{"user":"alice","event":"save"}'
        sha = hashlib.sha256(body).hexdigest()
        p1 = storage.predict_request_body_path("req-1")
        p2 = storage.predict_request_body_path("req-2")

        t1 = _make_txn(1, "https://example.test/api/1", "application/json")
        t1.method = "POST"
        t1.post_data_file = p1
        t1.post_data_sha256 = sha

        t2 = _make_txn(2, "https://example.test/api/2", "application/json")
        t2.method = "POST"
        t2.post_data_file = p2
        t2.post_data_sha256 = sha

        assert worker.submit(WriteTask("request_body", ("req-1", body, p1), len(body))).accepted
        assert worker.submit(WriteTask("finalize_transaction", t1, 0, seq=1)).accepted
        assert worker.submit(WriteTask("request_body", ("req-2", body, p2), len(body))).accepted
        assert worker.submit(WriteTask("finalize_transaction", t2, 0, seq=2)).accepted

        assert worker.drain_and_stop(timeout=5.0)
        assert storage.finalize().ok
        cap_dir = Path(storage.capture_dir)
    finally:
        storage.close_handles()

    assert os.listdir(cap_dir / "request_bodies") == [Path(p1).name]
    loader = RecordingLoader(str(cap_dir))
    txns = list(loader.iter_transactions())
    assert len(txns) == 2
    assert txns[0]["post_data_file"] == txns[1]["post_data_file"] == p1
    assert loader.load_request_body(txns[0]) == body
    assert loader.load_request_body(txns[1]) == body
