"""Playwright Chromium end-to-end tests for the hardened local Web UI."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest

from config import AppConfig
from session_controller import InspectorRingBuffer
from web_ui.server import LocalWebUIServer


class _StubController:
    def __init__(self, capture_dir: Path, ring: InspectorRingBuffer):
        self.cfg = AppConfig(output_dir=str(capture_dir.parent), headless=False)
        self.ring = ring
        self._capture_dir = str(capture_dir)
        self._on_event = None
        self.recording = False

    def get_last_or_active_capture_dir(self):
        return self._capture_dir

    def get_state_snapshot(self):
        stats = self.ring.stats_snapshot()
        return {
            "browser_state": "READY",
            "capture_state": "RECORDING" if self.recording else "SEALED",
            "recording": self.recording,
            "stopping": False,
            "resetting": False,
            "session_gen": 1,
            "browser_mode": self.cfg.browser_mode,
            "capture_dir": self._capture_dir,
            "last_capture_dir": self._capture_dir,
            "output_dir": self.cfg.output_dir,
            "recording_elapsed_sec": 12.0 if self.recording else 0.0,
            "onboarding": None,
            "counters": {
                "sse": 0,
                "workers": 0,
                "messaging": 0,
                "webrtc": 0,
                "cookies": 1,
                "web_storage": 0,
                "indexeddb": 0,
                "cache_storage": 0,
                "console": 1,
                "dialogs": 0,
                "screenshots": 0,
                "timing": 0,
            },
            "screencast_count": 0,
            "stats": {
                "requests": stats["requests"],
                "failed": stats["failed"],
                "ws_sse": 0,
                "console": 1,
                "storage": 1,
                "dedup_hits": 1,
                "dedup_bytes_saved": 2048,
                "evicted_count": stats["evicted_count"],
            },
            "can_start": not self.recording,
            "can_stop": self.recording,
            "can_launch": False,
            "can_new": not self.recording,
            "can_export_har": True,
            "can_edit_settings": not self.recording,
            "last_error": None,
        }


def _seed_synthetic_capture(tmp_path: Path):
    cap_dir = tmp_path / "captures" / "session_e2e"
    res_dir = cap_dir / "resources"
    res_dir.mkdir(parents=True, exist_ok=True)

    json_body = json.dumps(
        {
            "payload": '<img src=x onerror="window.__xss=1">',
            "token": "eyJhbGciOiJIUzI1Ni.SECRET_TOKEN",
        }
    ).encode("utf-8")
    (res_dir / "r1.json").write_bytes(json_body)

    html_body = (
        "<!doctype html><html><body>"
        "<script>window.__html_xss=1;</script>"
        "<p>Safe sandboxed preview</p>"
        "</body></html>"
    ).encode("utf-8")
    (res_dir / "r2.html").write_bytes(html_body)

    (cap_dir / "session.json").write_text(
        json.dumps({"schema_version": 3, "session_status": "OK"}),
        encoding="utf-8",
    )
    (cap_dir / "console.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-12-25T10:00:00Z",
                "type": "console",
                "level": "error",
                "message": '<img src=x onerror="window.__xss=1">',
            }
        )
        + "\n",
        encoding="utf-8",
    )

    ring = InspectorRingBuffer(maxlen=2000)
    ring.upsert(
        "COMPLETED",
        {
            "sequence": 1,
            "url": 'https://api.example.test/v1/auth?q=<img src=x onerror="window.__xss=1">',
            "method": "GET",
            "status": 200,
            "status_text": "OK",
            "content_type": "application/json",
            "resource_type": "fetch",
            "request_headers": {
                "Authorization": "Bearer eyJhbGciOiJIUzI1Ni.SECRET_TOKEN",
                "X-Evil": '<img src=x onerror="window.__xss=1">',
            },
            "response_headers": {
                "Set-Cookie": "session=REAL_COOKIE_VALUE; HttpOnly",
                "Content-Type": "application/json",
            },
            "resource": {
                "file_path": "resources/r1.json",
                "mime_type": "application/json",
                "size": len(json_body),
                "deduplicated": True,
            },
            "body_status": "DEDUPLICATED",
            "finalized": True,
            "completed": True,
            "response_provenance": {
                "protocol": "h2",
                "remote_ip": "93.184.216.34",
                "remote_port": 443,
                "from_service_worker": False,
                "timing": {
                    "dnsStart": 0,
                    "dnsEnd": 10,
                    "connectStart": 10,
                    "connectEnd": 35,
                    "sslStart": 20,
                    "sslEnd": 35,
                    "sendStart": 35,
                    "sendEnd": 36,
                    "receiveHeadersStart": 80,
                    "receiveHeadersEnd": 95,
                },
            },
            "tls_security_details": {
                "protocol": "TLS 1.3",
                "cipher": "AES_128_GCM_SHA256",
                "issuer": "Example CA",
            },
        },
    )
    ring.upsert(
        "COMPLETED",
        {
            "sequence": 2,
            "url": "https://api.example.test/page.html",
            "method": "GET",
            "status": 500,
            "status_text": "Internal Server Error",
            "content_type": "text/html; charset=utf-8",
            "resource_type": "document",
            "request_headers": {},
            "response_headers": {"Content-Type": "text/html; charset=utf-8"},
            "resource": {
                "file_path": "resources/r2.html",
                "mime_type": "text/html; charset=utf-8",
                "size": len(html_body),
            },
            "body_status": "SAVED",
            "finalized": True,
            "completed": True,
            "error": None,
        },
    )
    return cap_dir, ring


@pytest.mark.integration
def test_web_ui_end_to_end_chromium(tmp_path):
    from playwright.sync_api import sync_playwright

    cap_dir, ring = _seed_synthetic_capture(tmp_path)
    ctrl = _StubController(cap_dir, ring)
    server = LocalWebUIServer(("127.0.0.1", 0), ctrl)
    port = int(server.server_address[1])
    token = server.security.token
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    console_errors = []
    page_errors = []
    csp_violations = []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1360, "height": 860})
                page.on(
                    "console",
                    lambda msg: console_errors.append(msg.text)
                    if msg.type == "error"
                    else None,
                )
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.add_init_script(
                    "document.addEventListener('securitypolicyviolation', "
                    "(e) => { window.__csp = (window.__csp || []); "
                    "window.__csp.push(e.violatedDirective + ':' + e.blockedURI); });"
                )

                page.goto(f"http://127.0.0.1:{port}/#token={token}", wait_until="networkidle")
                page.wait_for_selector("#net-tbody tr")

                # Auth fragment stripped immediately.
                assert page.evaluate("window.location.hash") == ""

                # Select row 1 and verify full unredacted values with zero dot-masking.
                page.click('#net-tbody tr[data-seq="1"]')
                page.wait_for_selector(".inspector-body")
                inspector_text = page.locator("#inspector-root").inner_text()
                assert "Bearer eyJhbGciOiJIUzI1Ni.SECRET_TOKEN" in inspector_text
                assert "REAL_COOKIE_VALUE" in inspector_text
                assert "\u2022\u2022\u2022\u2022" not in page.content()

                # Waterfall footer renders non-zero colored segments cleanly under CSP.
                wf_widths = page.evaluate(
                    "Array.from(document.querySelectorAll('.wf-segment')).map(el => el.getBoundingClientRect().width)"
                )
                assert len(wf_widths) == 5
                assert all(w > 0 for w in wf_widths)

                # XSS payload in URL, headers, JSON body, and console must never execute.
                assert page.evaluate("window.__xss") is None
                assert page.evaluate("window.__html_xss") is None

                # Filter chips: Errors must show only row 2 (status=500 COMPLETED).
                page.click('[data-net-filter="errors"]')
                err_seqs = page.evaluate(
                    "Array.from(document.querySelectorAll('#net-tbody tr')).map(tr => tr.dataset.seq)"
                )
                assert err_seqs == ["2"]

                # Open row 2 Body tab and toggle sandboxed HTML preview.
                page.click('#net-tbody tr[data-seq="2"]')
                page.click('.inspector-tabs button:has-text("Body")')
                page.wait_for_selector('button:has-text("Sandboxed HTML Preview")')
                page.click('button:has-text("Sandboxed HTML Preview")')
                page.wait_for_selector("iframe.html-preview-frame")
                sandbox_attr = page.get_attribute("iframe.html-preview-frame", "sandbox")
                assert sandbox_attr == ""
                time.sleep(0.15)
                assert page.evaluate("window.__html_xss") is None

                # Switch theme to dark and verify persistence across reload.
                page.click("#theme-dark-btn")
                assert page.get_attribute("html", "data-theme") == "dark"
                page.reload(wait_until="networkidle")
                assert page.get_attribute("html", "data-theme") == "dark"

                # Console view loads XSS payload safely without executing.
                page.click('.rail-btn[data-view="console"]')
                page.wait_for_selector("#view-console .data-table")
                assert page.evaluate("window.__xss") is None

                # Settings view includes enable_dedup and locks while recording.
                page.click('.rail-btn[data-view="settings"]')
                page.wait_for_selector("#setting-enable_dedup")
                assert not page.is_disabled("#setting-enable_dedup")

                ctrl.recording = True
                page.evaluate("fetch('/api/state')")
                page.click('.rail-btn[data-view="network"]')
                page.reload(wait_until="networkidle")
                page.click('.rail-btn[data-view="settings"]')
                page.wait_for_selector("#setting-enable_dedup")
                assert page.is_disabled("#setting-enable_dedup")

                csp_violations = page.evaluate("window.__csp || []")
                assert csp_violations == [], f"CSP violations: {csp_violations}"
                assert page_errors == [], f"Page errors: {page_errors}"
                # Chromium logs an expected console error when our empty sandbox blocks <script> in srcdoc.
                sandbox_blocks = [
                    e
                    for e in console_errors
                    if "Blocked script execution in 'about:srcdoc'" in e
                    and "sandboxed" in e
                ]
                assert sandbox_blocks, f"Expected sandbox to block srcdoc script, got: {console_errors}"
                real_console_errors = [
                    e
                    for e in console_errors
                    if "Failed to load resource" not in e and e not in sandbox_blocks
                ]
                assert real_console_errors == [], f"Console errors: {real_console_errors}"
            finally:
                browser.close()
    finally:
        server.request_shutdown()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
