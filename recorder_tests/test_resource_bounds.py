"""Unit and integration tests for Phase 3 resource bounds, async persistence, O(1) WS, and 3-queue separation."""

import base64
import builtins
import hashlib
import json
import os
import queue
import threading
import time
import tracemalloc
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import browser_manager as bm_mod
import config as config_mod
import network_recorder as nr_mod
import record_cli
import storage as storage_mod
from conftest import FakeFrame, FakePage, FakeRequest, FakeResponse
from config import AppConfig
from models import BodyStatus, CaptureState, GUIEvent, SCHEMA_VERSION, TransactionState, WebSocketState
from network_recorder import (
    NetworkRecorder,
    _parse_content_length,
    _read_bounded_request_body,
    finalize_capture_session,
)
from persistence_worker import PersistenceWorker, WriteTask
from replay.loader import RecordingLoader
from storage import StorageManager


def _read_jsonl(path: str):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _same_cdp_timing():
    return {
        "dnsStart": 0.0,
        "dnsEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "sendStart": 2.0,
        "receiveHeadersEnd": 5.0,
    }


def _same_pw_timing():
    return {
        "domainLookupStart": 0.0,
        "domainLookupEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "requestStart": 2.0,
        "responseStart": 5.0,
    }


def _restore_global_config(monkeypatch: pytest.MonkeyPatch) -> None:
    for field_name in (
        "output_dir",
        "headless",
        "browser_mode",
        "enable_cdp",
        "enable_dom_snapshots",
        "enable_interactions",
        "extension_path",
        "user_data_dir",
    ):
        monkeypatch.setattr(
            config_mod.config,
            field_name,
            getattr(config_mod.config, field_name),
        )


@pytest.mark.unit
class TestRec06AsyncPersistenceWiring:
    def test_zero_disk_io_under_recorder_lock_and_sync_handlers(
        self, isolated_capture_dir: str, monkeypatch: pytest.MonkeyPatch
    ):
        cfg = AppConfig()
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, queue.Queue(maxsize=4096), cfg=cfg)
        recorder.start_recording()

        # Verify no storage.save_* runs synchronously inside the calling thread
        caller_thread = threading.current_thread()
        sync_hits = []
        orig_save_resource = storage.save_resource
        orig_finalize_txn = storage.finalize_transaction
        orig_write_ws_frame = storage.write_websocket_frame

        def _check_off_caller(label, fn):
            def _wrapped(*args, **kwargs):
                if threading.current_thread() is caller_thread:
                    sync_hits.append(label)
                return fn(*args, **kwargs)

            return _wrapped

        storage.save_resource = _check_off_caller("save_resource", orig_save_resource)
        storage.finalize_transaction = _check_off_caller("finalize_transaction", orig_finalize_txn)
        storage.write_websocket_frame = _check_off_caller("write_websocket_frame", orig_write_ws_frame)

        # Verify builtins.open / os.replace never happen while recorder.lock is held
        orig_open = builtins.open
        orig_replace = os.replace
        lock_held_io = []

        def _is_lock_held_by_caller() -> bool:
            result = []

            def _probe():
                acquired = recorder.lock.acquire(blocking=False)
                if acquired:
                    recorder.lock.release()
                result.append(not acquired)

            t = threading.Thread(target=_probe)
            t.start()
            t.join(timeout=2.0)
            return result == [True]

        def _guarded_open(file, *args, **kwargs):
            if threading.current_thread() is caller_thread and _is_lock_held_by_caller():
                lock_held_io.append(("open", str(file)))
            return orig_open(file, *args, **kwargs)

        def _guarded_replace(src, dst):
            if threading.current_thread() is caller_thread and _is_lock_held_by_caller():
                lock_held_io.append(("replace", str(dst)))
            return orig_replace(src, dst)

        monkeypatch.setattr(builtins, "open", _guarded_open)
        monkeypatch.setattr(os, "replace", _guarded_replace)

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        req = FakeRequest("pw-async-1", "http://async.test/data", frame=frame, timing=_same_pw_timing())
        resp = FakeResponse(req, body=b"async-payload")
        recorder.attach_cdp_request("http://async.test/data", "GET", "cdp-a1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-a1", "response": {"timing": _same_cdp_timing()}})
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)

        recorder.attach_cdp_websocket("ws://async.test/ws", "ws-a1", "page-001", {})
        recorder.attach_cdp_websocket_frame("ws-a1", "SENT", {"opcode": 1, "payloadData": "hello"})

        assert sync_hits == []
        assert lock_held_io == []

        assert recorder.flush_persistence() is True
        rows = _read_jsonl(storage.manifest_path)
        assert len(rows) == 1
        assert rows[0]["body_status"] == BodyStatus.SAVED.value
        recorder.seal_and_flush()

    def test_cli_exits_3_on_persistence_worker_required_failure(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ):
        _restore_global_config(monkeypatch)
        out = tmp_path / "out"

        class _CrashingWorkerBM:
            def __init__(self, recorder, state_queue, start_url=None, browser_mode=None, cfg=None):
                self.recorder = recorder
                self.state_queue = state_queue
                self._alive = False

            def start(self):
                self._alive = True
                # Force a required task failure on the PersistenceWorker
                self.recorder.submit_storage_task(
                    WriteTask(kind="no_such_kind", payload=None, estimated_bytes=0, required=True)
                )
                assert self.recorder.flush_persistence() is True
                self.state_queue.put({"type": "STATE", "state": "READY"})

            def is_alive(self):
                return self._alive

            def stop(self):
                self._alive = False

            def join(self, timeout=None):
                pass

        monkeypatch.setattr(bm_mod, "BrowserManager", _CrashingWorkerBM)

        rc = record_cli.main(
            ["--url", "http://example.com", "--output-dir", str(out), "--duration", "0.02"]
        )
        captured = capsys.readouterr()
        assert rc == 3
        assert captured.out == ""
        assert "no_such_kind" in captured.err or "PersistenceWorker" in captured.err

    def test_finalize_stop_browser_false_snapshots_cookies_before_clear(
        self, isolated_capture_dir: str
    ):
        cfg = AppConfig()
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        req = FakeRequest("pw-ck", "https://cookie.example.test/api", frame=frame)
        req._response = FakeResponse(req, body=b"{}")
        recorder.handle_request(req, "page-001")
        recorder.handle_request_finished(req)

        order = []

        class _CookieBM:
            def is_alive(self):
                return True

            def snapshot_cookies(self, timeout=3.0):
                order.append(("snapshot_cookies", set(recorder.recorded_hosts), recorder.state))
                return True

            def stop(self):
                order.append(("stop",))

            def join(self, timeout=None):
                order.append(("join",))

        res = finalize_capture_session(
            recorder,
            _CookieBM(),
            storage,
            stop_browser=False,
            drain_timeout=0.05,
        )
        assert res.ok is True
        assert order == [("snapshot_cookies", {"cookie.example.test"}, CaptureState.DRAINING)]
        assert recorder.recorded_hosts == set()
        assert recorder.state == CaptureState.SEALED

    def test_prepare_next_session_replaces_worker(self, isolated_capture_dir: str):
        cfg = AppConfig()
        s1 = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(s1, None, cfg=cfg)
        w1 = recorder.persistence_worker
        assert w1 is not None and w1.is_alive()

        recorder.start_recording()
        recorder.seal_and_flush()
        assert not w1.is_alive()

        s2 = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder.prepare_next_session(s2)
        w2 = recorder.persistence_worker
        assert w2 is not None and w2 is not w1 and w2.is_alive()
        recorder.start_recording()
        recorder.seal_and_flush()
        assert not w2.is_alive()


