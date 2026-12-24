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
    assert session["capabilities"]["shadow_dom"] == "disabled"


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
            dl_deadline = time.monotonic() + 6.0
            while time.monotonic() < dl_deadline:
                if _read_jsonl(storage.download_manifest_path):
                    break
                time.sleep(0.1)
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
    assert session["capabilities"]["downloads"] == "supported_cdp_behavior"
    dl_rows = _read_jsonl(storage.download_manifest_path)
    assert len(dl_rows) == 1
    assert dl_rows[0]["success"] is True
    assert dl_rows[0]["status"] == "COMPLETED"
    assert dl_rows[0]["capture_mode"] == "main_chrome"
    assert dl_rows[0]["path"].startswith("downloads/dl-") and dl_rows[0]["path"].endswith(".txt")
    assert dl_rows[0]["sha256"] == _SLOW_SHA256
    assert (Path(storage.capture_dir) / dl_rows[0]["path"]).read_bytes() == _SLOW_PAYLOAD
    assert not (Path(storage.capture_dir) / "downloads" / ".cdp_staging").exists()


# ---------------------------------------------------------------------------
# Task 3: Bounded grace-window reconciliation for CDP-only records (REC-11)
# ---------------------------------------------------------------------------

def _attach_cdp_req(recorder: NetworkRecorder, req_id: str, url: str, method: str = "GET", page_id: str = "page-001"):
    event = {
        "requestId": req_id,
        "frameId": "frame-001",
        "type": "Fetch",
        "request": {"url": url, "method": method, "headers": {"Accept": "*/*"}},
        "initiator": {"type": "script"},
    }
    recorder.attach_cdp_request(url, method, req_id, {"type": "script"}, event, page_id)


def _attach_cdp_resp(
    recorder: NetworkRecorder,
    req_id: str,
    *,
    status: int = 200,
    status_text: str = "OK",
    headers=None,
    mime_type: str = "application/json",
    timing=None,
):
    resp = {
        "status": status,
        "statusText": status_text,
        "headers": headers if headers is not None else {"Content-Type": mime_type},
        "mimeType": mime_type,
    }
    if timing is not None:
        resp["timing"] = timing
    recorder.attach_cdp_response({"requestId": req_id, "response": resp})


