"""Unit and isolated Chromium integration tests for main_chrome CDP downloads (DWN-01, DWN-02)."""

import hashlib
import json
import os
import queue
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import browser_manager as bm_mod
from config import AppConfig
from network_recorder import NetworkRecorder, finalize_capture_session
from persistence_worker import PersistenceWorker, SubmitResult
from storage import StorageManager


def _read_jsonl(path: str):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


class _FakeCDPSession:
    def __init__(self, *, fail_send=None, fail_cancel=None, fail_default=None, fail_detach=None):
        self.commands = []
        self.listeners = {}
        self.removed = []
        self.detached = False
        self._fail_send = fail_send
        self._fail_cancel = fail_cancel
        self._fail_default = fail_default
        self._fail_detach = fail_detach

    def on(self, event_name, handler):
        self.listeners.setdefault(event_name, []).append(handler)

    def remove_listener(self, event_name, handler):
        self.removed.append((event_name, handler))
        handlers = self.listeners.get(event_name, [])
        if handler in handlers:
            handlers.remove(handler)

    def send(self, method, params=None):
        self.commands.append((method, dict(params or {})))
        if method == "Browser.setDownloadBehavior":
            behavior = (params or {}).get("behavior")
            if behavior == "allowAndName" and self._fail_send is not None:
                raise self._fail_send
            if behavior == "default" and self._fail_default is not None:
                raise self._fail_default
        if method == "Browser.cancelDownload" and self._fail_cancel is not None:
            raise self._fail_cancel
        return {}

    def detach(self):
        self.detached = True
        if self._fail_detach is not None:
            raise self._fail_detach

    def emit(self, event_name, payload):
        for handler in list(self.listeners.get(event_name, [])):
            handler(payload)


class _FakeBrowser:
    def __init__(self, session=None, *, expose_session=True, contexts=None):
        self._session = session
        self._expose_session = expose_session
        self.contexts = contexts if contexts is not None else [object()]
        if expose_session:
            self.new_browser_cdp_session = self._new_browser_cdp_session

    def _new_browser_cdp_session(self):
        return self._session

    def close(self):
        return None


class _FakeDownload:
    def __init__(self, url="http://127.0.0.1/file.txt", suggested_filename="file.txt"):
        self.url = url
        self.suggested_filename = suggested_filename
        self.page = None

    def save_as(self, path):
        raise AssertionError("Playwright save_as must not be called in main_chrome mode")


def _drain_sync_submit(recorder: NetworkRecorder, storage: StorageManager):
    """Execute submitted download tasks synchronously against StorageManager."""
    submitted = []

    def _submit(task):
        submitted.append(task)
        if task.kind == "download_finalize":
            record, temp_abs, rel_path = task.payload
            storage.finalize_download_file(record, temp_abs, rel_path)
        elif task.kind == "download":
            storage.save_download_record(task.payload)
        return SubmitResult(accepted=True)

    recorder.submit_storage_task = _submit
    return submitted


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


