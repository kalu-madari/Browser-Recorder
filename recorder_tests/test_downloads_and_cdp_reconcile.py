"""Unit and integration tests for REC-08 (downloads) and REC-11 (CDP-only reconciliation)."""

import hashlib
import json
import os
import queue
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import browser_manager as bm_mod
import config as config_mod
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


def _read_jsonl(path: str):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _wait_for_ready(ctrl_q: queue.Queue, bm: bm_mod.BrowserManager, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = ctrl_q.get(timeout=0.5)
            if msg.get("state") == "READY":
                return True
            if msg.get("state") in ("ERROR", "CLOSED"):
                pytest.fail(f"Browser failed to start: {msg}")
        except queue.Empty:
            if not bm.is_alive():
                break
    return False


_SLOW_CHUNKS = [bytes([ord("A") + i]) * 250 for i in range(6)]
_SLOW_PAYLOAD = b"".join(_SLOW_CHUNKS)
_SLOW_SHA256 = hashlib.sha256(_SLOW_PAYLOAD).hexdigest()


class _DownloadTestHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path.startswith("/ping"):
            body = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/page":
            html = (
                "<!DOCTYPE html><html><head><title>dl-test</title></head><body>"
                "<a id='dl' href='/slow-download'>Download</a>"
                "<script>"
                "window.__startDl = () => {"
                "  setTimeout(() => fetch('/ping?during=1').catch(() => {}), 150);"
                "  setTimeout(() => fetch('/ping?during=2').catch(() => {}), 500);"
                "  document.getElementById('dl').click();"
                "};"
                "</script>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if self.path == "/slow-download":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Disposition", 'attachment; filename="test.txt"')
            self.send_header("Content-Length", str(len(_SLOW_PAYLOAD)))
            self.end_headers()
            for chunk in _SLOW_CHUNKS:
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.25)
            return

        if self.path == "/fail-download":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="broken.txt"')
            self.send_header("Content-Length", "100000")
            self.end_headers()
            try:
                self.wfile.write(b"partial-bytes")
                self.wfile.flush()
                time.sleep(0.15)
                self.connection.setsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_LINGER,
                    struct.pack("ii", 1, 0),
                )
            except OSError:
                pass
            return

        if self.path == "/slow-cancel":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="cancel.bin"')
            self.send_header("Content-Length", str(40 * 512))
            self.end_headers()
            for _ in range(40):
                try:
                    self.wfile.write(b"x" * 512)
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.2)
            return

        self.send_response(404)
        self.end_headers()


@pytest.mark.integration
def test_slow_download_isolated_persists_real_file_and_pumps_events(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _DownloadTestHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    cap_root = str(tmp_path / "captures")
    os.makedirs(cap_root, exist_ok=True)
    cfg = AppConfig(
        output_dir=cap_root,
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
    )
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
        storage = StorageManager(cap_root, cfg=cfg)
        ctrl_q: queue.Queue = queue.Queue(maxsize=256)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        bm = bm_mod.BrowserManager(
            recorder,
            ctrl_q,
            start_url=f"http://127.0.0.1:{port}/page",
            browser_mode="isolated",
            cfg=cfg,
        )
        recorder.start_recording()
        bm.start()
        assert _wait_for_ready(ctrl_q, bm), "Browser did not reach READY"

        # Wait for initial /page load, then trigger slow download + concurrent /ping fetches.
        time.sleep(1.8)
        bm.command_queue.put({"action": "evaluate", "js": "window.__startDl()"}, timeout=2.0)

        # Wait for download_finalize to complete.
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if recorder.persistence_worker is not None:
                recorder.persistence_worker.flush(timeout=2.0)
            rows = _read_jsonl(storage.download_manifest_path)
            if rows:
                break
            time.sleep(0.2)

        # Give concurrent pings time to finish before finalizing.
        time.sleep(0.5)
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
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    dl_rows = _read_jsonl(storage.download_manifest_path)
    assert len(dl_rows) == 1
    row = dl_rows[0]
    assert row["success"] is True
    assert row["status"] == "COMPLETED"
    assert row["capture_mode"] == "isolated"
    assert row["error"] is None
    assert row["path"] is not None
    assert row["path"].startswith("downloads/dl-") and row["path"].endswith(".txt")
    assert "test.txt" not in row["path"]
    assert row["size"] == len(_SLOW_PAYLOAD)
    assert row["sha256"] == _SLOW_SHA256

    saved_file = Path(storage.capture_dir) / Path(*row["path"].split("/"))
    assert saved_file.is_file()
    saved_bytes = saved_file.read_bytes()
    assert saved_bytes == _SLOW_PAYLOAD
    assert hashlib.sha256(saved_bytes).hexdigest() == _SLOW_SHA256

    # No leftover .tmp files in downloads/
    tmp_leftovers = list((Path(storage.capture_dir) / "downloads").glob("*.tmp"))
    assert tmp_leftovers == []

    # Concurrent /ping requests were captured during download.save_as()
    manifest_rows = _read_jsonl(storage.manifest_path)
    urls = {r["url"] for r in manifest_rows}
    assert f"http://127.0.0.1:{port}/ping?during=1" in urls
    assert f"http://127.0.0.1:{port}/ping?during=2" in urls

    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["downloads"] == "supported"
    assert session["capabilities"]["shadow_dom"] == "open_only"
