"""Unit and live Playwright tests for Phase 08-02 (EVT-04).

Covers:
- Popup / new-tab opener_page_id links in both session.json['pages'] and navigation.jsonl
- closed_time populated on page close
- Non-blocking filechooser / filechooser_cancel tracking on <input type="file">
  (without suppressing native OS file pickers)
- Full replay compatibility check (console.jsonl warns & passes; dialogs.jsonl fails strict)
"""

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
from models import NavigationRecord, SCHEMA_VERSION
from network_recorder import NetworkRecorder, finalize_capture_session
from replay.session import ReplaySession
from storage import StorageManager


_MAIN_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Main Page</title></head>
<body>
  <input id="fi" type="file" accept=".txt,.csv" multiple>
  <button id="open-popup" type="button">Open</button>
</body>
</html>
"""

_POPUP_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Popup Page</title></head>
<body><p id="popup-ok">POPUP_LOADED</p></body>
</html>
"""


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        html = _POPUP_HTML if self.path.startswith("/popup") else _MAIN_HTML
        body = html.encode("utf-8")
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
def test_navigation_record_opener_page_id_default():
    rec = NavigationRecord(
        navigation_id="nav-1",
        page_id="page-001",
        frame_id="frame-001",
        timestamp="2026-12-24T00:00:00",
        from_url=None,
        to_url="http://127.0.0.1/",
        type="document_navigation",
        reason="initial",
        status=200,
        success=True,
        document_request_sequence=1,
        dom_snapshot_id=None,
    )
    assert rec.to_dict()["opener_page_id"] is None


@pytest.mark.unit
def test_replay_policy_console_vs_dialogs(tmp_path):
    from replay.session import ReplaySession

    def _seed_minimal_nav(cap_dir: Path, extra_caps: dict):
        cap_dir.mkdir(parents=True)
        (cap_dir / "session.json").write_text(
            json.dumps({"schema_version": SCHEMA_VERSION, "capabilities": extra_caps}),
            encoding="utf-8",
        )
        res_dir = cap_dir / "resources"
        res_dir.mkdir(exist_ok=True)
        body = b"<!DOCTYPE html><html><body>ok</body></html>"
        import hashlib
        sha = hashlib.sha256(body).hexdigest()
        (res_dir / "page.html").write_bytes(body)
        (cap_dir / "manifest.jsonl").write_text(
            json.dumps({
                "id": "tx-1",
                "sequence": 1,
                "url": "http://example.test/",
                "method": "GET",
                "request_headers": {},
                "request_time": "2026-12-24T00:00:00",
                "resource_type": "document",
                "page_id": "page-001",
                "frame_id": "frame-001",
                "frame_url": "http://example.test/",
                "status": 200,
                "status_text": "OK",
                "response_headers": {"content-type": "text/html"},
                "content_type": "text/html",
                "completed": True,
                "finalized": True,
                "body_status": "SAVED",
                "resource": {
                    "file_path": "resources/page.html",
                    "size": len(body),
                    "sha256": sha,
                    "mime_type": "text/html",
                    "extension": ".html",
                },
            }) + "\n",
            encoding="utf-8",
        )
        (cap_dir / "navigation.jsonl").write_text(
            json.dumps({
                "navigation_id": "nav-1",
                "page_id": "page-001",
                "frame_id": "frame-001",
                "timestamp": "2026-12-24T00:00:00",
                "from_url": None,
                "to_url": "http://example.test/",
                "type": "document_navigation",
                "reason": "initial",
                "status": 200,
                "success": True,
                "document_request_sequence": 1,
                "dom_snapshot_id": None,
            }) + "\n",
            encoding="utf-8",
        )

    # Minimal valid capture with console.jsonl only -> strict PASS with warning
    cap_con = tmp_path / "cap_console"
    _seed_minimal_nav(cap_con, {"console": "supported"})
    (cap_con / "console.jsonl").write_text(
        json.dumps({"event_id": "con-1", "kind": "console", "text": "hi"}) + "\n",
        encoding="utf-8",
    )
    res_con = ReplaySession(str(cap_con), strict=True, headless=True).run()
    assert res_con.verdict == "PASS"
    assert any("console.jsonl" in w.message or "console" in w.message for w in res_con.warnings)

    # Minimal valid capture with dialogs.jsonl -> strict FAIL
    cap_dlg = tmp_path / "cap_dialog"
    _seed_minimal_nav(cap_dlg, {"dialogs": "supported"})
    (cap_dlg / "dialogs.jsonl").write_text(
        json.dumps({"dialog_id": "dlg-1", "type": "alert", "message": "hi"}) + "\n",
        encoding="utf-8",
    )
    res_dlg = ReplaySession(str(cap_dlg), strict=True, headless=True).run()
    assert res_dlg.verdict == "FAIL"
    assert any("dialogs" in u.message for u in res_dlg.unsupported_features)


@pytest.mark.integration
def test_popup_opener_page_id_and_nonblocking_filechooser(tmp_path):
    """EVT-04: window.open links opener_page_id; filechooser/cancel/change captured without interception."""
    server, port = _start_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=True,
        enable_console_capture=True,
        enable_dialog_capture=True,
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
                    // Open popup BEFORE dispatching <input type="file"> click
                    // (Chromium blocks window.open while a file chooser is active).
                    window.__pop = window.open('/popup', '_blank');

                    const fi = document.getElementById('fi');
                    fi.dispatchEvent(new MouseEvent('click', { bubbles: true }));
                    fi.dispatchEvent(new Event('cancel', { bubbles: true }));
                    const dt = new DataTransfer();
                    dt.items.add(new File(['abc'], 'note.txt', { type: 'text/plain', lastModified: 1700000000000 }));
                    fi.files = dt.files;
                    fi.dispatchEvent(new Event('change', { bubbles: true }));
                })()""",
            },
            critical=True,
        )
        time.sleep(0.8)
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": "if (window.__pop && !window.__pop.closed) window.__pop.location.href = '/popup?nav=2';",
            },
            critical=True,
        )
        time.sleep(0.8)
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": "if (window.__pop && !window.__pop.closed) window.__pop.close();",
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

    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    pages = session.get("pages", {})
    assert "page-001" in pages
    popup_entries = {pid: meta for pid, meta in pages.items() if meta.get("opener_page_id") == "page-001"}
    assert popup_entries, f"Expected popup linked to page-001 in session.json['pages'], got {pages}"
    popup_pid, popup_meta = next(iter(popup_entries.items()))
    assert popup_meta.get("closed_time"), "Expected closed_time set when popup closed"

    nav_rows = _read_jsonl(Path(storage.navigation_manifest_path))
    popup_navs = [n for n in nav_rows if n.get("page_id") == popup_pid and "/popup" in (n.get("to_url") or "")]
    assert popup_navs, f"Expected navigation row for {popup_pid}, got {nav_rows}"
    assert popup_navs[0]["opener_page_id"] == "page-001"

    int_rows = _read_jsonl(Path(storage.interaction_manifest_path))
    fc_rows = [r for r in int_rows if r.get("event_type") == "filechooser"]
    assert fc_rows
    meta = json.loads(fc_rows[0]["target_value"])
    assert meta == {"accept": ".txt,.csv", "multiple": True}

    fc_cancel = [r for r in int_rows if r.get("event_type") == "filechooser_cancel"]
    assert fc_cancel

    ch_rows = [r for r in int_rows if r.get("event_type") == "change" and r.get("target_selector", "").endswith("#fi")]
    assert ch_rows
    assert ch_rows[0]["files"][0]["name"] == "note.txt"
    assert ch_rows[0]["files"][0]["size"] == 3