@pytest.mark.unit
def test_cdp_download_enable_accept_and_complete_no_duplicate(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path / "cap"), enable_cdp=True, max_resource_size=1024 * 1024)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    worker = PersistenceWorker(storage)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=worker)
    submitted = _drain_sync_submit(recorder, storage)
    recorder.start_recording()

    session = _FakeCDPSession()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)
    bm._page_frame_ids["page-001"] = {"frame-abc"}

    assert bm._enable_cdp_downloads(storage=storage) is True
    assert bm._cdp_download_capture_active is True
    assert storage.capabilities["downloads"] == "supported_cdp_behavior"

    # Verify setDownloadBehavior used allowAndName and .cdp_staging
    staging_dir = os.path.join(storage.downloads_dir, ".cdp_staging")
    assert session.commands[0] == (
        "Browser.setDownloadBehavior",
        {
            "behavior": "allowAndName",
            "downloadPath": staging_dir,
            "eventsEnabled": True,
        },
    )

    # Playwright _handle_download fallback must be skipped while CDP capture is active
    bm._handle_download("page-001", _FakeDownload("http://127.0.0.1/evil.txt", "../../evil-name.txt"))
    assert submitted == []

    # Simulate CDP downloadWillBegin + staged file + downloadProgress(completed)
    guid = "guid-accept-0001"
    payload = b"hello main_chrome cdp download!"
    expected_sha = hashlib.sha256(payload).hexdigest()
    session.emit(
        "Browser.downloadWillBegin",
        {
            "frameId": "frame-abc",
            "guid": guid,
            "url": "http://127.0.0.1/files/report?token=secret123",
            "suggestedFilename": "../../evil-name.txt",
        },
    )
    staging_file = Path(staging_dir) / guid
    staging_file.write_bytes(payload)
    session.emit(
        "Browser.downloadProgress",
        {
            "guid": guid,
            "totalBytes": len(payload),
            "receivedBytes": len(payload),
            "state": "completed",
            "filePath": str(tmp_path / "untrusted_override.txt"),
        },
    )

    # Disable cleans up staging directory and restores default download behavior
    bm._disable_cdp_downloads()
    assert ("Browser.setDownloadBehavior", {"behavior": "default"}) in session.commands
    assert session.detached is True
    assert not Path(staging_dir).exists()

    storage.finalize()
    rows = _read_jsonl(storage.download_manifest_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["success"] is True
    assert row["status"] == "COMPLETED"
    assert row["capture_mode"] == "main_chrome"
    assert row["page_id"] == "page-001"
    assert row["frame_id"] == "frame-abc"
    assert row["url"] == "http://127.0.0.1/files/report?token=secret123"
    assert row["suggested_filename"] == "../../evil-name.txt"
    assert row["path"] == "downloads/dl-000001.txt"
    assert "evil-name" not in row["path"]
    assert row["sha256"] == expected_sha
    assert row["size"] == len(payload)
    assert (Path(storage.capture_dir) / row["path"]).read_bytes() == payload


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["rejected", "unavailable"])
def test_cdp_download_enable_rejected_fallback_and_unavailable(tmp_path, caplog, mode):
    cfg = AppConfig(output_dir=str(tmp_path / f"cap_{mode}"), enable_cdp=True)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    worker = PersistenceWorker(storage)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=worker)
    _drain_sync_submit(recorder, storage)
    recorder.start_recording()

    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    bm._cdp_attached = True
    if mode == "rejected":
        session = _FakeCDPSession(fail_send=RuntimeError("denied"))
        bm.browser = _FakeBrowser(session=session, expose_session=True)
    else:
        bm.browser = _FakeBrowser(expose_session=False)

    with caplog.at_level("WARNING"):
        enabled = bm._enable_cdp_downloads(storage=storage)

    assert enabled is False
    assert bm._cdp_download_capture_active is False
    assert storage.capabilities["downloads"] == "unsupported_main_chrome_no_defaults"
    assert any("no_defaults" in rec.message for rec in caplog.records)
    assert not (Path(storage.downloads_dir) / ".cdp_staging").exists()

    # Fallback UNSUPPORTED_CDP_MODE row must remain intact
    bm._handle_download("page-001", _FakeDownload("http://127.0.0.1/a.pdf", "a.pdf"))
    storage.finalize()
    rows = _read_jsonl(storage.download_manifest_path)
    assert len(rows) == 1
    assert rows[0]["status"] == "UNSUPPORTED_CDP_MODE"
    assert rows[0]["success"] is False
    assert rows[0]["capture_mode"] == "main_chrome"


