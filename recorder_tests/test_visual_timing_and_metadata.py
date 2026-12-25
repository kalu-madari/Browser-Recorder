"""Unit and live Playwright tests for Phase 11-01 (VIS-01, VIS-03, VIS-04)."""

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
import network_recorder as nr_mod
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Visual & Timing Test</title></head>
<body><h1>Hello v2.0</h1><img src="/px.png" alt="px"></body>
</html>
"""

_PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00"
    b"\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/px.png"):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(_PNG_1X1)))
            self.end_headers()
            self.wfile.write(_PNG_1X1)
            return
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
def test_phase11_capabilities_and_tls_extraction(tmp_path):
    c1 = AppConfig(output_dir=str(tmp_path / "c1"), screenshot_mode="navigation")
    s1 = StorageManager(c1.output_dir, cfg=c1)
    r1 = NetworkRecorder(s1, None, cfg=c1)
    bm1 = bm_mod.BrowserManager(r1, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c1)
    bm1.apply_capabilities(s1)
    for k in ("screenshots", "timing", "env_metadata", "tls_security"):
        assert s1.capabilities[k] == "supported"

    c2 = AppConfig(
        output_dir=str(tmp_path / "c2"),
        screenshot_mode="off",
        enable_timing_capture=False,
        enable_env_metadata=False,
        enable_cdp=False,
    )
    s2 = StorageManager(c2.output_dir, cfg=c2)
    r2 = NetworkRecorder(s2, None, cfg=c2)
    bm2 = bm_mod.BrowserManager(r2, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c2)
    bm2.apply_capabilities(s2)
    for k in ("screenshots", "timing", "env_metadata", "tls_security"):
        assert s2.capabilities[k] == "disabled"

    c3 = AppConfig(output_dir=str(tmp_path / "c3"))
    s3 = StorageManager(c3.output_dir, cfg=c3)
    r3 = NetworkRecorder(s3, None, cfg=c3)
    bm3 = bm_mod.BrowserManager(r3, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=c3)
    bm3.apply_capabilities(s3)
    for k in ("screenshots", "timing", "env_metadata", "tls_security"):
        assert s3.capabilities[k] == "not_implemented"

    # TLS extraction
    assert nr_mod._extract_tls_details({"status": 200}) is None
    tls = nr_mod._extract_tls_details({
        "securityDetails": {
            "protocol": "TLS 1.3",
            "cipher": "AES_256_GCM",
            "keyExchange": "",
            "issuer": "Let's Encrypt",
            "subjectName": "example.test",
            "validFrom": 1700000000,
            "validTo": 1800000000,
            "signedCertificateTimestampList": ["omit-me"],
        }
    })
    assert tls == {
        "protocol": "TLS 1.3",
        "cipher": "AES_256_GCM",
        "keyExchange": "",
        "issuer": "Let's Encrypt",
        "subjectName": "example.test",
        "validFrom": 1700000000,
        "validTo": 1800000000,
    }
    for s in (s1, s2, s3):
        s.finalize()


@pytest.mark.unit
def test_screenshot_count_and_byte_caps_emit_single_marker(tmp_path):
    cfg = AppConfig(
        output_dir=str(tmp_path / "c"),
        screenshot_mode="navigation",
        max_screenshots=1,
        max_screenshot_bytes=1024 * 1024,
    )
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    class _FakePage:
        url = "http://127.0.0.1/"

        def is_closed(self):
            return False

        def screenshot(self, **kwargs):
            return b"\xff\xd8\xff" + b"J" * 100

    pg = _FakePage()
    bm._capture_screenshot(pg, "page-001", "nav1")
    bm._capture_screenshot(pg, "page-001", "nav2")
    bm._capture_screenshot(pg, "page-001", "nav3")
    recorder.seal_and_flush()
    storage.finalize()

    rows = _read_jsonl(Path(storage.capture_dir) / "screenshots.jsonl")
    assert len(rows) == 2
    assert rows[0]["truncated"] is False
    assert rows[0]["file_path"] is not None
    assert rows[1]["truncated"] is True
    assert rows[1]["truncation_reason"] == "max_screenshots"
    assert rows[1]["file_path"] is None


@pytest.mark.integration
def test_live_screenshots_timing_and_environment(tmp_path):
    """VIS-01, VIS-03, VIS-04 live Playwright capture."""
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
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_sse_capture=False,
        enable_worker_capture=False,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
        screenshot_mode="navigation",
        screenshot_format="jpeg",
        enable_timing_capture=True,
        enable_env_metadata=True,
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
        time.sleep(1.8)
        # Re-trigger capture_meta to confirm timing deduplication
        bm._enqueue_command(
            {"action": "capture_meta", "page_id": "page-001", "reason": "repeat"},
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
    assert session["capabilities"]["screenshots"] == "supported"
    assert session["capabilities"]["timing"] == "supported"
    assert session["capabilities"]["env_metadata"] == "supported"
    assert session["capabilities"]["tls_security"] == "supported"

    env = session.get("environment")
    assert env is not None
    assert env["viewport"]["width"] > 0
    assert env["viewport"]["height"] > 0
    assert env["userAgent"]
    assert env["locale"]
    assert env["timezone"]

    ss_rows = _read_jsonl(Path(storage.capture_dir) / "screenshots.jsonl")
    assert ss_rows, "Expected screenshot metadata in screenshots.jsonl"
    assert ss_rows[0]["file_path"] is not None
    ss_file = Path(storage.capture_dir) / Path(*ss_rows[0]["file_path"].split("/"))
    assert ss_file.is_file()
    assert ss_file.read_bytes().startswith(b"\xff\xd8\xff")

    tm_rows = _read_jsonl(Path(storage.capture_dir) / "timing.jsonl")
    assert tm_rows, "Expected at least one timing snapshot row in timing.jsonl"
    all_entries = [e for row in tm_rows for e in row.get("entries", [])]
    entry_keys = [
        (
            e.get("entryType"),
            e.get("name"),
            e.get("startTime"),
            e.get("duration"),
            e.get("value"),
            e.get("hadRecentInput"),
        )
        for e in all_entries
    ]
    assert len(entry_keys) == len(set(entry_keys)), f"Duplicate timing entry keys detected across {len(tm_rows)} rows"
    assert any(e["entryType"] == "navigation" and e.get("dom_content_loaded_ms") is not None for e in all_entries)
    assert any(e["entryType"] == "resource" and "/px.png" in e["name"] for e in all_entries)
    # Repeat capture_meta must not introduce duplicate keys (and adds 0 rows if no new vitals fired)
    repeat_rows = [r for r in tm_rows if r.get("reason") == "repeat"]
    if repeat_rows:
        earlier_keys = {
            (
                e.get("entryType"),
                e.get("name"),
                e.get("startTime"),
                e.get("duration"),
                e.get("value"),
                e.get("hadRecentInput"),
            )
            for r in tm_rows
            if r.get("reason") != "repeat"
            for e in r.get("entries", [])
        }
        for r in repeat_rows:
            for e in r.get("entries", []):
                k = (
                    e.get("entryType"),
                    e.get("name"),
                    e.get("startTime"),
                    e.get("duration"),
                    e.get("value"),
                    e.get("hadRecentInput"),
                )
                assert k not in earlier_keys, f"Repeat capture_meta emitted duplicate key: {k}"


@pytest.mark.unit
def test_timing_vitals_binding_guards_and_dedup_unit(tmp_path):
    """CAP-05: binding payload guards, pure-CDP/flag exclusion, type-aware dedup, and schema invariants."""
    import models
    import timing_probes

    assert models.SCHEMA_VERSION == 3
    assert hasattr(timing_probes, "WEB_VITALS_OBSERVER_JS")
    assert "largest-contentful-paint" in timing_probes.WEB_VITALS_OBSERVER_JS
    assert "layout-shift" in timing_probes.WEB_VITALS_OBSERVER_JS
    assert "longtask" in timing_probes.WEB_VITALS_OBSERVER_JS
    assert "visibilitychange" in timing_probes.WEB_VITALS_OBSERVER_JS
    assert "pagehide" in timing_probes.WEB_VITALS_OBSERVER_JS
    assert "beforeunload" in timing_probes.WEB_VITALS_OBSERVER_JS

    class _DummyPage:
        _page_id = "page-001"

    # 1) Enabled isolated mode: guards + type-aware dedup
    cfg_on = AppConfig(output_dir=str(tmp_path / "on"), enable_timing_capture=True)
    s_on = StorageManager(cfg_on.output_dir, cfg=cfg_on)
    r_on = NetworkRecorder(s_on, None, cfg=cfg_on)
    r_on.start_recording()
    bm_on = bm_mod.BrowserManager(r_on, queue.Queue(maxsize=8), browser_mode="isolated", cfg=cfg_on)
    bm_on.apply_capabilities(s_on)
    bm_on.running = True
    assert s_on.capabilities["timing"] == "supported"

    src = {"page": _DummyPage()}
    # Reject invalid payloads cleanly
    bm_on._on_timing_vitals(src, None)
    bm_on._on_timing_vitals(src, "invalid")
    bm_on._on_timing_vitals(src, [])
    bm_on._on_timing_vitals(src, {"origin": "http://x", "entries": "not-a-list"})
    bm_on._on_timing_vitals(src, {"origin": "http://x", "entries": []})

    # Two distinct layout-shift entries at the exact same startTime must NOT collapse
    ls1 = {"entryType": "layout-shift", "name": "", "startTime": 100.0, "duration": 0.0, "value": 0.12, "hadRecentInput": False}
    ls2 = {"entryType": "layout-shift", "name": "", "startTime": 100.0, "duration": 0.0, "value": 0.25, "hadRecentInput": False}
    ls3 = {"entryType": "layout-shift", "name": "", "startTime": 100.0, "duration": 0.0, "value": 0.12, "hadRecentInput": True}
    bm_on._on_timing_vitals(src, {"origin": "http://x", "reason": "pagehide", "entries": [ls1, ls2, ls3]})
    # Exact repeat must be deduplicated completely
    bm_on._on_timing_vitals(src, {"origin": "http://x", "reason": "beforeunload", "entries": [ls1, ls2, ls3]})

    r_on.seal_and_flush()
    s_on.finalize()
    rows = _read_jsonl(Path(s_on.capture_dir) / "timing.jsonl")
    assert len(rows) == 1, f"Expected 1 row after exact repeat dedup, got {len(rows)}"
    assert len(rows[0]["entries"]) == 3, f"Distinct layout-shift entries collapsed: {rows[0]['entries']}"

    # 2) Disabled flag must drop events
    cfg_off = AppConfig(output_dir=str(tmp_path / "off"), enable_timing_capture=False)
    s_off = StorageManager(cfg_off.output_dir, cfg=cfg_off)
    r_off = NetworkRecorder(s_off, None, cfg=cfg_off)
    r_off.start_recording()
    bm_off = bm_mod.BrowserManager(r_off, queue.Queue(maxsize=8), browser_mode="isolated", cfg=cfg_off)
    bm_off.apply_capabilities(s_off)
    bm_off.running = True
    assert s_off.capabilities["timing"] == "disabled"
    bm_off._on_timing_vitals(src, {"origin": "http://x", "reason": "pagehide", "entries": [ls1]})
    r_off.seal_and_flush()
    s_off.finalize()
    assert _read_jsonl(Path(s_off.capture_dir) / "timing.jsonl") == []

    # 3) Pure CDP mode must drop events and keep capability not_implemented
    cfg_cdp = AppConfig(output_dir=str(tmp_path / "cdp"), enable_timing_capture=True)
    s_cdp = StorageManager(cfg_cdp.output_dir, cfg=cfg_cdp)
    r_cdp = NetworkRecorder(s_cdp, None, cfg=cfg_cdp)
    r_cdp.start_recording()
    bm_cdp = bm_mod.BrowserManager(r_cdp, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=cfg_cdp)
    bm_cdp.apply_capabilities(s_cdp)
    bm_cdp.running = True
    assert s_cdp.capabilities["timing"] == "not_implemented"
    bm_cdp._on_timing_vitals(src, {"origin": "http://x", "reason": "pagehide", "entries": [ls1]})
    r_cdp.seal_and_flush()
    s_cdp.finalize()
    assert _read_jsonl(Path(s_cdp.capture_dir) / "timing.jsonl") == []

    # Static check: main_chrome_cdp never registers record_timing_vitals or WEB_VITALS_OBSERVER_JS
    import inspect
    bm_src = Path(bm_mod.__file__).read_text(encoding="utf-8")
    assert 'expose_binding("record_timing_vitals"' in bm_src
    assert 'WEB_VITALS_OBSERVER_JS' in bm_src
    pure_cdp_src = inspect.getsource(bm_mod.BrowserManager._run_pure_cdp)
    assert "WEB_VITALS_OBSERVER_JS" not in pure_cdp_src
    assert "record_timing_vitals" not in pure_cdp_src


@pytest.mark.integration
def test_live_web_vitals_all_six_types_and_unload_flush(tmp_path):
    """CAP-05: live Chromium capture of all 6 Web Vitals types with unload flush and zero duplicate keys."""
    vitals_html = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Web Vitals Live</title>
  <style>
    #hero { font-size: 48px; margin: 0; padding: 20px; background: #eee; }
    #target { padding: 12px; background: #cce; }
  </style>
</head>
<body>
  <h1 id="hero">Largest Contentful Paint Hero Text Block</h1>
  <div id="target">Will shift down</div>
  <img src="/px.png" alt="px" width="120" height="80">
  <script>
    performance.mark('app-mark', { detail: { step: 1 } });
    performance.measure('app-measure', { start: 0, duration: 5, detail: { ok: true } });

    // Schedule layout-shift + longtask after initial paint
    requestAnimationFrame(() => {
      setTimeout(() => {
        const spacer = document.createElement('div');
        spacer.style.height = '240px';
        spacer.style.background = '#fdd';
        spacer.textContent = 'Inserted spacer';
        document.body.insertBefore(spacer, document.getElementById('target'));

        // Busy loop >= 70ms to reliably trigger longtask (>= 50ms)
        const end = performance.now() + 75;
        while (performance.now() < end) {}

        // Trigger another paint frame
        requestAnimationFrame(() => {
          document.getElementById('target').textContent = 'Shifted!';
        });
      }, 150);
    });
  </script>
</body>
</html>
"""

    class _VitalsHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/px.png"):
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(_PNG_1X1)))
                self.end_headers()
                self.wfile.write(_PNG_1X1)
                return
            if self.path.startswith("/done"):
                body = b"<!DOCTYPE html><html><body>Done</body></html>"
            else:
                body = vitals_html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = _ThreadingHTTPServer(("127.0.0.1", 0), _VitalsHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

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
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_sse_capture=False,
        enable_worker_capture=False,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
        screenshot_mode="off",
        enable_timing_capture=True,
        enable_env_metadata=False,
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
        time.sleep(2.0)
        # Navigate away to trigger real pagehide/beforeunload vitals flush
        bm._enqueue_command(
            {"action": "evaluate", "js": f"window.location.href = 'http://127.0.0.1:{port}/done';"},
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
    tm_rows = _read_jsonl(Path(storage.capture_dir) / "timing.jsonl")
    assert tm_rows, "Expected timing.jsonl rows"

    all_entries = [e for row in tm_rows for e in row.get("entries", [])]
    keys = [
        (
            e.get("entryType"),
            e.get("name"),
            e.get("startTime"),
            e.get("duration"),
            e.get("value"),
            e.get("hadRecentInput"),
        )
        for e in all_entries
    ]
    assert len(keys) == len(set(keys)), f"Duplicate timing entry keys detected: {len(keys)} vs {len(set(keys))}"

    seen_types = {e.get("entryType") for e in all_entries}
    expected_six = {"paint", "largest-contentful-paint", "layout-shift", "longtask", "mark", "measure"}
    missing = expected_six - seen_types
    assert not missing, f"Missing Web Vitals entry types: {missing}; seen={seen_types}"

    paint_names = {e.get("name") for e in all_entries if e.get("entryType") == "paint"}
    assert "first-paint" in paint_names or "first-contentful-paint" in paint_names

    lcps = [e for e in all_entries if e.get("entryType") == "largest-contentful-paint"]
    assert all(e.get("element_tag") is None or isinstance(e.get("element_tag"), str) for e in lcps)

    shifts = [e for e in all_entries if e.get("entryType") == "layout-shift"]
    assert any(isinstance(e.get("value"), (int, float)) and e.get("value") > 0 for e in shifts)
    assert all(isinstance(e.get("hadRecentInput"), bool) for e in shifts)

    assert any(e.get("entryType") == "mark" and e.get("name") == "app-mark" for e in all_entries)
    assert any(e.get("entryType") == "measure" and e.get("name") == "app-measure" for e in all_entries)
    assert any(e.get("entryType") == "longtask" and (e.get("duration") or 0) >= 50 for e in all_entries)


@pytest.mark.unit
def test_timing_unhashable_keys_and_byte_caps_unit(tmp_path):
    """CR-01 & CR-02: unhashable timing keys do not crash; origin/reason/entries/batch are allowlisted and capped."""
    cfg = AppConfig(output_dir=str(tmp_path / "sec"), enable_timing_capture=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), browser_mode="isolated", cfg=cfg)
    bm.running = True

    class _FakePage:
        _page_id = "page-001"

    src = {"page": _FakePage()}

    # Malformed unhashable entries followed by valid entry in same batch
    bm._on_timing_vitals(
        src,
        {
            "origin": "http://example.test/" + ("O" * 5000),
            "reason": "pagehide_" + ("R" * 200),
            "entries": [
                {"entryType": ["bad"], "name": "x", "startTime": 0},
                {"entryType": "mark", "name": {"nested": 1}, "startTime": [1], "duration": {}, "value": [], "hadRecentInput": {}},
                {"entryType": "mark", "name": "huge-detail", "startTime": 2, "duration": 0, "detail": "D" * 50000},
                {"entryType": "mark", "name": "U" * 50000, "startTime": 3, "duration": 0},
                {"entryType": "mark", "name": "valid-trailing", "startTime": 4, "duration": 0, "spoofed_extra": "drop"},
            ],
        },
    )

    recorder.seal_and_flush()
    storage.finalize()
    rows = _read_jsonl(Path(storage.capture_dir) / "timing.jsonl")
    assert len(rows) == 1
    row = rows[0]
    assert len(row["origin"]) == bm_mod._MAX_TIMING_ORIGIN_LEN
    assert len(row["reason"]) == bm_mod._MAX_TIMING_REASON_LEN
    assert row["truncated"] is True

    entries = row["entries"]
    names = [e.get("name") for e in entries]
    assert "valid-trailing" in names
    assert "huge-detail" in names
    huge_entry = next(e for e in entries if e.get("name") == "huge-detail")
    assert huge_entry["detail"]["__truncated"] is True
    valid_entry = next(e for e in entries if e.get("name") == "valid-trailing")
    assert "spoofed_extra" not in valid_entry
    # Unsalvageably large name entry must be dropped
    assert all(len(str(e.get("name") or "")) < 20000 for e in entries)


@pytest.mark.integration
def test_timing_snapshot_preserves_vitals_over_many_resources():
    """WR-03: TIMING_SNAPSHOT_JS keeps navigation and Web Vitals ahead of resource waterfall slicing."""
    import timing_probes as tp
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        page.set_content("<!DOCTYPE html><html><body>OK</body></html>")
        snap = page.evaluate(
            f"""() => {{
                performance.mark('vital-must-survive', {{ detail: {{ ok: true }} }});
                const origGetByType = performance.getEntriesByType.bind(performance);
                performance.getEntriesByType = (type) => {{
                    if (type === 'resource') {{
                        const out = [];
                        for (let i = 0; i < 600; i++) {{
                            out.push({{ entryType: 'resource', name: 'https://example.test/r' + i, initiatorType: 'fetch', startTime: i, duration: 1 }});
                        }}
                        return out;
                    }}
                    return origGetByType(type);
                }};
                const fn = {tp.TIMING_SNAPSHOT_JS};
                return fn({{ maxEntries: 500 }});
            }}"""
        )
        browser.close()

    assert snap["truncated"] is True
    assert len(snap["entries"]) == 500
    assert any(e.get("entryType") == "navigation" for e in snap["entries"])
    assert any(e.get("entryType") == "mark" and e.get("name") == "vital-must-survive" for e in snap["entries"])
