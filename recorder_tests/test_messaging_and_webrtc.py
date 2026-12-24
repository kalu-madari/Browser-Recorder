"""Live Playwright tests for Phase 10-02 (STR-03, STR-04)."""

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
<head><meta charset="utf-8"><title>Messaging & WebRTC Test</title></head>
<body><p>ok</p></body>
</html>
"""


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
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


@pytest.mark.integration
def test_live_postmessage_broadcastchannel_and_webrtc(tmp_path):
    """STR-03 & STR-04 live Playwright capture including binary DC summary & instanceof preservation."""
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
        enable_messaging_capture=True,
        enable_webrtc_capture=True,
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
                "js": """(async () => {
                    // 1. window.postMessage (normal + oversized >64KB)
                    window.postMessage({ type: 'ping-pm', val: 42 }, '*');
                    window.postMessage('P'.repeat(70000), '*');

                    // 2. BroadcastChannel (sent + received across two channels)
                    const bcA = new BroadcastChannel('demo-bus');
                    const bcB = new BroadcastChannel('demo-bus');
                    window.__bcOk = (bcA instanceof BroadcastChannel);
                    bcA.postMessage({ hello: 'broadcast' });
                    await new Promise((r) => setTimeout(r, 150));
                    bcA.close();
                    bcB.close();

                    // 3. Loopback RTCPeerConnection + DataChannel (text + binary Uint8Array)
                    const pc1 = new RTCPeerConnection();
                    const pc2 = new RTCPeerConnection();
                    window.__pcOk = (pc1 instanceof RTCPeerConnection);
                    pc1.onicecandidate = (e) => { if (e.candidate) pc2.addIceCandidate(e.candidate); };
                    pc2.onicecandidate = (e) => { if (e.candidate) pc1.addIceCandidate(e.candidate); };

                    const dc1 = pc1.createDataChannel('chat');
                    const done = new Promise((resolve) => {
                        let got = 0;
                        pc2.ondatachannel = (ev) => {
                            ev.channel.onmessage = () => {
                                got++;
                                if (got >= 2) resolve();
                            };
                        };
                    });
                    dc1.onopen = () => {
                        dc1.send('hello-rtc');
                        dc1.send(new Uint8Array([9, 8, 7]).buffer);
                    };

                    const offer = await pc1.createOffer();
                    await pc1.setLocalDescription(offer);
                    await pc2.setRemoteDescription(offer);
                    const answer = await pc2.createAnswer();
                    await pc2.setLocalDescription(answer);
                    await pc1.setRemoteDescription(answer);

                    await Promise.race([done, new Promise((r) => setTimeout(r, 3000))]);
                    dc1.close();
                    pc1.close();
                    pc2.close();
                })()""",
            },
            critical=True,
        )
        time.sleep(1.5)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    msg_rows = _read_jsonl(Path(storage.capture_dir) / "messaging.jsonl")
    assert msg_rows, "Expected messaging.jsonl rows"
    assert any(r.get("channel") == "postMessage" and r.get("direction") == "sent" and r.get("data") == {"type": "ping-pm", "val": 42} for r in msg_rows)
    assert any(r.get("channel") == "postMessage" and r.get("direction") == "received" and r.get("data") == {"type": "ping-pm", "val": 42} for r in msg_rows)
    assert any(r.get("channel") == "postMessage" and r.get("truncated") is True and len(r.get("data", "")) == 65536 for r in msg_rows)
    assert any(r.get("channel") == "BroadcastChannel" and r.get("direction") == "sent" and r.get("channel_name") == "demo-bus" and r.get("data") == {"hello": "broadcast"} for r in msg_rows)
    assert any(r.get("channel") == "BroadcastChannel" and r.get("direction") == "received" and r.get("channel_name") == "demo-bus" and r.get("data") == {"hello": "broadcast"} for r in msg_rows)

    rtc_rows = _read_jsonl(Path(storage.capture_dir) / "webrtc.jsonl")
    assert rtc_rows, "Expected webrtc.jsonl rows"
    sdp_types = {r.get("sdp_type") for r in rtc_rows if r.get("kind") == "sdp"}
    assert {"offer", "answer"}.issubset(sdp_types)
    assert any(r.get("kind") == "ice" for r in rtc_rows)
    assert any(r.get("kind") == "state" for r in rtc_rows)
    assert any(r.get("kind") == "datachannel" and r.get("event") == "send" and r.get("data") == "hello-rtc" for r in rtc_rows)
    assert any(r.get("kind") == "datachannel" and r.get("event") == "message" and r.get("data") == "hello-rtc" for r in rtc_rows)
    assert any(r.get("kind") == "datachannel" and r.get("payload_type") == "binary" and r.get("data") == {"__type": "ArrayBuffer", "byteLength": 3} for r in rtc_rows)