@pytest.mark.unit
class TestSaf02SizeBounds:
    @pytest.mark.parametrize(
        "headers,expected",
        [
            ({}, None),
            ({"Content-Length": "0"}, 0),
            ({"content-length": "123"}, 123),
            ({"Content-Length": "10, 250"}, 250),
            ({"Content-Length": "100", "content-length": "42"}, 100),
            ({"Content-Length": "abc"}, None),
            ({"Content-Length": "-5"}, None),
            ({"Content-Length": "+10"}, None),
            ({"Content-Length": "abc, 77, -1"}, 77),
        ],
    )
    def test_parse_content_length_edge_cases(self, headers, expected):
        assert _parse_content_length(headers) == expected

    def test_response_preflight_content_length_skips_body_and_zero_is_empty(
        self, isolated_capture_dir: str
    ):
        cfg = AppConfig(max_resource_size=100)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        body_calls = []

        class _CountingResponse(FakeResponse):
            def body(self):
                body_calls.append(self.request.url)
                return super().body()

        # Oversized Content-Length skips response.body()
        r_big = FakeRequest("pw-big", "http://bounds.test/big", frame=frame)
        resp_big = _CountingResponse(
            r_big,
            headers={"content-type": "application/octet-stream", "Content-Length": "101"},
            body=b"x" * 101,
        )
        recorder.handle_request(r_big, "page-001")
        recorder.handle_response(resp_big)
        recorder.handle_request_finished(r_big)

        # Content-Length: 0 still reads empty body -> EMPTY
        r_zero = FakeRequest("pw-zero", "http://bounds.test/zero", frame=frame)
        resp_zero = _CountingResponse(
            r_zero,
            headers={"content-type": "text/plain", "Content-Length": "0"},
            body=b"",
        )
        recorder.handle_request(r_zero, "page-001")
        recorder.handle_response(resp_zero)
        recorder.handle_request_finished(r_zero)

        # Post-read decompressed body > max_resource_size drops body -> SKIPPED_TOO_LARGE
        r_decomp = FakeRequest("pw-decomp", "http://bounds.test/decomp", frame=frame)
        resp_decomp = _CountingResponse(
            r_decomp,
            headers={"content-type": "text/plain", "Content-Length": "10"},
            body=b"z" * 150,
        )
        recorder.handle_request(r_decomp, "page-001")
        recorder.handle_response(resp_decomp)
        recorder.handle_request_finished(r_decomp)

        assert "http://bounds.test/big" not in body_calls
        assert "http://bounds.test/zero" in body_calls
        assert "http://bounds.test/decomp" in body_calls

        assert recorder.flush_persistence() is True
        rows = {r["url"]: r for r in _read_jsonl(storage.manifest_path)}
        assert rows["http://bounds.test/big"]["body_status"] == BodyStatus.SKIPPED_TOO_LARGE.value
        assert rows["http://bounds.test/big"]["resource"] is None
        assert rows["http://bounds.test/zero"]["body_status"] == BodyStatus.EMPTY.value
        assert rows["http://bounds.test/decomp"]["body_status"] == BodyStatus.SKIPPED_TOO_LARGE.value
        assert rows["http://bounds.test/decomp"]["resource"] is None
        recorder.seal_and_flush()

    def test_cdp_encoded_data_length_skips_response_body(self, isolated_capture_dir: str):
        cfg = AppConfig(max_resource_size=100)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        body_called = []

        class _CountingResponse(FakeResponse):
            def body(self):
                body_called.append(True)
                return super().body()

        req = FakeRequest("pw-enc", "http://bounds.test/enc", frame=frame, timing=_same_pw_timing())
        resp = _CountingResponse(req, headers={"content-type": "application/octet-stream"}, body=b"y" * 200)
        recorder.attach_cdp_request("http://bounds.test/enc", "GET", "cdp-enc", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-enc", "response": {"timing": _same_cdp_timing()}})
        recorder.attach_cdp_loading_finished("cdp-enc", encoded_data_length=500)
        assert recorder.pending_cdp["cdp-enc"].encoded_data_length == 500

        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)

        assert body_called == []
        assert recorder.flush_persistence() is True
        rows = _read_jsonl(storage.manifest_path)
        assert len(rows) == 1
        assert rows[0]["body_status"] == BodyStatus.SKIPPED_TOO_LARGE.value
        assert rows[0]["resource"] is None
        # Verify encoded_data_length is NOT added to TransactionState / manifest
        assert "encoded_data_length" not in rows[0]
        recorder.seal_and_flush()

    def test_request_body_cap_all_three_paths_zero_truncated_sha256(self, isolated_capture_dir: str):
        cfg = AppConfig(max_request_body_size=64)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        # Direct helper check for text post_data exceeding cap
        txt_req = FakeRequest(
            "pw-txt",
            "http://bounds.test/txt",
            method="POST",
            frame=frame,
            post_data="a" * 65,
            post_data_buffer=None,
        )
        assert _read_bounded_request_body(txt_req, cfg) == (None, None, None, True)

        # Path 1: handle_request
        r1 = FakeRequest(
            "pw-req-1",
            "http://bounds.test/post1",
            method="POST",
            frame=frame,
            post_data=None,
            post_data_buffer=b"\x01" * 100,
        )
        r1._response = FakeResponse(r1, body=b"ok")
        recorder.handle_request(r1, "page-001")
        recorder.handle_request_finished(r1)

        # Path 2: handle_request_finished fallback (no prior handle_request)
        r2 = FakeRequest(
            "pw-req-2",
            "http://bounds.test/post2",
            method="POST",
            frame=frame,
            post_data="b" * 100,
            post_data_buffer=None,
        )
        r2._response = FakeResponse(r2, body=b"ok")
        recorder.handle_request_finished(r2)

        # Path 3: handle_request_failed fallback (no prior handle_request)
        r3 = FakeRequest(
            "pw-req-3",
            "http://bounds.test/post3",
            method="POST",
            frame=frame,
            failure="net::ERR_FAILED",
            post_data=None,
            post_data_buffer=b"\x02" * 100,
        )
        recorder.handle_request_failed(r3)

        assert recorder.flush_persistence() is True
        rows = {r["url"]: r for r in _read_jsonl(storage.manifest_path)}
        for url in (
            "http://bounds.test/post1",
            "http://bounds.test/post2",
            "http://bounds.test/post3",
        ):
            row = rows[url]
            assert row["post_data"] is None
            assert row["post_data_file"] is None
            assert row["post_data_sha256"] is None
            assert row["post_data_truncated"] is True
            assert row["request_body_status"] == BodyStatus.SKIPPED_TOO_LARGE.value
        assert recorder.counters["dropped_request_bodies"] == 3
        recorder.seal_and_flush()

    def test_post_hash_request_body_drop_distinguishes_overflow_and_write_failure(
        self, isolated_capture_dir: str
    ):
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        raw = b"\xaa" * 64

        # Case A: worker TOO_LARGE clears post_data_file and sets SKIPPED_TOO_LARGE (sha256 preserved)
        cfg_tl = AppConfig(max_request_body_size=1024, max_persist_queue_bytes=32)
        storage_tl = StorageManager(isolated_capture_dir, cfg=cfg_tl)
        recorder_tl = NetworkRecorder(storage_tl, None, cfg=cfg_tl)
        recorder_tl.start_recording()
        r_tl = FakeRequest(
            "pw-tl",
            "http://bounds.test/req-tl",
            method="POST",
            frame=frame,
            post_data=None,
            post_data_buffer=raw,
        )
        r_tl._response = FakeResponse(r_tl, body=b"")
        recorder_tl.handle_request(r_tl, "page-001")
        recorder_tl.handle_request_finished(r_tl)
        assert recorder_tl.flush_persistence() is True

        rows_tl = _read_jsonl(storage_tl.manifest_path)
        assert len(rows_tl) == 1
        assert rows_tl[0]["post_data_file"] is None
        assert rows_tl[0]["post_data_truncated"] is True
        assert rows_tl[0]["post_data_sha256"] == hashlib.sha256(raw).hexdigest()
        assert rows_tl[0]["request_body_status"] == BodyStatus.SKIPPED_TOO_LARGE.value
        recorder_tl.seal_and_flush()

        # Case B: real queue overflow (worker blocked, max_items=1) sets SKIPPED_QUEUE_OVERFLOW
        cfg = AppConfig(max_request_body_size=1024, max_persist_queue_items=1)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()

        gate_entered = threading.Event()
        gate_release = threading.Event()

        def _blocking_save_nav(rec):
            gate_entered.set()
            gate_release.wait(timeout=5.0)
            return storage_mod.StorageWriteResult(ok=True, path="navigation.jsonl", required=True)

        storage.save_navigation_record = _blocking_save_nav
        # Task 1 occupies the worker thread; task 2 fills the 1-item queue
        from models import NavigationRecord
        dummy_nav = NavigationRecord(
            navigation_id="nav-g1", page_id="p", frame_id="f", timestamp="t",
            from_url=None, to_url="http://x", type="doc", reason="r",
            status=None, success=True, document_request_sequence=None, dom_snapshot_id=None,
        )
        assert recorder.submit_storage_task(
            WriteTask(kind="navigation", payload=dummy_nav, estimated_bytes=0, required=False)
        ).accepted
        assert gate_entered.wait(timeout=2.0)
        assert recorder.submit_storage_task(
            WriteTask(kind="navigation", payload=dummy_nav, estimated_bytes=0, required=False)
        ).accepted

        orig_submit = recorder.persistence_worker.submit
        recorder.persistence_worker.submit = (
            lambda task, *, block_timeout=None: orig_submit(
                task,
                block_timeout=0.05 if task.kind == "request_body" else block_timeout,
            )
        )

        r_ov = FakeRequest(
            "pw-ov",
            "http://bounds.test/req-ov",
            method="POST",
            frame=frame,
            post_data=None,
            post_data_buffer=raw,
        )
        r_ov._response = FakeResponse(r_ov, body=b"")
        recorder.handle_request(r_ov, "page-001")
        gate_release.set()
        recorder.handle_request_finished(r_ov)
        assert recorder.flush_persistence() is True

        rows = _read_jsonl(storage.manifest_path)
        assert len(rows) == 1
        assert rows[0]["post_data_file"] is None
        assert rows[0]["post_data_truncated"] is True
        assert rows[0]["post_data_sha256"] == hashlib.sha256(raw).hexdigest()
        assert rows[0]["request_body_status"] == BodyStatus.SKIPPED_QUEUE_OVERFLOW.value
        recorder.seal_and_flush()

        # Case C: disk write failure clears post_data_file and sets FAILED_WRITE
        cfg2 = AppConfig(max_request_body_size=1024)
        storage2 = StorageManager(isolated_capture_dir, cfg=cfg2)
        storage2.save_request_body = lambda req_id, body: storage_mod.StorageWriteResult(
            ok=False, path="request_bodies/fail.bin", error="disk full", required=True
        )
        recorder2 = NetworkRecorder(storage2, None, cfg=cfg2)
        recorder2.start_recording()
        r_fw = FakeRequest(
            "pw-fw",
            "http://bounds.test/req-fw",
            method="POST",
            frame=frame,
            post_data=None,
            post_data_buffer=raw,
        )
        r_fw._response = FakeResponse(r_fw, body=b"")
        recorder2.handle_request(r_fw, "page-001")
        recorder2.handle_request_finished(r_fw)
        assert recorder2.flush_persistence() is True

        rows2 = _read_jsonl(storage2.manifest_path)
        assert len(rows2) == 1
        assert rows2[0]["post_data_file"] is None
        assert rows2[0]["post_data_truncated"] is True
        assert rows2[0]["post_data_sha256"] == hashlib.sha256(raw).hexdigest()
        assert rows2[0]["request_body_status"] == BodyStatus.FAILED_WRITE.value
        recorder2.seal_and_flush()

    @pytest.mark.parametrize("save_bodies", [True, False])
    def test_ws_oversize_skips_b64decode_and_encode(
        self, isolated_capture_dir: str, monkeypatch: pytest.MonkeyPatch, save_bodies: bool
    ):
        cfg = AppConfig(max_ws_frame_size=100, save_response_bodies=save_bodies)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()
        recorder.attach_cdp_websocket("ws://bounds.test/ws", "ws-big", "page-001", {})

        b64_called = []

        def _fail_b64(_data):
            b64_called.append(True)
            raise AssertionError("base64.b64decode should not be called for oversized frame")

        monkeypatch.setattr(base64, "b64decode", _fail_b64)

        big_bin_b64 = "A" * 200  # estimated 150 bytes > 100 + 3
        big_txt = "T" * 101

        recorder.attach_cdp_websocket_frame("ws-big", "RECEIVED", {"opcode": 2, "payloadData": big_bin_b64})
        recorder.attach_cdp_websocket_frame("ws-big", "SENT", {"opcode": 1, "payloadData": big_txt})

        assert b64_called == []
        ws_state = recorder.active_websockets["ws-big"]
        assert ws_state.frames == []
        assert ws_state.frame_count == 2
        assert ws_state.dropped_frames == 2

        assert recorder.flush_persistence() is True
        ws_rows = [r for r in _read_jsonl(storage.websocket_jsonl_path) if r.get("type") == "frame"]
        assert len(ws_rows) == 2
        for r in ws_rows:
            assert r["truncated"] is True
            assert r["payload"] is None
            assert r["payload_file"] is None
        recorder.seal_and_flush()


