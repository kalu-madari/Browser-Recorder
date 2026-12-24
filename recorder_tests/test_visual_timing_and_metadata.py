"""Unit and live Playwright tests for Phase 11-01 (VIS-01, VIS-03, VIS-04)."""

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
import network_recorder as nr_mod
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Visual & Timing Test</title></head>
<body><h1>Hello v2.0</h1><img src="/px.png" alt="px"></body>
</html>
"""

_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00"
    b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/px.png"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_PNG_1X1)))
            self.end_headers()
            self.wfile.write(_PNG_1X1)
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
    server = _ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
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
def test_phase11_capabilities_and_tls_extraction(tmp_path):
    c1 = AppConfig(output_dir=str(tmp_path / "c1"), screenshot_mode="navigation")
    s1 = StorageManager(c1.output_dir, cfg=c1)
    r1 = NetworkRecorder(s1, None, cfg=c1)
    bm1 = bm_mod.BrowserManager(r1, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c1)
    bm1.apply_capabilities(s1)
    for k in ("screenshots", "timing", "env_metadata", "tls_security"):
        assert s1.capabilities[k] == "supported"

    c2 = AppConfig(
        output_dir=str(tmp_path / "c2"),
        screenshot_mode="off",
        enable_timing_capture=False,
        enable_env_metadata=False,
        enable_cdp=False,
    )
    s2 = StorageManager(c2.output_dir, cfg=c2)
    r2 = NetworkRecorder(s2, None, cfg=c2)
    bm2 = bm_mod.BrowserManager(r2, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c2)
    bm2.apply_capabilities(s2)
    for k in ("screenshots", "timing", "env_metadata", "tls_security"):
        assert s2.capabilities[k] == "disabled"

    c3 = AppConfig(output_dir=str(tmp_path / "c3"))
    s3 = StorageManager(c3.output_dir, cfg=c3)
    r3 = NetworkRecorder(s3, None, cfg=c3)
    bm3 = bm_mod.BrowserManager(r3, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=c3)
    bm3.apply_capabilities(s3)
    for k in ("screenshots", "timing", "env_metadata", "tls_security"):
        assert s3.capabilities[k] == "not_implemented"

    # TLS extraction
    assert nr_mod._extract_tls_details({"status": 200}) is None
    tls = nr_mod._extract_tls_details({
        "securityDetails": {
            "protocol": "TLS 1.3",
            "cipher": "AES_256_GCM",
            "keyExchange": "",
            "issuer": "Let's Encrypt",
            "subjectName": "example.test",
            "validFrom": 1700000000,
            "validTo": 1800000000,
            "signedCertificateTimestampList": ["omit-me"],
        }
    })
    assert tls == {
        "protocol": "TLS 1.3",
        "cipher": "AES_256_GCM",
        "keyExchange": "",
        "issuer": "Let's Encrypt",
        "subjectName": "example.test",
        "validFrom": 1700000000,
        "validTo": 1800000000,
    }
    for s in (s1, s2, s3):
        s.finalize()


@pytest.mark.unit
def test_screenshot_count_and_byte_caps_emit_single_marker(tmp_path):
    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        screenshot_mode="navigation",
        max_screenshots=1,
        max_screenshot_bytes=1024 * 1024,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    class _FakePage:
        url = "http://127.0.0.1/"

        def is_closed(self):
            return False

        def screenshot(self, **kwargs):
            return b"\xff\xd8\xff" + b"J" * 100

    pg = _FakePage()
    bm._capture_screenshot(pg, "page-001", "nav1")
    bm._capture_screenshot(pg, "page-001", "nav2")
    bm._capture_screenshot(pg, "page-001", "nav3")
    recorder.seal_and_flush()
    storage.finalize()

    rows = _read_jsonl(Path(storage.capture_dir) / "screenshots.jsonl")
    assert len(rows) == 2
    assert rows[0]["truncated"] is False
    assert rows[0]["file_path"] is not None
    assert rows[1]["truncated"] is True
    assert rows[1]["truncation_reason"] == "max_screenshots"
    assert rows[1]["file_path"] is None


@pytest.mark.integration
def test_live_screenshots_timing_and_environment(tmp_path):
    """VIS-01, VIS-03, VIS-04 live Playwright capture."""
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
        enable_sse_capture=False,
        enable_worker_capture=False,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
        screenshot_mode="navigation",
        screenshot_format="jpeg",
        enable_timing_capture=True,
        enable_env_metadata=True,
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
        time.sleep(1.8)
        # Re-trigger capture_meta to confirm timing deduplication
        bm._enqueue_command(
            {"action": "capture_meta", "page_id": "page-001", "reason": "repeat"},
            critical=True,
        )
        time.sleep(0.5)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["screenshots"] == "supported"
    assert session["capabilities"]["timing"] == "supported"
    assert session["capabilities"]["env_metadata"] == "supported"
    assert session["capabilities"]["tls_security"] == "supported"

    env = session.get("environment")
    assert env is not None
    assert env["viewport"]["width"] > 0
    assert env["viewport"]["height"] > 0
    assert env["userAgent"]
    assert env["locale"]
    assert env["timezone"]

    ss_rows = _read_jsonl(Path(storage.capture_dir) / "screenshots.jsonl")
    assert ss_rows, "Expected screenshot metadata in screenshots.jsonl"
    assert ss_rows[0]["file_path"] is not None
    ss_file = Path(storage.capture_dir) / Path(*ss_rows[0]["file_path"].split("/"))
    assert ss_file.is_file()
    assert ss_file.read_bytes().startswith(b"\xff\xd8\xff")

    tm_rows = _read_jsonl(Path(storage.capture_dir) / "timing.jsonl")
    assert len(tm_rows) == 1, f"Expected deduplicated single timing snapshot, got {len(tm_rows)}"
    entries = tm_rows[0]["entries"]
    assert any(e["entryType"] == "navigation" and e.get("dom_content_loaded_ms") is not None for e in entries)
    assert any(e["entryType"] == "resource" and "/px.png" in e["name"] for e in entries)
