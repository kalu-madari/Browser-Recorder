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
            bm.pages_by_id["page-001"] = page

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


# ---------------------------------------------------------------------------
# REC-09: FrameRegistry.remove_frame / handle_page_close leak cleanup
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_frame_registry_remove_frame_clears_page_frames_when_page_none():
    from conftest import FakeFrame, FakePage
    from network_recorder import FrameRegistry

    registry = FrameRegistry()
    page = FakePage("page-001")
    frame = FakeFrame("f-1", page)
    registry.map_frame(frame, "CDP-F1")

    assert frame in registry._page_frames["page-001"]
    assert registry._frame_to_page.get(frame) == "page-001"

    # Simulate detached frame whose .page reference has already been cleared
    frame.page = None
    registry.remove_frame(frame)

    assert "page-001" not in registry._page_frames
    assert frame not in registry._mapping
    assert frame not in registry._frame_to_page
    # Existing FrameRegistry contract returns "unknown" for unmapped truthy frames
    assert registry.get_cdp_frame_id(frame) == "unknown"


@pytest.mark.unit
def test_frame_registry_keeps_weakset_and_other_frames():
    import weakref
    from conftest import FakeFrame, FakePage
    from network_recorder import FrameRegistry

    registry = FrameRegistry()
    page = FakePage("page-001")
    f1 = FakeFrame("f-1", page)
    f2 = FakeFrame("f-2", page)
    registry.map_frame(f1, "CDP-F1")
    registry.map_frame(f2, "CDP-F2")

    f1.page = None
    registry.remove_frame(f1)

    assert "page-001" in registry._page_frames
    assert isinstance(registry._page_frames["page-001"], weakref.WeakSet)
    assert list(registry._page_frames["page-001"]) == [f2]
    assert f1 not in registry._frame_to_page
    assert registry._frame_to_page.get(f2) == "page-001"

    f2.page = None
    registry.remove_frame(f2)
    assert "page-001" not in registry._page_frames
    assert f2 not in registry._frame_to_page


@pytest.mark.unit
def test_frame_registry_handle_page_close_clears_frame_to_page():
    from conftest import FakeFrame, FakePage
    from network_recorder import FrameRegistry

    registry = FrameRegistry()
    p1 = FakePage("page-001")
    p2 = FakePage("page-002")
    f1 = FakeFrame("f-1", p1)
    f2 = FakeFrame("f-2", p1)
    f3 = FakeFrame("f-3", p2)
    registry.map_frame(f1, "CDP-F1")
    registry.map_frame(f2, "CDP-F2")
    registry.map_frame(f3, "CDP-F3")

    registry.handle_page_close("page-001")

    assert "page-001" not in registry._page_frames
    assert f1 not in registry._mapping
    assert f2 not in registry._mapping
    assert f1 not in registry._frame_to_page
    assert f2 not in registry._frame_to_page
    # Unrelated page intact
    assert registry._mapping.get(f3) == "CDP-F3"
    assert registry._frame_to_page.get(f3) == "page-002"
    assert f3 in registry._page_frames["page-002"]


# ---------------------------------------------------------------------------
# REC-10: Dead recent_navs removal & frame/nav/DOM map purging
# ---------------------------------------------------------------------------


def _make_bm_unit(tmp_path):
    from conftest import FakePage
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
    return bm, recorder, storage, FakePage


class _EvalFakeFrame:
    """Weakref-capable frame double supporting evaluate() for capture_frame_dom()."""

    def __init__(self, guid, page, url="http://example.test/", html="<!DOCTYPE html><html><body>hi</body></html>"):
        from conftest import FakeImpl
        self._impl_obj = FakeImpl(guid)
        self.page = page
        self.url = url
        self._html = html

    def is_detached(self):
        return False

    def evaluate(self, js):
        return self._html


