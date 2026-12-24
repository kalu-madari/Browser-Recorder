"""Unit tests for Phase 3 non-blocking GUI async UX, bounded queues, and O(1) eviction."""

import ast
import gc
import pathlib
import queue
import threading
import time
from types import SimpleNamespace
import tkinter as tk
from unittest.mock import patch

import pytest

import gui
from browser_manager import BrowserManager
from gui import AppGUI, _put_control
from models import CaptureState, GUIEvent, SessionFinalizeResult, TransactionState
from network_recorder import NetworkRecorder
from storage import StorageManager

_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
_GUI_PATH = _REPO_ROOT / "gui.py"


def _make_txn(seq: int, url: str = "http://example.com/item") -> TransactionState:
    return TransactionState(
        id=f"tx-{seq}",
        sequence=seq,
        url=f"{url}/{seq}",
        method="GET",
        request_headers={},
        request_time="2026-12-23T12:00:00.000",
        resource_type="xhr",
        page_id="page-001",
        frame_id="main",
        frame_url="http://example.com/",
        status=200,
        completed=True,
    )


def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class _FakeControlContext:
    def __init__(self, cookies):
        self._cookies = list(cookies)
        self.thread_ids = []

    def cookies(self):
        self.thread_ids.append(threading.get_ident())
        return list(self._cookies)


class _ControlledBrowserManager(BrowserManager):
    """BrowserManager subclass running only _drain_commands() on its own thread."""

    def __init__(self, recorder, control_queue, cookies, *, cdp_attached: bool = True):
        super().__init__(recorder, control_queue, browser_mode="main_chrome" if cdp_attached else "isolated")
        self._cdp_attached = cdp_attached
        self.context = _FakeControlContext(cookies)
        self.thread_id = None
        self._ready = threading.Event()
        self._stop_evt = threading.Event()

    def run(self):
        self.thread_id = threading.get_ident()
        self._ready.set()
        while not self._stop_evt.is_set() and self.running:
            self._drain_commands()
            time.sleep(0.005)

    def stop(self):
        self.running = False
        self._stop_evt.set()


@pytest.fixture
def tk_app(tmp_path: pathlib.Path):
    """Create a withdrawn AppGUI backed by a temp capture dir; skip if no Tk display."""
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")

    root.withdraw()
    app = AppGUI(root)
    storage = StorageManager(str(tmp_path / "captures"))
    recorder = NetworkRecorder(storage, app.gui_queue)
    app.storage = storage
    app.recorder = recorder
    try:
        yield app, root, storage, recorder
    finally:
        # Stop any scheduled poll timer and clean up background worker cleanly.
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
        # Finalize any Tk Variable/widget wrappers on the Tcl thread so a later
        # background worker thread cannot trigger Tcl finalizers during GC.
        del app
        del root
        gc.collect()


@pytest.mark.unit
def test_gui_source_has_no_background_root_after_or_on_eviction():
    """Static check runs headless: zero O(N) eviction and zero root.after/widgets in workers."""
    source = _GUI_PATH.read_text(encoding="utf-8")
    assert "min(self.tree_item_map.keys())" not in source

    tree = ast.parse(source)
    worker_names = {"_stop_worker", "_new_session_worker", "_close_worker"}
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in worker_names:
            found[node.name] = ast.get_source_segment(source, node) or ""

    assert set(found.keys()) == worker_names
    for name, body in found.items():
        assert "root.after" not in body, f"{name} must never call root.after()"
        for forbidden in ("self.btn_", "self.lbl_", "self.tree", "self.cmb_", "self.root"):
            assert forbidden not in body, f"{name} must not access Tk widget {forbidden}"


@pytest.mark.unit
def test_put_control_preserves_terminal_states_when_full():
    """Non-terminal items are evicted so terminal state messages are preserved."""
    q: queue.Queue = queue.Queue(maxsize=3)
    assert _put_control(q, {"type": "STATE", "state": "READY"})
    assert _put_control(q, {"type": "STATE", "state": "ERROR", "error": "boom"})
    assert _put_control(q, {"type": "STATE", "state": "CONNECTING_CHROME"})

    assert _put_control(q, {"type": "STATE", "state": "RECORDING_STOPPED"})

    states = []
    while not q.empty():
        states.append(q.get_nowait()["state"])
    assert "ERROR" in states
    assert "RECORDING_STOPPED" in states
    assert "READY" not in states


