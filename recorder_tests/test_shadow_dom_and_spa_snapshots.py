"""Live Playwright and unit tests for Phase 07-02 (DOM-05, DOM-06).

Covers:
- DOM-05: WeakMap closed shadow root tracking (independent of enable_interactions),
  <template shadowrootmode="closed"> serialization, no DOM mutation, and capability flag.
- DOM-06: Debounced (200 ms) SPA route-change DOM snapshots via shared history hooks,
  unload best-effort snapshots, and strict RECORDING state gating.
"""

import http.server
import json
import queue
import re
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
<head><meta charset="utf-8"><title>Shadow & SPA Test</title></head>
<body>
  <div id="open-host"></div>
  <div id="closed-host"></div>
  <div id="view">INITIAL_VIEW</div>
  <script>
    const openHost = document.getElementById('open-host');
    const openRoot = openHost.attachShadow({ mode: 'open' });
    openRoot.innerHTML = '<span class="o">OPEN_TREE_CONTENT</span>';

    const closedHost = document.getElementById('closed-host');
    const closedRoot = closedHost.attachShadow({ mode: 'closed' });
    closedRoot.innerHTML = '<span class="c">CLOSED_TREE_CONTENT</span>';
    window.__closedAttachValid = (closedHost.shadowRoot === null && closedRoot instanceof ShadowRoot);
  </script>
</body>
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
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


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
def test_shadow_dom_capability_flags(tmp_path):
    # Default Playwright mode with DOM snapshots enabled
    cfg_on = AppConfig(output_dir=str(tmp_path / "c1"), enable_dom_snapshots=True)
    s1 = StorageManager(cfg_on.output_dir, cfg=cfg_on)
    r1 = NetworkRecorder(s1, None, cfg=cfg_on)
    bm1 = bm_mod.BrowserManager(r1, queue.Queue(maxsize=8), browser_mode="isolated", cfg=cfg_on)
    bm1.apply_capabilities(s1)
    assert s1.capabilities["shadow_dom"] == "open_and_new_closed"

    # Default Playwright mode with DOM snapshots disabled
    cfg_off = AppConfig(output_dir=str(tmp_path / "c2"), enable_dom_snapshots=False)
    s2 = StorageManager(cfg_off.output_dir, cfg=cfg_off)
    r2 = NetworkRecorder(s2, None, cfg=cfg_off)
    bm2 = bm_mod.BrowserManager(r2, queue.Queue(maxsize=8), browser_mode="isolated", cfg=cfg_off)
    bm2.apply_capabilities(s2)
    assert s2.capabilities["shadow_dom"] == "disabled"

    # Pure CDP mode stays honestly disabled_pure_cdp
    cfg_cdp = AppConfig(output_dir=str(tmp_path / "c3"), enable_dom_snapshots=True)
    s3 = StorageManager(cfg_cdp.output_dir, cfg=cfg_cdp)
    r3 = NetworkRecorder(s3, None, cfg=cfg_cdp)
    bm3 = bm_mod.BrowserManager(r3, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=cfg_cdp)
    bm3.apply_capabilities(s3)
    assert s3.capabilities["shadow_dom"] == "disabled_pure_cdp"

    for s in (s1, s2, s3):
        s.finalize()


@pytest.mark.unit
def test_spa_snapshot_trigger_gated_by_recording_state(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path / "c"), enable_dom_snapshots=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), browser_mode="isolated", cfg=cfg)

    class _DummyPage:
        _page_id = "page-001"

    bm.pages_by_id["page-001"] = _DummyPage()
    # IDLE -> must not enqueue
    bm._on_dom_snapshot_trigger({"page": _DummyPage()}, {"reason": "spa_navigation"})
    assert bm.command_queue.empty()

    # RECORDING -> enqueues capture_dom
    recorder.start_recording()
    bm._on_dom_snapshot_trigger({"page": _DummyPage()}, {"reason": "spa_navigation"})
    cmd = bm.command_queue.get_nowait()
    assert cmd == {"action": "capture_dom", "reason": "spa_navigation", "page_id": "page-001"}

    # SEALED -> must not enqueue
    recorder.seal_and_flush()
    bm._on_dom_snapshot_trigger({"page": _DummyPage()}, {"reason": "spa_navigation"})
    assert bm.command_queue.empty()
    storage.finalize()


@pytest.mark.integration
def test_closed_shadow_root_and_no_interactions(tmp_path):
    """DOM-05: Closed shadow roots serialize even when enable_interactions=False."""
    server, port = _start_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=True,
        enable_interactions=False,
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
    bm.apply_capabilities(storage)

    try:
        bm.start()
        assert _wait_ready(ctrl_q), "Browser did not reach READY state"
        time.sleep(1.5)
        bm.trigger_dom_snapshot()
        time.sleep(1.0)
        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["shadow_dom"] == "open_and_new_closed"

    html_files = sorted(Path(storage.dom_dir).rglob("*.html"))
    assert html_files
    combined = [f.read_text(encoding="utf-8") for f in html_files]
    target_html = next((h for h in combined if "CLOSED_TREE_CONTENT" in h), None)
    assert target_html is not None, "Expected closed shadow root content in snapshot"
    assert '<template shadowrootmode="open">' in target_html
    assert '<template shadowrootmode="closed">' in target_html
    no_scripts = re.sub(r"<script\b[^>]*>.*?</script>", "", target_html, flags=re.S | re.I)
    assert "OPEN_TREE_CONTENT" in no_scripts
    assert "CLOSED_TREE_CONTENT" in no_scripts


@pytest.mark.integration
def test_spa_debounced_snapshot_and_pre_spa_mutation_flush(tmp_path):
    """DOM-06 + DOM-01 integration: rapid pushState/replaceState burst coalesces into 1 SPA snapshot and flushes sync mutations."""
    server, port = _start_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=True,
        enable_interactions=True,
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

        # Rapid burst of 4 route changes + synchronous DOM mutation right before pushState
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": """(() => {
                    const v = document.getElementById('view');
                    v.textContent = 'SPA_SYNC_BEFORE_PUSH';
                    history.pushState({ n: 1 }, '', '/r1');
                    history.replaceState({ n: 2 }, '', '/r2');
                    history.pushState({ n: 3 }, '', '/r3');
                    v.textContent = 'SPA_FINAL_VIEW';
                    history.replaceState({ n: 4 }, '', '/r4');
                })()""",
            },
            critical=True,
        )
        time.sleep(1.0)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    dom_rows = _read_jsonl(Path(storage.dom_manifest_path))
    spa_rows = [r for r in dom_rows if r.get("reason") == "spa_navigation"]
    assert len(spa_rows) == 1, f"Expected 1 debounced spa_navigation snapshot, got {len(spa_rows)}: {spa_rows}"
    assert spa_rows[0]["url"].endswith("/r4")

    snap_file = Path(storage.capture_dir) / Path(*spa_rows[0]["html_path"].split("/"))
    snap_html = snap_file.read_text(encoding="utf-8")
    assert "SPA_FINAL_VIEW" in snap_html
    assert '<template shadowrootmode="closed">' in snap_html

    # Synchronous mutation before pushState flushed into mutations.jsonl
    mut_rows = _read_jsonl(Path(storage.mutation_manifest_path))
    all_muts = [m for row in mut_rows for m in row.get("mutations", [])]
    assert any(
        m.get("type") == "childList"
        and any("SPA_SYNC_BEFORE_PUSH" in h for h in m.get("added_html", []))
        for m in all_muts
    )