@pytest.mark.unit
def test_cdp_only_reconcile_waits_for_grace_window(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=0.5)
    recorder.start_recording()

    _attach_cdp_req(recorder, "cdp-1", "http://127.0.0.1/bg.json")
    _attach_cdp_resp(
        recorder,
        "cdp-1",
        status=200,
        status_text="OK",
        headers={"X-Test": "1", "Content-Type": "application/json"},
        mime_type="application/json",
        timing=None,
    )
    recorder.attach_cdp_loading_finished("cdp-1", error=None, encoded_data_length=None)

    assert "cdp-1" in recorder.pending_cdp
    fin_ts = recorder.pending_cdp["cdp-1"].loading_finished_monotonic
    assert fin_ts is not None

    # Before grace window elapses
    assert recorder.reconcile_cdp_only(now=fin_ts + 0.1) == 0
    assert "cdp-1" in recorder.pending_cdp

    # After grace window elapses
    assert recorder.reconcile_cdp_only(now=fin_ts + 0.6) == 1
    assert "cdp-1" not in recorder.pending_cdp
    assert "cdp-1" not in recorder._cdp_encoded_lengths
    assert recorder.counters["duplicate_finalizations"] == 0

    assert recorder.persistence_worker.flush(timeout=5.0)
    rows = _read_jsonl(storage.manifest_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "cdp-1"
    assert row["correlation_state"] == "CDP_ONLY_UNCORRELATED"
    assert row["status"] == 200
    assert row["status_text"] == "OK"
    assert row["response_headers"] == {"X-Test": "1", "Content-Type": "application/json"}
    assert row["content_type"] == "application/json"
    assert row["completed"] is True
    assert row["error"] is None
    assert row["body_status"] == "UNAVAILABLE"


@pytest.mark.unit
def test_cdp_only_reconcile_not_applicable_body_for_204_and_head(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=0.1)
    recorder.start_recording()

    _attach_cdp_req(recorder, "cdp-204", "http://127.0.0.1/empty", method="GET")
    _attach_cdp_resp(recorder, "cdp-204", status=204, status_text="No Content", headers={}, mime_type="")
    recorder.attach_cdp_loading_finished("cdp-204", error=None, encoded_data_length=0)

    _attach_cdp_req(recorder, "cdp-head", "http://127.0.0.1/head", method="HEAD")
    _attach_cdp_resp(recorder, "cdp-head", status=200, status_text="OK", headers={}, mime_type="text/plain")
    recorder.attach_cdp_loading_finished("cdp-head", error=None, encoded_data_length=0)

    reconciled = recorder.reconcile_cdp_only(force=True)
    assert reconciled == 2
    assert recorder.persistence_worker.flush(timeout=5.0)
    rows = {r["id"]: r for r in _read_jsonl(storage.manifest_path)}
    assert rows["cdp-204"]["body_status"] == "NOT_APPLICABLE"
    assert rows["cdp-head"]["body_status"] == "NOT_APPLICABLE"


@pytest.mark.unit
def test_cdp_only_reconcile_max_batch_bounds_work(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=0.05)
    recorder.start_recording()

    for i in range(5):
        rid = f"cdp-b-{i}"
        _attach_cdp_req(recorder, rid, f"http://127.0.0.1/item/{i}")
        _attach_cdp_resp(recorder, rid, status=200)
        recorder.attach_cdp_loading_finished(rid, error=None, encoded_data_length=12)

    now = time.monotonic() + 1.0
    assert recorder.reconcile_cdp_only(now=now, max_batch=2) == 2
    assert len(recorder.pending_cdp) == 3
    assert recorder.reconcile_cdp_only(now=now, max_batch=2) == 2
    assert len(recorder.pending_cdp) == 1
    assert recorder.reconcile_cdp_only(now=now, max_batch=2) == 1
    assert len(recorder.pending_cdp) == 0


@pytest.mark.unit
def test_cdp_only_reconcile_on_page_close_preserves_completed_and_drops_incomplete(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=60.0)
    recorder.start_recording()

    _attach_cdp_req(recorder, "cdp-done", "http://127.0.0.1/done", page_id="page-001")
    _attach_cdp_resp(recorder, "cdp-done", status=200, mime_type="text/plain")
    recorder.attach_cdp_loading_finished("cdp-done", error=None, encoded_data_length=10)

    _attach_cdp_req(recorder, "cdp-open", "http://127.0.0.1/open", page_id="page-001")
    _attach_cdp_resp(recorder, "cdp-open", status=200, mime_type="text/plain")
    # loading_finished intentionally NOT called

    recorder.handle_page_close("page-001")
    assert recorder.pending_cdp == {}
    assert recorder.persistence_worker.flush(timeout=5.0)
    rows = _read_jsonl(storage.manifest_path)
    assert len(rows) == 1
    assert rows[0]["id"] == "cdp-done"
    assert rows[0]["correlation_state"] == "CDP_ONLY_UNCORRELATED"
    assert rows[0]["error"] is None
    assert rows[0]["status"] == 200


@pytest.mark.unit
def test_cdp_only_reconcile_on_seal_and_flush(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=60.0)
    recorder.start_recording()

    _attach_cdp_req(recorder, "cdp-fin", "http://127.0.0.1/fin")
    _attach_cdp_resp(recorder, "cdp-fin", status=200, mime_type="application/json")
    recorder.attach_cdp_loading_finished("cdp-fin", error=None, encoded_data_length=25)

    _attach_cdp_req(recorder, "cdp-inc", "http://127.0.0.1/inc")
    _attach_cdp_resp(recorder, "cdp-inc", status=200, mime_type="application/json")

    recorder.begin_drain()
    recorder.seal_and_flush()

    rows = {r["id"]: r for r in _read_jsonl(storage.manifest_path)}
    assert rows["cdp-fin"]["correlation_state"] == "CDP_ONLY_UNCORRELATED"
    assert rows["cdp-fin"]["error"] is None
    assert rows["cdp-fin"]["status"] == 200
    assert rows["cdp-inc"]["error"] == "INCOMPLETE (CDP-only: no Playwright event observed)"


@pytest.mark.unit
def test_cdp_only_reconcile_cleans_timing_fp_and_not_failure_state(tmp_path):
    from replay.matcher import _FAILURE_STATES

    assert "CDP_ONLY_UNCORRELATED" not in _FAILURE_STATES

    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=0.05)
    recorder.start_recording()

    timing = {
        "requestTime": 100.0,
        "dnsStart": 1.0,
        "dnsEnd": 2.0,
        "connectStart": 2.0,
        "connectEnd": 5.0,
        "sslStart": -1,
        "sslEnd": -1,
        "sendStart": 6.0,
        "sendEnd": 7.0,
        "receiveHeadersEnd": 20.0,
    }
    _attach_cdp_req(recorder, "cdp-fp", "http://127.0.0.1/fp")
    _attach_cdp_resp(recorder, "cdp-fp", status=200, timing=timing)
    fp = recorder.pending_cdp["cdp-fp"].fp
    assert fp is not None
    assert "cdp-fp" in recorder.cdp_timing_fps[fp]

    recorder.attach_cdp_loading_finished("cdp-fp", error=None, encoded_data_length=42)
    assert recorder.reconcile_cdp_only(force=True) == 1
    assert fp not in recorder.cdp_timing_fps
    assert "cdp-fp" not in recorder.pending_cdp
    assert "cdp-fp" not in recorder._cdp_encoded_lengths