@pytest.mark.unit
class TestSaf03WebSocketConstantMemory:
    def test_ws_10k_frames_constant_memory(self, isolated_capture_dir: str):
        cfg = AppConfig(save_response_bodies=True)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()
        recorder.attach_cdp_websocket("ws://stream.test/ws", "ws-10k", "page-001", {})

        # Warm up
        for i in range(100):
            recorder.attach_cdp_websocket_frame("ws-10k", "RECEIVED", {"opcode": 1, "payloadData": f"w-{i}"})
        assert recorder.flush_persistence() is True

        tracemalloc.start()
        try:
            snap_before = tracemalloc.take_snapshot()
            for i in range(10000):
                recorder.attach_cdp_websocket_frame(
                    "ws-10k", "RECEIVED", {"opcode": 1, "payloadData": f"msg-{i}"}
                )
            assert recorder.flush_persistence() is True
            snap_after = tracemalloc.take_snapshot()
        finally:
            tracemalloc.stop()

        ws_state = recorder.active_websockets["ws-10k"]
        assert ws_state.frames == []
        assert ws_state.frame_count == 10100
        assert ws_state.dropped_frames == 0

        # Ensure recorder/ws_state memory did not retain 10k frame objects
        diff_stats = snap_after.compare_to(snap_before, "lineno")
        total_growth_bytes = sum(s.size_diff for s in diff_stats if s.size_diff > 0)
        assert total_growth_bytes < 8 * 1024 * 1024, (
            f"Unexpected memory growth after 10k WS frames: {total_growth_bytes} bytes"
        )

        recorder.seal_and_flush()
        # Verify replay/loader.py reads websocket.jsonl verbatim
        loader = RecordingLoader(storage.capture_dir)
        ws_events = list(loader.iter_websocket_events())
        frame_events = [e for e in ws_events if e.get("type") == "frame"]
        assert len(frame_events) == 10100
        conn_events = [e for e in ws_events if e.get("type") == "connection"]
        assert conn_events[-1]["frame_count"] == 10100
        assert "frames" not in conn_events[-1]

    def test_ws_frame_overflow_retry_increments_dropped_frames(self, isolated_capture_dir: str):
        cfg = AppConfig(max_ws_frame_size=4096, max_persist_queue_bytes=512, save_response_bodies=True)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()
        recorder.attach_cdp_websocket("ws://ov.test/ws", "ws-ov", "page-001", {})

        # 1200-byte text frame exceeds 512-byte worker queue cap -> triggers overflow retry
        recorder.attach_cdp_websocket_frame(
            "ws-ov", "RECEIVED", {"opcode": 1, "payloadData": "z" * 1200}
        )
        ws_state = recorder.active_websockets["ws-ov"]
        assert ws_state.frames == []
        assert ws_state.frame_count == 1
        assert ws_state.dropped_frames == 1
        assert recorder.counters["dropped_ws_frames"] == 1

        assert recorder.flush_persistence() is True
        frame_rows = [r for r in _read_jsonl(storage.websocket_jsonl_path) if r.get("type") == "frame"]
        assert len(frame_rows) == 1
        assert frame_rows[0]["truncated"] is True
        assert frame_rows[0]["payload"] is None
        assert frame_rows[0]["payload_file"] is None
        recorder.seal_and_flush()


