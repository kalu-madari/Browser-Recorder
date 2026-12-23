"""Pytest-isolated port of all 40 tests from root test_replay_foundation.py.

Groups:
    1. TestRecordingLoader              (11 unit tests)
    2. TestRequestMatcher               (10 unit tests)
    3. TestPageManager                  ( 6 unit tests)
    4. TestSequenceCoordinator          ( 4 unit tests)
    5. TestNetworkInterceptor           ( 6 unit tests)
    6. TestReplayIntegration            ( 1 integration test)
    7. TestRequestMatcherAdversarial    ( 1 unit test)
    8. TestRecordingLoaderPerformance   ( 1 unit test)

All tests use pytest ``tmp_path``, local ``AppConfig`` instances (never
mutating the global ``config`` singleton), ephemeral ``127.0.0.1:0`` servers,
and leak-free ``shutdown()`` / ``server_close()`` / ``close_handles()`` cleanup.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import queue
import threading
import time
import tracemalloc
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Dict, Tuple

import pytest

from replay.coordinator import SequenceCoordinator
from replay.errors import (
    CorruptBinaryBody,
    MissingBinaryBody,
    MissingPage,
    PageIdentityAmbiguous,
    PageLifecycleMismatch,
    RecordingCorruption,
    RecordingLoadError,
    ReplaySequenceMismatch,
    RequestMismatch,
    UnexpectedRequest,
)
from replay.loader import RecordingLoader
from replay.matcher import RequestMatcher, _candidates_interchangeable
from replay.network import NetworkInterceptor
from replay.pages import PageManager


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_capture_dir(base_path: Path) -> str:
    """Create a minimal valid capture directory structure inside base_path."""
    d = base_path / "capture"
    (d / "resources").mkdir(parents=True, exist_ok=True)
    (d / "request_bodies").mkdir(parents=True, exist_ok=True)
    (d / "dom").mkdir(parents=True, exist_ok=True)
    (d / "websocket").mkdir(parents=True, exist_ok=True)
    (d / "session.json").write_text(
        json.dumps({"session_id": "test", "browser": "Chromium"}),
        encoding="utf-8",
    )
    for name in ("manifest.jsonl", "navigation.jsonl", "interaction.jsonl", "dom.jsonl"):
        (d / name).write_text("", encoding="utf-8")
    return str(d)


def _write_txn(d: str, txn: dict) -> None:
    """Append a transaction to manifest.jsonl."""
    with open(os.path.join(d, "manifest.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(txn) + "\n")


def _make_txn(
    seq: int,
    url: str = "http://example.com/",
    method: str = "GET",
    status: int = 200,
    body: bytes = b"hello",
    page_id: str = "page-001",
    corr: str = "PLAYWRIGHT_ONLY",
    post_data=None,
) -> dict:
    sha = hashlib.sha256(body).hexdigest()
    return {
        "id": f"tx-{seq:06d}",
        "sequence": seq,
        "url": url,
        "method": method,
        "request_headers": {},
        "request_time": "2026-01-01T00:00:00",
        "resource_type": "document",
        "page_id": page_id,
        "frame_id": "unknown",
        "frame_url": "",
        "post_data": post_data,
        "post_data_file": None,
        "request_cookies": [],
        "initiator": None,
        "response_time": "2026-01-01T00:00:01",
        "status": status,
        "status_text": "OK",
        "response_headers": {"content-type": "text/html"},
        "content_type": "text/html",
        "resource": {
            "file_path": f"resources/{seq:06d}.html",
            "size": len(body),
            "sha256": sha,
            "mime_type": "text/html",
            "extension": ".html",
        },
        "error": None,
        "completed": True,
        "completion_time": "2026-01-01T00:00:01",
        "finalized": True,
        "correlation_state": corr,
    }


def _save_body(d: str, relative_path: str, body: bytes) -> None:
    abs_path = os.path.join(d, relative_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "wb") as f:
        f.write(body)


# ---------------------------------------------------------------------------
# 1. RecordingLoader
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRecordingLoader:
    @pytest.fixture(autouse=True)
    def _setup_capture(self, tmp_path: Path) -> None:
        self.d = _make_capture_dir(tmp_path)

    def test_valid_recording_loads(self) -> None:
        body = b"<html>hello</html>"
        txn = _make_txn(1, body=body)
        _write_txn(self.d, txn)
        _save_body(self.d, "resources/000001.html", body)

        loader = RecordingLoader(self.d)
        txns = list(loader.iter_transactions())
        assert len(txns) == 1
        assert txns[0]["sequence"] == 1

    def test_missing_capture_dir_raises(self, tmp_path: Path) -> None:
        missing = tmp_path / "nonexistent" / "abc123"
        with pytest.raises(RecordingLoadError):
            RecordingLoader(str(missing))

    def test_missing_manifest_raises(self) -> None:
        os.remove(os.path.join(self.d, "manifest.jsonl"))
        loader = RecordingLoader(self.d)
        with pytest.raises(RecordingLoadError):
            list(loader.iter_transactions())

    def test_malformed_json_raises_corruption(self) -> None:
        with open(os.path.join(self.d, "manifest.jsonl"), "w", encoding="utf-8") as f:
            f.write('{"sequence": 1, "url": "http://a.com/", "method": "GET", "id": "x"}\n')
            f.write("NOT VALID JSON\n")
            f.write('{"sequence": 2, "url": "http://b.com/", "method": "GET", "id": "y"}\n')
        loader = RecordingLoader(self.d)
        with pytest.raises(RecordingCorruption):
            list(loader.iter_transactions())

    def test_truncated_final_line_tolerated(self) -> None:
        """Truncated final JSONL line is skipped for crash-recovery streaming
        while explicitly recorded in loader.truncated_files (RPL-06)."""
        body = b"hi"
        txn1 = _make_txn(1, body=body)
        _save_body(self.d, "resources/000001.html", body)
        with open(os.path.join(self.d, "manifest.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(txn1) + "\n")
            f.write('{"sequence": 2, "TRUNCATED')
        loader = RecordingLoader(self.d)
        txns = list(loader.iter_transactions())
        assert len(txns) == 1
        assert txns[0]["sequence"] == 1
        assert len(loader.truncated_files) == 1
        assert loader.truncated_files[0]["label"] == "manifest.jsonl"
        assert loader.truncated_files[0]["lineno"] == 2

    def test_load_body_validates_sha256(self) -> None:
        body = b"correct body"
        txn = _make_txn(1, body=body)
        _write_txn(self.d, txn)
        _save_body(self.d, "resources/000001.html", body)

        loader = RecordingLoader(self.d)
        txns = list(loader.iter_transactions())
        data = loader.load_response_body(txns[0])
        assert data == body

    def test_missing_binary_body_raises(self) -> None:
        body = b"not on disk"
        txn = _make_txn(1, body=body)
        _write_txn(self.d, txn)

        loader = RecordingLoader(self.d)
        txns = list(loader.iter_transactions())
        with pytest.raises(MissingBinaryBody):
            loader.load_response_body(txns[0])

    def test_corrupt_binary_body_raises(self) -> None:
        body = b"original"
        txn = _make_txn(1, body=body)
        _write_txn(self.d, txn)
        _save_body(self.d, "resources/000001.html", b"wrong content")

        loader = RecordingLoader(self.d)
        txns = list(loader.iter_transactions())
        with pytest.raises(CorruptBinaryBody):
            loader.load_response_body(txns[0])

    def test_streaming_does_not_load_all_at_once(self) -> None:
        """Confirm the loader is genuinely streaming (returns a generator)."""
        for i in range(1, 6):
            body = f"body{i}".encode()
            txn = _make_txn(i, url=f"http://example.com/r{i}", body=body)
            _write_txn(self.d, txn)
            _save_body(self.d, f"resources/{i:06d}.html", body)

        loader = RecordingLoader(self.d)
        gen = loader.iter_transactions()
        assert inspect.isgenerator(gen)
        txns = list(gen)
        assert len(txns) == 5

    def test_sequence_ordering_preserved(self) -> None:
        """Records are yielded in file order = sequence order."""
        for seq in [3, 1, 2]:
            body = f"body{seq}".encode()
            txn = _make_txn(seq, url=f"http://example.com/r{seq}", body=body)
            _write_txn(self.d, txn)
            _save_body(self.d, f"resources/{seq:06d}.html", body)
        loader = RecordingLoader(self.d)
        txns = list(loader.iter_transactions())
        assert [t["sequence"] for t in txns] == [3, 1, 2]

    def test_optional_manifests_absent_ok(self) -> None:
        """mutations.jsonl / downloads.jsonl may be absent without error."""
        loader = RecordingLoader(self.d)
        assert list(loader.iter_mutations()) == []
        assert list(loader.iter_downloads()) == []


# ---------------------------------------------------------------------------
# 2. RequestMatcher
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRequestMatcher:
    def _make_pool(self, txns) -> RequestMatcher:
        m = RequestMatcher()
        m.load_transactions(iter(txns))
        return m

    def test_simple_get_match(self) -> None:
        txn = _make_txn(1, url="http://example.com/", method="GET", body=b"response")
        m = self._make_pool([txn])
        result = m.match("http://example.com/", "GET", page_id="page-001")
        assert result["sequence"] == 1
        assert m.pending_count() == 0

    def test_url_only_insufficient_when_method_differs(self) -> None:
        txn = _make_txn(1, url="http://example.com/", method="POST", body=b"r")
        m = self._make_pool([txn])
        with pytest.raises(UnexpectedRequest):
            m.match("http://example.com/", "GET", page_id="page-001")

    def test_unexpected_url_raises(self) -> None:
        txn = _make_txn(1, url="http://example.com/a", method="GET", body=b"r")
        m = self._make_pool([txn])
        with pytest.raises(UnexpectedRequest):
            m.match("http://example.com/b", "GET", page_id="page-001")

    def test_concurrent_identical_interchangeable(self) -> None:
        """Two identical GET requests with identical responses -> FIFO is safe."""
        body = b"same response"
        t1 = _make_txn(1, url="http://ex.com/api", method="GET", body=body)
        t2 = _make_txn(2, url="http://ex.com/api", method="GET", body=body)
        m = self._make_pool([t1, t2])
        r1 = m.match("http://ex.com/api", "GET", page_id="page-001")
        r2 = m.match("http://ex.com/api", "GET", page_id="page-001")
        assert sorted([r1["sequence"], r2["sequence"]]) == [1, 2]
        assert m.pending_count() == 0

    def test_post_body_discrimination(self) -> None:
        """Two POSTs to same URL with different bodies match independently."""
        t1 = _make_txn(
            1, url="http://ex.com/submit", method="POST", body=b"resp-a", post_data="payload-a"
        )
        t2 = _make_txn(
            2, url="http://ex.com/submit", method="POST", body=b"resp-b", post_data="payload-b"
        )
        m = self._make_pool([t1, t2])
        r = m.match("http://ex.com/submit", "POST", body=b"payload-b", page_id="page-001")
        assert r["sequence"] == 2
        r2 = m.match("http://ex.com/submit", "POST", body=b"payload-a", page_id="page-001")
        assert r2["sequence"] == 1

    def test_body_mismatch_raises(self) -> None:
        t = _make_txn(1, url="http://ex.com/", method="POST", body=b"resp", post_data="expected")
        m = self._make_pool([t])
        with pytest.raises(RequestMismatch):
            m.match("http://ex.com/", "POST", body=b"wrong payload", page_id="page-001")

    def test_failure_transactions_routed_separately(self) -> None:
        """Failure transactions do not appear as normal matches."""
        t_fail = _make_txn(1, url="http://ex.com/fail", method="GET", body=b"", corr="CDP_ONLY_FAILED")
        t_fail["error"] = "net::ERR_FAILED"
        m = self._make_pool([t_fail])
        with pytest.raises(UnexpectedRequest):
            m.match("http://ex.com/fail", "GET", page_id="page-001")

    def test_match_failure_explicit(self) -> None:
        t_fail = _make_txn(1, url="http://ex.com/fail", method="GET", body=b"", corr="CDP_ONLY_FAILED")
        m = self._make_pool([t_fail])
        result = m.match_failure("http://ex.com/fail", "GET", page_id="page-001")
        assert result is not None
        assert result["sequence"] == 1

    def test_ambiguous_multi_candidate_raises(self) -> None:
        """Two candidates with DIFFERENT responses and no body -> ambiguity."""
        t1 = _make_txn(1, url="http://ex.com/", method="GET", body=b"response-A")
        t2 = _make_txn(2, url="http://ex.com/", method="GET", body=b"response-B")
        m = self._make_pool([t1, t2])
        with pytest.raises(RequestMismatch):
            m.match("http://ex.com/", "GET", body=None, page_id="page-001")

    def test_candidates_interchangeable_helper(self) -> None:
        t1 = _make_txn(1, body=b"same")
        t2 = _make_txn(2, body=b"same")
        assert _candidates_interchangeable([t1, t2]) is True

        t3 = _make_txn(3, body=b"different")
        assert _candidates_interchangeable([t1, t3]) is False

        # Differing volatile/hop-by-hop headers or header casing remain interchangeable.
        t_h1 = _make_txn(4, body=b"same")
        t_h1["response_headers"] = {
            "Content-Type": "text/html",
            "Date": "Mon, 01 Jan 2026 00:00:00 GMT",
            "Content-Length": "4",
            "Transfer-Encoding": "chunked",
        }
        t_h2 = _make_txn(5, body=b"same")
        t_h2["response_headers"] = {
            "content-type": "text/html",
            "date": "Tue, 02 Jan 2026 00:00:00 GMT",
            "content-length": "999",
            "transfer-encoding": "identity",
        }
        assert _candidates_interchangeable([t_h1, t_h2]) is True

        # Differing semantic headers are NOT interchangeable.
        for header, val_a, val_b in (
            ("cache-control", "no-store", "max-age=60"),
            ("set-cookie", "sid=aaa", "sid=bbb"),
            ("x-custom", "one", "two"),
        ):
            ta = _make_txn(6, body=b"same")
            ta["response_headers"] = {"content-type": "text/html", header: val_a}
            tb = _make_txn(7, body=b"same")
            tb["response_headers"] = {"content-type": "text/html", header: val_b}
            assert not _candidates_interchangeable([ta, tb]), (
                f"Expected differing {header} headers not to be interchangeable"
            )


# ---------------------------------------------------------------------------
# 3. PageManager
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestPageManager:
    def test_register_and_get(self) -> None:
        pm = PageManager()
        fake_page = object()
        pm.register_page("page-001", fake_page)
        assert pm.get_page("page-001") is fake_page

    def test_missing_page_raises(self) -> None:
        pm = PageManager()
        with pytest.raises(MissingPage):
            pm.get_page("page-999")

    def test_duplicate_page_id_raises(self) -> None:
        pm = PageManager()
        pm.register_page("page-001", object())
        with pytest.raises(PageIdentityAmbiguous):
            pm.register_page("page-001", object())

    def test_close_page_removes_mapping(self) -> None:
        pm = PageManager()
        pm.register_page("page-001", object())
        pm.close_page("page-001")
        with pytest.raises(MissingPage):
            pm.get_page("page-001")

    def test_close_unregistered_raises(self) -> None:
        pm = PageManager()
        with pytest.raises(PageLifecycleMismatch):
            pm.close_page("page-999")

    def test_multiple_pages(self) -> None:
        pm = PageManager()
        p1, p2 = object(), object()
        pm.register_page("page-001", p1)
        pm.register_page("page-002", p2)
        assert pm.get_page("page-001") is p1
        assert pm.get_page("page-002") is p2
        assert len(pm.active_page_ids) == 2


# ---------------------------------------------------------------------------
# 4. SequenceCoordinator
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestSequenceCoordinator:
    def test_basic_notify_and_query(self) -> None:
        sc = SequenceCoordinator()
        sc.load_sequences([1, 2, 3])
        sc.notify(1)
        assert sc.is_completed(1) is True
        assert sc.is_completed(2) is False
        assert sc.pending_sequences() == [2, 3]

    def test_double_notify_raises(self) -> None:
        sc = SequenceCoordinator()
        sc.load_sequences([1])
        sc.notify(1)
        with pytest.raises(ReplaySequenceMismatch):
            sc.notify(1)

    def test_wait_for_completed_ok(self) -> None:
        sc = SequenceCoordinator()
        sc.load_sequences([1])
        sc.notify(1)
        sc.wait_for(1)

    def test_wait_for_not_completed_raises(self) -> None:
        sc = SequenceCoordinator()
        sc.load_sequences([1])
        with pytest.raises(ReplaySequenceMismatch):
            sc.wait_for(1)


# ---------------------------------------------------------------------------
# 5. NetworkInterceptor -- security and strict mode tests
# ---------------------------------------------------------------------------


class _FakeRoute:
    """Minimal Playwright route double for testing."""

    def __init__(self, url: str, method: str, body=None) -> None:
        self._url = url
        self._method = method
        self._body = body
        self.fulfilled = None
        self.aborted = None
        self.continued = False

    def fulfill(self, **kwargs) -> None:
        self.fulfilled = kwargs

    def abort(self, reason: str = "failed") -> None:
        self.aborted = reason

    def continue_(self) -> None:
        self.continued = True


class _FakeReplayFrame:
    def __init__(self, page) -> None:
        self.page = page


class _FakeReplayRequest:
    def __init__(self, url: str, method: str, body=None, page=None) -> None:
        self.url = url
        self.method = method
        self.post_data_buffer = body
        if page is not None:
            self.frame = _FakeReplayFrame(page)


@pytest.mark.unit
class TestNetworkInterceptor:
    @pytest.fixture(autouse=True)
    def _setup_capture(self, tmp_path: Path) -> None:
        self.d = _make_capture_dir(tmp_path)
        self.fake_page = object()

    def _make_interceptor(self, txns, strict: bool = True) -> Tuple[NetworkInterceptor, list]:
        body = b"response body"
        for txn in txns:
            path = (txn.get("resource") or {}).get("file_path")
            if path and not os.path.exists(os.path.join(self.d, path)):
                _save_body(self.d, path, body)

        loader = RecordingLoader(self.d)
        matcher = RequestMatcher()
        matcher.load_transactions(iter(txns))
        mismatches = []
        page_manager = PageManager()
        page_manager.register_page("page-001", self.fake_page)
        interceptor = NetworkInterceptor(
            loader=loader,
            matcher=matcher,
            page_manager=page_manager,
            on_mismatch=lambda e: mismatches.append(e),
            strict=strict,
        )
        return interceptor, mismatches

    def test_normal_get_fulfilled(self) -> None:
        body = b"hello world"
        txn = _make_txn(1, url="http://example.com/", method="GET", body=body)
        _write_txn(self.d, txn)
        _save_body(self.d, "resources/000001.html", body)

        interceptor, mismatches = self._make_interceptor([txn])
        route = _FakeRoute("http://example.com/", "GET")
        request = _FakeReplayRequest("http://example.com/", "GET", page=self.fake_page)
        interceptor.handle_route(route, request)

        assert route.fulfilled is not None
        assert route.fulfilled["status"] == 200
        assert len(mismatches) == 0

    def test_decoded_body_strips_encoding_and_length_headers(self) -> None:
        """Recorded decoded bodies must not replay stale Content-Encoding or Content-Length."""
        body = b"hello world"
        txn = _make_txn(1, url="http://example.com/compressed", method="GET", body=body)
        txn["response_headers"] = {
            "content-type": "text/html",
            "Content-Encoding": "gzip",
            "Content-Length": "9999",
            "Transfer-Encoding": "chunked",
        }
        _write_txn(self.d, txn)
        _save_body(self.d, "resources/000001.html", body)

        interceptor, mismatches = self._make_interceptor([txn])
        route = _FakeRoute("http://example.com/compressed", "GET")
        request = _FakeReplayRequest("http://example.com/compressed", "GET", page=self.fake_page)
        interceptor.handle_route(route, request)

        assert len(mismatches) == 0
        assert route.fulfilled is not None
        lowered = {k.lower() for k in route.fulfilled["headers"]}
        assert "content-encoding" not in lowered
        assert "content-length" not in lowered
        assert "transfer-encoding" not in lowered
        assert "content-type" in lowered

    def test_unexpected_request_strict_mode_blocked(self) -> None:
        """In strict mode unexpected requests must NOT be forwarded."""
        interceptor, mismatches = self._make_interceptor([], strict=True)
        route = _FakeRoute("http://unexpected.example.com/", "GET")
        request = _FakeReplayRequest("http://unexpected.example.com/", "GET", page=self.fake_page)
        interceptor.handle_route(route, request)

        assert len(mismatches) == 1
        assert isinstance(mismatches[0], UnexpectedRequest)
        assert route.continued is False
        assert route.fulfilled is not None or route.aborted is not None, (
            "Unexpected request must be blocked (fulfilled or aborted), not silently passed"
        )

    def test_unexpected_request_non_strict_allowed_through(self) -> None:
        """In non-strict mode unexpected requests continue to real network."""
        interceptor, mismatches = self._make_interceptor([], strict=False)
        route = _FakeRoute("http://unexpected.example.com/", "GET")
        request = _FakeReplayRequest("http://unexpected.example.com/", "GET", page=self.fake_page)
        interceptor.handle_route(route, request)

        assert len(mismatches) == 1
        assert route.continued is True

    def test_internal_url_bypassed(self) -> None:
        """chrome-extension:// URLs must bypass matching without error."""
        interceptor, mismatches = self._make_interceptor([], strict=True)
        route = _FakeRoute("chrome-extension://abc/background.js", "GET")
        request = _FakeReplayRequest("chrome-extension://abc/background.js", "GET")
        interceptor.handle_route(route, request)

        assert len(mismatches) == 0
        assert route.continued is True

    def test_failure_transaction_aborted(self) -> None:
        """Recorded failures must be aborted, not fulfilled."""
        txn = _make_txn(1, url="http://example.com/fail", method="GET", body=b"", corr="CDP_ONLY_FAILED")
        txn["error"] = "net::ERR_FAILED"
        txn["resource"] = None
        _write_txn(self.d, txn)

        interceptor, mismatches = self._make_interceptor([txn])
        route = _FakeRoute("http://example.com/fail", "GET")
        request = _FakeReplayRequest("http://example.com/fail", "GET", page=self.fake_page)
        interceptor.handle_route(route, request)

        assert route.aborted is not None
        assert len(mismatches) == 0