@pytest.mark.unit
@pytest.mark.parametrize("field", ["totalBytes", "receivedBytes"])
def test_cdp_download_oversize_in_flight_cancels_and_dedups_canceled(tmp_path, field):
    cfg = AppConfig(output_dir=str(tmp_path / f"cap_{field}"), enable_cdp=True, max_resource_size=100)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    worker = PersistenceWorker(storage)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=worker)
    _drain_sync_submit(recorder, storage)
    recorder.start_recording()

    session = _FakeCDPSession()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)
    assert bm._enable_cdp_downloads(storage=storage) is True

    guid = f"guid-oversize-{field}"
    staging_path = Path(storage.downloads_dir) / ".cdp_staging" / guid
    session.emit(
        "Browser.downloadWillBegin",
        {
            "frameId": "f1",
            "guid": guid,
            "url": "http://127.0.0.1/big.bin",
            "suggestedFilename": "big.bin",
        },
    )
    staging_path.write_bytes(b"X" * 50)
    progress = {
        "guid": guid,
        "totalBytes": 101 if field == "totalBytes" else 50,
        "receivedBytes": 101 if field == "receivedBytes" else 50,
        "state": "inProgress",
    }
    session.emit("Browser.downloadProgress", progress)
    # Subsequent canceled progress event must NOT emit a duplicate row
    session.emit(
        "Browser.downloadProgress",
        {"guid": guid, "totalBytes": 101, "receivedBytes": 50, "state": "canceled"},
    )

    assert ("Browser.cancelDownload", {"guid": guid}) in session.commands
    assert not staging_path.exists()

    bm._disable_cdp_downloads()
    storage.finalize()
    rows = _read_jsonl(storage.download_manifest_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "SKIPPED_TOO_LARGE"
    assert row["truncated"] is True
    assert row["success"] is False
    assert row["path"] is None
    assert row["sha256"] is None
    assert row["size"] == 101


@pytest.mark.unit
def test_cdp_download_stop_cancels_inflight_and_swallows_closed_browser(tmp_path):
    cfg = AppConfig(output_dir=str(tmp_path / "cap"), enable_cdp=True, max_resource_size=1024 * 1024)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    worker = PersistenceWorker(storage)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=worker)
    _drain_sync_submit(recorder, storage)
    recorder.start_recording()

    session = _FakeCDPSession(
        fail_cancel=RuntimeError("Target closed"),
        fail_default=RuntimeError("Browser closed"),
        fail_detach=RuntimeError("Session closed"),
    )
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)
    assert bm._enable_cdp_downloads(storage=storage) is True

    guid = "guid-inflight-stop"
    staging_dir = Path(storage.downloads_dir) / ".cdp_staging"
    partial = staging_dir / guid
    session.emit(
        "Browser.downloadWillBegin",
        {
            "frameId": "f1",
            "guid": guid,
            "url": "http://127.0.0.1/slow.zip",
            "suggestedFilename": "slow.zip",
        },
    )
    partial.write_bytes(b"partial-bytes")

    # Must cancel via snapshotted session, clean up staging dir, and swallow closed-browser errors
    bm._disable_cdp_downloads()

    assert ("Browser.cancelDownload", {"guid": guid}) in session.commands
    assert ("Browser.setDownloadBehavior", {"behavior": "default"}) in session.commands
    assert session.detached is True
    assert not partial.exists()
    assert not staging_dir.exists()

    storage.finalize()
    rows = _read_jsonl(storage.download_manifest_path)
    assert len(rows) == 1
    assert rows[0]["status"] == "CANCELLED"
    assert rows[0]["success"] is False
    assert rows[0]["path"] is None
    assert rows[0]["sha256"] is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_guid",
    ["", None, ".", "..", "../escape", "sub/file", "sub\\file", "bad\x00guid", "C:evil"],
)
def test_cdp_download_guid_traversal_and_symlink_rejection(tmp_path, bad_guid):
    cfg = AppConfig(output_dir=str(tmp_path / "cap"), enable_cdp=True)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    worker = PersistenceWorker(storage)
    recorder = NetworkRecorder(storage, None, cfg=cfg, persistence_worker=worker)
    _drain_sync_submit(recorder, storage)
    recorder.start_recording()

    session = _FakeCDPSession()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)
    assert bm._enable_cdp_downloads(storage=storage) is True

    staging_dir = os.path.join(storage.downloads_dir, ".cdp_staging")
    assert bm._resolve_cdp_staging_path(bad_guid, staging_dir) is None
    session.emit(
        "Browser.downloadWillBegin",
        {
            "frameId": "f1",
            "guid": bad_guid,
            "url": "http://127.0.0.1/evil.bin",
            "suggestedFilename": "evil.bin",
        },
    )
    assert bm._cdp_downloads_inflight == {}
    assert _read_jsonl(storage.download_manifest_path) == []

    bm._disable_cdp_downloads()
    storage.finalize()