@pytest.mark.unit
def test_nav_cleanup_no_recent_navs_and_purge_on_detach(tmp_path):
    bm, recorder, storage, FakePage = _make_bm_unit(tmp_path)
    try:
        assert not hasattr(bm, "recent_navs")

        page = FakePage("page-001")
        page.title = lambda: "Title"
        main_frame = _EvalFakeFrame("mf-1", page, "http://example.test/")
        iframe = _EvalFakeFrame("if-1", page, "http://example.test/sub")
        page.main_frame = main_frame
        bm.pages_by_id["page-001"] = page

        recorder.frame_registry.map_frame(main_frame, "CDP-MAIN")
        recorder.frame_registry.map_frame(iframe, "CDP-SUB")

        bm._handle_navigation_event(
            "page-001",
            {"frame": {"id": "CDP-MAIN", "url": "http://example.test/"}, "type": "nav"},
            is_within_document=False,
        )
        bm._handle_navigation_event(
            "page-001",
            {"frame": {"id": "CDP-SUB", "parentId": "CDP-MAIN", "url": "http://example.test/sub"}, "type": "nav"},
            is_within_document=False,
        )
        bm.capture_frame_dom(main_frame, "page-001", "test")
        bm.capture_frame_dom(iframe, "page-001", "test")

        assert "CDP-MAIN" in bm.frame_urls and "CDP-SUB" in bm.frame_urls
        assert "CDP-MAIN" in bm.latest_nav_id and "CDP-SUB" in bm.latest_nav_id
        assert "CDP-MAIN" in bm.latest_dom_id and "CDP-SUB" in bm.latest_dom_id

        # Detach iframe (simulate page cleared before callback too)
        iframe.page = None
        bm._on_frame_detached("page-001", iframe)

        assert "CDP-SUB" not in bm.frame_urls
        assert "CDP-SUB" not in bm.latest_nav_id
        assert "CDP-SUB" not in bm.latest_dom_id
        assert iframe not in recorder.frame_registry._mapping

        # Main frame completely untouched
        assert "CDP-MAIN" in bm.frame_urls
        assert "CDP-MAIN" in bm.latest_nav_id
        assert "CDP-MAIN" in bm.latest_dom_id
        assert main_frame in recorder.frame_registry._mapping
    finally:
        recorder.seal_and_flush()
        storage.finalize()


@pytest.mark.unit
def test_nav_cleanup_purge_on_page_close(tmp_path):
    bm, recorder, storage, FakePage = _make_bm_unit(tmp_path)
    try:
        p1 = FakePage("page-001")
        p1.title = lambda: "P1"
        p1_main = _EvalFakeFrame("p1m", p1, "http://one.test/")
        p1_sub = _EvalFakeFrame("p1s", p1, "http://one.test/sub")
        p1.main_frame = p1_main
        bm.pages_by_id["page-001"] = p1
        recorder.frame_registry.map_frame(p1_main, "CDP-P1-M")
        recorder.frame_registry.map_frame(p1_sub, "CDP-P1-S")

        p2 = FakePage("page-002")
        p2.title = lambda: "P2"
        p2_main = _EvalFakeFrame("p2m", p2, "http://two.test/")
        p2.main_frame = p2_main
        bm.pages_by_id["page-002"] = p2
        recorder.frame_registry.map_frame(p2_main, "CDP-P2-M")

        bm._handle_navigation_event(
            "page-001",
            {"frame": {"id": "CDP-P1-M", "url": "http://one.test/"}, "type": "nav"},
            is_within_document=False,
        )
        bm._handle_navigation_event(
            "page-001",
            {"frame": {"id": "CDP-P1-S", "parentId": "CDP-P1-M", "url": "http://one.test/sub"}, "type": "nav"},
            is_within_document=False,
        )
        bm._handle_navigation_event(
            "page-002",
            {"frame": {"id": "CDP-P2-M", "url": "http://two.test/"}, "type": "nav"},
            is_within_document=False,
        )
        bm.capture_frame_dom(p1_main, "page-001", "test")
        bm.capture_frame_dom(p1_sub, "page-001", "test")
        bm.capture_frame_dom(p2_main, "page-002", "test")

        bm._on_page_close("page-001")

        for fid in ("CDP-P1-M", "CDP-P1-S"):
            assert fid not in bm.frame_urls
            assert fid not in bm.latest_nav_id
            assert fid not in bm.latest_dom_id
        assert "page-001" not in bm._page_frame_ids

        # Unrelated open page intact
        assert "CDP-P2-M" in bm.frame_urls
        assert "CDP-P2-M" in bm.latest_nav_id
        assert "CDP-P2-M" in bm.latest_dom_id
        assert "CDP-P2-M" in bm._page_frame_ids["page-002"]
    finally:
        recorder.seal_and_flush()
        storage.finalize()


@pytest.mark.unit
def test_nav_cleanup_unknown_frame_id_ignored(tmp_path):
    bm, recorder, storage, FakePage = _make_bm_unit(tmp_path)
    try:
        bm.frame_urls["unknown"] = "http://keep-unrelated/"
        bm.latest_nav_id["unknown"] = "nav-keep"
        bm.latest_dom_id["unknown"] = "dom-keep"

        bm._track_frame_id("page-001", None)
        bm._track_frame_id("page-001", "")
        bm._track_frame_id("page-001", "unknown")
        assert "page-001" not in bm._page_frame_ids

        bm._purge_frame_state(None, page_id="page-001")
        bm._purge_frame_state("", page_id="page-001")
        bm._purge_frame_state("unknown", page_id="page-001")
        assert bm.frame_urls["unknown"] == "http://keep-unrelated/"
        assert bm.latest_nav_id["unknown"] == "nav-keep"
        assert bm.latest_dom_id["unknown"] == "dom-keep"
    finally:
        recorder.seal_and_flush()
        storage.finalize()


