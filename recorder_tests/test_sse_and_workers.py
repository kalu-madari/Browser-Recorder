"""Unit and live Playwright tests for Phase 10-01 (STR-01, STR-02)."""

from __future__ import annotations

import http.server
import json
import queue
import socketserver
import threading
import time
from pathlib import Path

import pytest

import browser_manager as bm_mod
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>SSE & Worker Test</title></head>
<body><p>ok</p></body>
</html>
"""


class _SSEHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            big = "S" * 70000
            payload = (
                "id: evt-1\n"
                "event: ping\n"
                "data: hello-sse\n\n"
                "id: evt-2\n"
                "event: huge\n"
                f"data: {big}\n\n"
            ).encode("utf-8")
            self.wfile.write(payload)
            self.wfile.flush()
            return
        body = _PAGE_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _start_server():
    server = _ThreadingHTTPServer(("127.0.0.1", 0), _SSEHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _read_jsonl(path: Path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _wait_ready(ctrl_q: queue.Queue, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            msg = ctrl_q.get(timeout=0.2)
            if msg.get("state") == "READY":
                return True
            if msg.get("state") == "ERROR":
                raise AssertionError(f"Browser error: {msg.get('error')}")
        except queue.Empty:
            pass
    return False


@pytest.mark.unit
def test_stream_capabilities_and_worker_target_filtering(tmp_path):
    c1 = AppConfig(output_dir=str(tmp_path / "c1"))
    s1 = StorageManager(c1.output_dir, cfg=c1)
    r1 = NetworkRecorder(s1, None, cfg=c1)
    bm1 = bm_mod.BrowserManager(r1, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c1)
    bm1.apply_capabilities(s1)
    for k in ("sse", "workers", "messaging", "webrtc"):
        assert s1.capabilities[k] == "supported"

    c2 = AppConfig(
        output_dir=str(tmp_path / "c2"),
        enable_sse_capture=False,
        enable_worker_capture=False,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
    )
    s2 = StorageManager(c2.output_dir, cfg=c2)
    r2 = NetworkRecorder(s2, None, cfg=c2)
    bm2 = bm_mod.BrowserManager(r2, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c2)
    bm2.apply_capabilities(s2)
    for k in ("sse", "workers", "messaging", "webrtc"):
        assert s2.capabilities[k] == "disabled"

    c3 = AppConfig(output_dir=str(tmp_path / "c3"))
    s3 = StorageManager(c3.output_dir, cfg=c3)
    r3 = NetworkRecorder(s3, None, cfg=c3)
    bm3 = bm_mod.BrowserManager(r3, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=c3)
    bm3.apply_capabilities(s3)
    for k in ("sse", "workers", "messaging", "webrtc"):
        assert s3.capabilities[k] == "not_implemented"

    # Target.attachedToTarget filters out page/iframe and tracks worker detach
    r1.start_recording()
    bm1.running = True
    bm1._on_cdp_target_attached("page-001", {"sessionId": "sid-page", "targetInfo": {"type": "page", "targetId": "t0", "url": "http://x/"}})
    bm1._on_cdp_target_detached("page-001", {"sessionId": "sid-page", "targetId": "t0"})
    bm1._on_cdp_target_attached("page-001", {"sessionId": "sid-sw", "targetInfo": {"type": "service_worker", "targetId": "t1", "url": "http://x/sw.js"}})
    bm1._on_cdp_target_detached("page-001", {"sessionId": "sid-sw", "targetId": "t1"})

    r1.seal_and_flush()
    for s in (s1, s2, s3):
        s.finalize()

    rows = _read_jsonl(Path(s1.capture_dir) / "workers.jsonl")
    assert [(r["event"], r.get("session_id")) for r in rows] == [("attached", "sid-sw"), ("detached", "sid-sw")]


@pytest.mark.integration
def test_live_sse_stream_and_web_worker_lifecycle(tmp_path):
    """STR-01 & STR-02 live Playwright capture against local SSE endpoint and blob Web Worker."""
    server, port = _start_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
        enable_web_storage_capture=False,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_sse_capture=True,
        enable_worker_capture=True,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    ctrl_q: queue.Queue = queue.Queue(maxsize=64)
    bm = bm_mod.BrowserManager(
        recorder,
        ctrl_q,
        start_url=f"http://127.0.0.1:{port}/",
        browser_mode="isolated",
        cfg=cfg,
    )

    try:
        bm.start()
        assert _wait_ready(ctrl_q), "Browser did not reach READY state"
        time.sleep(1.5)

        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": """(() => {
                    const es = new EventSource('/events');
                    window.__es = es;
                    es.addEventListener('huge', () => es.close());

                    const blob = new Blob(['self.postMessage("worker-ok");'], { type: 'application/javascript' });
                    const w = new Worker(URL.createObjectURL(blob));
                    window.__w = w;
                    w.onmessage = () => setTimeout(() => w.terminate(), 100);
                })()""",
            },
            critical=True,
        )
        time.sleep(1.2)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    sse_rows = _read_jsonl(Path(storage.capture_dir) / "sse.jsonl")
    assert len(sse_rows) >= 2, f"Expected >= 2 SSE events, got {sse_rows}"
    ping = next(r for r in sse_rows if r.get("event_name") == "ping")
    assert ping["sse_event_id"] == "evt-1"
    assert ping["data"] == "hello-sse"
    assert ping["truncated"] is False
    huge = next(r for r in sse_rows if r.get("event_name") == "huge")
    assert huge["sse_event_id"] == "evt-2"
    assert huge["truncated"] is True
    assert len(huge["data"]) == 65536

    wrk_rows = _read_jsonl(Path(storage.capture_dir) / "workers.jsonl")
    events = {r.get("event") for r in wrk_rows}
    assert "created" in events or "attached" in events
    assert "closed" in events or "detached" in events
