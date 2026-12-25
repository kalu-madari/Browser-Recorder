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
    idb_snaps = [r for r in idb_rows if r.get("kind") not in ("mutation", "binary_artifact")]
    assert idb_snaps, "Expected at least one indexeddb snapshot row"
    assert idb_snaps[0]["artifact_path"] is not None
    artifact = Path(storage.capture_dir) / Path(*idb_snaps[0]["artifact_path"].split("/"))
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


@pytest.mark.unit
def test_indexeddb_binary_two_pass_and_caps_unit(tmp_path):
    """CAP-02 unit: strip binary_artifacts from snapshot JSON, validate base64, enforce caps, synthetic names."""
    bin_ok = b"\x00\x01\x02\x03\x04\x05"
    bin_ok_b64 = base64.b64encode(bin_ok).decode("ascii")
    bin_big = b"B" * 64
    bin_big_b64 = base64.b64encode(bin_big).decode("ascii")

    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        enable_indexeddb_capture=True,
        max_idb_binary_bytes=32,
        max_indexeddb_size=4096,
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
                "truncated": False,
                "databases": [
                    {
                        "name": "../../evil-db",
                        "version": 1,
                        "truncated": False,
                        "object_stores": [
                            {
                                "name": "../evil-store",
                                "records": [
                                    {"key": "k1", "value": {"raw": {"__type": "Uint8Array", "byteLength": 6}}}
                                ],
                            }
                        ],
                    }
                ],
                "binary_artifacts": [
                    {
                        "database": "../../evil-db",
                        "store": "../evil-store",
                        "key_preview": "k1",
                        "type": "Uint8Array",
                        "byte_length": len(bin_ok),
                        "mime_type": None,
                        "file_name": "../../secret.bin",
                        "data_b64": bin_ok_b64,
                        "truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "database": "db",
                        "store": "s",
                        "key_preview": "dup",
                        "type": "ArrayBuffer",
                        "byte_length": len(bin_ok),
                        "mime_type": None,
                        "file_name": None,
                        "data_b64": bin_ok_b64,
                        "truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "database": "db",
                        "store": "s",
                        "key_preview": "bad",
                        "type": "Uint8Array",
                        "byte_length": 4,
                        "mime_type": None,
                        "file_name": None,
                        "data_b64": "%%%INVALID%%%",
                        "truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "database": "db",
                        "store": "s",
                        "key_preview": "py_big",
                        "type": "Blob",
                        "byte_length": len(bin_big),
                        "mime_type": "application/octet-stream",
                        "file_name": None,
                        "data_b64": bin_big_b64,
                        "truncated": False,
                        "truncation_reason": None,
                    },
                    {
                        "database": "db",
                        "store": "s",
                        "key_preview": "js_big",
                        "type": "File",
                        "byte_length": 5000,
                        "mime_type": "application/octet-stream",
                        "file_name": "huge.bin",
                        "data_b64": None,
                        "truncated": True,
                        "truncation_reason": "max_idb_binary_bytes",
                    },
                ],
            }

    bm._capture_indexeddb(_FakePage(), "page-001", "unit")
    recorder.seal_and_flush()
    storage.finalize()

    idb_jsonl = Path(storage.capture_dir) / "indexeddb.jsonl"
    raw_jsonl = idb_jsonl.read_text(encoding="utf-8")
    assert "data_b64" not in raw_jsonl
    assert "binary_artifacts" not in raw_jsonl

    rows = _read_jsonl(idb_jsonl)
    snap_row = rows[0]
    assert snap_row["artifact_path"] is not None
    snap_path = Path(storage.capture_dir) / Path(*snap_row["artifact_path"].split("/"))
    snap_data = json.loads(snap_path.read_text(encoding="utf-8"))
    assert "binary_artifacts" not in snap_data
    assert "data_b64" not in snap_path.read_text(encoding="utf-8")

    bin_rows = [r for r in rows[1:] if r.get("kind") == "binary_artifact"]
    by_key = {r["key_preview"]: r for r in bin_rows}
    assert "bad" not in by_key

    assert by_key["k1"]["artifact_path"] == "indexeddb/idb-000001_bin_0000.bin"
    assert ".." not in by_key["k1"]["artifact_path"]
    assert by_key["k1"]["artifact_path"] == by_key["dup"]["artifact_path"]
    assert storage.dedup_hits >= 1
    assert (Path(storage.capture_dir) / Path(*by_key["k1"]["artifact_path"].split("/"))).read_bytes() == bin_ok

    assert by_key["py_big"]["truncated"] is True
    assert by_key["py_big"]["truncation_reason"] == "max_idb_binary_bytes"
    assert by_key["py_big"]["artifact_path"] is None

    assert by_key["js_big"]["truncated"] is True
    assert by_key["js_big"]["truncation_reason"] == "max_idb_binary_bytes"
    assert by_key["js_big"]["artifact_path"] is None

    # Verify combined max_indexeddb_size blocks oversized binary cleanly without dangling file
    cfg2 = AppConfig(
        output_dir=str(tmp_path / "c_total"),
        enable_indexeddb_capture=True,
        max_idb_binary_bytes=1024,
        max_indexeddb_size=320,
    )
    storage2 = StorageManager(cfg2.output_dir, cfg=cfg2)
    recorder2 = NetworkRecorder(storage2, None, cfg=cfg2)
    recorder2.start_recording()
    bm2 = bm_mod.BrowserManager(recorder2, queue.Queue(maxsize=8), cfg=cfg2)
    bm2.running = True
    big_total = b"T" * 200
    big_total_b64 = base64.b64encode(big_total).decode("ascii")

    class _FakePage2:
        def evaluate(self, js, arg=None):
            return {
                "origin": "http://127.0.0.1",
                "truncated": False,
                "databases": [{"name": "d", "version": 1, "truncated": False, "object_stores": []}],
                "binary_artifacts": [
                    {
                        "database": "d",
                        "store": "s",
                        "key_preview": "overflow",
                        "type": "Blob",
                        "byte_length": len(big_total),
                        "mime_type": "application/octet-stream",
                        "file_name": None,
                        "data_b64": big_total_b64,
                        "truncated": False,
                        "truncation_reason": None,
                    }
                ],
            }

    bm2._capture_indexeddb(_FakePage2(), "page-001", "unit")
    recorder2.seal_and_flush()
    storage2.finalize()
    rows2 = _read_jsonl(Path(storage2.capture_dir) / "indexeddb.jsonl")
    assert len(rows2) == 2
    assert rows2[1]["kind"] == "binary_artifact"
    assert rows2[1]["truncated"] is True
    assert rows2[1]["truncation_reason"] == "max_indexeddb_size"
    assert rows2[1]["artifact_path"] is None
    assert not list((Path(storage2.capture_dir) / "indexeddb").glob("*_bin_*"))