# ---------------------------------------------------------------------------
# 6. Integration test -- record -> persist -> load -> replay browser -> verify
# ---------------------------------------------------------------------------


class _SimpleHTTPHandler(BaseHTTPRequestHandler):
    """Minimal HTTP server for integration recording."""

    responses: Dict[str, bytes] = {}

    def do_GET(self) -> None:
        body = self.responses.get(self.path, b"<html>404</html>")
        status = 200 if self.path in self.responses else 404
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a) -> None:
        pass


def _start_ephemeral_server(routes: Dict[str, bytes]) -> Tuple[HTTPServer, int]:
    class _Handler(_SimpleHTTPHandler):
        responses = routes

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = int(srv.server_address[1])
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


@pytest.mark.integration
class TestReplayIntegration:
    """End-to-end: record a small deterministic session on an ephemeral port, then replay it."""

    def test_record_and_replay(self, tmp_path: Path) -> None:
        from browser_manager import BrowserManager
        from config import AppConfig
        from network_recorder import NetworkRecorder
        from replay.session import ReplaySession
        from storage import StorageManager

        srv, port = _start_ephemeral_server(
            {
                "/": b"<html><body><h1>Home</h1></body></html>",
                "/page2": b"<html><body><h1>Page 2</h1></body></html>",
            }
        )
        capture_base = tmp_path / "captures"
        user_dir = tmp_path / "profile"
        capture_base.mkdir(parents=True, exist_ok=True)
        local_cfg = AppConfig(
            output_dir=str(capture_base),
            user_data_dir=str(user_dir),
            enable_dom_snapshots=False,
            enable_interactions=False,
            headless=True,
            browser_mode="isolated",
            extension_path="",
        )

        storage = StorageManager(str(capture_base), cfg=local_cfg)
        gui_q: "queue.Queue" = queue.Queue()
        recorder = NetworkRecorder(storage, gui_q, cfg=local_cfg)
        bm = BrowserManager(
            recorder,
            gui_q,
            f"http://127.0.0.1:{port}/",
            browser_mode="isolated",
            cfg=local_cfg,
        )

        try:
            try:
                recorder.start_recording()
                bm.start()

                deadline = time.time() + 12
                ready = False
                while time.time() < deadline:
                    try:
                        msg = gui_q.get(timeout=0.3)
                        if isinstance(msg, dict) and msg.get("state") == "READY":
                            ready = True
                            break
                    except queue.Empty:
                        pass
                assert ready, "Browser never became READY"

                time.sleep(2)
            finally:
                recorder.begin_drain()
                try:
                    bm.stop()
                    bm.join(timeout=8)
                finally:
                    try:
                        recorder.seal_and_flush()
                        storage.finalize()
                    finally:
                        storage.close_handles()

            session_dir = storage.capture_dir
            manifest = os.path.join(session_dir, "manifest.jsonl")
            assert os.path.exists(manifest)

            with open(manifest, "r", encoding="utf-8") as f:
                txns = [json.loads(line) for line in f if line.strip()]
            assert len(txns) > 0, "Recording must have captured at least one transaction"

            session = ReplaySession(
                capture_dir=session_dir,
                headless=True,
                strict=True,
            )
            result = session.run()

            assert result.fulfilled_count + result.aborted_count >= 1, (
                "Replay must have processed at least one transaction"
            )
            assert result.verdict == "PASS", f"Expected strict replay PASS, got:\n{result}"
        finally:
            srv.shutdown()
            srv.server_close()


