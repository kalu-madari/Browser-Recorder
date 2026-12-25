"""Unit and live Playwright tests for Phase 12 (CLI-01..CLI-03, DOC-05)."""

from __future__ import annotations

import dataclasses
import http.server
import json
import queue
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import browser_manager as bm_mod
import config as config_mod
import record_cli
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from storage import StorageManager


_REPO_ROOT = Path(__file__).resolve().parent.parent

_PAGE_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Stop Snapshot Test</title></head>
<body><h1>CLI v3</h1></body>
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
def test_record_cli_flags_validation_and_pure_cdp(tmp_path: Path, capsys):
    # Defaults match AppConfig Phase 20 values
    default_cfg = record_cli._build_config(record_cli._parse_args(["--url", "http://example.test"]))
    assert default_cfg.enable_indexeddb_mutations is True
    assert default_cfg.enable_cache_storage_bodies is True
    assert default_cfg.max_idb_binary_bytes == 2097152
    assert default_cfg.max_idb_mutations == 1000
    assert default_cfg.max_cache_storage_body_size == 2097152
    assert default_cfg.max_cache_storage_bytes == 26214400

    # Valid flags propagate cleanly into AppConfig
    argv = [
        "--url", "http://example.test",
        "--screenshot-mode", "navigation",
        "--screenshot-format", "png",
        "--screenshot-interval-ms", "500",
        "--max-screenshots", "10",
        "--max-screenshot-bytes", "1048576",
        "--dialog-policy", "dismiss",
        "--max-indexeddb-size", "2048",
        "--no-indexeddb-mutations",
        "--no-cache-storage-bodies",
        "--max-idb-binary-bytes", "4096",
        "--max-idb-mutations", "50",
        "--max-cache-storage-body-size", "8192",
        "--max-cache-storage-bytes", "16384",
        "--no-console",
        "--no-webrtc",
        "--no-timing",
        "--export-har", "out.har",
    ]
    global_before = dataclasses.asdict(config_mod.config)
    args = record_cli._parse_args(argv)
    assert record_cli._validate_args(args) is None
    cfg = record_cli._build_config(args)
    cfg2 = record_cli._build_config(record_cli._parse_args(argv))
    assert cfg == cfg2
    assert cfg is not cfg2
    assert cfg is not config_mod.config
    assert dataclasses.asdict(config_mod.config) == global_before
    assert cfg.screenshot_mode == "navigation"
    assert cfg.screenshot_format == "png"
    assert cfg.screenshot_interval_ms == 500
    assert cfg.max_screenshots == 10
    assert cfg.max_screenshot_bytes == 1048576
    assert cfg.dialog_policy == "dismiss"
    assert cfg.max_indexeddb_size == 2048
    assert cfg.enable_indexeddb_mutations is False
    assert cfg.enable_cache_storage_bodies is False
    assert cfg.max_idb_binary_bytes == 4096
    assert cfg.max_idb_mutations == 50
    assert cfg.max_cache_storage_body_size == 8192
    assert cfg.max_cache_storage_bytes == 16384
    assert cfg.enable_console_capture is False
    assert cfg.enable_webrtc_capture is False
    assert cfg.enable_timing_capture is False
    assert cfg.enable_sse_capture is True

    # --pure-cdp forces all JS/Playwright v2.0 and Phase 20 probe options off
    pure_args = record_cli._parse_args([
        "--url", "http://example.test",
        "--pure-cdp",
        "--screenshot-mode", "navigation",
        "--max-idb-binary-bytes", "1024",
        "--max-idb-mutations", "25",
        "--max-cache-storage-body-size", "2048",
        "--max-cache-storage-bytes", "4096",
    ])
    pure_cfg = record_cli._build_config(pure_args)
    assert pure_cfg.browser_mode == "main_chrome_cdp"
    assert pure_cfg.screenshot_mode == "off"
    assert pure_cfg.enable_console_capture is False
    assert pure_cfg.enable_web_storage_capture is False
    assert pure_cfg.enable_indexeddb_mutations is False
    assert pure_cfg.enable_cache_storage_bodies is False
    assert pure_cfg.max_idb_binary_bytes == 1024
    assert pure_cfg.max_idb_mutations == 25
    assert pure_cfg.max_cache_storage_body_size == 2048
    assert pure_cfg.max_cache_storage_bytes == 4096
    assert pure_cfg.enable_timing_capture is False

    # Invalid bounds rejected with exit 2, empty stdout, and no output dir created
    bad_dir = tmp_path / "never_created"
    for bad in (
        ["--url", "http://x", "--output-dir", str(bad_dir), "--screenshot-interval-ms", "50"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-screenshots", "-1"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-screenshot-bytes", "-5"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-indexeddb-size", "-10"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-idb-binary-bytes", "-1"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-idb-mutations", "-1"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-cache-storage-body-size", "-1"],
        ["--url", "http://x", "--output-dir", str(bad_dir), "--max-cache-storage-bytes", "-1"],
    ):
        assert record_cli.main(bad) == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert not bad_dir.exists()


