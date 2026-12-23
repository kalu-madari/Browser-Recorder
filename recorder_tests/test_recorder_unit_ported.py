"""Pytest-isolated port of the 6 unit tests from root test_recorder_unit.py.

Uses pytest ``tmp_path``, local ``AppConfig`` instances (never mutating the
global ``config`` singleton), weakref-capable fakes from ``conftest.py``, and
explicit ``drain_and_stop()`` + ``close_handles()`` teardown to avoid
``ResourceWarning``s and leaked Windows file handles.
"""

import json
import queue
from pathlib import Path
from typing import Tuple

import pytest

from conftest import FakeFrame, FakePage, FakeRequest, FakeResponse
from config import AppConfig
from network_recorder import NetworkRecorder, PendingPWRecord
from storage import StorageManager


def _make_local_cfg(tmp_path: Path) -> AppConfig:
    return AppConfig(
        output_dir=str(tmp_path),
        user_data_dir=str(tmp_path / "profile"),
        extension_path="",
    )


def _shutdown_recorder(recorder: NetworkRecorder, storage: StorageManager) -> None:
    worker = getattr(recorder, "persistence_worker", None)
    if worker is not None:
        worker.drain_and_stop(timeout=2.0)
    storage.close_handles()


@pytest.fixture
def recorder_env(tmp_path: Path) -> Tuple[StorageManager, NetworkRecorder, "queue.Queue"]:
    cfg = _make_local_cfg(tmp_path)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    gui_q: "queue.Queue" = queue.Queue()
    recorder = NetworkRecorder(storage, gui_q, cfg=cfg)
    recorder.start_recording()
    try:
        yield storage, recorder, gui_q
    finally:
        _shutdown_recorder(recorder, storage)


@pytest.mark.unit
def test_handle_page_close_cleans_pending_pw_and_preserves_other_pages(recorder_env) -> None:
    _storage, recorder, _gui_q = recorder_env
    page1 = FakePage("page-001")
    page2 = FakePage("page-002")
    f1 = FakeFrame("frame-guid-1", page1)
    f2 = FakeFrame("frame-guid-2", page2)

    recorder.attach_cdp_request(
        "http://ex.com/1", "GET", "cdp-1", {"type": "other"}, {"frameId": "F1"}, "page-001"
    )
    req1 = FakeRequest("pw-guid-1", "http://ex.com/1", frame=f1)
    recorder.handle_request(req1, "page-001")
    req1_id = recorder.get_pw_request_id(req1)

    recorder.attach_cdp_request(
        "http://ex.com/2", "GET", "cdp-2", {"type": "other"}, {"frameId": "F2"}, "page-002"
    )
    req2 = FakeRequest("pw-guid-2", "http://ex.com/2", frame=f2)
    recorder.handle_request(req2, "page-002")
    req2_id = recorder.get_pw_request_id(req2)

    recorder.handle_page_close("page-001")

    assert "cdp-1" not in recorder.pending_cdp
    assert req1_id not in recorder.pending_pw
    assert "cdp-2" in recorder.pending_cdp
    assert req2_id in recorder.pending_pw