@pytest.mark.unit
def test_cdp_download_guid_symlink_rejection(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"outside-secret")
    staging_dir = tmp_path / "downloads" / ".cdp_staging"
    staging_dir.mkdir(parents=True)
    link_path = staging_dir / "guid-symlink"
    try:
        os.symlink(str(outside), str(link_path))
    except OSError as exc:
        pytest.skip(f"Symlink creation unavailable in this environment: {exc}")

    cfg = AppConfig(output_dir=str(tmp_path / "cap"), enable_cdp=True)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    assert bm._resolve_cdp_staging_path("guid-symlink", str(staging_dir)) is None
    storage.finalize()


@pytest.mark.unit
def test_cdp_download_session_isolation_across_stop_start(tmp_path):
    cfg_a = AppConfig(output_dir=str(tmp_path / "cap_a"), enable_cdp=True, max_resource_size=1024 * 1024)
    cfg_b = AppConfig(output_dir=str(tmp_path / "cap_b"), enable_cdp=True, max_resource_size=1024 * 1024)
    os.makedirs(cfg_a.output_dir, exist_ok=True)
    os.makedirs(cfg_b.output_dir, exist_ok=True)
    storage_a = StorageManager(cfg_a.output_dir, cfg=cfg_a)
    storage_b = StorageManager(cfg_b.output_dir, cfg=cfg_b)
    worker_a = PersistenceWorker(storage_a)
    worker_b = PersistenceWorker(storage_b)
    worker_a.start()
    worker_b.start()

    recorder = NetworkRecorder(storage_a, None, cfg=cfg_a, persistence_worker=worker_a)
    recorder.start_recording()

    session = _FakeCDPSession()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg_a)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)
    assert bm._enable_cdp_downloads(storage=storage_a) is True

    guid_a = "guid-session-a"
    payload_a = b"session-A-only-payload"
    expected_sha = hashlib.sha256(payload_a).hexdigest()
    staging_a = Path(storage_a.downloads_dir) / ".cdp_staging"
    session.emit(
        "Browser.downloadWillBegin",
        {
            "frameId": "f1",
            "guid": guid_a,
            "url": "http://127.0.0.1/a.txt",
            "suggestedFilename": "a.txt",
        },
    )
    (staging_a / guid_a).write_bytes(payload_a)

    # Transition recorder's active storage/worker to Session B while Session A's
    # download is still in flight and worker_a is still accepting tasks.
    with recorder.lock:
        recorder.storage = storage_b
        recorder.persistence_worker = worker_b

    # A late downloadWillBegin still bound to Session A must be ignored
    session.emit(
        "Browser.downloadWillBegin",
        {
            "frameId": "f1",
            "guid": "guid-late-after-transition",
            "url": "http://127.0.0.1/late.txt",
            "suggestedFilename": "late.txt",
        },
    )
    assert "guid-late-after-transition" not in bm._cdp_downloads_inflight

    # Session A's completed progress must route strictly into Session A
    session.emit(
        "Browser.downloadProgress",
        {
            "guid": guid_a,
            "totalBytes": len(payload_a),
            "receivedBytes": len(payload_a),
            "state": "completed",
        },
    )

    bm._disable_cdp_downloads()
    assert worker_a.drain_and_stop(timeout=5.0) is True
    assert worker_b.drain_and_stop(timeout=5.0) is True
    storage_a.finalize()
    storage_b.finalize()

    rows_a = _read_jsonl(storage_a.download_manifest_path)
    assert len(rows_a) == 1
    assert rows_a[0]["status"] == "COMPLETED"
    assert rows_a[0]["success"] is True
    assert rows_a[0]["sha256"] == expected_sha
    assert (Path(storage_a.capture_dir) / rows_a[0]["path"]).read_bytes() == payload_a

    assert not Path(storage_b.download_manifest_path).exists()
    assert list(Path(storage_b.downloads_dir).iterdir()) == []