@pytest.mark.unit
def test_record_cli_startup_timeout_pure_cdp_vs_isolated(
    tmp_path: Path, capsys, monkeypatch
):
    class _NeverReadyBrowserManager:
        def __init__(self, recorder, state_queue, url, browser_mode=None, cfg=None):
            self.recorder = recorder
            self.state_queue = state_queue
            self.url = url
            self.browser_mode = browser_mode
            self.cfg = cfg

        def start(self):
            return None

        def is_alive(self):
            return False

        def stop(self):
            return None

        def join(self, timeout=None):
            return None

        def drain_pending_terminal_states(self):
            return []

    monkeypatch.setattr(bm_mod, "BrowserManager", _NeverReadyBrowserManager)

    for label, extra_args, expected_timeout in (
        ("pure", ["--pure-cdp"], "120 s"),
        ("isolated", [], "30 s"),
    ):
        calls = {"n": 0}

        def _fake_monotonic() -> float:
            calls["n"] += 1
            return 0.0 if calls["n"] == 1 else 1000.0

        monkeypatch.setattr(record_cli.time, "monotonic", _fake_monotonic)
        out_dir = tmp_path / label
        rc = record_cli.main([
            "--url", "http://example.test",
            "--output-dir", str(out_dir),
            *extra_args,
        ])
        captured = capsys.readouterr()
        assert rc == 1
        assert captured.out == ""
        assert expected_timeout in captured.err


@pytest.mark.unit
def test_docs_synced_to_schema_v3():
    for fname in ("README.md", "SKILL.md"):
        text = (_REPO_ROOT / fname).read_text(encoding="utf-8")
        assert "schema_version: 3" in text
        assert "export_har_cli.py" in text
        assert "console.jsonl" in text
        assert "screenshots.jsonl" in text
        assert "--export-har" in text
        assert "open_and_new_closed" in text
        for token in (
            "export_screencast_cli.py",
            "--screencast",
            "--pure-cdp",
            "--seed-storage",
            "--replay-sse",
            "--replay-dialogs",
            "--no-indexeddb-mutations",
            "--no-cache-storage-bodies",
            "cache_storage_bodies/",
            "screencast.jsonl",
            "BROWSER_RECORDER_UI=tk",
            "--tk",
            "Web Vitals",
            "response_provenance",
        ):
            assert token in text, f"{fname} missing v3/v4 token {token!r}"


@pytest.mark.integration
def test_stop_time_final_snapshot_captures_late_storage_and_cookie(tmp_path: Path):
    """CLI-01: finalize_capture_session() runs snapshot_final_state() BEFORE begin_drain()."""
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
        enable_timing_capture=True,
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
        # Write localStorage + cookie and IMMEDIATELY stop (< 1.5s cookie poll tick!)
        bm._enqueue_command(
            {
                "action": "evaluate",
                "js": "localStorage.setItem('late_key', 'late_val'); document.cookie = 'late_c=final; path=/';",
            },
            critical=True,
        )
        time.sleep(0.25)

        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"

    ws_rows = _read_jsonl(Path(storage.capture_dir) / "web_storage.jsonl")
    stop_snaps = [r for r in ws_rows if r.get("kind") == "snapshot" and r.get("reason") == "stop"]
    assert stop_snaps, f"Expected stop snapshot in web_storage.jsonl, got {ws_rows}"
    assert stop_snaps[-1]["storages"]["localStorage"]["late_key"] == "late_val"

    ck_rows = _read_jsonl(Path(storage.capture_dir) / "cookies.jsonl")
    assert any(r["cookie"]["name"] == "late_c" and r["cookie"]["value"] == "final" for r in ck_rows)


@pytest.mark.integration
def test_record_cli_screenshot_and_stdout_pure_export_har(tmp_path: Path):
    """CLI-02 & CLI-03: record_cli --screenshot-mode navigation --export-har stays stdout-pure."""
    server, port = _start_server()
    out_dir = tmp_path / "caps"
    har_path = tmp_path / "out.har"
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(_REPO_ROOT / "record_cli.py"),
                "--url", f"http://127.0.0.1:{port}/",
                "--output-dir", str(out_dir),
                "--duration", "2.0",
                "--screenshot-mode", "navigation",
                "--export-har", str(har_path),
            ],
            capture_output=True,
            text=True,
            timeout=45,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert proc.returncode == 0, f"stderr: {proc.stderr}"
    stdout_lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(stdout_lines) == 1
    cap_dir = Path(stdout_lines[0])
    assert cap_dir.is_dir()
    assert har_path.is_file()
    har = json.loads(har_path.read_text(encoding="utf-8"))
    assert har["log"]["version"] == "1.2"
    assert har["log"]["entries"]
    assert (cap_dir / "screenshots.jsonl").is_file()
    assert "Exported HAR 1.2" in proc.stderr