@pytest.mark.integration
def test_live_indexeddb_binary_export_and_ghost_db_guard(tmp_path):
    """CAP-02 live Chromium: ArrayBuffer, sliced Uint8Array, >70 KiB Blob/File, dedup, ghost-DB guard."""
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
        enable_indexeddb_mutations=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        max_idb_binary_bytes=2 * 1024 * 1024,
        max_indexeddb_size=25 * 1024 * 1024,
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
        time.sleep(1.0)

        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": """(async () => {
                    window.__testPageErrors = [];
                    window.addEventListener('unhandledrejection', (e) => window.__testPageErrors.push(String(e.reason)));
                    window.addEventListener('error', (e) => window.__testPageErrors.push(String(e.message)));

                    await new Promise((resolve, reject) => {
                        const req = indexedDB.open('bin_db', 1);
                        req.onupgradeneeded = (ev) => {
                            const db = ev.target.result;
                            db.createObjectStore('bins', { keyPath: 'id' });
                        };
                        req.onsuccess = (ev) => {
                            const db = ev.target.result;
                            const tx = db.transaction('bins', 'readwrite');
                            const store = tx.objectStore('bins');

                            // Sliced Uint8Array with non-zero byteOffset (should export [10, 11, 12, 13])
                            const backing = new Uint8Array([99, 98, 10, 11, 12, 13, 97, 96]);
                            const sliced = backing.subarray(2, 6);

                            // ArrayBuffer
                            const ab = new Uint8Array([20, 21, 22, 23, 24]).buffer;

                            // >70 KiB Blob (triggers chunked Base64 & second pass)
                            const blobBytes = new Uint8Array(70000);
                            for (let i = 0; i < blobBytes.length; i++) blobBytes[i] = i % 251;
                            const bigBlob = new Blob([blobBytes], { type: 'application/octet-stream' });

                            // File with identical bytes -> deduped!
                            const dupFile = new File([blobBytes], 'dup.bin', { type: 'application/octet-stream' });

                            store.put({ id: 'b1', raw: sliced, ab: ab, blob: bigBlob, file: dupFile });
                            tx.oncomplete = () => { db.close(); resolve(); };
                            tx.onerror = () => reject(tx.error);
                        };
                        req.onerror = () => reject(req.error);
                    });

                    // Ghost-DB guard probe: monkey-patch databases() to include a nonexistent DB name
                    window.__ghostOrigDatabases = indexedDB.databases.bind(indexedDB);
                    indexedDB.databases = async () => {
                        const real = await window.__ghostOrigDatabases();
                        return real.concat([{ name: 'ghost_nonexistent_db', version: 1 }]);
                    };
                })()""",
            },
            critical=True,
        )
        time.sleep(0.8)
        bm._enqueue_command(
            {"action": "capture_storage", "page_id": "page-001", "reason": "manual"},
            critical=True,
        )
        time.sleep(1.5)
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": "console.log('TEST_PAGE_ERRORS:' + JSON.stringify(window.__testPageErrors || []));",
            },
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

    idb_jsonl = Path(storage.capture_dir) / "indexeddb.jsonl"
    rows = _read_jsonl(idb_jsonl)
    assert rows, "Expected indexeddb.jsonl rows"

    snap_row = rows[0]
    assert snap_row["artifact_path"] is not None
    # Ghost DB must NOT appear in any snapshot row
    snap_rows = [r for r in rows if r.get("kind") != "binary_artifact"]
    assert snap_rows
    for sr in snap_rows:
        assert all(d["name"] != "ghost_nonexistent_db" for d in sr["databases"])

    snap_data = json.loads(
        (Path(storage.capture_dir) / Path(*snap_row["artifact_path"].split("/"))).read_text(encoding="utf-8")
    )
    assert "binary_artifacts" not in snap_data
    db = next(d for d in snap_data["databases"] if d["name"] == "bin_db")
    rec_val = db["object_stores"][0]["records"][0]["value"]
    assert rec_val["raw"] == {"__type": "Uint8Array", "byteLength": 4}
    assert rec_val["ab"] == {"__type": "ArrayBuffer", "byteLength": 5}
    assert rec_val["blob"] == {"__type": "Blob", "byteLength": 70000, "type": "application/octet-stream"}
    assert rec_val["file"]["__type"] == "File"
    assert rec_val["file"]["name"] == "dup.bin"
    assert rec_val["file"]["byteLength"] == 70000

    bin_rows = [
        r
        for r in rows[1:]
        if r.get("kind") == "binary_artifact" and r.get("snapshot_id") == snap_row["snapshot_id"]
    ]
    assert len(bin_rows) == 4
    by_type = {r["type"]: r for r in bin_rows}

    sliced_bytes = (Path(storage.capture_dir) / Path(*by_type["Uint8Array"]["artifact_path"].split("/"))).read_bytes()
    assert sliced_bytes == bytes([10, 11, 12, 13])

    ab_bytes = (Path(storage.capture_dir) / Path(*by_type["ArrayBuffer"]["artifact_path"].split("/"))).read_bytes()
    assert ab_bytes == bytes([20, 21, 22, 23, 24])

    expected_blob = bytes(i % 251 for i in range(70000))
    blob_path = by_type["Blob"]["artifact_path"]
    file_path = by_type["File"]["artifact_path"]
    assert blob_path == file_path, "Identical Blob and File payloads should deduplicate"
    assert (Path(storage.capture_dir) / Path(*blob_path.split("/"))).read_bytes() == expected_blob
    assert storage.dedup_hits >= 1

    # No console/page errors from TransactionInactiveError or RangeError
    console_rows = _read_jsonl(Path(storage.capture_dir) / "console.jsonl")
    for cr in console_rows:
        txt = str(cr.get("text", ""))
        assert "TransactionInactiveError" not in txt
        assert "RangeError" not in txt
    err_lines = [
        str(cr.get("text", ""))
        for cr in console_rows
        if str(cr.get("text", "")).startswith("TEST_PAGE_ERRORS:")
    ]
    assert err_lines, "Expected TEST_PAGE_ERRORS sentinel in console.jsonl"
    page_errors = json.loads(err_lines[-1].split("TEST_PAGE_ERRORS:", 1)[1])
    assert page_errors == [], f"Unexpected page errors: {page_errors}"


@pytest.mark.unit
def test_indexeddb_mutation_hook_cap_and_guards_unit(tmp_path):
    """CAP-03 unit: payload validation, config/mode guards, server-side kind enforcement, single truncation marker."""
    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        enable_indexeddb_capture=True,
        enable_indexeddb_mutations=True,
        max_idb_mutations=3,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    class _FakePageObj:
        _page_id = "page-007"

    src = {"page": _FakePageObj()}

    # Non-dict payloads must be rejected silently
    for bad in (None, "str", 123, ["a"]):
        bm._on_indexeddb_mutation(src, bad)

    # Send 6 valid mutations (cap is 3); include spoofed kind on first
    for i in range(6):
        bm._on_indexeddb_mutation(
            src,
            {
                "kind": "spoofed_snapshot" if i == 0 else "mutation",
                "operation": "put",
                "origin": "http://127.0.0.1",
                "database": "app",
                "store": "kv",
                "key": f"k{i}",
                "value": {"secret": f"pw-{i}"},
                "truncated": False,
            },
        )

    recorder.seal_and_flush()
    storage.finalize()

    rows = _read_jsonl(Path(storage.capture_dir) / "indexeddb.jsonl")
    assert len(rows) == 4  # 3 mutations + exactly 1 truncation marker
    for r in rows[:3]:
        assert r["kind"] == "mutation"
        assert r["page_id"] == "page-007"
        assert r["truncated"] is False
    assert rows[0]["value"] == {"secret": "pw-0"}
    assert rows[3]["kind"] == "mutation"
    assert rows[3]["truncated"] is True
    assert rows[3]["truncation_reason"] == "max_idb_mutations"

    # Session reset clears mutation counter and truncation flag
    storage2 = StorageManager(str(tmp_path / "c2"), cfg=cfg)
    bm._sync_storage_session_refs(storage2)
    assert bm._idb_mutation_counter == 0
    assert bm._idb_mutation_truncated_logged is False

    # Guards: enable_indexeddb_capture=False, enable_indexeddb_mutations=False, main_chrome_cdp
    for label, override_kwargs, mode in [
        ("cap_off", {"enable_indexeddb_capture": False, "enable_indexeddb_mutations": True}, "isolated"),
        ("mut_off", {"enable_indexeddb_capture": True, "enable_indexeddb_mutations": False}, "isolated"),
        ("pure_cdp", {"enable_indexeddb_capture": True, "enable_indexeddb_mutations": True}, "main_chrome_cdp"),
    ]:
        g_cfg = AppConfig(output_dir=str(tmp_path / f"g_{label}"), **override_kwargs)
        g_st = StorageManager(g_cfg.output_dir, cfg=g_cfg)
        g_rec = NetworkRecorder(g_st, None, cfg=g_cfg)
        g_rec.start_recording()
        g_bm = bm_mod.BrowserManager(g_rec, queue.Queue(maxsize=8), browser_mode=mode, cfg=g_cfg)
        g_bm.running = True
        g_bm._on_indexeddb_mutation(src, {"operation": "add", "database": "d", "store": "s", "key": 1, "value": 2})
        g_rec.seal_and_flush()
        g_st.finalize()
        assert _read_jsonl(Path(g_st.capture_dir) / "indexeddb.jsonl") == [], f"Guard failed for {label}"


@pytest.mark.integration
def test_live_indexeddb_mutation_capture_and_pure_cdp_exclusion(tmp_path):
    """CAP-03 live Chromium: all 6 IDB ops captured unredacted, exceptions propagate, pure-CDP excluded."""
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
        enable_indexeddb_mutations=True,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        max_idb_mutations=100,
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
        time.sleep(1.0)

        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": """(async () => {
                    window.__hookExceptionPropagated = false;
                    window.__dupAddFailed = false;
                    await new Promise((resolve, reject) => {
                        const req = indexedDB.open('mut_db', 1);
                        req.onupgradeneeded = (ev) => {
                            const db = ev.target.result;
                            db.createObjectStore('mstore', { keyPath: 'id' });
                            try {
                                // Duplicate store name throws ConstraintError synchronously
                                db.createObjectStore('mstore', { keyPath: 'id' });
                            } catch (e) {
                                window.__hookExceptionPropagated = (e && e.name === 'ConstraintError');
                            }
                            db.createObjectStore('temp_store', { keyPath: 'id' });
                            db.deleteObjectStore('temp_store');
                        };
                        req.onsuccess = (ev) => {
                            const db = ev.target.result;
                            const tx = db.transaction('mstore', 'readwrite');
                            const st = tx.objectStore('mstore');
                            st.add({ id: 'u1', password: 's3cr3t-value!' });
                            const dupReq = st.add({ id: 'u1', password: 'dup' });
                            dupReq.onerror = (errEv) => {
                                errEv.preventDefault();
                                window.__dupAddFailed = true;
                            };
                            st.put({ id: 'u1', password: 'updated-s3cr3t!' });
                            st.delete('u1');
                            st.clear();
                            tx.oncomplete = () => { db.close(); resolve(); };
                            tx.onerror = () => resolve();
                        };
                        req.onerror = () => reject(req.error);
                    });
                    if (!window.__hookExceptionPropagated) {
                        throw new Error('Expected ConstraintError to propagate from createObjectStore');
                    }
                    if (!window.__dupAddFailed) {
                        throw new Error('Expected duplicate add ConstraintError');
                    }
                    // Marker in console so we confirm JS completed cleanly without swallowed exceptions
                    console.log('CAP03_OK:' + window.__hookExceptionPropagated + ':' + window.__dupAddFailed);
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

    rows = _read_jsonl(Path(storage.capture_dir) / "indexeddb.jsonl")
    mut_rows = [r for r in rows if r.get("kind") == "mutation"]
    ops = {r.get("operation") for r in mut_rows}
    for expected_op in ("createObjectStore", "deleteObjectStore", "add", "put", "delete", "clear"):
        assert expected_op in ops, f"Missing IDB mutation op {expected_op!r} in {ops}"

    add_rows = [r for r in mut_rows if r.get("operation") == "add" and r.get("database") == "mut_db"]
    assert any(
        isinstance(r.get("value"), dict) and r["value"].get("password") == "s3cr3t-value!"
        for r in add_rows
    ), "Expected unredacted password in add mutation"

    put_rows = [r for r in mut_rows if r.get("operation") == "put" and r.get("database") == "mut_db"]
    assert any(
        isinstance(r.get("value"), dict) and r["value"].get("password") == "updated-s3cr3t!"
        for r in put_rows
    ), "Expected unredacted password in put mutation"

    # Confirm JS marker showing exceptions propagated untouched
    console_rows = _read_jsonl(Path(storage.capture_dir) / "console.jsonl")
    assert any("CAP03_OK:true:true" in str(r.get("text", "")) for r in console_rows)

    # Pure-CDP mode exclusion check: _run_pure_cdp must never reference INDEXEDDB_HOOK_JS or record_indexeddb_mutation
    import inspect
    pure_cdp_src = inspect.getsource(bm_mod.BrowserManager._run_pure_cdp)
    assert "INDEXEDDB_HOOK_JS" not in pure_cdp_src
    assert "record_indexeddb_mutation" not in pure_cdp_src


@pytest.mark.unit
def test_idb_mutation_allowlist_and_byte_cap_unit(tmp_path):
    """CR-02: untrusted record_indexeddb_mutation enforces field allowlist and serialized byte cap."""
    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        enable_indexeddb_capture=True,
        enable_indexeddb_mutations=True,
        max_idb_mutations=10,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    class _FakePageObj:
        _page_id = "page-sec"

    src = {"page": _FakePageObj()}

    # 1) Spoofed schema fields must be stripped
    bm._on_indexeddb_mutation(
        src,
        {
            "kind": "snapshot",
            "operation": "put",
            "origin": "http://127.0.0.1",
            "database": "db",
            "store": "st",
            "key": "k1",
            "value": {"token": "keep-unredacted"},
            "truncated": False,
            "truncation_reason": "spoofed_reason",
            "snapshot_id": "spoofed-snap",
            "artifact_path": "../../etc/passwd",
            "byte_length": 999999999,
            "extra_evil": "drop-me",
        },
    )

    # 2) Oversized value must be replaced with truncated stub
    bm._on_indexeddb_mutation(
        src,
        {
            "operation": "put",
            "origin": "http://127.0.0.1",
            "database": "db",
            "store": "st",
            "key": "k_big_val",
            "value": {"blob": "A" * (bm_mod._MAX_IDB_MUTATION_JSON_BYTES + 1024)},
        },
    )

    # 3) Oversized key/origin/database/store must also stay strictly within cap
    bm._on_indexeddb_mutation(
        src,
        {
            "operation": "X" * 1000,
            "origin": "http://evil/" + ("O" * (bm_mod._MAX_IDB_MUTATION_JSON_BYTES + 500)),
            "database": "D" * 10000,
            "store": "S" * 10000,
            "key": "K" * (bm_mod._MAX_IDB_MUTATION_JSON_BYTES + 500),
            "value": None,
        },
    )

    recorder.seal_and_flush()
    storage.finalize()

    rows = _read_jsonl(Path(storage.capture_dir) / "indexeddb.jsonl")
    assert len(rows) == 3

    r0 = rows[0]
    assert r0["kind"] == "mutation"
    assert r0["value"] == {"token": "keep-unredacted"}
    for forbidden in ("truncation_reason", "snapshot_id", "artifact_path", "byte_length", "extra_evil"):
        assert forbidden not in r0

    r1 = rows[1]
    assert r1["value"] is None
    assert r1["truncated"] is True
    assert r1["truncation_reason"] == "max_mutation_payload_bytes"
    assert len(json.dumps(r1, ensure_ascii=False).encode("utf-8")) <= bm_mod._MAX_IDB_MUTATION_JSON_BYTES

    r2 = rows[2]
    assert r2["key"] is None
    assert r2["truncated"] is True
    assert r2["truncation_reason"] == "max_mutation_payload_bytes"
    assert len(json.dumps(r2, ensure_ascii=False).encode("utf-8")) <= bm_mod._MAX_IDB_MUTATION_JSON_BYTES


@pytest.mark.unit
def test_base64_precheck_skips_decode_before_cap(tmp_path, monkeypatch):
    """WR-01: _capture_indexeddb and _capture_cache_storage reject oversized base64 before b64decode."""
    import base64 as _b64

    called = {"count": 0}
    real_decode = _b64.b64decode

    def _spy_decode(*args, **kwargs):
        called["count"] += 1
        return real_decode(*args, **kwargs)

    monkeypatch.setattr(bm_mod.base64, "b64decode", _spy_decode)

    # 10 bytes encoded = 16 base64 chars; cap is 4 bytes (max_b64_len = 8)
    oversized_b64 = _b64.b64encode(b"0123456789").decode("ascii")

    class _FakeIDBPage:
        def evaluate(self, js, opts):
            return {
                "origin": "http://127.0.0.1",
                "databases": [{"name": "db", "version": 1, "object_stores": []}],
                "truncated": False,
                "binary_artifacts": [
                    {
                        "database": "db",
                        "store": "st",
                        "key_preview": "k",
                        "type": "ArrayBuffer",
                        "byte_length": 10,
                        "data_b64": oversized_b64,
                        "truncated": False,
                    }
                ],
            }

    class _FakeCSPage:
        def evaluate(self, js, opts):
            return {
                "origin": "http://127.0.0.1",
                "cache_count": 1,
                "truncated": False,
                "entries": [
                    {
                        "cache_name": "c1",
                        "url": "http://127.0.0.1/big.bin",
                        "method": "GET",
                        "status": 200,
                        "headers": {"content-type": "application/octet-stream"},
                        "opaque": False,
                        "body_status": "CAPTURED",
                        "body_size": 10,
                        "body_truncated": False,
                        "body_b64": oversized_b64,
                    }
                ],
            }

    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        enable_indexeddb_capture=True,
        enable_cache_storage_capture=True,
        enable_cache_storage_bodies=True,
        max_idb_binary_bytes=4,
        max_cache_storage_body_size=4,
        max_indexeddb_size=1024 * 1024,
        max_cache_storage_bytes=1024 * 1024,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    bm._capture_indexeddb(_FakeIDBPage(), "page-001", "manual")
    bm._capture_cache_storage(_FakeCSPage(), "page-001", "manual")
    recorder.seal_and_flush()
    storage.finalize()

    assert called["count"] == 0, f"b64decode should not be called for oversized payloads (called {called['count']}x)"

    idb_rows = _read_jsonl(Path(storage.capture_dir) / "indexeddb.jsonl")
    bin_rows = [r for r in idb_rows if r.get("kind") == "binary_artifact"]
    assert len(bin_rows) == 1
    assert bin_rows[0]["truncated"] is True
    assert bin_rows[0]["truncation_reason"] == "max_idb_binary_bytes"

    cs_rows = _read_jsonl(Path(storage.capture_dir) / "cache_storage.jsonl")
    body_rows = [r for r in cs_rows if r.get("kind") == "body"]
    assert len(body_rows) == 1
    assert body_rows[0]["truncated"] is True
    assert body_rows[0]["truncation_reason"] == "max_cache_storage_body_size"


@pytest.mark.integration
def test_idb_hook_budget_keyrange_cursor_error_and_cache_stream_remaining():
    """CR-02 (JS budget), WR-04 (readStore catch), WR-05 (remainingTotal cancel), WR-07 (IDBKeyRange)."""
    import storage_probes as sp
    from playwright.sync_api import sync_playwright

    server, port = _start_server()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")

            # 1) CR-02 JS budget + WR-07 IDBKeyRange via INDEXEDDB_HOOK_JS
            page.evaluate(sp.INDEXEDDB_HOOK_JS)
            hook_events = page.evaluate(
                """() => {
                    const captured = [];
                    window.record_indexeddb_mutation = async (payload) => { captured.push(payload); };
                    return new Promise((resolve, reject) => {
                        const req = indexedDB.open('review_fix_db', 1);
                        req.onupgradeneeded = (ev) => {
                            ev.target.result.createObjectStore('s', { keyPath: 'id' });
                        };
                        req.onsuccess = (ev) => {
                            const db = ev.target.result;
                            const tx = db.transaction('s', 'readwrite');
                            const st = tx.objectStore('s');
                            const big = { id: 'big1' };
                            const chunk = 'A'.repeat(65536);
                            for (let i = 0; i < 200; i++) big['k' + i] = chunk;
                            st.put(big);
                            st.delete(IDBKeyRange.bound(1, 10, false, true));
                            tx.oncomplete = () => {
                                db.close();
                                resolve(captured.map((e) => ({
                                    op: e.operation,
                                    truncated: e.truncated,
                                    jsonLen: JSON.stringify(e).length,
                                    key: e.key,
                                    keyCount: (e.value && typeof e.value === 'object') ? Object.keys(e.value).length : 0,
                                })));
                            };
                            tx.onerror = () => { db.close(); resolve([]); };
                        };
                        req.onerror = () => reject(req.error);
                    });
                }"""
            )

            put_ev = next(e for e in hook_events if e["op"] == "put")
            assert put_ev["truncated"] is True
            assert put_ev["keyCount"] <= 100
            assert put_ev["jsonLen"] < 256 * 1024

            del_ev = next(e for e in hook_events if e["op"] == "delete")
            assert del_ev["key"] == {
                "__type": "IDBKeyRange",
                "lower": 1,
                "upper": 10,
                "lowerOpen": False,
                "upperOpen": True,
            }

            # 2) WR-04: readStore() resolves cleanly (does not hang) if cursor.continue() throws synchronously
            cursor_res = page.evaluate(
                f"""async () => {{
                    const origOpen = indexedDB.open.bind(indexedDB);
                    await new Promise((resolve, reject) => {{
                        const r = origOpen('cursor_err_db', 1);
                        r.onupgradeneeded = (ev) => {{
                            const s = ev.target.result.createObjectStore('s', {{ keyPath: 'id' }});
                            s.put({{ id: 1, v: 'a' }});
                            s.put({{ id: 2, v: 'b' }});
                        }};
                        r.onsuccess = (ev) => {{ ev.target.result.close(); resolve(); }};
                        r.onerror = () => reject(r.error);
                    }});
                    const origContinue = IDBCursor.prototype.continue;
                    IDBCursor.prototype.continue = function() {{
                        throw new Error('simulated cursor failure');
                    }};
                    try {{
                        const fn = {sp.INDEXEDDB_SNAPSHOT_JS};
                        return await fn({{ maxRecordsPerStore: 100, maxBinaryBytes: 1024, remainingTotalBytes: 4096 }});
                    }} finally {{
                        IDBCursor.prototype.continue = origContinue;
                    }}
                }}"""
            )
            assert isinstance(cursor_res, dict) and cursor_res.get("databases")

            # 3) WR-05: readBoundedResponseBody() cancels stream early when total > remainingTotal
            stream_res = page.evaluate(
                f"""async () => {{
                    let pulls = 0;
                    let cancelled = false;
                    const fakeResp = {{
                        type: 'basic',
                        status: 200,
                        statusText: 'OK',
                        headers: new Headers({{ 'content-type': 'application/octet-stream' }}),
                        clone() {{
                            return {{
                                body: new ReadableStream({{
                                    pull(controller) {{
                                        pulls += 1;
                                        controller.enqueue(new Uint8Array(64));
                                        if (pulls >= 50) controller.close();
                                    }},
                                    cancel() {{
                                        cancelled = true;
                                    }}
                                }})
                            }};
                        }}
                    }};
                    const fakeCache = {{
                        keys: async () => [new Request('https://example.test/stream.bin')],
                        match: async () => fakeResp,
                    }};
                    const origCaches = window.caches;
                    Object.defineProperty(window, 'caches', {{
                        configurable: true,
                        value: {{
                            keys: async () => ['c1'],
                            open: async () => fakeCache,
                        }}
                    }});
                    try {{
                        const fn = {sp.CACHE_STORAGE_SNAPSHOT_JS};
                        const snap = await fn({{
                            maxCaches: 5,
                            maxEntriesPerCache: 5,
                            captureBodies: true,
                            maxBodyBytes: 2 * 1024 * 1024,
                            remainingTotalBytes: 10,
                        }});
                        return {{ snap: snap, pulls: pulls, cancelled: cancelled }};
                    }} finally {{
                        Object.defineProperty(window, 'caches', {{ configurable: true, value: origCaches }});
                    }}
                }}"""
            )
            entry = stream_res["snap"]["entries"][0]
            assert entry["body_truncated"] is True
            assert entry["truncation_reason"] == "max_cache_storage_bytes"
            assert stream_res["cancelled"] is True
            assert stream_res["pulls"] < 10, f"Stream buffered too many chunks: {stream_res['pulls']}"

            # Also verify a real cloned ReadableStream Response never deadlocks on reader.cancel()
            real_tee_res = page.evaluate(
                f"""async () => {{
                    const realResp = new Response(new ReadableStream({{
                        pull(controller) {{
                            controller.enqueue(new Uint8Array(64));
                        }}
                    }}), {{ headers: {{ 'content-type': 'application/octet-stream' }} }});
                    const fakeCache = {{
                        keys: async () => [new Request('https://example.test/tee.bin')],
                        match: async () => realResp,
                    }};
                    const origCaches = window.caches;
                    Object.defineProperty(window, 'caches', {{
                        configurable: true,
                        value: {{
                            keys: async () => ['c1'],
                            open: async () => fakeCache,
                        }}
                    }});
                    try {{
                        const fn = {sp.CACHE_STORAGE_SNAPSHOT_JS};
                        const snap = await fn({{
                            maxCaches: 5,
                            maxEntriesPerCache: 5,
                            captureBodies: true,
                            maxBodyBytes: 2 * 1024 * 1024,
                            remainingTotalBytes: 10,
                        }});
                        return snap.entries[0];
                    }} finally {{
                        Object.defineProperty(window, 'caches', {{ configurable: true, value: origCaches }});
                    }}
                }}"""
            )
            assert real_tee_res["body_truncated"] is True
            assert real_tee_res["truncation_reason"] == "max_cache_storage_bytes"

            browser.close()
    finally:
        server.shutdown()
        server.server_close()
