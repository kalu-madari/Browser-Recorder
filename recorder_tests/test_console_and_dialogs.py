"""Unit and live Playwright tests for Phase 08-01 (EVT-01, EVT-02, EVT-03, crash)."""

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
<head><meta charset="utf-8"><title>Console & Dialog Test</title></head>
<body>
  <button id="go">go</button>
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
def test_config_and_dialog_policy_matrix(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path / "c"))
    assert cfg.enable_console_capture is True
    assert cfg.enable_dialog_capture is True
    assert cfg.dialog_policy == "auto"

    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)

    # auto -> headless=True => auto_safe
    cfg.headless = True
    cfg.dialog_policy = "auto"
    assert bm._resolve_dialog_policy() == "auto_safe"

    # auto -> headless=False with CDP => observe_cdp
    cfg.headless = False
    cfg.enable_cdp = True
    assert bm._resolve_dialog_policy() == "observe_cdp"

    # observe_cdp without CDP falls back safely to auto_safe
    cfg.enable_cdp = False
    assert bm._resolve_dialog_policy() == "auto_safe"

    # explicit overrides
    cfg.enable_cdp = True
    for p in ("observe_cdp", "auto_safe", "accept", "dismiss"):
        cfg.dialog_policy = p
        assert bm._resolve_dialog_policy() == p

    # invalid fallback
    cfg.dialog_policy = "bogus"
    cfg.headless = True
    assert bm._resolve_dialog_policy() == "auto_safe"
    storage.finalize()


@pytest.mark.unit
def test_serialize_console_arg_bounds_and_fallbacks():
    class _OkHandle:
        def __init__(self, v):
            self._v = v

        def json_value(self):
            return self._v

    class _BadHandle:
        def json_value(self):
            raise RuntimeError("Execution context destroyed")

        def __str__(self):
            return "JSHandle@node"

    val, trunc = bm_mod._serialize_console_arg(_OkHandle({"a": 1, "b": [2, 3]}))
    assert val == {"a": 1, "b": [2, 3]}
    assert trunc is False

    big_val, big_trunc = bm_mod._serialize_console_arg(_OkHandle("X" * 6000))
    assert big_trunc is True
    assert len(big_val) == 4096

    bad_val, bad_trunc = bm_mod._serialize_console_arg(_BadHandle())
    assert bad_val == "JSHandle@node"
    assert bad_trunc is False


@pytest.mark.unit
def test_observe_cdp_dialog_correlation_and_crash_required(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path / "c"), headless=False, dialog_policy="observe_cdp")
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()

    tasks = []
    orig_submit = recorder.submit_storage_task

    def _spy(task):
        tasks.append(task)
        return orig_submit(task)

    recorder.submit_storage_task = _spy
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=8), cfg=cfg)
    bm.running = True

    # Normal CDP open -> close correlation with user input
    bm._on_cdp_dialog_opening(
        "page-001",
        {"type": "prompt", "message": "Name?", "defaultPrompt": "anon", "url": "http://127.0.0.1/"},
    )
    bm._on_cdp_dialog_closed("page-001", {"result": True, "userInput": "Alice"})

    # Pending dialog flushed on page close
    bm._on_cdp_dialog_opening(
        "page-002",
        {"type": "confirm", "message": "Leave?", "defaultPrompt": None, "url": "http://127.0.0.1/2"},
    )
    bm._on_page_close("page-002")

    # Renderer crash is required=True
    class _CrashPage:
        url = "http://127.0.0.1/boom"

    bm._on_page_crash("page-003", _CrashPage())

    recorder.seal_and_flush()
    storage.finalize()

    dlg_rows = _read_jsonl(Path(storage.capture_dir) / "dialogs.jsonl")
    assert len(dlg_rows) == 2
    assert dlg_rows[0]["action"] == "accepted"
    assert dlg_rows[0]["user_input"] == "Alice"
    assert dlg_rows[0]["default_prompt"] == "anon"
    assert dlg_rows[0]["source"] == "cdp_observe"
    assert dlg_rows[1]["action"] == "unknown_open_at_close"

    con_rows = _read_jsonl(Path(storage.capture_dir) / "console.jsonl")
    assert len(con_rows) == 1
    assert con_rows[0]["kind"] == "crash"
    assert con_rows[0]["url"] == "http://127.0.0.1/boom"

    assert all(t.required is True for t in tasks)


