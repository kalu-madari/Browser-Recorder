"""Unit tests for CaptureState lifecycle, WeakKey identity, and finalize_capture_session()."""

import gc
import json
import os
import weakref

import pytest

from conftest import FakeFrame, FakePage, FakeRequest, FakeResponse
from config import AppConfig
from models import CaptureState, StorageWriteResult
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


def _make_recorder(capture_dir: str, gui_queue, *, drain_timeout: float = 0.05):
    cfg = AppConfig()
    storage = StorageManager(capture_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, gui_queue, cfg=cfg, drain_timeout=drain_timeout)
    return recorder, storage, cfg


def _read_jsonl(path: str):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _timing_cdp():
    return {
        "dnsStart": 0.0,
        "dnsEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "sendStart": 2.0,
        "receiveHeadersEnd": 6.0,
    }


def _timing_pw():
    return {
        "domainLookupStart": 0.0,
        "domainLookupEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "requestStart": 2.0,
        "responseStart": 6.0,
    }


@pytest.mark.unit
class TestCaptureStateMachine:
    def test_idle_and_sealed_drop_all_network_and_ws_events(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        assert recorder.state == CaptureState.IDLE
        assert recorder.recording is False
        assert recorder.can_admit_new() is False

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        req = FakeRequest("r1", "http://idle.test/api", frame=frame, timing=_timing_pw())
        resp = FakeResponse(req, body=b"idle")

        # IDLE drops everything without allocating PW IDs
        recorder.attach_cdp_request("http://idle.test/api", "GET", "cdp-1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-1", "response": {"timing": _timing_cdp()}})
        recorder.attach_cdp_loading_finished("cdp-1", error="net::ERR_FAILED")
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)
        recorder.handle_request_failed(req)
        recorder.attach_cdp_websocket("ws://idle.test/ws", "ws-1", "page-001", {})
        recorder.attach_cdp_websocket_handshake("ws-1", True, {"Upgrade": "websocket"})
        recorder.attach_cdp_websocket_frame("ws-1", "sent", {"opcode": 1, "payloadData": "hi"})
        recorder.attach_cdp_websocket_close("ws-1", "2026-01-01T00:00:00", "bye", 1000)

        assert recorder.pending_cdp == {}
        assert recorder.pending_pw == {}
        assert recorder.active_websockets == {}
        assert len(recorder._pw_req_ids) == 0
        assert _read_jsonl(storage.manifest_path) == []

        # Transition IDLE -> RECORDING -> DRAINING -> SEALED
        recorder.start_recording()
        assert recorder.state == CaptureState.RECORDING
        assert recorder.recording is True
        recorder.stop_recording(drain_timeout=0.05)
        assert recorder.state == CaptureState.SEALED
        assert recorder.recording is False

        # SEALED drops everything as well
        req2 = FakeRequest("r2", "http://sealed.test/api", frame=frame, timing=_timing_pw())
        resp2 = FakeResponse(req2, body=b"sealed")
        recorder.attach_cdp_request("http://sealed.test/api", "GET", "cdp-2", {}, {"frameId": "F2"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-2", "response": {"timing": _timing_cdp()}})
        recorder.attach_cdp_loading_finished("cdp-2", error="net::ERR_FAILED")
        recorder.handle_request(req2, "page-001")
        recorder.handle_response(resp2)
        recorder.handle_request_finished(req2)
        recorder.handle_request_failed(req2)
        recorder.attach_cdp_websocket("ws://sealed.test/ws", "ws-2", "page-001", {})
        recorder.attach_cdp_websocket_handshake("ws-2", True, {"Upgrade": "websocket"})
        recorder.attach_cdp_websocket_frame("ws-2", "sent", {"opcode": 1, "payloadData": "hi"})
        recorder.attach_cdp_websocket_close("ws-2", "2026-01-01T00:00:00", "bye", 1000)

        assert recorder.pending_cdp == {}
        assert recorder.pending_pw == {}
        assert recorder.active_websockets == {}
        assert len(recorder._pw_req_ids) == 0
        assert _read_jsonl(storage.manifest_path) == []

    def test_draining_rejects_new_and_accepts_tracked_inflight(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        recorder.start_recording()

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        # In-flight tracked request started during RECORDING
        inflight_req = FakeRequest(
            "r-inflight",
            "http://tracked.test/data",
            frame=frame,
            timing=_timing_pw(),
        )
        inflight_resp = FakeResponse(inflight_req, body=b"tracked-body")
        recorder.attach_cdp_request(
            "http://tracked.test/data",
            "GET",
            "cdp-inflight",
            {},
            {"frameId": "F1"},
            "page-001",
        )
        recorder.handle_request(inflight_req, "page-001")
        recorder.attach_cdp_websocket("ws://tracked.test/ws", "ws-inflight", "page-001", {})

        # Unseen request created only after DRAINING starts
        new_req = FakeRequest("r-new", "http://new.test/blocked", frame=frame, timing=_timing_pw())
        new_resp = FakeResponse(new_req, body=b"nope")

        assert recorder.begin_drain() is True
        assert recorder.state == CaptureState.DRAINING
        assert recorder.begin_drain() is False

        # New initiations and unseen completions are rejected without allocating PW IDs
        recorder.attach_cdp_request("http://new.test/blocked", "GET", "cdp-new", {}, {"frameId": "F2"}, "page-001")
        recorder.handle_request(new_req, "page-001")
        recorder.handle_response(new_resp)
        recorder.handle_request_finished(new_req)
        recorder.handle_request_failed(new_req)
        recorder.attach_cdp_websocket("ws://new.test/ws", "ws-new", "page-001", {})
        recorder.attach_cdp_websocket_handshake("ws-inflight", True, {"Upgrade": "websocket"})
        recorder.attach_cdp_websocket_frame("ws-inflight", "sent", {"opcode": 1, "payloadData": "late"})

        assert "cdp-new" not in recorder.pending_cdp
        assert "ws-new" not in recorder.active_websockets
        assert recorder._lookup_pw_request_id(new_req) is None
        assert len(recorder.active_websockets["ws-inflight"].frames) == 0

        # Tracked in-flight completions succeed during DRAINING
        recorder.attach_cdp_response({"requestId": "cdp-inflight", "response": {"timing": _timing_cdp()}})
        recorder.handle_response(inflight_resp)
        recorder.handle_request_finished(inflight_req)
        recorder.attach_cdp_websocket_close("ws-inflight", "2026-01-01T00:00:01", "normal", 1000)

        assert recorder.wait_for_inflight(timeout=0.05) is True
        assert "ws-inflight" not in recorder.active_websockets
        assert recorder.flush_persistence() is True

        rows = _read_jsonl(storage.manifest_path)
        assert len(rows) == 1
        assert rows[0]["id"] == "cdp-inflight"
        assert rows[0]["correlation_state"] == "CDP_CORRELATED"
        assert rows[0]["body_status"] == "SAVED"

    def test_bare_start_on_sealed_raises_and_prepare_next_preserves_frames(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage1, cfg = _make_recorder(isolated_capture_dir, gui_queue)
        recorder.start_recording()

        page = FakePage("page-001")
        frame = FakeFrame("f-keep", page)
        recorder.frame_registry.map_frame(frame, "CDP-FRAME-KEEP")
        recorder.loader_to_seq["loader-1"] = 7
        recorder.recorded_hosts.add("example.com")
        recorder.stop_recording(drain_timeout=0.05)

        with pytest.raises(RuntimeError):
            recorder.start_recording()

        # FrameRegistry preserved across seal and prepare_next_session
        assert recorder.frame_registry.get_cdp_frame_id(frame) == "CDP-FRAME-KEEP"
        assert recorder.loader_to_seq == {}
        assert recorder.recorded_hosts == set()

        storage2 = StorageManager(isolated_capture_dir, cfg=cfg)
        recorder.prepare_next_session(storage2)
        assert recorder.state == CaptureState.IDLE
        assert recorder.storage is storage2
        assert recorder.seq_counter == 0
        assert recorder.frame_registry.get_cdp_frame_id(frame) == "CDP-FRAME-KEEP"

        recorder.start_recording()
        assert recorder.state == CaptureState.RECORDING
        req = FakeRequest("r-s2", "http://session2.test/ok", frame=frame)
        req._response = FakeResponse(req, body=b"hello")
        recorder.handle_request(req, "page-001")
        recorder.handle_request_finished(req)
        recorder.stop_recording(drain_timeout=0.05)

        assert _read_jsonl(storage1.manifest_path) == []
        s2_rows = _read_jsonl(storage2.manifest_path)
        assert len(s2_rows) == 1
        assert s2_rows[0]["frame_id"] == "CDP-FRAME-KEEP"
        assert s2_rows[0]["sequence"] == 1

    def test_weakkey_registry_and_request_ids_allow_gc(self, isolated_capture_dir, gui_queue):
        recorder, _, _ = _make_recorder(isolated_capture_dir, gui_queue)
        recorder.start_recording()

        page = FakePage("page-gc")
        frame = FakeFrame("f-gc", page)
        req = FakeRequest("r-gc", "http://gc.test/", frame=frame)

        frame_ref = weakref.ref(frame)
        req_ref = weakref.ref(req)

        recorder.frame_registry.map_frame(frame, "CDP-GC-1")
        pw_id = recorder.get_pw_request_id(req)
        assert pw_id.startswith("pw-")
        assert isinstance(recorder.frame_registry._mapping, weakref.WeakKeyDictionary)
        assert isinstance(recorder.frame_registry._page_frames["page-gc"], weakref.WeakSet)

        del frame
        del req
        gc.collect()

        assert frame_ref() is None
        assert req_ref() is None
        assert len(recorder.frame_registry._mapping) == 0
        assert len(recorder._pw_req_ids) == 0

    def test_recorded_hosts_survive_begin_drain_until_after_browser_stop_join(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        recorder.start_recording()

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        req = FakeRequest("r-host", "https://App.Example.Test/api/data", frame=frame)
        req._response = FakeResponse(req, body=b"{}")
        recorder.handle_request(req, "page-001")
        recorder.handle_request_finished(req)
        recorder.loader_to_seq["loader-abc"] = 1

        assert "app.example.test" in recorder.recorded_hosts

        # begin_drain() MUST NOT clear recorded_hosts or loader_to_seq
        recorder.begin_drain()
        assert "app.example.test" in recorder.recorded_hosts
        assert recorder.loader_to_seq == {"loader-abc": 1}

        # Reset for finalize_capture_session() ordering test
        recorder._state = CaptureState.RECORDING
        events = []

        class _FakeBM:
            def stop(self):
                events.append(("stop", set(recorder.recorded_hosts), recorder.state))

            def is_alive(self):
                return True

            def join(self, timeout=None):
                events.append(("join", set(recorder.recorded_hosts), recorder.state, timeout))

        bm = _FakeBM()
        result = finalize_capture_session(
            recorder,
            browser_manager=bm,
            storage=storage,
            drain_timeout=0.05,
            join_timeout=3.0,
        )

        assert events == [
            ("stop", {"app.example.test"}, CaptureState.DRAINING),
            ("join", {"app.example.test"}, CaptureState.DRAINING, 3.0),
        ]
        assert recorder.state == CaptureState.SEALED
        assert recorder.recorded_hosts == set()
        assert recorder.loader_to_seq == {}
        assert result.ok is True
        assert result.session_status == "OK"

        # Calling finalize_capture_session again is idempotent
        result2 = finalize_capture_session(recorder, browser_manager=None, storage=storage)
        assert result2.already_finalized is True

    def test_handle_request_and_ws_frame_recheck_state_under_lock(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        recorder.start_recording()
        recorder.attach_cdp_websocket("ws://race.test/ws", "ws-race", "page-001", {})

        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        class _RacingRequest(FakeRequest):
            @property
            def post_data_buffer(self):
                # Simulate seal_and_flush() racing while post_data is read off-lock
                recorder.seal_and_flush()
                return b"\x00\x01binary"

            @post_data_buffer.setter
            def post_data_buffer(self, _value):
                pass

        req = _RacingRequest("r-race", "http://race.test/upload", method="POST", frame=frame)
        recorder.handle_request(req, "page-001")

        assert recorder.state == CaptureState.SEALED
        assert recorder.pending_pw == {}
        req_bodies_dir = os.path.join(storage.capture_dir, "request_bodies")
        assert not os.path.exists(req_bodies_dir) or os.listdir(req_bodies_dir) == []

        # Also verify WS frame rechecks state under lock when begin_drain() races
        # mid-handler between Lock #1 and Lock #2 (off-lock decode hook).
        import base64

        recorder2, storage2, _ = _make_recorder(isolated_capture_dir, gui_queue)
        recorder2.start_recording()
        recorder2.attach_cdp_websocket("ws://race.test/ws2", "ws-race-2", "page-001", {})
        hook_called = []
        real_b64decode = base64.b64decode

        def _racing_b64decode(data):
            hook_called.append(True)
            recorder2.begin_drain()
            return real_b64decode(data)

        orig_b64decode = base64.b64decode
        base64.b64decode = _racing_b64decode
        try:
            payload_b64 = base64.b64encode(b"x" * 1200).decode("ascii")
            recorder2.attach_cdp_websocket_frame(
                "ws-race-2", "received", {"opcode": 2, "payloadData": payload_b64}
            )
        finally:
            base64.b64decode = orig_b64decode
        assert recorder2.flush_persistence() is True
        assert hook_called == [True]
        assert recorder2.state == CaptureState.DRAINING
        assert recorder2.active_websockets["ws-race-2"].frames == []
        assert recorder2.active_websockets["ws-race-2"].frame_count == 0
        ws_dir = os.path.join(storage2.capture_dir, "websocket")
        assert not os.path.exists(ws_dir) or os.listdir(ws_dir) == []