@pytest.mark.unit
def test_apply_capabilities_off_thread_enqueues_enable_command(tmp_path, monkeypatch):
    cfg = AppConfig(output_dir=str(tmp_path / "cap"), enable_cdp=True)
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage_1 = StorageManager(cfg.output_dir, cfg=cfg)
    storage_2 = StorageManager(str(tmp_path / "cap_2"), cfg=cfg)
    recorder = NetworkRecorder(storage_1, None, cfg=cfg)

    session = _FakeCDPSession()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)
    monkeypatch.setattr(bm, "is_alive", lambda: True)

    bm.apply_capabilities(storage_2)

    assert session.commands == []
    cmd = bm.command_queue.get_nowait()
    assert cmd == {"action": "enable_cdp_downloads", "storage": storage_2}
    storage_1.finalize()
    storage_2.finalize()


@pytest.mark.unit
def test_cdp_download_deferred_while_idle_before_start(tmp_path, monkeypatch, caplog):
    cfg = AppConfig(output_dir=str(tmp_path / "cap"), enable_cdp=True, browser_mode="main_chrome")
    os.makedirs(cfg.output_dir, exist_ok=True)
    storage = StorageManager(cfg.output_dir, cfg=cfg)
    # Recorder stays IDLE (can_admit_new() == False)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    assert recorder.can_admit_new() is False

    session = _FakeCDPSession()
    fake_browser = _FakeBrowser(session=session, contexts=[object()])

    class _FakeChromium:
        def connect_over_cdp(self, endpoint, no_defaults=True, timeout=60000):
            return fake_browser

    class _FakePlaywright:
        chromium = _FakeChromium()

    monkeypatch.setenv("BROWSER_RECORDER_CHROME_USER_DATA_DIR", str(tmp_path / "fake_ud"))
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg)
    monkeypatch.setattr(bm, "_wait_for_chrome_debug_endpoint", lambda: "ws://127.0.0.1:9222/devtools/browser/fake")

    with caplog.at_level("WARNING"):
        assert bm._connect_to_main_chrome(_FakePlaywright()) is True

    assert session.commands == []
    assert bm._cdp_download_capture_active is False
    assert not (Path(storage.downloads_dir) / ".cdp_staging").exists()
    assert not any("download file capture is unsupported" in rec.message for rec in caplog.records)
    storage.finalize()


@pytest.mark.unit
def test_cdp_download_enable_rejects_mismatched_storage(tmp_path):
    cfg_a = AppConfig(output_dir=str(tmp_path / "cap_a"), enable_cdp=True)
    cfg_b = AppConfig(output_dir=str(tmp_path / "cap_b"), enable_cdp=True)
    os.makedirs(cfg_a.output_dir, exist_ok=True)
    os.makedirs(cfg_b.output_dir, exist_ok=True)
    storage_a = StorageManager(cfg_a.output_dir, cfg=cfg_a)
    storage_b = StorageManager(cfg_b.output_dir, cfg=cfg_b)
    recorder = NetworkRecorder(storage_b, None, cfg=cfg_b)
    recorder.start_recording()

    session = _FakeCDPSession()
    bm = bm_mod.BrowserManager(recorder, queue.Queue(), browser_mode="main_chrome", cfg=cfg_b)
    bm._cdp_attached = True
    bm.browser = _FakeBrowser(session=session)

    assert bm._enable_cdp_downloads(storage=storage_a) is False
    assert bm._cdp_download_capture_active is False
    assert bm._cdp_download_storage_ref is None
    assert session.commands == []
    assert not (Path(storage_a.downloads_dir) / ".cdp_staging").exists()
    assert not (Path(storage_b.downloads_dir) / ".cdp_staging").exists()
    storage_a.finalize()
    storage_b.finalize()


