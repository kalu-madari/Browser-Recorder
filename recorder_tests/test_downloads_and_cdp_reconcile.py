"""Unit and integration tests for REC-08 (downloads) and REC-11 (CDP-only reconciliation)."""

import hashlib
import json
import os
import queue
import re
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import browser_manager as bm_mod
import config as config_mod
from config import AppConfig
from models import DownloadRecord
from network_recorder import NetworkRecorder, finalize_capture_session
from persistence_worker import SubmitResult
from storage import StorageManager


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _read_jsonl(path: str):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _wait_for_ready(ctrl_q: queue.Queue, bm: bm_mod.BrowserManager, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = ctrl_q.get(timeout=0.5)
            if msg.get("state") == "READY":
                return True
            if msg.get("state") in ("ERROR", "CLOSED"):
                pytest.fail(f"Browser failed to start: {msg}")
        except queue.Empty:
            if not bm.is_alive():
                break
    return False


_SLOW_CHUNKS = [bytes([ord("A") + i]) * 250 for i in range(6)]
_SLOW_PAYLOAD = b"".join(_SLOW_CHUNKS)
_SLOW_SHA256 = hashlib.sha256(_SLOW_PAYLOAD).hexdigest()


class _DownloadTestHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path.startswith("/ping"):
            body = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if self.path == "/page":
            html = (
                "<!DOCTYPE html><html><head><title>dl-test</title></head><body>"
                "<a id='dl' href='/slow-download'>Download</a>"
                "<script>"
                "window.__startDl = () => {"
                "  setTimeout(() => fetch('/ping?during=1').catch(() => {}), 150);"
                "  setTimeout(() => fetch('/ping?during=2').catch(() => {}), 500);"
                "  document.getElementById('dl').click();"
                "};"
                "</script>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if self.path == "/slow-download":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Disposition", 'attachment; filename="test.txt"')
            self.send_header("Content-Length", str(len(_SLOW_PAYLOAD)))
            self.end_headers()
            for chunk in _SLOW_CHUNKS:
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.25)
            return

        if self.path == "/fail-download":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="broken.txt"')
            self.send_header("Content-Length", "100000")
            self.end_headers()
            try:
                self.wfile.write(b"partial-bytes")
                self.wfile.flush()
                time.sleep(0.15)
                self.connection.setsockopt(
                    socket.SOL_SOCKET,
                    socket.SO_LINGER,
                    struct.pack("ii", 1, 0),
                )
            except OSError:
                pass
            return

        if self.path == "/slow-cancel":
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", 'attachment; filename="cancel.bin"')
            self.send_header("Content-Length", str(40 * 512))
            self.end_headers()
            for _ in range(40):
                try:
                    self.wfile.write(b"x" * 512)
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.2)
            return

        self.send_response(404)
        self.end_headers()