@pytest.mark.unit
def test_console_dialog_capability_flags(tmp_path):
    # Default Playwright mode -> supported
    c1 = AppConfig(output_dir=str(tmp_path / "c1"))
    s1 = StorageManager(c1.output_dir, cfg=c1)
    r1 = NetworkRecorder(s1, None, cfg=c1)
    bm1 = bm_mod.BrowserManager(r1, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c1)
    bm1.apply_capabilities(s1)
    assert s1.capabilities["console"] == "supported"
    assert s1.capabilities["dialogs"] == "supported"

    # Disabled flags -> disabled
    c2 = AppConfig(output_dir=str(tmp_path / "c2"), enable_console_capture=False, enable_dialog_capture=False)
    s2 = StorageManager(c2.output_dir, cfg=c2)
    r2 = NetworkRecorder(s2, None, cfg=c2)
    bm2 = bm_mod.BrowserManager(r2, queue.Queue(maxsize=8), browser_mode="isolated", cfg=c2)
    bm2.apply_capabilities(s2)
    assert s2.capabilities["console"] == "disabled"
    assert s2.capabilities["dialogs"] == "disabled"

    # Pure CDP stays untouched ("not_implemented")
    c3 = AppConfig(output_dir=str(tmp_path / "c3"))
    s3 = StorageManager(c3.output_dir, cfg=c3)
    r3 = NetworkRecorder(s3, None, cfg=c3)
    bm3 = bm_mod.BrowserManager(r3, queue.Queue(maxsize=8), browser_mode="main_chrome_cdp", cfg=c3)
    bm3.apply_capabilities(s3)
    assert s3.capabilities["console"] == "not_implemented"
    assert s3.capabilities["dialogs"] == "not_implemented"

    for s in (s1, s2, s3):
        s.finalize()


@pytest.mark.integration
def test_live_console_pageerror_and_auto_safe_dialogs(tmp_path):
    """EVT-01, EVT-02, EVT-03 live Playwright capture in headless isolated mode."""
    server, port = _start_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
        enable_console_capture=True,
        enable_dialog_capture=True,
        dialog_policy="auto",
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
                    console.log('hello-log', { count: 7, ok: true });
                    console.warn('hello-warn');
                    console.error('hello-error');
                    console.info('hello-info');
                    console.debug('hello-debug');
                    console.log('big-msg', 'M'.repeat(20000));
                    console.log(...Array.from({ length: 25 }, (_, i) => i));

                    // Dialogs must NOT deadlock headless run
                    alert('ALERT_TEXT');
                    window.__confirmResult = confirm('CONFIRM_TEXT');
                    window.__promptResult = prompt('PROMPT_TEXT', 'default-val');

                    // Uncaught exception and unhandled rejection
                    setTimeout(() => { throw new TypeError('BOOM_UNCAUGHT'); }, 0);
                    Promise.reject(new Error('BOOM_REJECTION'));
                })()""",
            },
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

    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["console"] == "supported"
    assert session["capabilities"]["dialogs"] == "supported"

    con_rows = _read_jsonl(Path(storage.capture_dir) / "console.jsonl")
    assert con_rows, "Expected console.jsonl rows"

    logs = [r for r in con_rows if r.get("kind") == "console"]
    log_types = {r.get("type") for r in logs}
    assert {"log", "warning", "error", "info", "debug"}.issubset(log_types)

    structured = next(r for r in logs if "hello-log" in r.get("text", ""))
    assert structured["args"][0] == "hello-log"
    assert structured["args"][1] == {"count": 7, "ok": True}

    big = next(r for r in logs if r.get("text", "").startswith("big-msg"))
    assert big["truncated"] is True
    assert len(big["text"]) == 16384

    many_args = next(r for r in logs if len(r.get("args", [])) == 20)
    assert many_args["truncated"] is True

    errs = [r for r in con_rows if r.get("kind") == "pageerror"]
    err_msgs = " | ".join(r.get("message", "") for r in errs)
    assert "BOOM_UNCAUGHT" in err_msgs
    assert "BOOM_REJECTION" in err_msgs

    dlg_rows = _read_jsonl(Path(storage.capture_dir) / "dialogs.jsonl")
    by_type = {r["type"]: r for r in dlg_rows}
    assert by_type["alert"]["message"] == "ALERT_TEXT"
    assert by_type["alert"]["action"] == "accepted"
    assert by_type["confirm"]["message"] == "CONFIRM_TEXT"
    assert by_type["confirm"]["action"] == "dismissed"
    assert by_type["prompt"]["message"] == "PROMPT_TEXT"
    assert by_type["prompt"]["default_prompt"] == "default-val"
    assert by_type["prompt"]["action"] == "dismissed"
