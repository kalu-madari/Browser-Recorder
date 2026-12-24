"""Unit and live Playwright tests for Phase 09-02 (STO-03, STO-04)."""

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
<head><meta charset="utf-8"><title>IDB & Cache Test</title></head>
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


@pytest.mark.unit
def test_indexeddb_max_size_cap_enforced_without_dangling_artifact(tmp_path):
    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        enable_indexeddb_capture=True,
        max_indexeddb_size=128,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    class _FakePage:
        def evaluate(self, js, arg=None):
            return {
                "origin": "http://127.0.0.1",
                "databases": [
                    {
                        "name": "bigdb",
                        "version": 1,
                        "truncated": False,
                        "object_stores": [
                            {"name": "items", "records": [{"k": 1, "v": "X" * 500}]}
                        ],
                    }
                ],
                "truncated": False,
            }

    bm._capture_indexeddb(_FakePage(), "page-001", "test")
    recorder.seal_and_flush()
    storage.finalize()

    rows = _read_jsonl(Path(storage.capture_dir) / "indexeddb.jsonl")
    assert len(rows) == 1
    assert rows[0]["truncated"] is True
    assert rows[0]["truncation_reason"] == "max_indexeddb_size"
    assert rows[0]["artifact_path"] is None
    assert not (Path(storage.capture_dir) / "indexeddb").exists()


@pytest.mark.integration
def test_live_indexeddb_and_cache_storage_capture(tmp_path):
    """STO-03 & STO-04 live Playwright capture including binary summaries & Cache metadata."""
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
        enable_indexeddb_capture=True,
        enable_cache_storage_capture=True,
        enable_live_cookies=False,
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

        # Populate IndexedDB (with Uint8Array & Date) and Cache Storage
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": """(async () => {
                    await new Promise((resolve, reject) => {
                        const req = indexedDB.open('app_db', 1);
                        req.onupgradeneeded = (ev) => {
                            const db = ev.target.result;
                            db.createObjectStore('profiles', { keyPath: 'id' });
                        };
                        req.onsuccess = (ev) => {
                            const db = ev.target.result;
                            const tx = db.transaction('profiles', 'readwrite');
                            tx.objectStore('profiles').put({
                                id: 'u1',
                                name: 'Alice',
                                created: new Date('2026-01-01T00:00:00.000Z'),
                                raw: new Uint8Array([1, 2, 3, 4])
                            });
                            tx.oncomplete = () => { db.close(); resolve(); };
                            tx.onerror = () => reject(tx.error);
                        };
                        req.onerror = () => reject(req.error);
                    });

                    const cache = await caches.open('static-v1');
                    await cache.put(
                        new Request('/cached.json'),
                        new Response(JSON.stringify({ ok: true }), {
                            status: 200,
                            statusText: 'OK',
                            headers: { 'Content-Type': 'application/json', 'Content-Length': '11' }
                        })
                    );
                })()""",
            },
            critical=True,
        )
        time.sleep(0.8)
        bm._enqueue_command(
            {"action": "capture_storage", "page_id": "page-001", "reason": "manual"},
            critical=True,
        )
        time.sleep(0.8)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    idb_rows = _read_jsonl(Path(storage.capture_dir) / "indexeddb.jsonl")
    assert idb_rows, "Expected indexeddb.jsonl rows"
    assert idb_rows[0]["artifact_path"] is not None
    artifact = Path(storage.capture_dir) / Path(*idb_rows[0]["artifact_path"].split("/"))
    assert artifact.is_file()
    idb_data = json.loads(artifact.read_text(encoding="utf-8"))
    db = next(d for d in idb_data["databases"] if d["name"] == "app_db")
    rec_val = db["object_stores"][0]["records"][0]["value"]
    assert rec_val["name"] == "Alice"
    assert rec_val["created"] == "2026-01-01T00:00:00.000Z"
    assert rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}

    cs_rows = _read_jsonl(Path(storage.capture_dir) / "cache_storage.jsonl")
    assert cs_rows, "Expected cache_storage.jsonl rows"
    entry = cs_rows[0]["entries"][0]
    assert entry["cache_name"] == "static-v1"
    assert entry["url"].endswith("/cached.json")
    assert entry["status"] == 200
    assert entry["headers"]["content-type"] == "application/json"
    assert entry["content_length"] == 11
