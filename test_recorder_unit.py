"""Unit tests for recorder, GUI, and replay bugfixes (no live browser required)."""

import json
import os
import queue
import shutil
import tempfile
import unittest

from network_recorder import NetworkRecorder, PendingPWRecord
from storage import StorageManager


class _FakeImpl:
    def __init__(self, guid):
        self._guid = guid


class _FakePage:
    def __init__(self, page_id):
        self._page_id = page_id
        self.main_frame = None


class _FakeFrame:
    def __init__(self, guid, page, url="http://example.com/", name=""):
        self._impl_obj = _FakeImpl(guid)
        self.page = page
        self.url = url
        self.name = name


class _FakeRequest:
    def __init__(self, guid, url="http://example.com/api", method="GET",
                 frame=None, timing=None, failure="net::ERR_FAILED",
                 is_nav=False):
        self._impl_obj = _FakeImpl(guid)
        self.url = url
        self.method = method
        self.headers = {}
        self.resource_type = "xhr"
        self.frame = frame
        self.timing = timing
        self.failure = failure
        self._is_nav = is_nav
        self.post_data = None
        self.post_data_buffer = None

    def is_navigation_request(self):
        return self._is_nav

    def response(self):
        return None


class _FakeResponse:
    def __init__(self, request, status=200, status_text="OK", headers=None, body=b"ok"):
        self.request = request
        self.status = status
        self.status_text = status_text
        self.headers = headers or {"content-type": "text/plain"}
        self._body = body

    def body(self):
        return self._body


