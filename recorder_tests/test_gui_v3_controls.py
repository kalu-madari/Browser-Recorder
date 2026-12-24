"""Tests for Phase 13 GUI v3 controls, lock-free stream counters, and background HAR export."""

import ast
import gc
import json
import pathlib
import queue
import threading
import time
import tkinter as tk
from unittest.mock import patch

import pytest

from browser_manager import BrowserManager
from config import AppConfig, config as global_config
from gui import AppGUI, _format_stream_counters, _V2_TOGGLE_SPECS
from models import SessionFinalizeResult
from network_recorder import NetworkRecorder
from storage import StorageManager

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_GUI_PATH = _REPO_ROOT / "gui.py"

_EXPECTED_STREAM_KEYS = {
    "console",
    "dialogs",
    "web_storage",
    "indexeddb",
    "cache_storage",
    "cookies",
    "sse",
    "workers",
    "messaging",
    "webrtc",
    "screenshots",
    "timing",
}


class _LockSpy:
    """Fails if acquired while reading lock-free stream counters."""

    def __enter__(self):
        raise AssertionError("get_stream_counters() must not acquire recorder.lock")

    def __exit__(self, *args):
        return False


class _FakeCounterBM:
    def __init__(self, counters):
        self._counters = dict(counters)

    def get_stream_counters(self):
        return dict(self._counters)

    def is_alive(self):
        return False