@pytest.mark.unit
def test_gui_stop_snapshots_cookies_on_playwright_thread(isolated_capture_dir: str):
    """finalize_capture_session(stop_browser=False) collects cookies on the browser thread before seal."""
    storage = StorageManager(isolated_capture_dir)
    ctrl_q: queue.Queue = queue.Queue(maxsize=256)
    recorder = NetworkRecorder(storage, None)
    recorder.start_recording()

    with recorder.lock:
        recorder.recorded_hosts.add("app.example.test")

    bm = _ControlledBrowserManager(
        recorder,
        ctrl_q,
        cookies=[
            {"name": "session", "value": "secret-token", "domain": ".example.test"},
            {"name": "unrelated", "value": "skip-me", "domain": "other.invalid"},
        ],
        cdp_attached=True,
    )
    bm.start()
    assert bm._ready.wait(timeout=2.0)

    # Saturate non-priority command_queue to prove _priority_commands is never starved.
    for _ in range(bm.command_queue.maxsize):
        try:
            bm.command_queue.put_nowait({"action": "noop"})
        except queue.Full:
            break

    try:
        res = gui.finalize_capture_session(recorder, bm, storage, stop_browser=False, cookie_timeout=2.0)
        assert res.ok is True
        # Cookies were read strictly on the controlled BrowserManager thread.
        assert bm.context.thread_ids == [bm.thread_id]
        # main_chrome scoping ran before seal_and_flush() cleared recorded_hosts.
        with storage.lock:
            assert storage.final_cookies == [
                {"name": "session", "value": "secret-token", "domain": ".example.test"}
            ]
        assert recorder.recorded_hosts == set()
        assert bm.is_alive() is True
    finally:
        bm.stop()
        bm.join(timeout=2.0)
        if recorder.persistence_worker is not None:
            recorder.persistence_worker.drain_and_stop(timeout=2.0)


@pytest.mark.unit
def test_gui_uses_bounded_queues_and_o1_deque_eviction(tk_app):
    """Bounded queues, deque eviction past 2,000 rows, and dropped_ui_events stats display."""
    app, _root, storage, recorder = tk_app

    assert app.gui_queue.maxsize == 4096
    assert app.gui_msg_queue.maxsize == 256

    for seq in range(1, 2501):
        app.handle_gui_event(GUIEvent(type="STARTED", transaction=_make_txn(seq)))

    assert len(app.tree_item_map) == 2000
    assert len(app._tree_order) == 2000
    assert len(app.tree.get_children()) == 2000
    assert list(app._tree_order)[0] == 501
    assert list(app._tree_order)[-1] == 2500
    assert set(app.tree_item_map.keys()) == set(range(501, 2501))

    with recorder.lock:
        recorder.counters["dropped_ui_events"] = 5
    with storage.lock:
        storage.stats["requests"] = 10
        storage.stats["responses"] = 9
    app.update_stats()
    assert "UI Dropped: 5" in app.lbl_stats.cget("text")