@pytest.mark.integration
def test_slow_download_isolated_persists_real_file_and_pumps_events(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _DownloadTestHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    cap_root = str(tmp_path / "captures")
    os.makedirs(cap_root, exist_ok=True)
    cfg = AppConfig(
        output_dir=cap_root,
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
    )
    orig_headless = config_mod.config.headless
    orig_ext = config_mod.config.extension_path
    orig_ud = config_mod.config.user_data_dir
    orig_cdp = config_mod.config.enable_cdp
    orig_int = config_mod.config.enable_interactions
    config_mod.config.headless = True
    config_mod.config.extension_path = ""
    config_mod.config.user_data_dir = cfg.user_data_dir
    config_mod.config.enable_cdp = True
    config_mod.config.enable_interactions = False

    try:
        storage = StorageManager(cap_root, cfg=cfg)
        ctrl_q: queue.Queue = queue.Queue(maxsize=256)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        bm = bm_mod.BrowserManager(
            recorder,
            ctrl_q,
            start_url=f"http://127.0.0.1:{port}/page",
            browser_mode="isolated",
            cfg=cfg,
        )
        recorder.start_recording()
        bm.start()
        assert _wait_for_ready(ctrl_q, bm), "Browser did not reach READY"

        # Wait for initial /page load, then trigger slow download + concurrent /ping fetches.
        time.sleep(1.8)
        bm.command_queue.put({"action": "evaluate", "js": "window.__startDl()"}, timeout=2.0)

        # Wait for download_finalize to complete.
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if recorder.persistence_worker is not None:
                recorder.persistence_worker.flush(timeout=2.0)
            rows = _read_jsonl(storage.download_manifest_path)
            if rows:
                break
            time.sleep(0.2)

        # Give concurrent pings time to finish before finalizing.
        time.sleep(0.5)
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

    dl_rows = _read_jsonl(storage.download_manifest_path)
    assert len(dl_rows) == 1
    row = dl_rows[0]
    assert row["success"] is True
    assert row["status"] == "COMPLETED"
    assert row["capture_mode"] == "isolated"
    assert row["error"] is None
    assert row["path"] is not None
    assert row["path"].startswith("downloads/dl-") and row["path"].endswith(".txt")
    assert "test.txt" not in row["path"]
    assert row["size"] == len(_SLOW_PAYLOAD)
    assert row["sha256"] == _SLOW_SHA256

    saved_file = Path(storage.capture_dir) / Path(*row["path"].split("/"))
    assert saved_file.is_file()
    saved_bytes = saved_file.read_bytes()
    assert saved_bytes == _SLOW_PAYLOAD
    assert hashlib.sha256(saved_bytes).hexdigest() == _SLOW_SHA256

    # No leftover .tmp files in downloads/
    tmp_leftovers = list((Path(storage.capture_dir) / "downloads").glob("*.tmp"))
    assert tmp_leftovers == []

    # Concurrent /ping requests were captured during download.save_as()
    manifest_rows = _read_jsonl(storage.manifest_path)
    urls = {r["url"] for r in manifest_rows}
    assert f"http://127.0.0.1:{port}/ping?during=1" in urls
    assert f"http://127.0.0.1:{port}/ping?during=2" in urls

    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["downloads"] == "supported"
    assert session["capabilities"]["shadow_dom"] == "open_only"


# ---------------------------------------------------------------------------
# Task 2: Download failure/cancel/oversize/path-safety & main_chrome honesty
# ---------------------------------------------------------------------------

def _make_dl_record(dl_id: str = "dl-000001") -> DownloadRecord:
    return DownloadRecord(
        download_id=dl_id,
        sequence=1,
        page_id="page-001",
        frame_id="frame-001",
        timestamp="2026-12-23T00:00:00",
        url="http://127.0.0.1/file",
        suggested_filename="original.txt",
        capture_mode="isolated",
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "suggested,url",
    [
        ("../../evil.exe", "http://example.com/a"),
        ("CON.txt", "http://example.com/b"),
        ("file.txt.", "http://example.com/c"),
        ("foo:bar.zip", "http://example.com/d"),
        ("日本語ファイル.pdf", "http://example.com/e"),
        ("", "http://example.com/report.csv?x=1"),
        ("", "http://example.com/no-ext"),
        ("weird.ext\r\n", "http://example.com/fallback.json"),
    ],
)
def test_predict_download_path_blocks_traversal_and_reserved(tmp_path, suggested, url):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    rel = storage.predict_download_path("dl-000007", suggested, url)
    assert rel.startswith("downloads/dl-000007.")
    assert ".." not in rel
    assert "\\" not in rel
    assert ":" not in rel
    for bad_stem in ("evil", "CON", "foo", "bar", "日本語", "file.txt."):
        assert bad_stem not in rel
    ext = os.path.splitext(rel)[1]
    assert ext.startswith(".")
    assert re.fullmatch(r"[a-z0-9]{1,9}", ext[1:]) is not None


@pytest.mark.unit
def test_download_lazy_manifest_not_created(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    assert os.path.isdir(storage.downloads_dir)
    assert not os.path.exists(storage.download_manifest_path)


@pytest.mark.unit
def test_finalize_download_oversize_skips_without_storage_failure(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path), max_resource_size=16)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    rel = "downloads/dl-000001.bin"
    temp_abs = os.path.join(storage.capture_dir, "downloads", "dl-000001.bin.tmp")
    with open(temp_abs, "wb") as fh:
        fh.write(b"x" * 64)

    record = _make_dl_record("dl-000001")
    res = storage.finalize_download_file(record, temp_abs, rel)
    assert res.ok is True
    assert storage.has_required_write_failure is False
    assert not os.path.exists(temp_abs)
    assert not os.path.exists(os.path.join(storage.capture_dir, "downloads", "dl-000001.bin"))
    assert record.success is False
    assert record.path is None
    assert record.status == "SKIPPED_TOO_LARGE"
    assert record.truncated is True
    assert record.size == 64
    assert record.sha256 is None
    assert record.error and "max_resource_size" in record.error

    storage.flush_handles()
    rows = _read_jsonl(storage.download_manifest_path)
    assert len(rows) == 1
    assert rows[0]["status"] == "SKIPPED_TOO_LARGE"
    assert rows[0]["truncated"] is True


@pytest.mark.unit
def test_finalize_download_missing_temp_records_failure(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    rel = "downloads/dl-000002.bin"
    missing_tmp = os.path.join(storage.capture_dir, "downloads", "dl-000002.bin.tmp")
    record = _make_dl_record("dl-000002")

    res = storage.finalize_download_file(record, missing_tmp, rel)
    assert res.ok is False
    assert storage.has_required_write_failure is True
    assert record.success is False
    assert record.path is None
    assert record.status == "FAILED"
    assert record.error

    storage.flush_handles()
    rows = _read_jsonl(storage.download_manifest_path)
    assert len(rows) == 1
    assert rows[0]["status"] == "FAILED"
    assert rows[0]["success"] is False


@pytest.mark.unit
def test_handle_download_main_chrome_honest_status(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=None)
    submitted = []
    recorder.submit_storage_task = lambda task: (submitted.append(task) or SubmitResult(True))
    recorder.start_recording()

    bm = bm_mod.BrowserManager(recorder, queue.Queue(), cfg=cfg)
    bm._cdp_attached = True

    class _FakeDownload:
        url = "http://127.0.0.1/secret.pdf"
        suggested_filename = "secret.pdf"
        page = None

        def save_as(self, path):
            raise AssertionError("save_as must NOT be called in main_chrome mode")

    bm._handle_download("page-001", _FakeDownload())
    assert len(submitted) == 1
    task = submitted[0]
    assert task.kind == "download"
    rec = task.payload
    assert rec.success is False
    assert rec.path is None
    assert rec.status == "UNSUPPORTED_CDP_MODE"
    assert rec.capture_mode == "main_chrome"
    assert rec.error and "no_defaults" in rec.error


@pytest.mark.unit
def test_handle_download_isolated_oversize_deletes_temp_on_pw_thread(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path), max_resource_size=10)
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=None)
    submitted = []
    recorder.submit_storage_task = lambda task: (submitted.append(task) or SubmitResult(True))
    recorder.start_recording()

    bm = bm_mod.BrowserManager(recorder, queue.Queue(), cfg=cfg)
    deleted = []

    class _BigDownload:
        url = "http://127.0.0.1/big.bin"
        suggested_filename = "big.bin"
        page = None

        def save_as(self, path):
            with open(path, "wb") as fh:
                fh.write(b"0123456789ABCDEF")

        def failure(self):
            return None

        def delete(self):
            deleted.append(True)

    bm._handle_download("page-001", _BigDownload())
    assert len(submitted) == 1
    assert submitted[0].kind == "download"
    rec = submitted[0].payload
    assert rec.status == "SKIPPED_TOO_LARGE"
    assert rec.truncated is True
    assert rec.size == 16
    assert rec.success is False
    assert rec.path is None
    assert list(Path(storage.downloads_dir).glob("*")) == []
    assert deleted == [True]