def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def _create_minimal_v3_capture(capture_dir: pathlib.Path) -> pathlib.Path:
    capture_dir.mkdir(parents=True, exist_ok=True)
    session = {
        "schema_version": 3,
        "started_at": "2026-12-24T12:00:00.000",
        "stopped_at": "2026-12-24T12:00:05.000",
        "capture_dir": str(capture_dir),
    }
    (capture_dir / "session.json").write_text(json.dumps(session), encoding="utf-8")
    (capture_dir / "navigation.jsonl").write_text(
        json.dumps(
            {
                "navigation_id": "nav-1",
                "page_id": "page-001",
                "timestamp": "2026-12-24T12:00:00.100",
                "to_url": "https://example.com/",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (capture_dir / "manifest.jsonl").write_text(
        json.dumps(
            {
                "sequence": 1,
                "page_id": "page-001",
                "url": "https://example.com/",
                "method": "GET",
                "status": 200,
                "request_time": "2026-12-24T12:00:00.200",
                "request_headers": {"Accept": "text/html"},
                "response_headers": {"Content-Type": "text/html"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return capture_dir


@pytest.fixture
def tk_app(tmp_path: pathlib.Path):
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")

    root.withdraw()
    app = AppGUI(root, cfg=AppConfig(output_dir=str(tmp_path / "captures")))
    storage = StorageManager(str(tmp_path / "captures"), cfg=app.cfg)
    recorder = NetworkRecorder(storage, app.gui_queue, cfg=app.cfg)
    app.storage = storage
    app.recorder = recorder
    try:
        yield app, root, storage, recorder
    finally:
        app._destroyed = True
        if app._poll_after_id is not None:
            try:
                root.after_cancel(app._poll_after_id)
            except (tk.TclError, ValueError):
                pass
            app._poll_after_id = None
        if app.recorder is not None and getattr(app.recorder, "persistence_worker", None) is not None:
            app.recorder.persistence_worker.drain_and_stop(timeout=2.0)
        if app.storage is not None:
            app.storage.close_handles()
        try:
            tk.Tk.destroy(root)
        except tk.TclError:
            pass
        del app
        del root
        gc.collect()


@pytest.mark.unit
def test_har_export_worker_has_no_tk_calls():
    source = _GUI_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    bodies = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_har_export_worker":
            bodies[node.name] = ast.get_source_segment(source, node) or ""
    assert "_har_export_worker" in bodies
    body = bodies["_har_export_worker"]
    assert "root.after" not in body
    for forbidden in ("self.btn_", "self.lbl_", "self.tree", "self.cmb_", "self.root", "messagebox", "filedialog"):
        assert forbidden not in body, f"_har_export_worker must not touch {forbidden}"


@pytest.mark.unit
def test_get_stream_counters_lock_free_and_distinct_cache_storage(tmp_path: pathlib.Path):
    storage = StorageManager(str(tmp_path / "captures"))
    q: queue.Queue = queue.Queue()
    recorder = NetworkRecorder(storage, q)
    try:
        bm = BrowserManager(recorder, q)
        bm._console_counter = 1
        bm._dialog_counter = 2
        bm._storage_event_counter = 3
        bm._idb_counter = 4
        bm._cache_storage_counter = 5
        bm._cookie_event_counter = 6
        bm._sse_counter = 7
        bm._worker_counter = 8
        bm._messaging_counter = 9
        bm._webrtc_counter = 10
        bm._ss_counter = 11
        bm._timing_counter = 12

        # Verify cache_storage snapshot increments _cache_storage_counter, not _storage_event_counter.
        recorder.start_recording()

        class _FakePage:
            def evaluate(self, js, arg):
                return {
                    "origin": "https://example.com",
                    "cache_count": 1,
                    "entries": [{"cache_name": "v1", "url": "https://example.com/a.js"}],
                    "truncated": False,
                }

        bm._capture_cache_storage(_FakePage(), "page-001", "load")
        assert bm._storage_event_counter == 3
        assert bm._cache_storage_counter == 6

        # Ensure get_stream_counters() never acquires recorder.lock.
        orig_lock = recorder.lock
        recorder.lock = _LockSpy()
        try:
            snap = bm.get_stream_counters()
        finally:
            recorder.lock = orig_lock

        assert set(snap.keys()) == _EXPECTED_STREAM_KEYS
        assert snap == {
            "console": 1,
            "dialogs": 2,
            "web_storage": 3,
            "indexeddb": 4,
            "cache_storage": 6,
            "cookies": 6,
            "sse": 7,
            "workers": 8,
            "messaging": 9,
            "webrtc": 10,
            "screenshots": 11,
            "timing": 12,
        }
        assert all(type(v) is int for v in snap.values())
    finally:
        recorder.persistence_worker.drain_and_stop(timeout=2.0)
        storage.close_handles()


@pytest.mark.unit
def test_format_stream_counters_contains_all_streams():
    line = _format_stream_counters({k: i for i, k in enumerate(sorted(_EXPECTED_STREAM_KEYS), start=1)})
    for label in ("Console:", "Dialogs:", "WebStor:", "IDB:", "Cache:", "Cookies:", "SSE:", "Workers:", "Msg:", "WebRTC:", "Shots:", "Timing:"):
        assert label in line


@pytest.mark.unit
def test_sync_cfg_from_controls_never_mutates_global_config(tk_app):
    app, _root, _storage, _recorder = tk_app
    orig_global_mode = global_config.screenshot_mode
    orig_global_dialog = global_config.dialog_policy
    orig_global_sse = global_config.enable_sse_capture
    orig_global_max_ss = global_config.max_screenshots
    orig_global_idb = global_config.max_indexeddb_size

    app.screenshot_mode_var.set("interval")
    app.screenshot_format_var.set("png")
    app.dialog_policy_var.set("dismiss")
    app.max_screenshots_var.set("42")
    app.max_indexeddb_mb_var.set("12")
    app._toggle_vars["enable_sse_capture"].set(False)
    app._toggle_vars["enable_webrtc_capture"].set(False)

    new_cfg = app._sync_cfg_from_controls()
    assert new_cfg is app.cfg
    assert new_cfg is not global_config
    assert new_cfg.screenshot_mode == "interval"
    assert new_cfg.screenshot_format == "png"
    assert new_cfg.dialog_policy == "dismiss"
    assert new_cfg.max_screenshots == 42
    assert new_cfg.max_indexeddb_size == 12 * 1024 * 1024
    assert new_cfg.enable_sse_capture is False
    assert new_cfg.enable_webrtc_capture is False
    assert new_cfg.headless is False
    assert len(_V2_TOGGLE_SPECS) == 12

    # Global singleton must remain completely untouched.
    assert global_config.screenshot_mode == orig_global_mode
    assert global_config.dialog_policy == orig_global_dialog
    assert global_config.enable_sse_capture == orig_global_sse
    assert global_config.max_screenshots == orig_global_max_ss
    assert global_config.max_indexeddb_size == orig_global_idb

    # Invalid numeric entries fall back cleanly to current cfg values.
    app.max_screenshots_var.set("oops")
    app.max_indexeddb_mb_var.set("-5")
    fallback_cfg = app._sync_cfg_from_controls()
    assert fallback_cfg.max_screenshots == 42
    assert fallback_cfg.max_indexeddb_size == 12 * 1024 * 1024


@pytest.mark.unit
def test_settings_enable_disable_and_stream_stats_display(tk_app):
    app, _root, _storage, _recorder = tk_app

    app._set_settings_enabled(False)
    assert str(app.cmb_screenshot_mode["state"]) == "disabled"
    assert str(app.cmb_screenshot_format["state"]) == "disabled"
    assert str(app.cmb_dialog_policy["state"]) == "disabled"
    assert str(app.btn_options["state"]) == "disabled"

    app._set_settings_enabled(True)
    assert str(app.cmb_screenshot_mode["state"]) == "readonly"
    assert str(app.cmb_screenshot_format["state"]) == "readonly"
    assert str(app.cmb_dialog_policy["state"]) == "readonly"
    assert str(app.btn_options["state"]) == "normal"

    counts = {k: idx for idx, k in enumerate(sorted(_EXPECTED_STREAM_KEYS), start=1)}
    app.browser_manager = _FakeCounterBM(counts)
    app.update_stats()
    text = app.lbl_stream_stats.cget("text")
    assert f"Console: {counts['console']}" in text
    assert f"WebStor: {counts['web_storage']}" in text
    assert f"Cache: {counts['cache_storage']}" in text
    assert f"Timing: {counts['timing']}" in text

    # RECORDING_STOPPED records _last_capture_dir for Export HAR...
    fake_res = SessionFinalizeResult(
        ok=True,
        capture_dir="C:/tmp/fake_cap",
        session_status="stopped",
        storage_errors=[],
    )
    app._handle_recording_stopped({"finalize_result": fake_res, "from_browser_exit": False})
    assert app._last_capture_dir == "C:/tmp/fake_cap"


@pytest.mark.unit
def test_background_har_export_emits_done_and_error(tk_app, tmp_path: pathlib.Path):
    app, _root, _storage, _recorder = tk_app
    cap_dir = _create_minimal_v3_capture(tmp_path / "cap_ok")
    out_har = tmp_path / "exported.har"

    with patch("gui.messagebox.showinfo") as mock_info, patch("gui.messagebox.showerror") as mock_err:
        t = app._start_har_export(str(cap_dir), str(out_har))
        assert str(app.btn_export_har["state"]) == "disabled"
        assert _wait_until(lambda: not t.is_alive() and not app.gui_msg_queue.empty())
        assert out_har.is_file()
        data = json.loads(out_har.read_text(encoding="utf-8"))
        assert len(data["log"]["entries"]) == 1

        app.poll_queues()
        assert app._har_exporting is False
        assert str(app.btn_export_har["state"]) == "normal"
        mock_info.assert_called_once()
        mock_err.assert_not_called()

        # Invalid capture dir emits HAR_EXPORT_ERROR.
        bad_dir = tmp_path / "does_not_exist"
        bad_out = tmp_path / "bad.har"
        t2 = app._start_har_export(str(bad_dir), str(bad_out))
        assert _wait_until(lambda: not t2.is_alive() and not app.gui_msg_queue.empty())
        app.poll_queues()
        assert app._har_exporting is False
        assert str(app.btn_export_har["state"]) == "normal"
        mock_err.assert_called_once()