# ---------------------------------------------------------------------------
# Roadmap SC 3: Strict DevToolsActivePort validation
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "content,expected",
    [
        ("9222\n/devtools/browser/abc-123\n", (9222, "/devtools/browser/abc-123")),
        ("1\n", (1, "/devtools/browser")),
        ("65535\n", (65535, "/devtools/browser")),
        ("9222\n/devtools/browser\n", (9222, "/devtools/browser")),
    ],
)
def test_devtools_active_port_valid(tmp_path, content, expected):
    (tmp_path / "DevToolsActivePort").write_text(content, encoding="utf-8")
    assert bm_mod._read_devtools_active_port(str(tmp_path)) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "content",
    [
        "0\n",
        "-1\n",
        "65536\n",
        "99999\n",
        "+9222\n",
        "9222abc\n",
        "",
        "   \n\t\n",
        "9222\n/evil\n",
        "9222\ndevtools/browser\n",
        "9222\n/devtools/../json\n",
        "9222\n/devtools/browser/../../secret\n",
        "9222\n/devtools/browser?token=1\n",
        "9222\n/devtools/browser#frag\n",
        "9222\n/devtools/bad path\n",
        "9222\n/devtools/bad\\path\n",
        "9222\n/devtools/bad\x00path\n",
        "9222\n/devtools/bad\x07path\n",
        "9222\n/devtools/bad\x7fpath\n",
        "9222\x00\n/devtools/browser\n",
    ],
)
def test_devtools_active_port_invalid_rejected(tmp_path, content):
    (tmp_path / "DevToolsActivePort").write_bytes(content.encode("utf-8"))
    assert bm_mod._read_devtools_active_port(str(tmp_path)) is None


@pytest.mark.unit
def test_devtools_active_port_missing_and_empty_dir(tmp_path):
    assert bm_mod._read_devtools_active_port("") is None
    assert bm_mod._read_devtools_active_port(None) is None
    assert bm_mod._read_devtools_active_port(str(tmp_path / "nonexistent")) is None
    assert bm_mod._read_devtools_active_port(str(tmp_path)) is None


@pytest.mark.unit
def test_m03_nav_and_capture_frame_dom_do_not_repopulate_closed_page(tmp_path):
    """M-03: queued nav and post-evaluate DOM capture skip closed/removed pages."""
    cfg = AppConfig(output_dir=str(tmp_path), enable_dom_snapshots=True)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), cfg=cfg)
    bm.running = True

    # Closed / removed page navigation event must not populate frame maps.
    bm._handle_navigation_event(
        "page-closed",
        {"frame": {"id": "f-dead", "url": "http://127.0.0.1/dead"}, "type": "nav"},
        is_within_document=False,
    )
    assert "f-dead" not in bm.frame_urls
    assert "f-dead" not in bm.latest_nav_id
    assert "page-closed" not in bm._page_frame_ids

    # Simulate page closing while frame.evaluate() runs.
    class _ClosingFrame:
        url = "http://127.0.0.1/live"
        page = None

        def is_detached(self):
            return False

        def evaluate(self, _js):
            bm.pages_by_id.pop("page-live", None)
            return "<!DOCTYPE html><html><body>x</body></html>"

    bm.pages_by_id["page-live"] = object()
    bm.capture_frame_dom(_ClosingFrame(), "page-live", "test")
    assert not bm.latest_dom_id
    assert "page-live" not in bm._page_frame_ids
    recorder.seal_and_flush()
    storage.finalize()


@pytest.mark.integration
def test_m06_shadow_dom_ignores_tampered_global_serializer(tmp_path):
    """M-06: page tampering with window.__recorder_serializeDOM cannot spoof DOM output."""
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
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), cfg=cfg)
    bm.running = True

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            page.goto(f"http://127.0.0.1:{port}/shadow", wait_until="load")
            page.evaluate("window.__recorder_serializeDOM = () => 'SPOOFED_HTML';")
            bm.pages_by_id["page-001"] = page
            bm.capture_frame_dom(page.main_frame, "page-001", "tamper_test")
            browser.close()
    finally:
        recorder.seal_and_flush()
        storage.finalize()
        server.shutdown()
        server.server_close()

    html_files = sorted(Path(storage.dom_dir).rglob("*.html"))
    assert len(html_files) == 1
    content = html_files[0].read_text(encoding="utf-8")
    assert "SPOOFED_HTML" not in content
    assert '<template shadowrootmode="open">' in content
