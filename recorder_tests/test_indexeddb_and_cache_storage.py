"""Unit and live Playwright tests for Phase 09-02 (STO-03, STO-04)."""

from __future__ import annotations

import base64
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


@pytest.mark.unit
def test_cache_storage_body_dedup_and_malformed_base64_unit(tmp_path):
    """CAP-01 unit: strict base64 validation, JS/Python caps, dedup, and traversal safety."""
    payload = b'{"hello":"world"}'
    payload_b64 = base64.b64encode(payload).decode("ascii")
    oversized = b"A" * 64
    oversized_b64 = base64.b64encode(oversized).decode("ascii")

    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        enable_cache_storage_capture=True,
        enable_cache_storage_bodies=True,
        max_cache_storage_body_size=40,
        max_cache_storage_bytes=40,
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
                "cache_count": 1,
                "truncated": False,
                "entries": [
                    {
                        "cache_name": "../../evil",
                        "url": "http://127.0.0.1/../../escape/a.json",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {"content-type": "application/json"},
                        "content_length": len(payload),
                        "opaque": False,
                        "body_status": "CAPTURED",
                        "body_b64": payload_b64,
                        "body_size": len(payload),
                        "body_truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "cache_name": "../../evil",
                        "url": "http://127.0.0.1/dup.json",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {"content-type": "application/json"},
                        "content_length": len(payload),
                        "opaque": False,
                        "body_status": "CAPTURED",
                        "body_b64": payload_b64,
                        "body_size": len(payload),
                        "body_truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "cache_name": "v1",
                        "url": "http://127.0.0.1/bad-b64.bin",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {},
                        "content_length": 4,
                        "opaque": False,
                        "body_status": "CAPTURED",
                        "body_b64": "!!!not-valid-base64!!!",
                        "body_size": 4,
                        "body_truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "cache_name": "v1",
                        "url": "http://127.0.0.1/py-big.bin",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {},
                        "content_length": len(oversized),
                        "opaque": False,
                        "body_status": "CAPTURED",
                        "body_b64": oversized_b64,
                        "body_size": len(oversized),
                        "body_truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "cache_name": "v1",
                        "url": "http://127.0.0.1/js-big.bin",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {},
                        "content_length": 999,
                        "opaque": False,
                        "body_status": "TRUNCATED",
                        "body_b64": None,
                        "body_size": 999,
                        "body_truncated": True,
                        "truncation_reason": "max_cache_storage_body_size",
                    },
                    {
                        "cache_name": "v1",
                        "url": "http://127.0.0.1/err.bin",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {},
                        "content_length": 10,
                        "opaque": False,
                        "body_status": "READ_ERROR",
                        "body_b64": None,
                        "body_size": 0,
                        "body_truncated": False,
                        "truncation_reason": "read_error",
                    },
                    {
                        "cache_name": "v1",
                        "url": "http://127.0.0.1/total-cap.json",
                        "method": "GET",
                        "status": 200,
                        "status_text": "OK",
                        "headers": {"content-type": "application/json"},
                        "content_length": len(payload),
                        "opaque": False,
                        "body_status": "CAPTURED",
                        "body_b64": payload_b64,
                        "body_size": len(payload),
                        "body_truncated": False,
                        "truncation_reason": None,
                    },
                ],
            }

    bm._capture_cache_storage(_FakePage(), "page-001", "unit")
    assert bm._cache_storage_counter == 1
    recorder.seal_and_flush()
    storage.finalize()

    raw_text = (Path(storage.capture_dir) / "cache_storage.jsonl").read_text(encoding="utf-8")
    assert "body_b64" not in raw_text

    rows = _read_jsonl(Path(storage.capture_dir) / "cache_storage.jsonl")
    assert "entries" in rows[0] and len(rows[0]["entries"]) == 7

    body_rows = [r for r in rows[1:] if r.get("kind") == "body"]
    by_url = {r["url"]: r for r in body_rows}
    assert "http://127.0.0.1/bad-b64.bin" not in by_url

    first = by_url["http://127.0.0.1/../../escape/a.json"]
    second = by_url["http://127.0.0.1/dup.json"]
    assert first["body_path"] == second["body_path"]
    assert first["body_path"].startswith("cache_storage_bodies/cs-000001_0000.json")
    assert ".." not in first["body_path"]
    artifact = Path(storage.capture_dir) / Path(*first["body_path"].split("/"))
    assert artifact.read_bytes() == payload
    assert storage.dedup_hits >= 1

    assert by_url["http://127.0.0.1/py-big.bin"]["truncated"] is True
    assert by_url["http://127.0.0.1/py-big.bin"]["truncation_reason"] == "max_cache_storage_body_size"
    assert by_url["http://127.0.0.1/py-big.bin"]["body_path"] is None

    assert by_url["http://127.0.0.1/js-big.bin"]["truncated"] is True
    assert by_url["http://127.0.0.1/js-big.bin"]["truncation_reason"] == "max_cache_storage_body_size"
    assert by_url["http://127.0.0.1/js-big.bin"]["body_path"] is None

    assert by_url["http://127.0.0.1/err.bin"]["truncated"] is False
    assert by_url["http://127.0.0.1/err.bin"]["truncation_reason"] == "read_error"
    assert by_url["http://127.0.0.1/err.bin"]["body_path"] is None

    assert by_url["http://127.0.0.1/total-cap.json"]["truncated"] is True
    assert by_url["http://127.0.0.1/total-cap.json"]["truncation_reason"] == "max_cache_storage_bytes"
    assert by_url["http://127.0.0.1/total-cap.json"]["body_path"] is None

    # Exactly one physical file in cache_storage_bodies/
    files = list((Path(storage.capture_dir) / "cache_storage_bodies").iterdir())
    assert len(files) == 1

    # New storage resets _cache_storage_bytes_written
    storage2 = StorageManager(str(tmp_path / "c2"), cfg=cfg)
    bm._sync_storage_session_refs(storage2)
    assert bm._cache_storage_bytes_written == 0


