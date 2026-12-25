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


@pytest.mark.integration
def test_cssom_adopted_stylesheets_and_security_error_unit_live(tmp_path):
    """CAP-04: adoptedStyleSheets (doc/open/closed), runtime <style> CSSOM, and cross-origin SecurityError."""

    class _CrossOriginHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b".cross-origin-secret-css { color: purple; }\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/css; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            # Intentionally NO Access-Control-Allow-Origin header
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    cross_server = _ThreadingHTTPServer(("127.0.0.1", 0), _CrossOriginHandler)
    cross_port = cross_server.server_address[1]
    cross_thread = threading.Thread(target=cross_server.serve_forever, daemon=True)
    cross_thread.start()

    same_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>CSSOM Test</title>
  <link rel="stylesheet" href="/same.css">
  <link rel="stylesheet" href="http://127.0.0.1:{cross_port}/cross.css?x=a--><b>&quot;z-">
  <style id="empty-dyn"></style>
  <style id="static-plus-dyn">.static-rule {{ color: black; }}</style>
</head>
<body>
  <div id="open-host"></div>
  <div id="closed-host"></div>
  <script>
    const docSheet = new CSSStyleSheet();
    docSheet.replaceSync('.doc-adopted {{ color: rgb(1, 2, 3); }}');
    document.adoptedStyleSheets = [docSheet];

    const openHost = document.getElementById('open-host');
    const openRoot = openHost.attachShadow({{ mode: 'open' }});
    const openSheet = new CSSStyleSheet();
    openSheet.replaceSync('.open-sr-adopted {{ color: rgb(4, 5, 6); }}');
    openRoot.adoptedStyleSheets = [openSheet];
    openRoot.innerHTML = '<span>OPEN_CSSOM</span>';

    const closedHost = document.getElementById('closed-host');
    const closedRoot = closedHost.attachShadow({{ mode: 'closed' }});
    const closedSheet = new CSSStyleSheet();
    closedSheet.replaceSync('.closed-sr-adopted {{ color: rgb(7, 8, 9); }}');
    closedRoot.adoptedStyleSheets = [closedSheet];
    closedRoot.innerHTML = '<span>CLOSED_CSSOM</span>';

    const emptyStyle = document.getElementById('empty-dyn');
    emptyStyle.sheet.insertRule('.empty-style-cssom {{ color: rgb(10, 11, 12); }}', 0);

    const staticPlus = document.getElementById('static-plus-dyn');
    staticPlus.sheet.insertRule('.runtime-extra-rule {{ color: rgb(13, 14, 15); }}', 1);
  </script>
