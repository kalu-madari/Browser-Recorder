"""Tests for Phase 04-01: DOM Shadow DOM serialization (REC-07),
FrameRegistry leak cleanup (REC-09), nav/DOM frame map cleanup (REC-10),
and DevToolsActivePort validation (Roadmap SC 3).
"""

import http.server
import os
import queue
import re
import socketserver
import threading
import time
from pathlib import Path

import pytest

import browser_manager as bm_mod
import config as config_mod
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


_SHADOW_TEST_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Shadow DOM Test</title>
  <style>div > span { color: red; }</style>
</head>
<body>
  <div id="escaped" data-attr='a"b&c<d>e'>text &amp; &lt;tag&gt; &gt;</div>
  <br>
  <img src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7" alt="px">
  <form>
    <input id="pw" type="password" value="initial">
    <input id="cb" type="checkbox">
    <textarea id="ta">stale</textarea>
    <select id="sel">
      <option value="a" selected>Alpha</option>
      <option value="b">Beta</option>
    </select>
  </form>
  <template id="tpl"><p class="in-template">template-body &lt;ok&gt;</p></template>
  <div id="open-host"><span slot="s">light-slot</span></div>
  <div id="closed-host"></div>
  <script>
    const a = 1, b = 2, c = 3, d = 1;
    if (a < b && c > d) {
      window.__rawTextOk = true;
    }
    const openHost = document.getElementById('open-host');
    const openRoot = openHost.attachShadow({ mode: 'open' });
    openRoot.innerHTML = '<div class="shadow-open">OPEN_SHADOW_CONTENT &amp; &lt;safe&gt;</div><slot name="s"></slot>';

    const closedHost = document.getElementById('closed-host');
    const closedRoot = closedHost.attachShadow({ mode: 'closed' });
    closedRoot.innerHTML = '<div class="shadow-closed">CLOSED_SHADOW_SECRET</div>';

    // Mutate live form state after parse (must be captured unredacted)
    document.getElementById('pw').value = 's3cr3t!"<pass>';
    document.getElementById('cb').checked = true;
    document.getElementById('ta').value = 'live <textarea> & value';
    document.getElementById('sel').selectedIndex = 1;
  </script>
