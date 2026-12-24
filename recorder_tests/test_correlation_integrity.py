"""Unit tests for correlation integrity, BodyStatus, failure_group_id, and post_data_sha256."""

import hashlib
import json
import os

import pytest

from conftest import FakeFrame, FakePage, FakeRequest, FakeResponse
from config import AppConfig
from models import BodyStatus, SCHEMA_VERSION
from network_recorder import NetworkRecorder
from storage import StorageManager


def _make_recorder(capture_dir: str, gui_queue, *, failure_window: float = 2.0):
    cfg = AppConfig()
    storage = StorageManager(capture_dir, cfg=cfg)
    recorder = NetworkRecorder(
        storage,
        gui_queue,
        cfg=cfg,
        drain_timeout=0.05,
        failure_group_window_sec=failure_window,
    )
    recorder.start_recording()
    return recorder, storage, cfg


def _read_manifest(storage: StorageManager, recorder: NetworkRecorder = None):
    if recorder is not None:
        recorder.flush_persistence()
    if not os.path.exists(storage.manifest_path):
        return []
    with open(storage.manifest_path, "r", encoding="utf-8") as fh:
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


@pytest.mark.unit
class TestFingerprintCorrelationSafety:
    def test_unmatched_lookup_leaves_bucket_intact(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page1 = FakePage("page-001")
        page2 = FakePage("page-002")
        f1 = FakeFrame("f1", page1)
        f2 = FakeFrame("f2", page2)

        recorder.attach_cdp_request("http://ex.com/a", "GET", "cdp-a", {}, {"frameId": "FA"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-a", "response": {"timing": _same_cdp_timing()}})

        # Different URL sharing the exact same timing fingerprint must NOT steal cdp-a
        other_url_req = FakeRequest("pw-other-url", "http://ex.com/b", frame=f1, timing=_same_pw_timing())
        other_url_resp = FakeResponse(other_url_req, body=b"other")
        recorder.handle_request(other_url_req, "page-001")
        recorder.handle_response(other_url_resp)
        assert "cdp-a" in recorder.pending_cdp

        # Different page_id sharing URL, method, and timing fp must NOT steal cdp-a
        other_page_req = FakeRequest("pw-other-page", "http://ex.com/a", frame=f2, timing=_same_pw_timing())
        other_page_resp = FakeResponse(other_page_req, body=b"other-page")
        recorder.handle_request(other_page_req, "page-002")
        recorder.handle_response(other_page_resp)
        assert "cdp-a" in recorder.pending_cdp

        # Matching request still correlates cleanly
        real_req = FakeRequest("pw-real", "http://ex.com/a", frame=f1, timing=_same_pw_timing())
        real_resp = FakeResponse(real_req, body=b"real-body")
        recorder.handle_request(real_req, "page-001")
        recorder.handle_response(real_resp)
        recorder.handle_request_finished(real_req)
        recorder.handle_request_finished(other_url_req)
        recorder.handle_request_finished(other_page_req)

        rows = {r["url"] + "|" + r["page_id"]: r for r in _read_manifest(storage, recorder)}
        assert rows["http://ex.com/a|page-001"]["id"] == "cdp-a"
        assert rows["http://ex.com/a|page-001"]["correlation_state"] == "CDP_CORRELATED"
        assert rows["http://ex.com/b|page-001"]["correlation_state"] == "PLAYWRIGHT_ONLY"
        assert rows["http://ex.com/a|page-002"]["correlation_state"] == "PLAYWRIGHT_ONLY"

    def test_ambiguous_collision_emits_candidates_without_cross_wiring(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("http://ex.com/dup", "GET", "cdp-1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_request("http://ex.com/dup", "GET", "cdp-2", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-1", "response": {"timing": _same_cdp_timing()}})
        recorder.attach_cdp_response({"requestId": "cdp-2", "response": {"timing": _same_cdp_timing()}})

        req = FakeRequest("pw-dup", "http://ex.com/dup", frame=frame, timing=_same_pw_timing())
        resp = FakeResponse(req, body=b"dup-payload")
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        # Neither CDP candidate was popped/cross-wired
        assert "cdp-1" in recorder.pending_cdp
        assert "cdp-2" in recorder.pending_cdp
        assert recorder.active_transactions == {}

        # Even if one CDP record disappears before requestfinished, stashed ambiguity stays intact
        recorder.pending_cdp.pop("cdp-1", None)
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["correlation_state"] == "AMBIGUOUS_COLLISION"
        assert row["collision_candidates"] == [1, 2]
        assert row["body_status"] == BodyStatus.SAVED.value
        assert row["schema_version"] == SCHEMA_VERSION
        assert recorder.counters["fingerprint_collisions"] == 1
        assert recorder.counters["fp_duplicate_registrations"] == 1


@pytest.mark.unit
class TestBodyFinalizationAndStatus:
    def test_all_three_paths_save_response_bodies(self, isolated_capture_dir, gui_queue):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        # Path 1: CDP responseReceived arrives before Playwright response
        r1 = FakeRequest("pw-1", "http://ex.com/p1", frame=frame, timing=_same_pw_timing())
        resp1 = FakeResponse(r1, body=b"path1-bytes")
        recorder.attach_cdp_request("http://ex.com/p1", "GET", "cdp-p1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_response({"requestId": "cdp-p1", "response": {"timing": _same_cdp_timing()}})
        recorder.handle_request(r1, "page-001")
        recorder.handle_response(resp1)
        recorder.handle_request_finished(r1)

        # Path 2: CDP responseReceived arrives BETWEEN Playwright response and requestfinished
        r2 = FakeRequest("pw-2", "http://ex.com/p2", frame=frame, timing=_same_pw_timing())
        resp2 = FakeResponse(r2, body=b"path2-bytes")
        recorder.attach_cdp_request("http://ex.com/p2", "GET", "cdp-p2", {}, {"frameId": "F1"}, "page-001")
        recorder.handle_request(r2, "page-001")
        recorder.handle_response(resp2)
        recorder.attach_cdp_response({"requestId": "cdp-p2", "response": {"timing": _same_cdp_timing()}})
        recorder.handle_request_finished(r2)

        # Path 3: PLAYWRIGHT_ONLY (no timing proof)
        r3 = FakeRequest("pw-3", "http://ex.com/p3", frame=frame, timing=None)
        resp3 = FakeResponse(r3, body=b"path3-bytes")
        recorder.handle_request(r3, "page-001")
        recorder.handle_response(resp3)
        recorder.handle_request_finished(r3)

        rows = {r["url"]: r for r in _read_manifest(storage, recorder)}
        for url, expected in (
            ("http://ex.com/p1", b"path1-bytes"),
            ("http://ex.com/p2", b"path2-bytes"),
            ("http://ex.com/p3", b"path3-bytes"),
        ):
            row = rows[url]
            assert row["body_status"] == BodyStatus.SAVED.value
            assert row["error"] is None
            assert row["resource"] is not None
            saved_path = os.path.join(storage.capture_dir, row["resource"]["file_path"])
            with open(saved_path, "rb") as fh:
                assert fh.read() == expected
        assert rows["http://ex.com/p1"]["correlation_state"] == "CDP_CORRELATED"
        assert rows["http://ex.com/p2"]["correlation_state"] == "CDP_CORRELATED"
        assert rows["http://ex.com/p3"]["correlation_state"] == "PLAYWRIGHT_ONLY"

    @pytest.mark.parametrize(
        "method,status,body,body_error,expected_status,expect_error",
        [
            ("GET", 200, b"", None, BodyStatus.EMPTY.value, None),
            ("HEAD", 200, b"", None, BodyStatus.NOT_APPLICABLE.value, None),
            ("GET", 204, b"", None, BodyStatus.NOT_APPLICABLE.value, None),
            ("GET", 304, b"", None, BodyStatus.NOT_APPLICABLE.value, None),
            ("GET", 302, b"", None, BodyStatus.NOT_APPLICABLE.value, None),
            ("GET", 200, b"", RuntimeError("evicted"), BodyStatus.UNAVAILABLE.value, "Body unavailable"),
        ],
    )
    def test_body_status_semantics(
        self,
        isolated_capture_dir,
        gui_queue,
        method,
        status,
        body,
        body_error,
        expected_status,
        expect_error,
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        req = FakeRequest("pw-bs", f"http://ex.com/{method}-{status}", method=method, frame=frame)
        resp = FakeResponse(req, status=status, body=body, body_error=body_error)
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["body_status"] == expected_status
        assert rows[0]["error"] == expect_error


@pytest.mark.unit
class TestFailureGroupsAndPostDataSha256:
    def test_failure_group_pairs_symmetrically_and_does_not_collapse_retries(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        # Pair 1: CDP then PW (with #fragment stripped during normalization)
        recorder.attach_cdp_request("http://ex.com/flaky#one", "GET", "cdp-f1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_loading_finished("cdp-f1", error="net::ERR_CONNECTION_RESET")
        pw1 = FakeRequest("pw-f1", "http://ex.com/flaky#two", frame=frame, failure="net::ERR_CONNECTION_RESET")
        recorder.handle_request(pw1, "page-001")
        recorder.handle_request_failed(pw1)

        # Pair 2: PW then CDP for a second distinct retry on the same URL
        pw2 = FakeRequest("pw-f2", "http://ex.com/flaky", frame=frame, failure="net::ERR_ABORTED")
        recorder.handle_request(pw2, "page-001")
        recorder.handle_request_failed(pw2)
        recorder.attach_cdp_request("http://ex.com/flaky", "GET", "cdp-f2", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_loading_finished("cdp-f2", error="net::ERR_ABORTED")

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 4
        assert rows[0]["failure_group_id"] == rows[1]["failure_group_id"]
        assert rows[0]["failure_ambiguity"] is False
        assert rows[1]["failure_ambiguity"] is False

        assert rows[2]["failure_group_id"] == rows[3]["failure_group_id"]
        assert rows[2]["failure_group_id"] != rows[0]["failure_group_id"]
        assert rows[2]["failure_ambiguity"] is False
        assert rows[3]["failure_ambiguity"] is False

    def test_failure_group_sets_ambiguity_when_multiple_unpaired_siblings_exist(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("http://ex.com/burst", "POST", "cdp-b1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_loading_finished("cdp-b1", error="net::ERR_FAILED")
        recorder.attach_cdp_request("http://ex.com/burst", "POST", "cdp-b2", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_loading_finished("cdp-b2", error="net::ERR_FAILED")

        pw_b = FakeRequest("pw-b1", "http://ex.com/burst", method="POST", frame=frame, failure="net::ERR_FAILED")
        recorder.handle_request(pw_b, "page-001")
        recorder.handle_request_failed(pw_b)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 3
        assert rows[2]["failure_ambiguity"] is True
        assert rows[2]["failure_group_id"] == rows[0]["failure_group_id"]

    def test_post_data_sha256_uses_exact_raw_bytes_and_schema_version_2(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        raw_payload = b"\x00\x01binary-body\xff\xfe"

        req = FakeRequest(
            "pw-post",
            "http://ex.com/upload",
            method="POST",
            frame=frame,
            post_data=None,
            post_data_buffer=raw_payload,
        )
        req._response = FakeResponse(req, body=b"ok")
        recorder.handle_request(req, "page-001")
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["schema_version"] == SCHEMA_VERSION
        assert row["post_data_sha256"] == hashlib.sha256(raw_payload).hexdigest()
        assert row["post_data_file"] is not None

    def test_playwright_ipc_reads_occur_off_lock(self, isolated_capture_dir, gui_queue):
        import threading

        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        checked = []

        def _assert_lock_free(label: str) -> None:
            result = []

            def _probe():
                acquired = recorder.lock.acquire(blocking=False)
                if acquired:
                    recorder.lock.release()
                result.append(acquired)

            t = threading.Thread(target=_probe)
            t.start()
            t.join(timeout=2.0)
            assert result == [True], f"recorder.lock was held during {label}"
            checked.append(label)

        class _LockCheckRequest(FakeRequest):
            @property
            def timing(self):
                _assert_lock_free("request.timing")
                return self._timing

            @timing.setter
            def timing(self, val):
                self._timing = val

            @property
            def headers(self):
                _assert_lock_free("request.headers")
                return self._headers

            @headers.setter
            def headers(self, val):
                self._headers = val

            def response(self):
                _assert_lock_free("request.response()")
                return self._response

        class _LockCheckResponse(FakeResponse):
            @property
            def headers(self):
                _assert_lock_free("response.headers")
                return self._headers

            @headers.setter
            def headers(self, val):
                self._headers = val

        pw_timing = {
            "domainLookupStart": 0.0,
            "domainLookupEnd": 1.0,
            "connectStart": 1.0,
            "connectEnd": 2.0,
            "requestStart": 2.0,
            "responseStart": 5.0,
        }
        req = _LockCheckRequest("pw-lock-1", "http://ex.com/lock", frame=frame, timing=pw_timing)
        resp = _LockCheckResponse(req, body=b"ok")
        req._response = resp
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)

        fail_req = _LockCheckRequest("pw-lock-2", "http://ex.com/fail", frame=frame, failure="net::ERR_FAILED")
        recorder.handle_request_failed(fail_req)

        assert "request.timing" in checked
        assert "response.headers" in checked
        assert "request.headers" in checked
        assert "request.response()" in checked
        assert len(_read_manifest(storage, recorder)) == 2

    def test_failed_and_incomplete_finalizations_never_leave_body_status_pending(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        page2 = FakePage("page-002")
        f1 = FakeFrame("f1", page)
        f2 = FakeFrame("f2", page2)

        # 1. CDP failure
        recorder.attach_cdp_request("http://ex.com/cdp-fail", "GET", "cdp-fail-1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_loading_finished("cdp-fail-1", error="net::ERR_FAILED")

        # 2. PW failure
        pw_fail = FakeRequest("pw-fail-1", "http://ex.com/pw-fail", frame=f1, failure="net::ERR_ABORTED")
        recorder.handle_request(pw_fail, "page-001")
        recorder.handle_request_failed(pw_fail)

        # 3. Active transaction finalized by page close
        from models import TransactionState
        active_close_txn = TransactionState(
            id="cdp-close-1",
            sequence=100,
            url="http://ex.com/page-close",
            method="GET",
            request_headers={},
            request_time="2026-01-01T00:00:00",
            resource_type="xhr",
            page_id="page-002",
            frame_id="F2",
            frame_url="http://ex.com/",
        )
        recorder.active_transactions["cdp-close-1"] = active_close_txn
        recorder.pw_to_active["pw-close-1"] = "cdp-close-1"
        recorder.handle_page_close("page-002")

        # 4. Active transaction, CDP orphan, and PW orphan flushed on seal_and_flush
        active_seal_txn = TransactionState(
            id="cdp-seal-1",
            sequence=101,
            url="http://ex.com/active-seal",
            method="GET",
            request_headers={},
            request_time="2026-01-01T00:00:00",
            resource_type="xhr",
            page_id="page-001",
            frame_id="F1",
            frame_url="http://ex.com/",
        )
        recorder.active_transactions["cdp-seal-1"] = active_seal_txn
        recorder.attach_cdp_request("http://ex.com/cdp-orphan", "GET", "cdp-orphan-1", {}, {"frameId": "F1"}, "page-001")
        pw_orphan = FakeRequest("pw-orphan-1", "http://ex.com/pw-orphan", frame=f1)
        recorder.handle_request(pw_orphan, "page-001")
        recorder.seal_and_flush()

        rows_by_url = {row["url"]: row for row in _read_manifest(storage, recorder)}
        assert rows_by_url["http://ex.com/cdp-fail"]["body_status"] == BodyStatus.NOT_APPLICABLE.value
        assert rows_by_url["http://ex.com/pw-fail"]["body_status"] == BodyStatus.NOT_APPLICABLE.value
        assert rows_by_url["http://ex.com/page-close"]["body_status"] == BodyStatus.UNAVAILABLE.value
        assert rows_by_url["http://ex.com/active-seal"]["body_status"] == BodyStatus.UNAVAILABLE.value
        assert rows_by_url["http://ex.com/cdp-orphan"]["body_status"] == BodyStatus.UNAVAILABLE.value
        assert rows_by_url["http://ex.com/pw-orphan"]["body_status"] == BodyStatus.UNAVAILABLE.value
        assert all(r["body_status"] != BodyStatus.PENDING.value for r in rows_by_url.values())

    def test_handle_request_failed_path3_saves_binary_post_data_buffer(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        raw_payload = b"\x00\x02failed-binary\xfe\xff"

        # Call handle_request_failed directly without prior handle_request (Path 3 fallback)
        req = FakeRequest(
            "pw-fail-bin",
            "http://ex.com/fail-upload",
            method="POST",
            frame=frame,
            failure="net::ERR_CONNECTION_RESET",
            post_data=None,
            post_data_buffer=raw_payload,
        )
        recorder.handle_request_failed(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["correlation_state"] == "PLAYWRIGHT_ONLY_FAILED"
        assert row["post_data_sha256"] == hashlib.sha256(raw_payload).hexdigest()
        assert row["post_data_file"] is not None
        assert os.path.isfile(os.path.join(storage.capture_dir, row["post_data_file"]))
        with open(os.path.join(storage.capture_dir, row["post_data_file"]), "rb") as fh:
            assert fh.read() == raw_payload

    def test_duplicate_handle_response_for_correlated_pw_id_is_ignored(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request("http://ex.com/dup-resp", "GET", "cdp-r1", {}, {"frameId": "F1"}, "page-001")
        recorder.attach_cdp_request("http://ex.com/dup-resp", "GET", "cdp-r2", {}, {"frameId": "F1"}, "page-001")

        req = FakeRequest("pw-dup-resp", "http://ex.com/dup-resp", frame=frame, timing=_same_pw_timing())
        resp = FakeResponse(req, body=b"first")
        recorder.handle_request(req, "page-001")

        # Register only cdp-r1 first so the initial handle_response correlates uniquely
        recorder.attach_cdp_response({"requestId": "cdp-r1", "response": {"timing": _same_cdp_timing()}})
        recorder.handle_response(resp)
        assert len(recorder.active_transactions) == 1
        first_cdp_id = next(iter(recorder.active_transactions))

        # Re-register a second matching CDP record and invoke handle_response again for same pw_id
        recorder.attach_cdp_response({"requestId": "cdp-r2", "response": {"timing": _same_cdp_timing()}})
        recorder.handle_response(resp)

        # Must NOT overwrite pw_to_active or orphan the first active transaction
        assert len(recorder.active_transactions) == 1
        assert next(iter(recorder.active_transactions)) == first_cdp_id
        assert "cdp-r2" in recorder.pending_cdp
        recorder.handle_request_finished(req)
        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["id"] == first_cdp_id

    def test_handle_request_finished_path3_saves_binary_post_data_buffer(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        raw_payload = b"\x00\x03finished-bin\xfd\xff"

        req = FakeRequest(
            "pw-fin-bin",
            "http://ex.com/fin-upload",
            method="POST",
            frame=frame,
            post_data=None,
            post_data_buffer=raw_payload,
        )
        req._response = FakeResponse(req, body=b"ok")
        recorder.handle_request_finished(req)

        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        row = rows[0]
        assert row["correlation_state"] == "PLAYWRIGHT_ONLY"
        assert row["post_data_sha256"] == hashlib.sha256(raw_payload).hexdigest()
        assert row["post_data_file"] is not None
        with open(os.path.join(storage.capture_dir, row["post_data_file"]), "rb") as fh:
            assert fh.read() == raw_payload

    def test_path2_fallback_preserves_body_without_orphans(
        self, isolated_capture_dir, gui_queue
    ):
        # Case A: handle_request_finished Path 2 with pw_rec is None
        rec1, st1, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)
        raw_fin = b"\x01\x02path2-fin\xff"
        rec1.attach_cdp_request("http://ex.com/p2-fin", "POST", "cdp-p2-fin", {}, {"frameId": "F1"}, "page-001")
        rec1.attach_cdp_response({"requestId": "cdp-p2-fin", "response": {"timing": _same_cdp_timing()}})
        req_fin = FakeRequest(
            "pw-p2-fin",
            "http://ex.com/p2-fin",
            method="POST",
            frame=frame,
            timing=_same_pw_timing(),
            post_data=None,
            post_data_buffer=raw_fin,
        )
        req_fin._response = FakeResponse(req_fin, body=b"done")
        rec1.handle_request_finished(req_fin)

        rows1 = _read_manifest(st1, rec1)
        assert len(rows1) == 1
        assert rows1[0]["correlation_state"] == "CDP_CORRELATED"
        assert rows1[0]["post_data_sha256"] == hashlib.sha256(raw_fin).hexdigest()
        assert rows1[0]["post_data_file"] is not None
        assert os.listdir(os.path.join(st1.capture_dir, "request_bodies")) == [
            os.path.basename(rows1[0]["post_data_file"])
        ]

        # Case B: handle_request_failed Path 2 with pw_rec is None
        rec2, st2, _ = _make_recorder(isolated_capture_dir, gui_queue)
        raw_fail = b"\x03\x04path2-fail\xfe"
        rec2.attach_cdp_request("http://ex.com/p2-fail", "POST", "cdp-p2-fail", {}, {"frameId": "F1"}, "page-001")
        rec2.attach_cdp_response({"requestId": "cdp-p2-fail", "response": {"timing": _same_cdp_timing()}})
        req_fail = FakeRequest(
            "pw-p2-fail",
            "http://ex.com/p2-fail",
            method="POST",
            frame=frame,
            timing=_same_pw_timing(),
            failure="net::ERR_FAILED",
            post_data=None,
            post_data_buffer=raw_fail,
        )
        rec2.handle_request_failed(req_fail)

        rows2 = _read_manifest(st2, rec2)
        assert len(rows2) == 1
        assert rows2[0]["correlation_state"] == "FAILED_CORRELATED"
        assert rows2[0]["post_data_sha256"] == hashlib.sha256(raw_fail).hexdigest()
        assert rows2[0]["post_data_file"] is not None
        assert os.listdir(os.path.join(st2.capture_dir, "request_bodies")) == [
            os.path.basename(rows2[0]["post_data_file"])
        ]

        # Case C: seal_and_flush() racing before Lock #2 writes NO orphan body file
        rec3, st3, _ = _make_recorder(isolated_capture_dir, gui_queue)

        class _SealOnBufferReq(FakeRequest):
            @property
            def post_data_buffer(self):
                rec3.seal_and_flush()
                return b"\x05\x06never-persist"

            @post_data_buffer.setter
            def post_data_buffer(self, _value):
                pass

        req_race = _SealOnBufferReq(
            "pw-race-fail",
            "http://ex.com/race-fail",
            method="POST",
            frame=frame,
            failure="net::ERR_FAILED",
        )
        rec3.handle_request_failed(req_race)
        assert _read_manifest(st3, rec3) == []
        req_bodies_dir = os.path.join(st3.capture_dir, "request_bodies")
        assert not os.path.exists(req_bodies_dir) or os.listdir(req_bodies_dir) == []

    def test_attach_cdp_response_skips_unknown_and_deduplicates_request_id(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        # Unknown requestId must be ignored without registering a fingerprint
        recorder.attach_cdp_response(
            {"requestId": "cdp-unknown", "response": {"timing": _same_cdp_timing()}}
        )
        assert recorder.cdp_timing_fps == {}
        assert recorder.counters["fp_duplicate_registrations"] == 0

        # Duplicate responseReceived for the same known requestId must not collide with itself
        recorder.attach_cdp_request(
            "http://ex.com/dup-cdp", "GET", "cdp-same", {}, {"frameId": "F1"}, "page-001"
        )
        recorder.attach_cdp_response(
            {"requestId": "cdp-same", "response": {"timing": _same_cdp_timing()}}
        )
        recorder.attach_cdp_response(
            {"requestId": "cdp-same", "response": {"timing": _same_cdp_timing()}}
        )
        assert recorder.counters["fp_duplicate_registrations"] == 0
        assert sum(len(v) for v in recorder.cdp_timing_fps.values()) == 1

        req = FakeRequest("pw-same", "http://ex.com/dup-cdp", frame=frame, timing=_same_pw_timing())
        recorder.handle_request(req, "page-001")
        recorder.handle_response(FakeResponse(req, body=b"ok"))
        recorder.handle_request_finished(req)
        rows = _read_manifest(storage, recorder)
        assert len(rows) == 1
        assert rows[0]["id"] == "cdp-same"
        assert rows[0]["correlation_state"] == "CDP_CORRELATED"
        assert recorder.counters["fingerprint_collisions"] == 0

    def test_late_duplicate_handle_response_after_finish_is_ignored(
        self, isolated_capture_dir, gui_queue
    ):
        recorder, storage, _ = _make_recorder(isolated_capture_dir, gui_queue)
        page = FakePage("page-001")
        frame = FakeFrame("f1", page)

        recorder.attach_cdp_request(
            "http://ex.com/late-dup", "GET", "cdp-ld-1", {}, {"frameId": "F1"}, "page-001"
        )
        recorder.attach_cdp_response(
            {"requestId": "cdp-ld-1", "response": {"timing": _same_cdp_timing()}}
        )
        req = FakeRequest("pw-ld-1", "http://ex.com/late-dup", frame=frame, timing=_same_pw_timing())
        resp = FakeResponse(req, body=b"first")
        recorder.handle_request(req, "page-001")
        recorder.handle_response(resp)
        recorder.handle_request_finished(req)
        assert recorder.active_transactions == {}
        assert recorder.pw_to_active == {}

        # A second identical CDP record arrives while still RECORDING, then a late
        # duplicate handle_response() fires for the already-finished req.
        recorder.attach_cdp_request(
            "http://ex.com/late-dup", "GET", "cdp-ld-2", {}, {"frameId": "F1"}, "page-001"
        )
        recorder.attach_cdp_response(
            {"requestId": "cdp-ld-2", "response": {"timing": _same_cdp_timing()}}
        )
        recorder.handle_response(resp)
        assert recorder.active_transactions == {}
        assert "cdp-ld-2" in recorder.pending_cdp

        # Bounded FIFO eviction check
        recorder._max_finalized_pw_ids = 2
        recorder._finalized_pw_ids.clear()
        recorder._mark_pw_finalized("pw-1")
        recorder._mark_pw_finalized("pw-2")
        recorder._mark_pw_finalized("pw-3")
        assert list(recorder._finalized_pw_ids.keys()) == ["pw-2", "pw-3"]

        # Cleared on seal_and_flush() and prepare_next_session()
        recorder.seal_and_flush()
        assert recorder._finalized_pw_ids == {}
        recorder.prepare_next_session(storage)
        assert recorder._finalized_pw_ids == {}