@pytest.mark.unit
def test_stop_recording_returns_immediately_without_blocking_tk(tk_app):
    """stop_recording() returns < 0.1s while worker drains, and late messages respect precedence."""
    app, _root, storage, recorder = tk_app
    recorder.start_recording()
    app.browser_manager = SimpleNamespace(is_alive=lambda: True)

    release_evt = threading.Event()

    def _slow_finalize(*_args, **_kwargs):
        time.sleep(0.35)
        release_evt.wait(timeout=2.0)
        return SessionFinalizeResult(
            ok=True,
            capture_dir=storage.capture_dir,
            session_status="COMPLETE",
        )

    with patch.object(gui, "finalize_capture_session", side_effect=_slow_finalize):
        t0 = time.monotonic()
        app.stop_recording()
        elapsed = time.monotonic() - t0

        assert elapsed < 0.1
        assert app._stopping is True
        assert str(app.btn_start.cget("state")) == "disabled"
        assert str(app.btn_stop.cget("state")) == "disabled"
        assert str(app.btn_new_session.cget("state")) == "disabled"
        assert str(app.btn_launch.cget("state")) == "disabled"
        assert str(app.cmb_mode.cget("state")) == "disabled"

        release_evt.set()
        assert _wait_until(lambda: not app.gui_msg_queue.empty(), timeout=2.0)

        app.poll_queues()

    assert app._stopping is False
    assert app._stop_thread is None
    assert str(app.btn_start.cget("state")) == "normal"
    assert str(app.btn_stop.cget("state")) == "disabled"
    assert str(app.btn_new_session.cget("state")) == "normal"
    assert app.lbl_browser_status.cget("text") == "Browser: Running"

    # Precedence guard: RECORDING_STOPPED must skip UI re-enables during _resetting_session
    # AND must use `continue` so NEW_SESSION_READY queued behind it runs in the same tick.
    app._stopping = True
    app._stop_thread = threading.Thread(target=lambda: None)
    app._resetting_session = True
    app.btn_start.config(state=tk.DISABLED)
    app.btn_new_session.config(state=tk.DISABLED)
    app.lbl_browser_status.config(text="Browser: Closing & Draining...")

    app.gui_msg_queue.put_nowait({
        "type": "STATE",
        "state": "RECORDING_STOPPED",
        "finalize_result": SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE"),
        "from_browser_exit": False,
    })
    app.gui_msg_queue.put_nowait({
        "type": "STATE",
        "state": "NEW_SESSION_READY",
        "finalize_result": SessionFinalizeResult(ok=False, capture_dir=storage.capture_dir, session_status="FAILED_STORAGE", storage_errors=["disk full"]),
        "prev_bm": None,
        "prev_worker": None,
        "stop_thread": None,
    })
    app.poll_queues()

    assert app._stopping is False
    assert app._stop_thread is None
    assert app._resetting_session is False
    # Processed NEW_SESSION_READY in the very same tick!
    assert app.lbl_browser_status.cget("text") == "Browser: Storage ERROR"
    assert str(app.btn_start.cget("state")) == "disabled"

    # Precedence guard: RECORDING_STOPPED must skip UI re-enables during _closing
    # AND must use `continue` so READY_TO_DESTROY queued behind it runs in the same tick.
    destroy_calls = []
    app._last_error = None
    app._stopping = True
    app._closing = True
    app._close_deadline = time.monotonic() + 15.0
    orig_destroy = app.root.destroy
    app.root.destroy = lambda: destroy_calls.append(True)
    try:
        app.gui_msg_queue.put_nowait({
            "type": "STATE",
            "state": "RECORDING_STOPPED",
            "finalize_result": SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE"),
            "from_browser_exit": False,
        })
        app.gui_msg_queue.put_nowait({"type": "STATE", "state": "READY_TO_DESTROY"})
        app.poll_queues()

        assert app._stopping is False
        assert app._destroyed is True
        assert destroy_calls == [True]
    finally:
        app.root.destroy = orig_destroy


@pytest.mark.unit
@pytest.mark.parametrize("exit_state", ["ERROR", "CLOSED"])
def test_browser_error_and_closed_do_not_block_or_relaunch_early(tk_app, exit_state: str):
    """ERROR/CLOSED while recording starts async stop and keeps btn_launch disabled until stopped."""
    app, _root, storage, recorder = tk_app
    recorder.start_recording()
    app.browser_manager = SimpleNamespace(is_alive=lambda: False)

    gate = threading.Event()

    def _slow_finalize(*_args, **_kwargs):
        gate.wait(timeout=2.0)
        return SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE")

    with patch.object(gui, "finalize_capture_session", side_effect=_slow_finalize):
        app.gui_msg_queue.put_nowait({"type": "STATE", "state": exit_state, "error": "boom"})
        t0 = time.monotonic()
        app.poll_queues()
        elapsed = time.monotonic() - t0

        assert elapsed < 0.1
        assert app._stopping is True
        assert str(app.btn_launch.cget("state")) == "disabled"
        assert str(app.cmb_mode.cget("state")) == "disabled"

        gate.set()
        assert _wait_until(lambda: not app.gui_msg_queue.empty(), timeout=2.0)
        app.poll_queues()

    assert app._stopping is False
    assert str(app.btn_launch.cget("state")) == "normal"
    assert str(app.cmb_mode.cget("state")) == "readonly"
    assert str(app.btn_start.cget("state")) == "disabled"
    assert str(app.btn_stop.cget("state")) == "disabled"


