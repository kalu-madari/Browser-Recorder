"""Live ephemeral WebSocket lifecycle integration test.

Exercises the pinned ``websockets`` package (``websockets.sync.server.serve``)
against real Chromium CDP recording via ``BrowserManager`` in ``isolated``
mode and verifies ``websocket.jsonl`` and ``websocket/`` payload artifacts.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Tuple

import pytest
import websockets
from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve as ws_serve

from browser_manager import BrowserManager
from config import AppConfig
from network_recorder import NetworkRecorder
from storage import StorageManager

TEXT_PAYLOAD = "hello-ws-recorder"
TEXT_ECHO = f"echo:{TEXT_PAYLOAD}"
BINARY_PAYLOAD = b"\x01\x02\x03\x04"


def _build_html_page(ws_url: str) -> bytes:
    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>WS_INIT</title></head>
<body>
<script>
(function() {{
  window.__wsDone = false;
  const received = {{ text: null, binary: null }};
  const ws = new WebSocket("{ws_url}");
  ws.binaryType = "arraybuffer";

  function maybeFinish() {{
    if (received.text !== null && received.binary !== null) {{
      window.__wsDone = true;
      document.title = "WS_DONE";
      ws.close(1000, "test-complete");
    }}
  }}

  ws.addEventListener("open", function() {{
    ws.send("{TEXT_PAYLOAD}");
    ws.send(new Uint8Array([1, 2, 3, 4]));
  }});

  ws.addEventListener("message", function(evt) {{
    if (typeof evt.data === "string") {{
      received.text = evt.data;
    }} else if (evt.data instanceof ArrayBuffer) {{
      received.binary = Array.from(new Uint8Array(evt.data));
    }}
    maybeFinish();
  }});
}})();
</script>
</body>
</html>
"""
    return html.encode("utf-8")


def _start_http_server(html_body: bytes) -> Tuple[HTTPServer, int]:
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_body)))
            self.end_headers()
            self.wfile.write(html_body)

        def log_message(self, *args) -> None:
            pass

    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    port = int(srv.server_address[1])
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, port


def _start_ws_echo_server():
    """Start an ephemeral 127.0.0.1:0 WebSocket echo server using websockets."""
    echoed_text = threading.Event()
    echoed_binary = threading.Event()
    closed_event = threading.Event()
    ready_event = threading.Event()
    state = {"server": None, "port": None, "error": None}

    def _handler(websocket) -> None:
        try:
            for message in websocket:
                if isinstance(message, str):
                    websocket.send(f"echo:{message}")
                    if message == TEXT_PAYLOAD:
                        echoed_text.set()
                else:
                    websocket.send(bytes(message))
                    if bytes(message) == BINARY_PAYLOAD:
                        echoed_binary.set()
        except ConnectionClosed:
            pass
        finally:
            closed_event.set()

    def _run() -> None:
        try:
            with ws_serve(_handler, "127.0.0.1", 0) as server:
                state["server"] = server
                state["port"] = int(server.socket.getsockname()[1])
                ready_event.set()
                server.serve_forever()
        except Exception as exc:
            state["error"] = exc
            ready_event.set()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()
    assert ready_event.wait(timeout=5.0), "WebSocket echo server failed to start"
    assert state["error"] is None, f"WebSocket echo server startup error: {state['error']}"
    return state["server"], int(state["port"]), thread, echoed_text, echoed_binary, closed_event