@pytest.mark.unit
def test_on_page_close_cancels_active_downloads(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), cfg=cfg)
    cancelled = []

    class _FakeDL:
        def cancel(self):
            cancelled.append(True)

    bm._active_downloads["page-001"] = {_FakeDL()}
    bm._on_page_close("page-001")
    assert cancelled == [True]
    assert "page-001" not in bm._active_downloads


@pytest.mark.integration
def test_download_fail_and_cancel_isolated(tmp_path):
    class _FailCancelHandler(_DownloadTestHandler):
        def do_GET(self):
            if self.path == "/fail-page":
                html = (
                    "<!DOCTYPE html><html><body>"
                    "<a id='f' href='/fail-download'>Fail</a>"
                    "<a id='c' href='/slow-cancel'>Cancel</a>"
                    "</body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _FailCancelHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cap_root = str(tmp_path / "captures")
    os.makedirs(cap_root, exist_ok=True)
    cfg = AppConfig(
        output_dir=cap_root,
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "_ud"),
        enable_dom_snapshots=False,
        enable_interactions=False,
    )
    orig_headless = config_mod.config.headless
    orig_ext = config_mod.config.extension_path
    orig_ud = config_mod.config.user_data_dir
    orig_cdp = config_mod.config.enable_cdp
    orig_int = config_mod.config.enable_interactions
    config_mod.config.headless = True
    config_mod.config.extension_path = ""
    config_mod.config.user_data_dir = cfg.user_data_dir
    config_mod.config.enable_cdp = True
    config_mod.config.enable_interactions = False

    try:
        storage = StorageManager(cap_root, cfg=cfg)
        ctrl_q: queue.Queue = queue.Queue(maxsize=256)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        bm = bm_mod.BrowserManager(
            recorder,
            ctrl_q,
            start_url=f"http://127.0.0.1:{port}/fail-page",
            browser_mode="isolated",
            cfg=cfg,
        )
        recorder.start_recording()
        bm.start()
        assert _wait_for_ready(ctrl_q, bm), "Browser did not reach READY"

        time.sleep(1.8)
        # 1. Trigger /fail-download (TCP RST mid-body)
        bm.command_queue.put({"action": "evaluate", "js": "document.getElementById('f').click()"}, timeout=2.0)

        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            if recorder.persistence_worker is not None:
                recorder.persistence_worker.flush(timeout=2.0)
            if len(_read_jsonl(storage.download_manifest_path)) >= 1:
                break
            time.sleep(0.2)

        # 2. Test explicit download.cancel() via isolated popup page close on PW thread
        bm.command_queue.put(
            {
                "action": "evaluate",
                "js": (
                    "const w = window.open('/fail-page', '_blank');"
                    "setTimeout(() => { try { w.document.getElementById('c').click(); } catch (e) {} }, 200);"
                    "setTimeout(() => { try { w.close(); } catch (e) {} }, 700);"
                ),
            },
            timeout=2.0,
        )
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            if recorder.persistence_worker is not None:
                recorder.persistence_worker.flush(timeout=2.0)
            if len(_read_jsonl(storage.download_manifest_path)) >= 2:
                break
            time.sleep(0.2)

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
    dl_rows = _read_jsonl(storage.download_manifest_path)
    assert len(dl_rows) >= 1, "Expected /fail-download record"
    fail_rows = [r for r in dl_rows if r["url"].endswith("/fail-download")]
    assert len(fail_rows) == 1
    assert fail_rows[0]["success"] is False
    assert fail_rows[0]["path"] is None
    assert fail_rows[0]["status"] in ("FAILED", "CANCELLED")
    assert fail_rows[0]["error"]

    cancel_rows = [r for r in dl_rows if r["url"].endswith("/slow-cancel")]
    assert len(cancel_rows) == 1
    assert cancel_rows[0]["success"] is False
    assert cancel_rows[0]["path"] is None
    assert cancel_rows[0]["status"] == "CANCELLED"
    assert cancel_rows[0]["error"]

    assert list(Path(storage.downloads_dir).glob("*")) == []