@pytest.mark.unit
def test_new_session_gates_on_stop_thread_worker_and_browser_exit(tk_app):
    """new_session() joins _stop_thread, gates relaunch on full exit + ok result, and respects _closing."""
    app, _root, storage, recorder = tk_app

    # (a) Waits for active _stop_thread before calling finalize_capture_session
    events = []
    stop_release = threading.Event()

    def _active_stop():
        events.append("stop_started")
        stop_release.wait(timeout=2.0)
        events.append("stop_finished")

    stop_t = threading.Thread(target=_active_stop, daemon=True)
    stop_t.start()
    app._stop_thread = stop_t
    app.browser_manager = SimpleNamespace(is_alive=lambda: False, stop=lambda: None, join=lambda timeout=None: None)

    def _track_finalize(*_args, **_kwargs):
        events.append("finalize_called")
        return SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE")

    launch_calls = []
    with patch.object(gui, "finalize_capture_session", side_effect=_track_finalize), \
         patch.object(app, "launch_browser", side_effect=lambda: launch_calls.append(True)):
        app.new_session()
        time.sleep(0.05)
        assert "finalize_called" not in events
        stop_release.set()
        assert _wait_until(lambda: not app.gui_msg_queue.empty(), timeout=2.0)
        msg = app.gui_msg_queue.get_nowait()
        assert msg["state"] == "NEW_SESSION_READY"
        assert events == ["stop_started", "stop_finished", "finalize_called"]

        # (d) Clears both _tree_order and tree_item_map and auto-launches when all exit cleanly
        app.handle_gui_event(GUIEvent(type="STARTED", transaction=_make_txn(1)))
        assert len(app._tree_order) == 1
        assert len(app.tree_item_map) == 1
        dead_bm = SimpleNamespace(is_alive=lambda: False)
        dead_worker = SimpleNamespace(is_alive=lambda: False)
        app._reset_ui_for_new_session(
            finalize_res=msg["finalize_result"],
            prev_browser_manager=dead_bm,
            prev_worker=dead_worker,
            stop_thread=stop_t,
        )
        assert len(app._tree_order) == 0
        assert len(app.tree_item_map) == 0
        assert len(app.tree.get_children()) == 0
        assert launch_calls == [True]

        # (b) Refuses relaunch if prev_bm or prev_worker is still alive
        for bm_alive, worker_alive in ((True, False), (False, True)):
            launch_calls.clear()
            app._resetting_session = True
            app._reset_ui_for_new_session(
                finalize_res=SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE"),
                prev_browser_manager=SimpleNamespace(is_alive=lambda a=bm_alive: a),
                prev_worker=SimpleNamespace(is_alive=lambda a=worker_alive: a),
                stop_thread=None,
            )
            assert app.lbl_browser_status.cget("text") == "Browser: Still Closing"
            assert launch_calls == []

        # (c) Refuses relaunch if finalize_result.ok is False
        launch_calls.clear()
        app._resetting_session = True
        app._reset_ui_for_new_session(
            finalize_res=SessionFinalizeResult(
                ok=False,
                capture_dir=storage.capture_dir,
                session_status="FAILED_STORAGE",
                storage_errors=["I/O error"],
            ),
            prev_browser_manager=SimpleNamespace(is_alive=lambda: False),
            prev_worker=SimpleNamespace(is_alive=lambda: False),
            stop_thread=None,
        )
        assert app.lbl_browser_status.cget("text") == "Browser: Storage ERROR"
        assert launch_calls == []

        # (e) Skips clearing, UI updates, and launch_browser() when self._closing is True
        launch_calls.clear()
        app.handle_gui_event(GUIEvent(type="STARTED", transaction=_make_txn(42)))
        app.lbl_browser_status.config(text="Browser: Finalizing before exit...")
        app._resetting_session = True
        app._closing = True
        app._reset_ui_for_new_session(
            finalize_res=SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE"),
            prev_browser_manager=SimpleNamespace(is_alive=lambda: False),
            prev_worker=SimpleNamespace(is_alive=lambda: False),
            stop_thread=None,
        )
        assert app._resetting_session is False
        assert launch_calls == []
        assert 42 in app.tree_item_map
        assert 42 in app._tree_order
        assert app.lbl_browser_status.cget("text") == "Browser: Finalizing before exit..."


@pytest.mark.unit
def test_on_closing_cancels_poll_timer_and_destroys_on_ready(tk_app):
    """on_closing() is non-blocking, re-entrancy guarded, cancels poll timer, and destroys on ready."""
    app, root, storage, _recorder = tk_app
    app.browser_manager = SimpleNamespace(is_alive=lambda: False, stop=lambda: None, join=lambda timeout=None: None)

    gate = threading.Event()
    calls = []

    def _slow_finalize(*_args, **_kwargs):
        calls.append(True)
        gate.wait(timeout=2.0)
        return SessionFinalizeResult(ok=True, capture_dir=storage.capture_dir, session_status="COMPLETE")

    canceled = []
    destroyed = []
    orig_cancel = root.after_cancel
    orig_destroy = root.destroy

    def _spy_cancel(after_id):
        canceled.append(after_id)
        try:
            orig_cancel(after_id)
        except (tk.TclError, ValueError):
            pass

    def _spy_destroy():
        destroyed.append(True)

    root.after_cancel = _spy_cancel
    root.destroy = _spy_destroy

    try:
        saved_after_id = app._poll_after_id
        with patch.object(gui, "finalize_capture_session", side_effect=_slow_finalize):
            t0 = time.monotonic()
            app.on_closing()
            elapsed = time.monotonic() - t0
            # Re-entrant close must not start a second worker.
            app.on_closing()

            assert elapsed < 0.1
            assert app._closing is True
            assert len(calls) == 1
            assert destroyed == []

            gate.set()
            assert _wait_until(lambda: not app.gui_msg_queue.empty(), timeout=2.0)
            app.poll_queues()

        assert app._destroyed is True
        assert saved_after_id in canceled
        assert destroyed == [True]
    finally:
        root.after_cancel = orig_cancel
        root.destroy = orig_destroy