@pytest.mark.integration
def test_cache_storage_body_capture_opaque_skip_and_caps(tmp_path):
    """CAP-01 live Chromium: non-opaque bodies saved & deduplicated, opaque skipped, caps enforced."""
    server1, port1 = _start_server()

    class _CrossOriginHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"cross-origin-secret-bytes"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server2 = _ThreadingHTTPServer(("127.0.0.1", 0), _CrossOriginHandler)
    port2 = server2.server_address[1]
    t2 = threading.Thread(target=server2.serve_forever, daemon=True)
    t2.start()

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
        enable_cache_storage_capture=True,
        enable_cache_storage_bodies=True,
        max_cache_storage_body_size=1024,
        max_cache_storage_bytes=1024 * 1024,
        enable_live_cookies=False,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    ctrl_q: queue.Queue = queue.Queue(maxsize=64)
    bm = bm_mod.BrowserManager(
        recorder,
        ctrl_q,
        start_url=f"http://127.0.0.1:{port1}/",
        browser_mode="isolated",
        cfg=cfg,
    )

    try:
        bm.start()
        assert _wait_ready(ctrl_q), "Browser did not reach READY state"
        time.sleep(1.0)

        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": f"""(async () => {{
                    const cache = await caches.open('cap01-v1');
                    const payload = JSON.stringify({{ token: 'abc123', ok: true }});
                    await cache.put('/dup-a.json', new Response(payload, {{
                        status: 200,
                        headers: {{ 'Content-Type': 'application/json' }}
                    }}));
                    await cache.put('/dup-b.json', new Response(payload, {{
                        status: 200,
                        headers: {{ 'Content-Type': 'application/json' }}
                    }}));
                    const big = 'Z'.repeat(2048);
                    await cache.put('/big.txt', new Response(big, {{
                        status: 200,
                        headers: {{ 'Content-Type': 'text/plain' }}
                    }}));
                    const opaqueResp = await fetch('http://127.0.0.1:{port2}/opaque.txt', {{ mode: 'no-cors' }});
                    await cache.put('http://127.0.0.1:{port2}/opaque.txt', opaqueResp);
                }})()""",
            },
            critical=True,
        )
        time.sleep(1.0)
        bm._enqueue_command(
            {"action": "capture_storage", "page_id": "page-001", "reason": "manual"},
            critical=True,
        )
        time.sleep(1.0)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server1.shutdown()
        server1.server_close()
        server2.shutdown()
        server2.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    cs_path = Path(storage.capture_dir) / "cache_storage.jsonl"
    assert "body_b64" not in cs_path.read_text(encoding="utf-8")
    cs_rows = _read_jsonl(cs_path)
    assert cs_rows and "entries" in cs_rows[0]
    summary_by_url = {e["url"]: e for e in cs_rows[0]["entries"]}

    opaque_url = f"http://127.0.0.1:{port2}/opaque.txt"
    assert summary_by_url[opaque_url]["opaque"] is True
    assert summary_by_url[opaque_url]["body_status"] == "UNAVAILABLE"

    body_rows = [r for r in cs_rows[1:] if r.get("kind") == "body"]
    body_by_url = {r["url"]: r for r in body_rows}
    assert opaque_url not in body_by_url

    dup_a = next(r for u, r in body_by_url.items() if u.endswith("/dup-a.json"))
    dup_b = next(r for u, r in body_by_url.items() if u.endswith("/dup-b.json"))
    assert dup_a["body_path"] is not None
    assert dup_a["body_path"] == dup_b["body_path"]
    body_file = Path(storage.capture_dir) / Path(*dup_a["body_path"].split("/"))
    assert json.loads(body_file.read_text(encoding="utf-8")) == {"token": "abc123", "ok": True}
    assert storage.dedup_hits >= 1

    big_row = next(r for u, r in body_by_url.items() if u.endswith("/big.txt"))
    assert big_row["truncated"] is True
    assert big_row["truncation_reason"] == "max_cache_storage_body_size"
    assert big_row["body_path"] is None

    # No 0-byte or extra body files on disk
    files = list((Path(storage.capture_dir) / "cache_storage_bodies").iterdir())
    assert len(files) == 1
    assert files[0].stat().st_size > 0