# ---------------------------------------------------------------------------
# 7. Adversarial matcher test
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRequestMatcherAdversarial:
    def _make_pool(self, txns) -> RequestMatcher:
        m = RequestMatcher()
        m.load_transactions(iter(txns))
        return m

    def test_cross_page_request_prevented(self) -> None:
        t1 = _make_txn(1, url="http://ex.com/", method="GET", page_id="page-001")
        m = self._make_pool([t1])
        with pytest.raises(UnexpectedRequest) as exc_info:
            m.match("http://ex.com/", "GET", page_id="page-002")
        assert exc_info.value.ctx.get("page_id") == "page-002"


# ---------------------------------------------------------------------------
# 8. Loader streaming memory efficiency
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestRecordingLoaderPerformance:
    """Verify the loader can handle a large recording without full-RAM load."""

    @pytest.fixture(autouse=True)
    def _setup_capture(self, tmp_path: Path) -> None:
        self.d = _make_capture_dir(tmp_path)

    def test_large_recording_memory_efficiency(self) -> None:
        manifest_path = os.path.join(self.d, "manifest.jsonl")
        with open(manifest_path, "w", encoding="utf-8") as f:
            for i in range(1, 100001):
                f.write(
                    f'{{"id":"tx-{i}","sequence":{i},"url":"http://ex.com/","method":"GET","page_id":"p1"}}\n'
                )

        tracemalloc.start()
        try:
            loader = RecordingLoader(self.d)
            count = 0
            for _txn in loader.iter_transactions():
                count += 1
                if count % 10000 == 0:
                    current, _peak = tracemalloc.get_traced_memory()
                    assert current < 10 * 1024 * 1024, (
                        "Loader is retaining too much memory in stream loop"
                    )
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert count == 100000
        assert peak < 10 * 1024 * 1024, "Peak memory exceeded streaming limit"