@pytest.mark.unit
def test_h03_new_session_worker_forwards_finalize_exception(tk_app):
    """H-03: exception in finalize_capture_session during new_session reports Storage ERROR and skips relaunch."""
    app, _root, _storage, _recorder = tk_app
    app.browser_manager = SimpleNamespace(is_alive=lambda: False, stop=lambda: None, join=lambda timeout=None: None)
    launch_calls = []

    with patch.object(gui, "finalize_capture_session", side_effect=RuntimeError("disk exploded")), \
         patch.object(app, "launch_browser", side_effect=lambda: launch_calls.append(True)):
        app.new_session()
        assert _wait_until(lambda: not app.gui_msg_queue.empty(), timeout=2.0)
        app.poll_queues()

    assert app.lbl_browser_status.cget("text") == "Browser: Storage ERROR"
    assert "disk exploded" in app.lbl_stats.cget("text")
    assert launch_calls == []


@pytest.mark.unit
def test_m01_stale_recording_stopped_ignored_for_new_session_gen(tk_app):
    """M-01: late RECORDING_STOPPED from a prior session_gen cannot clobber Session 2 UI."""
    app, _root, storage, recorder = tk_app
    app._session_gen = 2
    app._stopping = True
    app.storage = storage
    app.btn_stop.config(state=tk.NORMAL)
    app.lbl_browser_status.config(text="Browser: Running")

    app.gui_msg_queue.put_nowait({
        "type": "STATE",
        "state": "RECORDING_STOPPED",
        "session_gen": 1,
        "storage": object(),
        "finalize_result": None,
        "from_browser_exit": False,
    })
    app.poll_queues()

    assert app._stopping is True
    assert app.lbl_browser_status.cget("text") == "Browser: Running"
    assert str(app.btn_stop.cget("state")) == "normal"


@pytest.mark.unit
def test_m02_start_recording_clears_tree_after_sealed_session(tk_app, isolated_capture_dir: str):
    """M-02: Start Recording after SEALED clears Treeview before Session 2 resets seq_counter."""
    app, _root, _storage, recorder = tk_app
    recorder.start_recording()
    app.handle_gui_event(GUIEvent(type="STARTED", transaction=_make_txn(1)))
    assert len(app.tree_item_map) == 1
    assert len(app._tree_order) == 1

    recorder.seal_and_flush()
    app.dir_var.set(isolated_capture_dir)
    app.start_recording()

    assert len(app.tree_item_map) == 0
    assert len(app._tree_order) == 0
    assert len(app.tree.get_children()) == 0
    assert recorder.recording is True
    recorder.seal_and_flush()


@pytest.mark.unit
def test_m03_handle_gui_event_uses_event_body_size(tk_app):
    """M-03: Treeview Size column populates from GUIEvent.body_size when txn.resource is None."""
    app, _root, _storage, _recorder = tk_app
    txn = _make_txn(7)
    txn.resource = None
    app.handle_gui_event(GUIEvent(type="STARTED", transaction=txn))
    app.handle_gui_event(GUIEvent(type="COMPLETED", transaction=txn, body_size=4321))
    item = app.tree_item_map[7]
    values = app.tree.item(item, "values")
    assert values[5] == "4321 B"


@pytest.mark.unit
def test_h02_gui_emit_control_latches_and_poll_drains(tk_app):
    """H-02: AppGUI._emit_control latches terminal states when full and poll_queues drains them."""
    app, _root, _storage, _recorder = tk_app
    tiny_q: queue.Queue = queue.Queue(maxsize=1)
    tiny_q.put_nowait({"type": "STATE", "state": "CLOSED"})
    app.gui_msg_queue = tiny_q
    assert app._emit_control(tiny_q, {"type": "STATE", "state": "ERROR", "error": "latched-err"}) is False

    app.poll_queues()
    assert app._last_error == "latched-err"