@pytest.mark.integration
def test_main_chrome_cdp_real_chromium_remote_debugging_port_zero(tmp_path, monkeypatch):
    from playwright.sync_api import sync_playwright

    payload = b"isolated-chromium-cdp-download-payload-" * 32
    expected_sha = hashlib.sha256(payload).hexdigest()

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            if self.path == "/page":
                html = (
                    "<!DOCTYPE html><html><head><title>cdp-dl</title></head><body>"
                    "<a id='dl' href='/download'>Download</a>"
                    "</body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return

            if self.path == "/download":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Disposition", 'attachment; filename="../WindowsName.txt"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()

    tmp_ud = tmp_path / "isolated_chrome_ud"
    tmp_ud.mkdir(parents=True)
    host_ready = threading.Event()
    host_stop = threading.Event()
    host_error = []

    def _run_cdp_host():
        try:
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    str(tmp_ud),
                    headless=True,
                    args=["--remote-debugging-port=0", "--disable-gpu"],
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

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    cap_root = tmp_path / "captures"
    cap_root.mkdir(parents=True)
    cfg = AppConfig(
        output_dir=str(cap_root),
        headless=True,
        browser_mode="main_chrome",
        extension_path="",
        user_data_dir=str(tmp_ud),
        enable_cdp=True,
        enable_dom_snapshots=False,
        enable_interactions=False,
    )
    monkeypatch.setenv("BROWSER_RECORDER_CHROME_USER_DATA_DIR", str(tmp_ud))
    monkeypatch.setenv("BROWSER_RECORDER_DEBUG_WAIT_SECONDS", "15")

    try:
        assert host_ready.wait(timeout=15.0), "Isolated Chromium host did not start"
        assert not host_error, f"Isolated Chromium host failed: {host_error[0]}"
        dap = tmp_ud / "DevToolsActivePort"
        dap_deadline = time.monotonic() + 10.0
        while time.monotonic() < dap_deadline and not dap.is_file():
            time.sleep(0.1)
        assert dap.is_file(), "DevToolsActivePort did not appear for --remote-debugging-port=0"

        storage = StorageManager(str(cap_root), cfg=cfg)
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
        bm.start()
        assert _wait_for_ready(ctrl_q, bm), "main_chrome BrowserManager did not reach READY"

        deadline = time.monotonic() + 10.0
        last_click = 0.0
        while time.monotonic() < deadline:
            if _read_jsonl(storage.download_manifest_path):
                break
            now = time.monotonic()
            if now - last_click >= 0.3:
                bm.command_queue.put(
                    {
                        "action": "evaluate",
                        "js": (
                            "if (!window.__dlClicked) { "
                            "const a = document.getElementById('dl'); "
                            "if (a) { window.__dlClicked = true; a.click(); } }"
                        ),
                    },
                    timeout=2.0,
                )
                last_click = now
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
        server.shutdown()
        server.server_close()
        host_stop.set()
        host_thread.join(timeout=10.0)

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
    session = json.loads((Path(storage.capture_dir) / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["downloads"] == "supported_cdp_behavior"
    dl_rows = _read_jsonl(storage.download_manifest_path)
    assert len(dl_rows) == 1
    row = dl_rows[0]
    assert row["success"] is True
    assert row["status"] == "COMPLETED"
    assert row["capture_mode"] == "main_chrome"
    assert re.fullmatch(r"downloads/dl-\d{6}\.txt", row["path"])
    assert "WindowsName" not in row["path"]
    assert row["sha256"] == expected_sha
    assert (Path(storage.capture_dir) / row["path"]).read_bytes() == payload
    assert not (Path(storage.capture_dir) / "downloads" / ".cdp_staging").exists()
