"""Unit and live Playwright tests for Phase 09-01 (STO-01, STO-02, STO-05)."""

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
<head><meta charset="utf-8"><title>Storage & Cookie Test</title></head>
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
def test_storage_capability_flags_and_main_chrome_cookie_filter(tmp_path):
    # Enabled default Playwright mode
    c1 = AppConfig(output_dir=str(tmp_path / "c1"))
    s1 = StorageManager(c1.output_dir, cfg=c1)
    r1 = NetworkRecorder(s1, None, cfg=c1)
    bm1 = bm_mod.BrowserManager(r1, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c1)
    bm1.apply_capabilities(s1)
    assert s1.capabilities["web_storage"] == "supported"
    assert s1.capabilities["indexeddb"] == "supported"
    assert s1.capabilities["cache_storage"] == "supported"
    assert s1.capabilities["cookies_live"] == "supported"

    # Disabled flags
    c2 = AppConfig(
        output_dir=str(tmp_path / "c2"),
        enable_web_storage_capture=False,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
    )
    s2 = StorageManager(c2.output_dir, cfg=c2)
    r2 = NetworkRecorder(s2, None, cfg=c2)
    bm2 = bm_mod.BrowserManager(r2, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c2)
    bm2.apply_capabilities(s2)
    assert s2.capabilities["web_storage"] == "disabled"
    assert s2.capabilities["indexeddb"] == "disabled"
    assert s2.capabilities["cache_storage"] == "disabled"
    assert s2.capabilities["cookies_live"] == "disabled"

    # Pure CDP stays untouched
    c3 = AppConfig(output_dir=str(tmp_path / "c3"))
    s3 = StorageManager(c3.output_dir, cfg=c3)
    r3 = NetworkRecorder(s3, None, cfg=c3)
    bm3 = bm_mod.BrowserManager(r3, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=c3)
    bm3.apply_capabilities(s3)
    for k in ("web_storage", "indexeddb", "cache_storage", "cookies_live"):
        assert s3.capabilities[k] == "not_implemented"

    # main_chrome recorded_hosts cookie diff filtering
    r1.start_recording()
    r1.recorded_hosts.add("app.example.test")

    class _FakeContext:
        def __init__(self, items):
            self.items = items

        def cookies(self):
            return list(self.items)

    bm1._cdp_attached = True
    bm1.context = _FakeContext([
        {"name": "sid", "value": "1", "domain": ".example.test", "path": "/"},
        {"name": "other", "value": "x", "domain": "unrelated.test", "path": "/"},
    ])
    bm1._poll_live_cookies()
    # Update allowed cookie & delete none
    bm1.context.items[0] = {"name": "sid", "value": "2", "domain": ".example.test", "path": "/"}
    bm1._poll_live_cookies()
    # Delete allowed cookie
    bm1.context.items = [{"name": "other", "value": "x", "domain": "unrelated.test", "path": "/"}]
    bm1._poll_live_cookies()

    r1.seal_and_flush()
    for s in (s1, s2, s3):
        s.finalize()

    rows = _read_jsonl(Path(s1.capture_dir) / "cookies.jsonl")
    changes = [(r["change"], r["cookie"]["name"], r["cookie"]["value"]) for r in rows]
    assert changes == [("added", "sid", "1"), ("updated", "sid", "2"), ("deleted", "sid", "2")]


@pytest.mark.integration
def test_live_web_storage_mutations_snapshot_and_cookies(tmp_path):
    """STO-01, STO-02, STO-05 live Playwright capture."""
    server, port = _start_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
        enable_web_storage_capture=True,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=True,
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
                    localStorage.setItem('auth_token', 'tok-123');
                    localStorage.setItem('big_val', 'V'.repeat(70000));
                    localStorage.setItem('temp_k', 'v1');
                    localStorage.removeItem('temp_k');
                    sessionStorage.setItem('tab_state', 'open');
                    sessionStorage.clear();
                    sessionStorage.setItem('kept_session', 'yes');
                    document.cookie = 'live_c=hello; path=/';
                })()""",
            },
            critical=True,
        )
        # Allow 1.5s cookie poll tick to observe live_c=hello
        time.sleep(1.8)
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": "document.cookie = 'live_c=updated; path=/';",
            },
            critical=True,
        )
        # Allow 1.5s cookie poll tick to observe live_c=updated
        time.sleep(1.8)
        bm._enqueue_command(
            {"action": "capture_storage", "page_id": "page-001", "reason": "manual"},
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

    ws_rows = _read_jsonl(Path(storage.capture_dir) / "web_storage.jsonl")
    assert ws_rows, "Expected web_storage.jsonl rows"

    muts = [r for r in ws_rows if r.get("kind") == "mutation"]
    assert any(r.get("operation") == "setItem" and r.get("storage_type") == "localStorage" and r.get("key") == "auth_token" and r.get("new_value") == "tok-123" for r in muts)
    big = next(r for r in muts if r.get("key") == "big_val")
    assert big["truncated"] is True
    assert len(big["new_value"]) == 65536
    assert any(r.get("operation") == "removeItem" and r.get("key") == "temp_k" and r.get("old_value") == "v1" for r in muts)
    assert any(r.get("operation") == "clear" and r.get("storage_type") == "sessionStorage" for r in muts)

    snaps = [r for r in ws_rows if r.get("kind") == "snapshot"]
    assert snaps, "Expected web_storage snapshot"
    last_snap = snaps[-1]
    assert last_snap["storages"]["localStorage"]["auth_token"] == "tok-123"
    assert last_snap["storages"]["sessionStorage"]["kept_session"] == "yes"

    ck_rows = _read_jsonl(Path(storage.capture_dir) / "cookies.jsonl")
    ck_changes = [(r["change"], r["cookie"]["name"], r["cookie"]["value"]) for r in ck_rows]
    assert ("added", "live_c", "hello") in ck_changes
    assert ("updated", "live_c", "updated") in ck_changes