class TestNetworkRecorderFixes(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="test_nr_fixes_")
        self.storage = StorageManager(self.tmp_dir)
        self.gui_q = queue.Queue()
        self.recorder = NetworkRecorder(self.storage, self.gui_q)
        self.recorder.start_recording()

    def tearDown(self):
        if getattr(self.recorder, "persistence_worker", None) is not None:
            self.recorder.persistence_worker.drain_and_stop(timeout=2.0)
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_handle_page_close_cleans_pending_pw_and_preserves_other_pages(self):
        page1 = _FakePage("page-001")
        page2 = _FakePage("page-002")
        f1 = _FakeFrame("frame-guid-1", page1)
        f2 = _FakeFrame("frame-guid-2", page2)

        self.recorder.attach_cdp_request("http://ex.com/1", "GET", "cdp-1", {"type": "other"}, {"frameId": "F1"}, "page-001")
        req1 = _FakeRequest("pw-guid-1", "http://ex.com/1", frame=f1)
        self.recorder.handle_request(req1, "page-001")
        req1_id = self.recorder.get_pw_request_id(req1)
        self.recorder.attach_cdp_request("http://ex.com/2", "GET", "cdp-2", {"type": "other"}, {"frameId": "F2"}, "page-002")
        req2 = _FakeRequest("pw-guid-2", "http://ex.com/2", frame=f2)
        self.recorder.handle_request(req2, "page-002")
        req2_id = self.recorder.get_pw_request_id(req2)

        self.recorder.handle_page_close("page-001")

        self.assertNotIn("cdp-1", self.recorder.pending_cdp)
        self.assertNotIn(req1_id, self.recorder.pending_pw)
        self.assertIn("cdp-2", self.recorder.pending_cdp)
        self.assertIn(req2_id, self.recorder.pending_pw)

    def test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw(self):
        page1 = _FakePage("page-001")
        frame = _FakeFrame("frame-guid-1", page1)
        self.recorder.frame_registry.map_frame(frame, "CDP-FRAME-42")
        self.recorder.pending_pw["pw-guid-99"] = PendingPWRecord(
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

        # Fast drain_timeout avoids waiting 5s while verifying preserved FrameRegistry
        self.recorder.stop_recording(drain_timeout=0.05)

        with open(self.storage.manifest_path, "r", encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["frame_id"], "CDP-FRAME-42")
        self.assertEqual(self.recorder.frame_registry.get_cdp_frame_id(frame), "CDP-FRAME-42")

    def test_handle_response_path1_maps_frame_registry(self):
        page1 = _FakePage("page-001")
        frame = _FakeFrame("frame-guid-resp", page1)
        timing_cdp = {
            "dnsStart": 0.0, "dnsEnd": 1.0,
            "connectStart": 1.0, "connectEnd": 2.0,
            "sendStart": 2.0, "receiveHeadersEnd": 5.0,
        }
        timing_pw = {
            "domainLookupStart": 0.0, "domainLookupEnd": 1.0,
            "connectStart": 1.0, "connectEnd": 2.0,
            "requestStart": 2.0, "responseStart": 5.0,
        }
        self.recorder.attach_cdp_request("http://ex.com/a", "GET", "cdp-a", {"type": "other"}, {"frameId": "CDP-F99"}, "page-001")
        self.recorder.attach_cdp_response({"requestId": "cdp-a", "response": {"timing": timing_cdp}})
        req = _FakeRequest("pw-a", "http://ex.com/a", frame=frame, timing=timing_pw)
        self.recorder.handle_request(req, "page-001")
        self.recorder.handle_response(_FakeResponse(req))

        self.assertEqual(self.recorder.frame_registry.get_cdp_frame_id(frame), "CDP-F99")

    def test_handle_request_failed_navigation_with_none_frame_does_not_crash(self):
        req = _FakeRequest("pw-fail-nav", "http://ex.com/nav", frame=None, is_nav=True)
        self.recorder.handle_request_failed(req)
        self.assertTrue(self.recorder.flush_persistence())

        with open(self.storage.manifest_path, "r", encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["error"], "net::ERR_FAILED")


class TestGUIFixes(unittest.TestCase):
    def test_poll_queues_updates_stats_for_small_batches(self):
        import tkinter as tk
        from gui import AppGUI
        from models import GUIEvent, TransactionState

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")

        tmp_dir = tempfile.mkdtemp(prefix="test_gui_fixes_")
        try:
            root.withdraw()
            app = AppGUI(root)
            app.storage = StorageManager(tmp_dir)
            app.recorder = NetworkRecorder(app.storage, app.gui_queue)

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
            self.assertIn("Requests: 1", stats_text)
            self.assertIn("Responses: 1", stats_text)
        finally:
            try:
                root.destroy()
            except Exception:
                pass
            shutil.rmtree(tmp_dir, ignore_errors=True)


class TestBrowserManagerFixes(unittest.TestCase):
    def test_navigation_maps_correct_tab_main_frame(self):
        from browser_manager import BrowserManager

        tmp_dir = tempfile.mkdtemp(prefix="test_bm_fixes_")
        try:
            storage = StorageManager(tmp_dir)
            gui_q = queue.Queue()
            recorder = NetworkRecorder(storage, gui_q)
            bm = BrowserManager(recorder, gui_q)

            p1 = _FakePage("page-001")
            p2 = _FakePage("page-002")
            f1 = _FakeFrame("main-frame-1", p1, "http://tab1.test/")
            f2 = _FakeFrame("main-frame-2", p2, "http://tab2.test/")
            p1.main_frame = f1
            p2.main_frame = f2
            p1.is_closed = lambda: False
            p2.is_closed = lambda: False

            bm.primary_page = p1
            bm.pages_by_id["page-001"] = p1
            bm.pages_by_id["page-002"] = p2

            bm._handle_navigation_event("page-001", {"frame": {"id": "CDP-MAIN-1", "url": "http://tab1.test/"}}, False)
            bm._handle_navigation_event("page-002", {"frame": {"id": "CDP-MAIN-2", "url": "http://tab2.test/"}}, False)

            self.assertEqual(recorder.frame_registry.get_cdp_frame_id(f1), "CDP-MAIN-1")
            self.assertEqual(recorder.frame_registry.get_cdp_frame_id(f2), "CDP-MAIN-2")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