@pytest.mark.unit
class TestSaf04BoundedQueues:
    def test_ui_event_queue_evicts_oldest_and_counts_drops(self, isolated_capture_dir: str):
        cfg = AppConfig()
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        ui_q: queue.Queue = queue.Queue(maxsize=4)
        recorder = NetworkRecorder(storage, ui_q, cfg=cfg)
        recorder.start_recording()

        for i in range(10):
            recorder.attach_cdp_request(
                f"http://ui.test/{i}", "GET", f"cdp-{i}", {}, {"frameId": "F1"}, "page-001"
            )

        assert ui_q.qsize() == 4
        assert recorder.dropped_ui_events == 6
        seqs = []
        while not ui_q.empty():
            ev = ui_q.get_nowait()
            assert isinstance(ev, GUIEvent)
            seqs.append(ev.transaction.sequence)
        assert seqs == [7, 8, 9, 10]
        recorder.seal_and_flush()

    def test_gui_queue_none_allocates_zero_gui_events(
        self, isolated_capture_dir: str, monkeypatch: pytest.MonkeyPatch
    ):
        cfg = AppConfig()
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        recorder.start_recording()

        allocs = []

        def _forbid_gui_event(*args, **kwargs):
            allocs.append(True)
            raise AssertionError("GUIEvent must not be allocated when gui_queue is None")

        monkeypatch.setattr(nr_mod, "GUIEvent", _forbid_gui_event)

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        req = FakeRequest("pw-null", "http://null.test/a", frame=frame, timing=_same_pw_timing())
        resp = FakeResponse(req, body=b"ok")
        recorder.attach_cdp_request("http://null.test/a", "GET", "cdp-null", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-null", "response": {"timing": _same_cdp_timing()}})
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)
        recorder.attach_cdp_websocket("ws://null.test/ws", "ws-null", "page-001", {})
        recorder.attach_cdp_websocket_frame("ws-null", "SENT", {"opcode": 1, "payloadData": "hi"})

        assert allocs == []
        assert recorder.dropped_ui_events == 0
        recorder.seal_and_flush()

    def test_command_queue_full_no_deadlock_and_priority_snapshot_cookies(
        self, isolated_capture_dir: str
    ):
        cfg = AppConfig()
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        ctrl_q: queue.Queue = queue.Queue(maxsize=256)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        bm = bm_mod.BrowserManager(recorder, ctrl_q, cfg=cfg)

        assert bm.command_queue.maxsize == 8192
        assert bm._priority_commands.maxsize == 32
        assert bm.control_queue is ctrl_q

        # Fill command_queue completely
        for i in range(8192):
            bm.command_queue.put_nowait({"action": "noop", "i": i})
        assert bm.command_queue.full()

        # Enqueueing non-critical & critical commands with timeout=0 drops cleanly without blocking
        assert bm._enqueue_command({"action": "record_mutation"}, critical=False) is False
        assert bm._enqueue_command({"action": "navigation"}, critical=True) is False
        assert bm.dropped_commands == 1
        assert bm.dropped_critical_commands == 1

        # Also verify _priority_commands runs snapshot_cookies() even while command_queue is full
        cookies_collected = []

        class _FakeCtx:
            def cookies(self):
                cookies_collected.append(True)
                return [{"name": "sid", "value": "abc", "domain": "example.test"}]

        bm.context = _FakeCtx()
        bm._cdp_attached = False

        # Start a fake "Playwright thread" draining _drain_priority_commands()
        stop_ev = threading.Event()

        def _pw_loop():
            while not stop_ev.is_set():
                bm._drain_priority_commands()
                time.sleep(0.01)

        pw_thread = threading.Thread(target=_pw_loop, daemon=True)
        pw_thread.start()
        try:
            # Make bm.is_alive() reflect our simulated thread for snapshot_cookies()
            bm.is_alive = lambda: pw_thread.is_alive()
            assert bm.snapshot_cookies(timeout=2.0) is True
        finally:
            stop_ev.set()
            pw_thread.join(timeout=2.0)

        assert cookies_collected == [True]
        assert storage.final_cookies == [{"name": "sid", "value": "abc", "domain": "example.test"}]

        # Verify _put_control preserves terminal states even when control_queue is full
        tiny_q: queue.Queue = queue.Queue(maxsize=2)
        tiny_q.put_nowait({"type": "STATE", "state": "READY"})
        tiny_q.put_nowait({"type": "STATE", "state": "STARTING"})
        bm.control_queue = tiny_q
        assert bm._put_control({"type": "STATE", "state": "ERROR", "error": "boom"}) is True
        items = [tiny_q.get_nowait(), tiny_q.get_nowait()]
        assert any(m.get("state") == "ERROR" for m in items)

        recorder.seal_and_flush()