</body>
</html>
"""

    class _SameOriginHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/same.css"):
                body = b".same-origin-link-css { color: green; }\n"
                ctype = "text/css; charset=utf-8"
            else:
                body = same_html.encode("utf-8")
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    same_server = _ThreadingHTTPServer(("127.0.0.1", 0), _SameOriginHandler)
    same_port = same_server.server_address[1]
    same_thread = threading.Thread(target=same_server.serve_forever, daemon=True)
    same_thread.start()

    # 1) Verify self-contained direct frame.evaluate(DOM_SERIALIZER_JS) without add_init_script
    from playwright.sync_api import sync_playwright

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            # Intentionally NO add_init_script
            page.goto(f"http://localhost:{same_port}/", wait_until="load")
            assert page.evaluate("typeof window.__recorder_serializeDOM") == "undefined"
            direct_html = page.main_frame.evaluate(bm_mod.DOM_SERIALIZER_JS)
            browser.close()

        direct_no_scripts = re.sub(r"<script\b[^>]*>.*?</script>", "", direct_html, flags=re.S | re.I)
        assert "data-recorder-adopted=\"true\"" in direct_no_scripts
        assert ".doc-adopted" in direct_no_scripts
        assert ".open-sr-adopted" in direct_no_scripts
        assert "data-recorder-cssom=\"true\"" in direct_no_scripts
        assert ".empty-style-cssom" in direct_no_scripts
        assert ".runtime-extra-rule" in direct_no_scripts
        # Same-origin <link> CSS must NOT be duplicated inline
        assert ".same-origin-link-css" not in direct_no_scripts
        # Cross-origin <link> must emit comment-safe marker without breaking comment
        assert "<!-- recorder:cssom-inaccessible href=" in direct_no_scripts
        assert "a--><b>" not in direct_no_scripts
        assert "- -&gt;&lt;b&gt;" in direct_no_scripts
        # Closed shadow root unavailable without SHADOW_TRACKER_JS
        assert '<template shadowrootmode="closed">' not in direct_no_scripts
        assert ".closed-sr-adopted" not in direct_no_scripts

        # 2) Full BrowserManager flow with SHADOW_TRACKER_JS captures closed shadow root adoptedStyleSheets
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
            start_url=f"http://localhost:{same_port}/",
            browser_mode="isolated",
            cfg=cfg,
        )
        bm.apply_capabilities(storage)
        bm.start()
        assert _wait_ready(ctrl_q), "Browser did not reach READY state"
        time.sleep(1.2)
        bm.trigger_dom_snapshot()
        time.sleep(0.8)
        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        same_server.shutdown()
        same_server.server_close()
        cross_server.shutdown()
        cross_server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
    html_files = sorted(Path(storage.dom_dir).rglob("*.html"))
    assert html_files
    snap = next((f.read_text(encoding="utf-8") for f in html_files if "CLOSED_CSSOM" in f.read_text(encoding="utf-8")), None)
    assert snap is not None
    snap_no_scripts = re.sub(r"<script\b[^>]*>.*?</script>", "", snap, flags=re.S | re.I)
    assert '<template shadowrootmode="open">' in snap_no_scripts
    assert '<template shadowrootmode="closed">' in snap_no_scripts
    assert ".doc-adopted" in snap_no_scripts
    assert ".open-sr-adopted" in snap_no_scripts
    assert ".closed-sr-adopted" in snap_no_scripts
    assert ".empty-style-cssom" in snap_no_scripts
    assert ".runtime-extra-rule" in snap_no_scripts
    assert ".same-origin-link-css" not in snap_no_scripts
    assert "<!-- recorder:cssom-inaccessible href=" in snap_no_scripts


@pytest.mark.integration
def test_cssom_style_breakout_escape_cap_and_no_dom_mutation(tmp_path):
    """CAP-04: </style breakout escaping, >512 KiB and >2 MiB caps, and zero live DOM mutation."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        page.set_content("<!DOCTYPE html><html><head><title>Cap</title><style id='dyn-cap'></style></head><body><div id='x'></div></body></html>")

        before = page.evaluate(
            """() => {
                const breakout = new CSSStyleSheet();
                breakout.insertRule('.b::before { content: "</style><script>alert(1)</script>"; }', 0);
                breakout.insertRule('.u::before { content: "</STYLE><script>alert(2)</script>"; }', 1);

                const bigSheet = new CSSStyleSheet();
                const pad = 'a'.repeat(1000);
                for (let i = 0; i < 600; i++) {
                    bigSheet.insertRule(`.r${i} { --p: "${pad}"; }`, i);
                }

                // Also add multiple ~450 KiB sheets to exceed the 2 MiB total cap
                const totalSheets = [breakout, bigSheet];
                for (let s = 0; s < 5; s++) {
                    const sh = new CSSStyleSheet();
                    for (let i = 0; i < 460; i++) {
                        sh.insertRule(`.t${s}_${i} { --p: "${pad}"; }`, i);
                    }
                    totalSheets.push(sh);
                }
                document.adoptedStyleSheets = totalSheets;

                const dyn = document.getElementById('dyn-cap');
                dyn.sheet.insertRule('.dyn-big { --p: "x"; }', 0);

                return {
                    styleCount: document.querySelectorAll('style').length,
                    adoptedCount: document.adoptedStyleSheets.length,
                    bigRuleCount: bigSheet.cssRules.length,
                    breakoutRuleCount: breakout.cssRules.length,
                    dynRuleCount: dyn.sheet.cssRules.length,
                };
            }"""
        )

        serialized = page.evaluate(bm_mod.DOM_SERIALIZER_JS)

        after = page.evaluate(
            """() => {
                const dyn = document.getElementById('dyn-cap');
                return {
                    styleCount: document.querySelectorAll('style').length,
                    adoptedCount: document.adoptedStyleSheets.length,
                    bigRuleCount: document.adoptedStyleSheets[1].cssRules.length,
                    breakoutRuleCount: document.adoptedStyleSheets[0].cssRules.length,
                    dynRuleCount: dyn.sheet.cssRules.length,
                };
            }"""
        )
        browser.close()

    assert after == before, f"Live DOM/CSSOM mutated: before={before} after={after}"
    assert "<\\/style" in serialized
    assert "</style><script>alert(1)</script>" not in serialized.lower()
    assert "</style><script>alert(2)</script>" not in serialized.lower()
    assert "<!-- recorder:cssom-truncated -->" in serialized
    # Single oversized sheet must emit partial non-empty CSS followed immediately by truncation marker
    assert "</style><!-- recorder:cssom-truncated -->" in serialized
    # Trailing sheets beyond 2 MiB total cap must be skipped (t4_0 must not appear)
    assert ".t4_0" not in serialized


@pytest.mark.integration
def test_static_style_not_duplicated_and_adopted_budget_reserved():
    """WR-02: unchanged static <style> does not duplicate as data-recorder-cssom or starve adoptedStyleSheets."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        page.set_content(
            """<!DOCTYPE html>
            <html>
            <head>
              <title>WR02</title>
              <style id="unchanged">
                /* comment stripped by CSSOM */
                .card { color: #fff; margin: 0 0 0 0 }
              </style>
              <style id="mutated">.base { color: #000; }</style>
            </head>
            <body><div class="card">hi</div></body>
            </html>"""
        )
        page.evaluate(
            """() => {
                // Mutate only the second inline style
                document.getElementById('mutated').sheet.insertRule('.added-at-runtime { color: #f00; }', 1);

                // Create 3 genuinely mutated inline styles exceeding 1 MiB combined
                const pad = 'x'.repeat(1000);
                for (let s = 0; s < 3; s++) {
                    const st = document.createElement('style');
                    st.textContent = `.orig_${s} { color: #111; }`;
                    document.head.appendChild(st);
                    for (let i = 0; i < 420; i++) {
                        st.sheet.insertRule(`.inl_${s}_${i} { --p: "${pad}"; }`, i + 1);
                    }
                }

                // Adopted sheet must still be serialized using the reserved budget
                const adopted = new CSSStyleSheet();
                adopted.replaceSync('.must-survive-adopted { color: rgb(9, 8, 7); }');
                document.adoptedStyleSheets = [adopted];
            }"""
        )
        serialized = page.evaluate(bm_mod.DOM_SERIALIZER_JS)
        browser.close()

    # Unchanged #unchanged style must NOT emit a duplicate CSSOM style block
    assert serialized.count('rgb(255, 255, 255)') == 0, f"Unchanged static style was duplicated via CSSOM"
    # Mutated #mutated style MUST emit its runtime rule
    assert ".added-at-runtime" in serialized
    # Adopted stylesheet MUST survive even though inline styles exhausted the inline budget
    assert ".must-survive-adopted" in serialized
    assert 'data-recorder-adopted="true"' in serialized