@pytest.mark.integration
def test_websocket_lifecycle_live_cdp_capture(tmp_path: Path) -> None:
    """Record live text + binary WebSocket frames and clean close via CDP."""
    assert websockets.__version__ is not None

    ws_server, ws_port, ws_thread, echoed_text, echoed_binary, closed_event = _start_ws_echo_server()
    ws_url = f"ws://127.0.0.1:{ws_port}/echo"
    http_server, http_port = _start_http_server(_build_html_page(ws_url))
    http_url = f"http://127.0.0.1:{http_port}/"

    captures_dir = tmp_path / "captures"
    profile_dir = tmp_path / "profile"
    captures_dir.mkdir(parents=True, exist_ok=True)
    local_cfg = AppConfig(
        output_dir=str(captures_dir),
        user_data_dir=str(profile_dir),
        enable_cdp=True,
        enable_dom_snapshots=False,
        enable_interactions=False,
        headless=True,
        browser_mode="isolated",
        extension_path="",
    )

    storage = StorageManager(str(captures_dir), cfg=local_cfg)
    gui_q: "queue.Queue" = queue.Queue()
    recorder = NetworkRecorder(storage, gui_q, cfg=local_cfg)
    bm = BrowserManager(
        recorder,
        gui_q,
        start_url=http_url,
        browser_mode="isolated",
        cfg=local_cfg,
    )

    try:
        try:
            # Start recording BEFORE launching the browser so inline WS traffic is never dropped.
            recorder.start_recording()
            bm.start()

            ready_deadline = time.time() + 12.0
            ready = False
            while time.time() < ready_deadline:
                try:
                    msg = gui_q.get(timeout=0.3)
                    if isinstance(msg, dict) and msg.get("state") == "READY":
                        ready = True
                        break
                except queue.Empty:
                    pass
            assert ready, "BrowserManager never emitted READY"

            assert echoed_text.wait(timeout=10.0), "WS server never echoed text payload"
            assert echoed_binary.wait(timeout=10.0), "WS server never echoed binary payload"
            assert closed_event.wait(timeout=10.0), "WS client never closed connection"

            # Wait deterministically for CDP Network.webSocketCreated -> Network.webSocketClosed.
            # Track saw_ws first so we cannot exit early before the socket is registered,
            # and keep dropped_ws_frames out of the loop predicate so drops fail loudly below.
            close_deadline = time.time() + 5.0
            saw_ws = False
            while time.time() < close_deadline:
                with recorder.lock:
                    active_urls = {
                        getattr(ws, "url", None) for ws in recorder.active_websockets.values()
                    }
                    if ws_url in active_urls:
                        saw_ws = True
                    closed_in_memory = saw_ws and (ws_url not in active_urls)
                if closed_in_memory:
                    break
                time.sleep(0.05)

            assert recorder.counters.get("dropped_ws_frames", 0) == 0, (
                f"Unexpected dropped WebSocket frames: {recorder.counters}"
            )
        finally:
            recorder.begin_drain()
            try:
                bm.stop()
                bm.join(timeout=8.0)
            finally:
                try:
                    recorder.seal_and_flush()
                    storage.finalize()
                finally:
                    storage.close_handles()
    finally:
        http_server.shutdown()
        http_server.server_close()
        ws_server.shutdown()
        ws_thread.join(timeout=5.0)

    session_dir = Path(storage.capture_dir)
    ws_jsonl_path = session_dir / "websocket.jsonl"
    assert ws_jsonl_path.is_file(), "websocket.jsonl was not created"

    records = []
    with open(ws_jsonl_path, "r", encoding="utf-8") as fh:
        for lineno, raw_line in enumerate(fh, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                records.append(json.loads(stripped))
            except json.JSONDecodeError as exc:
                pytest.fail(f"Malformed JSON in websocket.jsonl line {lineno}: {exc}")

    connections = [r for r in records if r.get("type") == "connection"]
    frames = [r for r in records if r.get("type") == "frame"]

    echo_conns = [c for c in connections if c.get("url") == ws_url]
    assert echo_conns, f"No connection record referencing {ws_url}; got: {connections}"

    closed_conns = [
        c for c in echo_conns
        if c.get("status") == "CLOSED" and c.get("closed_time") is not None
    ]
    assert closed_conns, f"Expected CLOSED connection record with non-null closed_time; got: {echo_conns}"

    # Short text frames (< 1000 bytes) are stored inline with payload_file == None.
    text_sent = [
        f for f in frames
        if f.get("payload_type") == "text"
        and f.get("direction") == "SENT"
        and f.get("payload") == TEXT_PAYLOAD
        and f.get("payload_file") is None
    ]
    text_recv = [
        f for f in frames
        if f.get("payload_type") == "text"
        and f.get("direction") == "RECEIVED"
        and f.get("payload") == TEXT_ECHO
        and f.get("payload_file") is None
    ]
    assert text_sent, f"Missing inline SENT text frame {TEXT_PAYLOAD!r}; frames={frames}"
    assert text_recv, f"Missing inline RECEIVED text frame {TEXT_ECHO!r}; frames={frames}"

    # Binary frames are persisted under websocket/ with exact payload bytes.
    bin_sent = [
        f for f in frames
        if f.get("payload_type") == "binary" and f.get("direction") == "SENT"
    ]
    bin_recv = [
        f for f in frames
        if f.get("payload_type") == "binary" and f.get("direction") == "RECEIVED"
    ]
    assert bin_sent, f"Missing SENT binary frame; frames={frames}"
    assert bin_recv, f"Missing RECEIVED binary frame; frames={frames}"

    verified_files = set()
    for frame in bin_sent + bin_recv:
        rel_path = frame.get("payload_file")
        assert rel_path and rel_path.startswith("websocket/"), (
            f"Binary frame missing payload_file under websocket/: {frame}"
        )
        disk_path = session_dir / Path(rel_path)
        assert disk_path.is_file(), f"Binary payload file missing on disk: {disk_path}"
        assert disk_path.read_bytes() == BINARY_PAYLOAD, (
            f"Unexpected binary payload bytes in {disk_path}"
        )
        verified_files.add(os.path.normpath(rel_path))

    ws_dir = session_dir / "websocket"
    assert ws_dir.is_dir(), "websocket/ directory was not created"
    disk_payload_files = [p for p in ws_dir.rglob("*") if p.is_file()]
    # Phase 18 DED-05: default enable_dedup=True collapses the echoed identical
    # BINARY_PAYLOAD across SENT and RECEIVED into a single content-addressed file.
    assert len(disk_payload_files) == 1, (
        f"Expected 1 deduplicated binary payload file under websocket/, found {disk_payload_files}"
    )
    assert len(verified_files) == 1

    session_meta = json.loads((session_dir / "session.json").read_text(encoding="utf-8"))
    runtime_metrics = session_meta.get("runtime_metrics") or {}
    assert runtime_metrics.get("dedup_hits", 0) >= 1, f"Expected dedup_hits >= 1, got {runtime_metrics}"
    assert runtime_metrics.get("dedup_bytes_saved", 0) >= len(BINARY_PAYLOAD), (
        f"Expected dedup_bytes_saved >= {len(BINARY_PAYLOAD)}, got {runtime_metrics}"
    )