@pytest.mark.unit
def test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw(recorder_env) -> None:
    storage, recorder, _gui_q = recorder_env
    page1 = FakePage("page-001")
    frame = FakeFrame("frame-guid-1", page1)
    recorder.frame_registry.map_frame(frame, "CDP-FRAME-42")
    recorder.pending_pw["pw-guid-99"] = PendingPWRecord(
        pw_id="pw-guid-99",
        page_id="page-001",
        pw_frame=frame,
        url="http://ex.com/unfinished",
        method="GET",
        request_headers={},
        resource_type="xhr",
        frame_url="http://ex.com/",
        request_cookies=[],
        post_data=None,
        post_data_file=None,
        request_time="2026-01-01T00:00:00",
        request_obj=None,
    )

    # Fast drain_timeout avoids waiting 5s while verifying preserved FrameRegistry.
    recorder.stop_recording(drain_timeout=0.05)

    with open(storage.manifest_path, "r", encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    assert len(rows) == 1
    assert rows[0]["frame_id"] == "CDP-FRAME-42"
    assert recorder.frame_registry.get_cdp_frame_id(frame) == "CDP-FRAME-42"


@pytest.mark.unit
def test_handle_response_path1_maps_frame_registry(recorder_env) -> None:
    _storage, recorder, _gui_q = recorder_env
    page1 = FakePage("page-001")
    frame = FakeFrame("frame-guid-resp", page1)
    timing_cdp = {
        "dnsStart": 0.0,
        "dnsEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "sendStart": 2.0,
        "receiveHeadersEnd": 5.0,
    }
    timing_pw = {
        "domainLookupStart": 0.0,
        "domainLookupEnd": 1.0,
        "connectStart": 1.0,
        "connectEnd": 2.0,
        "requestStart": 2.0,
        "responseStart": 5.0,
    }
    recorder.attach_cdp_request(
        "http://ex.com/a", "GET", "cdp-a", {"type": "other"}, {"frameId": "CDP-F99"}, "page-001"
    )
    recorder.attach_cdp_response({"requestId": "cdp-a", "response": {"timing": timing_cdp}})
    req = FakeRequest("pw-a", "http://ex.com/a", frame=frame, timing=timing_pw)
    recorder.handle_request(req, "page-001")
    recorder.handle_response(FakeResponse(req))

    assert recorder.frame_registry.get_cdp_frame_id(frame) == "CDP-F99"


@pytest.mark.unit
def test_handle_request_failed_navigation_with_none_frame_does_not_crash(recorder_env) -> None:
    storage, recorder, _gui_q = recorder_env
    req = FakeRequest("pw-fail-nav", "http://ex.com/nav", frame=None, is_nav=True)
    recorder.handle_request_failed(req)
    assert recorder.flush_persistence() is True

    with open(storage.manifest_path, "r", encoding="utf-8") as fh:
        rows = [json.loads(line) for line in fh if line.strip()]
    assert len(rows) == 1
    assert rows[0]["error"] == "net::ERR_FAILED"


@pytest.mark.unit
def test_poll_queues_updates_stats_for_small_batches(tmp_path: Path) -> None:
    import tkinter as tk
    from gui import AppGUI
    from models import GUIEvent, TransactionState

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")

    cfg = _make_local_cfg(tmp_path)
    storage = None
    recorder = None
    try:
        root.withdraw()
        app = AppGUI(root)
        storage = StorageManager(str(tmp_path), cfg=cfg)
        recorder = NetworkRecorder(storage, app.gui_queue, cfg=cfg)
        app.storage = storage
        app.recorder = recorder

        txn = TransactionState(
            id="tx-1",
            sequence=1,
            url="http://example.com/",
            method="GET",
            request_headers={},
            request_time="2026-01-01T12:00:00",
            resource_type="document",
            page_id="page-001",
            frame_id="main",
            frame_url="http://example.com/",
            response_time="2026-01-01T12:00:01",
            status=200,
            completed=True,
        )
        app.storage.finalize_transaction(txn)
        app.gui_queue.put(GUIEvent(type="STARTED", transaction=txn))
        app.gui_queue.put(GUIEvent(type="COMPLETED", transaction=txn))

        app.poll_queues()
        stats_text = app.lbl_stats.cget("text")
        assert "Requests: 1" in stats_text
        assert "Responses: 1" in stats_text
    finally:
        if recorder is not None and storage is not None:
            _shutdown_recorder(recorder, storage)
        elif storage is not None:
            storage.close_handles()
        try:
            root.destroy()
        except Exception:
            pass


@pytest.mark.unit
def test_navigation_maps_correct_tab_main_frame(tmp_path: Path) -> None:
    from browser_manager import BrowserManager

    cfg = _make_local_cfg(tmp_path)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    gui_q: "queue.Queue" = queue.Queue()
    recorder = NetworkRecorder(storage, gui_q, cfg=cfg)
    try:
        bm = BrowserManager(recorder, gui_q, browser_mode="isolated", cfg=cfg)

        p1 = FakePage("page-001")
        p2 = FakePage("page-002")
        f1 = FakeFrame("main-frame-1", p1, "http://tab1.test/")
        f2 = FakeFrame("main-frame-2", p2, "http://tab2.test/")
        p1.main_frame = f1
        p2.main_frame = f2

        bm.primary_page = p1
        bm.pages_by_id["page-001"] = p1
        bm.pages_by_id["page-002"] = p2

        bm._handle_navigation_event(
            "page-001", {"frame": {"id": "CDP-MAIN-1", "url": "http://tab1.test/"}}, False
        )
        bm._handle_navigation_event(
            "page-002", {"frame": {"id": "CDP-MAIN-2", "url": "http://tab2.test/"}}, False
        )

        assert recorder.frame_registry.get_cdp_frame_id(f1) == "CDP-MAIN-1"
        assert recorder.frame_registry.get_cdp_frame_id(f2) == "CDP-MAIN-2"
    finally:
        _shutdown_recorder(recorder, storage)