@pytest.mark.integration
def test_download_main_chrome_cdp_honesty(tmp_path, monkeypatch, caplog):
    from playwright.sync_api import sync_playwright

    # Host an isolated headless Chromium with CDP enabled via Playwright's own
    # launch_persistent_context so Windows paths with spaces / ACLs never pop a
    # native "Failed To Create Data Directory" GUI dialog.
    chrome_ud = str(tmp_path / "chrome_cdp_profile")
    os.makedirs(chrome_ud, exist_ok=True)
    cdp_port = _pick_free_port()
    host_ready = threading.Event()
    host_stop = threading.Event()
    host_error = []

    def _run_cdp_host():
        try:
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    chrome_ud,
                    headless=True,
                    args=[f"--remote-debugging-port={cdp_port}", "--disable-gpu"],
                )
                try:
                    host_ready.set()
                    while not host_stop.is_set():
                        host_stop.wait(0.1)
                finally:
                    ctx.close()
        except Exception as exc:
            host_error.append(exc)
            host_ready.set()

    host_thread = threading.Thread(target=_run_cdp_host, daemon=True)
    host_thread.start()

    server = ThreadingHTTPServer(("127.0.0.1", 0), _DownloadTestHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cap_root = str(tmp_path / "captures")
    os.makedirs(cap_root, exist_ok=True)
    cfg = AppConfig(
        output_dir=cap_root,
        headless=True,
        browser_mode="main_chrome",
        extension_path="",
        user_data_dir=chrome_ud,
        enable_dom_snapshots=False,
        enable_interactions=False,
    )
    monkeypatch.setenv("BROWSER_RECORDER_CHROME_USER_DATA_DIR", chrome_ud)
    monkeypatch.setenv("BROWSER_RECORDER_DEBUG_WAIT_SECONDS", "15")
    orig_cdp = config_mod.config.enable_cdp
    orig_int = config_mod.config.enable_interactions
    config_mod.config.enable_cdp = True
    config_mod.config.enable_interactions = False

    try:
        assert host_ready.wait(timeout=15.0), "CDP host Chromium did not start"
        assert not host_error, f"CDP host Chromium failed: {host_error[0]}"
        dap = Path(chrome_ud) / "DevToolsActivePort"
        dap_deadline = time.monotonic() + 10.0
        while time.monotonic() < dap_deadline and not dap.is_file():
            time.sleep(0.1)
        assert dap.is_file(), "DevToolsActivePort did not appear for CDP host Chromium"

        storage = StorageManager(cap_root, cfg=cfg)
        ctrl_q: queue.Queue = queue.Queue(maxsize=256)
        recorder = NetworkRecorder(storage, None, cfg=cfg)
        bm = bm_mod.BrowserManager(
            recorder,
            ctrl_q,
            start_url=f"http://127.0.0.1:{port}/page",
            browser_mode="main_chrome",
            cfg=cfg,
        )
        recorder.start_recording()
        with caplog.at_level("WARNING"):
            bm.start()
            assert _wait_for_ready(ctrl_q, bm), "main_chrome BrowserManager did not reach READY"
            time.sleep(1.5)
            bm.command_queue.put({"action": "evaluate", "js": "window.__startDl()"}, timeout=2.0)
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
        config_mod.config.enable_cdp = orig_cdp
        config_mod.config.enable_interactions = orig_int
        server.shutdown()
        server.server_close()
        host_stop.set()
        host_thread.join(timeout=10.0)

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["downloads"] == "unsupported_main_chrome_no_defaults"
    assert any("no_defaults" in rec.message for rec in caplog.records)
    dl_rows = _read_jsonl(storage.download_manifest_path)
    assert all(r["success"] is False for r in dl_rows)