@pytest.mark.integration
def test_live_playwright_burst_40_requests_async_persistence(isolated_capture_dir: str):
    """End-to-end live local Chromium burst capture verifying REC-06 and SHA-256 integrity."""

    class _BurstHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            if self.path == "/":
                html = b"<html><body><h1>Burst Test</h1><script>window.__done = false;</script></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
            elif self.path == "/empty-204":
                self.send_response(204)
                self.end_headers()
            elif self.path == "/empty-200":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif self.path.startswith("/item/"):
                payload = json.dumps({"item": self.path, "ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b""
            resp = json.dumps({"received": len(body)}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _BurstHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        cfg = AppConfig(
            output_dir=isolated_capture_dir,
            headless=True,
            browser_mode="isolated",
            extension_path="",
            user_data_dir=os.path.join(isolated_capture_dir, "_ud"),
            enable_dom_snapshots=False,
            enable_interactions=False,
        )
        # BrowserManager still reads a few global config fields during launch
        orig_headless = config_mod.config.headless
        orig_ext = config_mod.config.extension_path
        orig_ud = config_mod.config.user_data_dir
        orig_cdp = config_mod.config.enable_cdp
        orig_int = config_mod.config.enable_interactions
        config_mod.config.headless = True
        config_mod.config.extension_path = ""
        config_mod.config.user_data_dir = cfg.user_data_dir
        config_mod.config.enable_cdp = True
        config_mod.config.enable_interactions = False

        try:
            storage = StorageManager(isolated_capture_dir, cfg=cfg)
            ctrl_q: queue.Queue = queue.Queue(maxsize=256)
            recorder = NetworkRecorder(storage, None, cfg=cfg)
            bm = bm_mod.BrowserManager(
                recorder,
                ctrl_q,
                start_url=f"http://127.0.0.1:{port}/",
                browser_mode="isolated",
                cfg=cfg,
            )
            recorder.start_recording()
            bm.start()

            ready = False
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                try:
                    msg = ctrl_q.get(timeout=0.5)
                    if msg.get("state") == "READY":
                        ready = True
                        break
                    if msg.get("state") in ("ERROR", "CLOSED"):
                        pytest.fail(f"Browser failed to start: {msg}")
                except queue.Empty:
                    if not bm.is_alive():
                        break
            assert ready, "Browser did not reach READY state"

            # Wait briefly for initial page load, then fire burst of 40 requests
            time.sleep(1.8)
            binary_post = bytes(range(256))
            burst_js = """
            (async () => {
              const jobs = [];
              jobs.push(fetch('/empty-204'));
              jobs.push(fetch('/empty-200'));
              for (let i = 0; i < 37; i++) {
                jobs.push(fetch('/item/' + i).then(r => r.text()));
              }
              const payload = new Uint8Array(256);
              for (let i = 0; i < 256; i++) payload[i] = i;
              jobs.push(fetch('/upload', { method: 'POST', body: payload }).then(r => r.text()));
              await Promise.all(jobs);
              window.__done = true;
            })();
            """
            bm.command_queue.put({"action": "evaluate", "js": burst_js}, timeout=2.0)

            # Allow burst to execute and settle
            time.sleep(3.5)

            result = finalize_capture_session(
                recorder,
                bm,
                storage,
                stop_browser=True,
                drain_timeout=5.0,
                join_timeout=15.0,
            )
        finally:
            config_mod.config.headless = orig_headless
            config_mod.config.extension_path = orig_ext
            config_mod.config.user_data_dir = orig_ud
            config_mod.config.enable_cdp = orig_cdp
            config_mod.config.enable_interactions = orig_int

        assert result.ok is True, f"Finalize failed: {result.storage_errors}"
        session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
        assert session["schema_version"] == SCHEMA_VERSION == 2
        assert session["session_status"] == "OK"

        rows = _read_jsonl(storage.manifest_path)
        urls = {r["url"] for r in rows}
        assert f"http://127.0.0.1:{port}/empty-204" in urls
        assert f"http://127.0.0.1:{port}/empty-200" in urls
        assert f"http://127.0.0.1:{port}/upload" in urls
        item_hits = sum(1 for r in rows if "/item/" in r["url"])
        assert item_hits >= 37, f"Expected >= 37 /item/ rows, got {item_hits}"

        # Verify zero dangling paths and exact SHA-256 on every saved resource and request body
        for row in rows:
            if row.get("resource"):
                fp = Path(storage.capture_dir) / row["resource"]["file_path"]
                assert fp.is_file(), f"Missing resource file: {fp}"
                data = fp.read_bytes()
                assert len(data) == row["resource"]["size"]
                assert hashlib.sha256(data).hexdigest() == row["resource"]["sha256"]
            if row.get("post_data_file"):
                pf = Path(storage.capture_dir) / row["post_data_file"]
                assert pf.is_file(), f"Missing request body file: {pf}"
                pdata = pf.read_bytes()
                assert hashlib.sha256(pdata).hexdigest() == row["post_data_sha256"]
            if row["url"].endswith("/upload"):
                assert row["post_data_sha256"] == hashlib.sha256(binary_post).hexdigest()
            if row["url"].endswith("/empty-204"):
                assert row["body_status"] == BodyStatus.NOT_APPLICABLE.value
            if row["url"].endswith("/empty-200"):
                assert row["body_status"] == BodyStatus.EMPTY.value
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.unit
class TestPhase3ReviewFixes:
    def test_h01_seal_and_page_close_preserve_staged_resource(self, isolated_capture_dir: str):
        """H-01: staged response bodies remain SAVED when seal_and_flush or page_close runs first."""
        for mode in ("seal", "page_close"):
            sub_dir = os.path.join(isolated_capture_dir, mode)
            os.makedirs(sub_dir, exist_ok=True)
            cfg = AppConfig()
            storage = StorageManager(sub_dir, cfg=cfg)
            recorder = NetworkRecorder(storage, None, cfg=cfg)
            recorder.start_recording()

            cdp_id = f"cdp-h01-{mode}"
            recorder.attach_cdp_request(
                f"http://h01.test/{mode}", "GET", cdp_id, {}, {"frameId": "F1"}, "page-001"
            )
            with recorder.lock:
                cdp_rec = recorder.pending_cdp.pop(cdp_id)
                txn = TransactionState(
                    id=cdp_id,
                    sequence=cdp_rec.sequence,
                    url=cdp_rec.url,
                    method="GET",
                    request_headers={},
                    request_time=cdp_rec.request_time,
                    resource_type="fetch",
                    page_id="page-001",
                    frame_id="F1",
                    frame_url="",
                    status=200,
                    content_type="text/plain",
                    correlation_state="CDP_CORRELATED",
                    schema_version=SCHEMA_VERSION,
                )
                recorder.active_transactions[cdp_id] = txn

            payload = b"staged-body-bytes"
            fake_req = FakeRequest(f"pw-h01-{mode}", txn.url, frame=FakeFrame("F1", FakePage("page-001")))
            recorder._finalize_response_body(txn, FakeResponse(fake_req, status=200, body=payload))
            assert txn.sequence in recorder._staged_body_seqs

            if mode == "page_close":
                recorder.handle_page_close("page-001")
                assert recorder.flush_persistence() is True
                recorder.seal_and_flush()
            else:
                recorder.seal_and_flush()

            rows = _read_jsonl(storage.manifest_path)
            assert len(rows) == 1
            assert rows[0]["body_status"] == BodyStatus.SAVED.value
            assert rows[0]["resource"] is not None
            assert rows[0]["resource"]["size"] == len(payload)
            assert (Path(storage.capture_dir) / rows[0]["resource"]["file_path"]).read_bytes() == payload

    def test_h02_put_control_latches_terminal_overflow_and_preserves_fifo(
        self, isolated_capture_dir: str
    ):
        """H-02: _put_control latches overflow terminal states and drain_pending_terminal_states drains them."""
        storage = StorageManager(isolated_capture_dir)
        recorder = NetworkRecorder(storage, None)
        ctrl_q: queue.Queue = queue.Queue(maxsize=2)
        bm = bm_mod.BrowserManager(recorder, ctrl_q)
        ctrl_q.put_nowait({"type": "STATE", "state": "ERROR", "error": "e1"})
        ctrl_q.put_nowait({"type": "STATE", "state": "CLOSED"})

        assert bm._put_control({"type": "STATE", "state": "ERROR", "error": "e2"}) is False
        pending = bm.drain_pending_terminal_states()
        assert [m.get("error") for m in pending] == ["e2"]
        assert bm.drain_pending_terminal_states() == []

        # Non-terminal evicted without reordering surviving terminal items
        q2: queue.Queue = queue.Queue(maxsize=3)
        q2.put_nowait({"type": "STATE", "state": "ERROR", "error": "first"})
        q2.put_nowait({"type": "STATE", "state": "READY"})
        q2.put_nowait({"type": "STATE", "state": "STARTING"})
        bm.control_queue = q2
        assert bm._put_control({"type": "STATE", "state": "CLOSED"}) is True
        states = [q2.get_nowait()["state"] for _ in range(3)]
        assert states == ["ERROR", "STARTING", "CLOSED"]
        recorder.seal_and_flush()

    def test_h04_wait_for_inflight_tracks_popped_submission_window(self, isolated_capture_dir: str):
        """H-04: wait_for_inflight() returns False while a popped txn is still finalizing off-lock."""
        storage = StorageManager(isolated_capture_dir)
        recorder = NetworkRecorder(storage, None)
        recorder.start_recording()

        entered = threading.Event()
        release = threading.Event()
        orig_finalize_resp = recorder._finalize_response_body

        def _slow_body(txn, resp):
            entered.set()
            release.wait(timeout=2.0)
            return orig_finalize_resp(txn, resp)

        recorder._finalize_response_body = _slow_body
        page = FakePage("page-001")
        frame = FakeFrame("F1", page)
        req = FakeRequest("pw-h04", "http://h04.test/data", frame=frame)
        req._response = FakeResponse(req, status=200, body=b"ok")
        recorder.handle_request(req, "page-001")
        recorder.begin_drain()

        t = threading.Thread(target=recorder.handle_request_finished, args=(req,), daemon=True)
        t.start()
        assert entered.wait(timeout=2.0)
        assert recorder.active_transactions == {}
        assert recorder.pending_pw == {}
        assert recorder.wait_for_inflight(timeout=0.05) is False

        release.set()
        t.join(timeout=2.0)
        assert recorder.wait_for_inflight(timeout=1.0) is True
        recorder.seal_and_flush()
        rows = _read_jsonl(storage.manifest_path)
        assert len(rows) == 1
        assert rows[0]["url"] == "http://h04.test/data"

    def test_m03_m04_m05_m06_m07_fixes(self, isolated_capture_dir: str):
        """M-03 body_size on GUIEvent, M-04 no double-count on WS retry & closed skip, M-05 encoded len bound, M-06 worker leak, M-07 command metrics."""
        # M-03: GUIEvent(COMPLETED) carries body_size before worker attaches txn.resource
        ui_q: queue.Queue = queue.Queue(maxsize=16)
        cfg = AppConfig(max_ws_frame_size=4096, max_persist_queue_bytes=512, save_response_bodies=True)
        storage = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder = NetworkRecorder(storage, ui_q, cfg=cfg)
        recorder.start_recording()

        page = FakePage("page-001")
        frame = FakeFrame("F1", page)
        req = FakeRequest("pw-m03", "http://m03.test/item", frame=frame)
        req._response = FakeResponse(req, status=200, body=b"1234567")
        recorder.handle_request(req, "page-001")
        recorder.handle_request_finished(req)
        completed_events = []
        while not ui_q.empty():
            ev = ui_q.get_nowait()
            if hasattr(ev, "type") and ev.type == "COMPLETED":
                completed_events.append(ev)
        assert len(completed_events) == 1
        assert completed_events[0].body_size == 7

        # M-05: Untracked request_id does not grow _cdp_encoded_lengths
        recorder.attach_cdp_loading_finished("cdp-untracked-999", encoded_data_length=1234)
        assert "cdp-untracked-999" not in recorder._cdp_encoded_lengths

        # M-04: WS overflow retry does not double-count worker.dropped_ws_frames
        recorder.attach_cdp_websocket("ws://m04.test/ws", "ws-m04", "page-001", {})
        recorder.attach_cdp_websocket_frame("ws-m04", "RECEIVED", {"opcode": 1, "payloadData": "x" * 1200})
        assert recorder.flush_persistence() is True
        assert recorder.persistence_worker.get_metrics()["dropped_ws_frames"] == 1
        assert recorder.counters["dropped_ws_frames"] == 1

        # M-04: Closed worker does NOT trigger metadata retry with required=True
        recorder.seal_and_flush()
        with recorder.lock:
            recorder._state = CaptureState.RECORDING
            recorder.active_websockets["ws-m04-closed"] = WebSocketState(
                id="ws-m04-closed", page_id="page-001", url="ws://m04.test/closed", created_time="2026-01-01T00:00:00"
            )
        recorder.attach_cdp_websocket_frame("ws-m04-closed", "RECEIVED", {"opcode": 1, "payloadData": "y" * 1200})
        assert storage.has_required_write_failure is False
        with recorder.lock:
            recorder._state = CaptureState.SEALED

        # M-06: prepare_next_session stops new_worker if re-check fails
        new_storage = StorageManager(os.path.join(isolated_capture_dir, "m06"), cfg=cfg)
        created_workers = []
        orig_pw_cls = nr_mod.PersistenceWorker

        class _SpyWorker(orig_pw_cls):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                created_workers.append(self)

        # Flip state to RECORDING right after new_worker.start() via subclass hook
        class _FlipWorker(_SpyWorker):
            def start(self):
                super().start()
                with recorder.lock:
                    recorder._state = CaptureState.RECORDING

        with patch.object(nr_mod, "PersistenceWorker", _FlipWorker):
            with pytest.raises(RuntimeError, match="prepare_next_session"):
                recorder.prepare_next_session(new_storage)
        assert len(created_workers) == 1
        assert created_workers[0].is_alive() is False

        # M-07: take_command_metrics snapshots & resets counters and finalize_capture_session persists them
        with recorder.lock:
            recorder._state = CaptureState.SEALED
        m07_storage = StorageManager(os.path.join(isolated_capture_dir, "m07"), cfg=cfg)
        m07_rec = NetworkRecorder(m07_storage, None, cfg=cfg)
        m07_rec.start_recording()
        bm = bm_mod.BrowserManager(m07_rec, queue.Queue(maxsize=16), cfg=cfg)
        bm.dropped_commands = 3
        bm.dropped_critical_commands = 2
        res = finalize_capture_session(m07_rec, bm, m07_storage, stop_browser=False)
        assert res.ok is True
        assert bm.dropped_commands == 0
        assert bm.dropped_critical_commands == 0
        assert m07_storage.runtime_metrics["dropped_commands"] == 3
        assert m07_storage.runtime_metrics["dropped_critical_commands"] == 2

        # Shutdown drain & L-05 priority drain checks
        ran = []
        bm.command_queue.put_nowait({"action": "evaluate", "js": "1+1"})
        bm.primary_page = SimpleNamespace(
            is_closed=lambda: False,
            evaluate=lambda _js: ran.append(True),
        )
        bm.running = False
        bm._drain_commands()
        assert ran == []

        done_ev = threading.Event()
        err_box = {}
        bm._priority_commands.put_nowait({"action": "snapshot_cookies", "event": done_ev, "result": err_box})
        bm._drain_priority_commands(exiting=True)
        assert done_ev.is_set() is True
        assert "exiting" in err_box.get("error", "").lower()