@pytest.mark.unit
def test_h01_download_save_as_outliving_session_does_not_leak_to_session_2(tmp_path):
    """H-01: download_finalize routes strictly to originating session's worker/storage."""
    cfg_a = AppConfig(output_dir=str(tmp_path / "sess_a"))
    cfg_b = AppConfig(output_dir=str(tmp_path / "sess_b"))
    storage_a = StorageManager(cfg_a.output_dir, cfg=cfg_a)
    storage_b = StorageManager(cfg_b.output_dir, cfg=cfg_b)
    recorder = NetworkRecorder(storage_a, None, cfg=cfg_a)
    recorder.start_recording()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), cfg=cfg_a)

    class _CrossSessionDownload:
        url = "http://127.0.0.1/file.bin"
        suggested_filename = "file.bin"
        page = None

        def save_as(self, dest):
            # Simulate Stop Session A -> Start Session B mid-download.
            Path(dest).write_bytes(b"session-a-bytes")
            recorder.seal_and_flush()
            recorder.prepare_next_session(storage_b)
            recorder.start_recording()

        def failure(self):
            return None

        def delete(self):
            pass

    try:
        bm._handle_download("page-001", _CrossSessionDownload())
    finally:
        recorder.seal_and_flush()
        storage_a.finalize()
        storage_b.finalize()

    assert not (Path(storage_b.capture_dir) / "downloads.jsonl").exists()
    assert list((Path(storage_b.capture_dir) / "downloads").iterdir()) == []
    assert list((Path(storage_a.capture_dir) / "downloads").glob("*.tmp")) == []


@pytest.mark.unit
def test_h02_apply_capabilities_persists_across_sessions(tmp_path):
    """H-02: main_chrome capability override applies to Session 2+ StorageManagers."""
    cfg = AppConfig(output_dir=str(tmp_path / "cap_out"), enable_dom_snapshots=False)
    storage_1 = StorageManager(cfg.output_dir, cfg=cfg)
    storage_2 = StorageManager(str(tmp_path / "cap_out_2"), cfg=cfg)
    recorder = NetworkRecorder(storage_1, None, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, queue.Queue(maxsize=16), cfg=cfg)
    bm._cdp_attached = True
    bm.apply_capabilities(storage_2)
    assert storage_2.capabilities["downloads"] == "unsupported_main_chrome_no_defaults"
    assert storage_2.capabilities["shadow_dom"] == "disabled"
    storage_1.finalize()
    storage_2.finalize()


@pytest.mark.unit
def test_h03_reconcile_cdp_only_defers_when_matching_pw_pending(tmp_path):
    """H-03: non-forced reconcile skips completed CDP record while matching PW is pending."""
    from network_recorder import PendingPWRecord

    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=0.0)
    recorder.start_recording()

    _attach_cdp_req(recorder, "cdp-delay", "http://127.0.0.1/slow")
    _attach_cdp_resp(recorder, "cdp-delay", status=200)
    recorder.attach_cdp_loading_finished("cdp-delay", error=None, encoded_data_length=10)
    recorder.pending_pw["pw-delay"] = PendingPWRecord(
        pw_id="pw-delay",
        page_id="page-001",
        pw_frame=None,
        url="http://127.0.0.1/slow",
        method="GET",
        request_headers={},
        resource_type="xhr",
        frame_url="http://127.0.0.1/",
        request_cookies=[],
        post_data=None,
        post_data_file=None,
        request_time="2026-12-23T00:00:00",
        request_obj=None,
    )

    assert recorder.reconcile_cdp_only(force=False) == 0
    assert "cdp-delay" in recorder.pending_cdp

    # Once PW counterpart clears, reconciliation proceeds.
    recorder.pending_pw.clear()
    assert recorder.reconcile_cdp_only(force=False) == 1
    recorder.seal_and_flush()
    storage.finalize()