</body>
</html>
"""


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/shadow":
            body = _SHADOW_TEST_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = b"<!DOCTYPE html><html><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format, *args):
        return


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _start_test_server():
    server = _ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


@pytest.mark.integration
def test_shadow_dom_serialization_no_interactions(tmp_path):
    """End-to-end REC-07 verification via BrowserManager with enable_interactions=False."""
    server, port = _start_test_server()
    capture_root = str(tmp_path / "captures")
    ud_dir = str(tmp_path / "_ud")

    cfg = AppConfig(
        output_dir=capture_root,
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=ud_dir,
        enable_dom_snapshots=True,
        enable_interactions=False,
    )

    # Pre-04-03 global config.config safety guard (never touch repo user_data/)
    orig_headless = config_mod.config.headless
    orig_ext = config_mod.config.extension_path
    orig_ud = config_mod.config.user_data_dir
    orig_cdp = config_mod.config.enable_cdp
    orig_int = config_mod.config.enable_interactions
    config_mod.config.headless = True
    config_mod.config.extension_path = ""
    config_mod.config.user_data_dir = ud_dir
    config_mod.config.enable_cdp = True
    config_mod.config.enable_interactions = False

    try:
        storage = StorageManager(capture_root, cfg=cfg)
        ctrl_q: queue.Queue = queue.Queue(maxsize=256)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        bm = bm_mod.BrowserManager(
            recorder,
            ctrl_q,
            start_url=f"http://127.0.0.1:{port}/shadow",
            browser_mode="isolated",
            cfg=cfg,
        )
        recorder.start_recording()
        bm.start()

        ready = False
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                msg = ctrl_q.get(timeout=0.5)
                if msg.get("state") == "READY":
                    ready = True
                    break
                if msg.get("state") in ("ERROR", "CLOSED"):
                    pytest.fail(f"Browser failed to start: {msg}")
            except queue.Empty:
                if not bm.is_alive():
                    break
        assert ready, "Browser did not reach READY state"

        # Wait for load + initial DOM snapshot, then force an explicit snapshot
        time.sleep(1.5)
        bm.trigger_dom_snapshot()
        time.sleep(1.5)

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

    dom_dir = Path(storage.dom_dir)
    html_files = sorted(dom_dir.rglob("*.html"))
    assert html_files, "Expected at least one captured DOM snapshot HTML file"

    shadow_html = None
    for f in html_files:
        content = f.read_text(encoding="utf-8")
        if "OPEN_SHADOW_CONTENT" in content:
            shadow_html = content
            break
    assert shadow_html is not None, (
        f"Open shadow root content missing from snapshots: {[p.name for p in html_files]}"
    )

    # 1. DOCTYPE prefix
    assert shadow_html.startswith("<!DOCTYPE html>")

    # 2. Open shadow root serialized declaratively; closed shadow root unavailable
    assert '<template shadowrootmode="open">' in shadow_html
    assert "OPEN_SHADOW_CONTENT &amp; &lt;safe&gt;" in shadow_html
    assert "light-slot" in shadow_html
    assert '<template shadowrootmode="closed">' not in shadow_html
    assert '<div id="closed-host"></div>' in shadow_html
    no_scripts = re.sub(r"<script\b[^>]*>.*?</script>", "", shadow_html, flags=re.S | re.I)
    assert "CLOSED_SHADOW_SECRET" not in no_scripts

    # 3. HTML text & attribute escaping (& escaped first)
    assert "text &amp; &lt;tag&gt; &gt;" in shadow_html
    assert 'data-attr="a&quot;b&amp;c&lt;d&gt;e"' in shadow_html

    # 4. Raw-text elements (<script>, <style>) NOT HTML-escaped
    assert "if (a < b && c > d)" in shadow_html
    assert "div > span { color: red; }" in shadow_html

    # 5. Void elements have NO closing tags
    for void_tag in ("br", "input", "img", "meta"):
        assert f"</{void_tag}>" not in shadow_html

    # 6. <template>.content serialized
    assert '<p class="in-template">template-body &lt;ok&gt;</p>' in shadow_html

    # 7. Live unredacted form state preserved
    assert 'value="s3cr3t!&quot;&lt;pass&gt;"' in shadow_html
    assert 'id="cb" type="checkbox" checked' in shadow_html or (
        'id="cb"' in shadow_html and " checked>" in shadow_html
    )
    assert '<textarea id="ta">live &lt;textarea&gt; &amp; value</textarea>' in shadow_html
    assert '<option value="b" selected>Beta</option>' in shadow_html
    assert '<option value="a" selected>' not in shadow_html


@pytest.mark.integration
def test_shadow_dom_fallback_when_init_script_absent(tmp_path):
    """capture_frame_dom() falls back inline when window.__recorder_serializeDOM is missing."""
    from playwright.sync_api import sync_playwright

    server, port = _start_test_server()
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
    ctrl_q: queue.Queue = queue.Queue(maxsize=32)
    bm = bm_mod.BrowserManager(recorder, ctrl_q, browser_mode="isolated", cfg=cfg)

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            # Intentionally do NOT call context.add_init_script(DOM_SERIALIZER_JS)
            page.goto(f"http://127.0.0.1:{port}/shadow", wait_until="load")
            assert page.evaluate("typeof window.__recorder_serializeDOM") == "undefined"

            bm.capture_frame_dom(page.main_frame, "page-001", "fallback_test")
            browser.close()
    finally:
        recorder.seal_and_flush()
        storage.finalize()
        server.shutdown()
        server.server_close()

    html_files = sorted(Path(storage.dom_dir).rglob("*.html"))
    assert len(html_files) == 1
    content = html_files[0].read_text(encoding="utf-8")
    assert content.startswith("<!DOCTYPE html>")
    assert '<template shadowrootmode="open">' in content
    assert "OPEN_SHADOW_CONTENT &amp; &lt;safe&gt;" in content
    assert '<template shadowrootmode="closed">' not in content
    assert '<div id="closed-host"></div>' in content
    no_scripts = re.sub(r"<script\b[^>]*>.*?</script>", "", content, flags=re.S | re.I)
    assert "CLOSED_SHADOW_SECRET" not in no_scripts