@pytest.mark.unit
def test_m01_cdp_only_unknown_status_is_unavailable_not_not_applicable(tmp_path):
    """M-01: completed CDP-only GET with response_status=None uses UNAVAILABLE."""
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg, cdp_only_grace_sec=0.0)
    recorder.start_recording()
    _attach_cdp_req(recorder, "cdp-nostatus", "http://127.0.0.1/nostatus")
    recorder.attach_cdp_loading_finished("cdp-nostatus", error=None, encoded_data_length=12)
    txn = recorder._build_cdp_only_txn(recorder.pending_cdp["cdp-nostatus"], finalized=False)
    assert txn.body_status == "UNAVAILABLE"
    recorder.seal_and_flush()
    storage.finalize()


@pytest.mark.unit
def test_m02_handle_page_close_and_seal_register_recorded_hosts_and_ui_event(tmp_path):
    """M-02: page close and seal register hosts and emit UI COMPLETED for CDP-only txns."""
    ui_q: queue.Queue = queue.Queue(maxsize=16)
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, ui_q, cfg=cfg, cdp_only_grace_sec=60.0)
    recorder.start_recording()

    _attach_cdp_req(recorder, "cdp-close", "http://close-host.example/a", page_id="page-001")
    _attach_cdp_resp(recorder, "cdp-close", status=200)
    recorder.attach_cdp_loading_finished("cdp-close", error=None, encoded_data_length=5)
    recorder.handle_page_close("page-001")
    assert "close-host.example" in recorder.recorded_hosts
    events = []
    while not ui_q.empty():
        events.append(ui_q.get_nowait())
    assert any(e.type == "COMPLETED" and e.transaction.id == "cdp-close" for e in events)

    _attach_cdp_req(recorder, "cdp-seal", "http://seal-host.example/b", page_id="page-002")
    _attach_cdp_resp(recorder, "cdp-seal", status=200)
    recorder.attach_cdp_loading_finished("cdp-seal", error=None, encoded_data_length=5)
    recorder.seal_and_flush()
    # seal_and_flush() clears recorded_hosts at end of session per REC-12,
    # and persists the completed CDP-only transaction cleanly.
    assert recorder.recorded_hosts == set()
    rows = [
        json.loads(line)
        for line in (Path(storage.capture_dir) / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_id = {r["id"]: r for r in rows}
    assert by_id["cdp-close"]["correlation_state"] == "CDP_ONLY_UNCORRELATED"
    assert by_id["cdp-seal"]["correlation_state"] == "CDP_ONLY_UNCORRELATED"
    storage.finalize()


@pytest.mark.unit
def test_m04_cdp_timing_fps_cleaned_on_overwrite_and_error(tmp_path):
    """M-04: reassigning fp or failing a pending CDP request removes old fp entries."""
    cfg = AppConfig(output_dir=str(tmp_path))
    storage = StorageManager(str(tmp_path), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    recorder.start_recording()

    t1 = {
        "requestTime": 1.0, "dnsStart": 1.0, "dnsEnd": 2.0,
        "connectStart": 2.0, "connectEnd": 3.0, "sslStart": -1, "sslEnd": -1,
        "sendStart": 4.0, "sendEnd": 5.0, "receiveHeadersEnd": 6.0,
    }
    t2 = {**t1, "receiveHeadersEnd": 99.0}
    _attach_cdp_req(recorder, "cdp-ow", "http://127.0.0.1/ow")
    _attach_cdp_resp(recorder, "cdp-ow", status=200, timing=t1)
    fp1 = recorder.pending_cdp["cdp-ow"].fp
    _attach_cdp_resp(recorder, "cdp-ow", status=200, timing=t2)
    fp2 = recorder.pending_cdp["cdp-ow"].fp
    assert fp1 != fp2
    assert fp1 not in recorder.cdp_timing_fps
    assert "cdp-ow" in recorder.cdp_timing_fps[fp2]

    recorder.attach_cdp_loading_finished("cdp-ow", error="net::ERR_FAILED")
    assert fp2 not in recorder.cdp_timing_fps
    recorder.seal_and_flush()
    storage.finalize()
