"""Unit tests for Phase 21 Plan 01: PersistenceWorker hook, InspectorRingBuffer, SessionController."""

from __future__ import annotations

import logging
import pathlib
import sys
import threading
import time
from typing import Any, Dict, List

import pytest

from config import AppConfig, config as global_config
from models import BodyStatus, CaptureState, GUIEvent, ResourceRecord, SessionFinalizeResult, TransactionState
from persistence_worker import PersistenceWorker, WriteTask
from session_controller import (
    TERMINAL_CONTROL_STATES,
    InspectorRingBuffer,
    SessionBusyError,
    SessionController,
    _put_control,
)
from storage import StorageManager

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


def _make_txn(seq: int, **overrides: Any) -> TransactionState:
    base: Dict[str, Any] = {
        "id": f"tx-{seq}",
        "sequence": seq,
        "url": f"https://example.com/api/item/{seq}",
        "method": "GET",
        "request_headers": {"Accept": "application/json"},
        "request_time": "2026-12-25T12:00:00.000",
        "resource_type": "xhr",
        "page_id": "page-001",
        "frame_id": "main",
        "frame_url": "https://example.com/",
        "status": 200,
        "status_text": "OK",
        "content_type": "application/json",
        "completed": True,
        "completion_time": "2026-12-25T12:00:00.250",
    }
    base.update(overrides)
    return TransactionState(**base)


def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


@pytest.mark.unit
def test_no_tkinter_import():
    import subprocess

    proc = subprocess.run(
        [sys.executable, "-c", "import sys, session_controller; assert 'tkinter' not in sys.modules"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


@pytest.mark.unit
def test_ring_buffer_strips_post_data_and_preserves_phase18_fields():
    ring = InspectorRingBuffer(maxlen=2000)
    raw_secret = "password=super-secret-payload" * 50
    txn = _make_txn(
        1,
        method="POST",
        post_data=raw_secret,
        post_data_file="request_bodies/tx-1.bin",
        post_data_sha256="abc123",
        post_data_truncated=False,
        request_body_status=BodyStatus.SAVED.value,
        tls_security_details={"protocol": "TLS 1.3", "cipher": "AES_256_GCM"},
        extra_request_headers={"X-Extra-Req": "1"},
        extra_response_headers={"X-Extra-Resp": "2"},
        extra_response_status_code=200,
        extra_response_headers_text="HTTP/1.1 200 OK\r\n",
        extra_request_metadata={"cookie_count": 1},
        extra_response_metadata={"blocked_cookies": []},
        response_provenance={
            "protocol": "h2",
            "remote_ip": "127.0.0.1",
            "timing": {"receiveHeadersEnd": 42.5},
        },
    )

    stored = ring.upsert("COMPLETED", txn)
    assert "post_data" not in stored
    assert stored["has_post_data"] is True
    assert stored["post_data_file"] == "request_bodies/tx-1.bin"
    assert stored["post_data_sha256"] == "abc123"
    assert stored["request_body_status"] == BodyStatus.SAVED.value
    assert stored["tls_security_details"] == {"protocol": "TLS 1.3", "cipher": "AES_256_GCM"}
    assert stored["extra_request_headers"] == {"X-Extra-Req": "1"}
    assert stored["extra_response_headers"] == {"X-Extra-Resp": "2"}
    assert stored["extra_response_status_code"] == 200
    assert stored["extra_response_headers_text"] == "HTTP/1.1 200 OK\r\n"
    assert stored["extra_request_metadata"] == {"cookie_count": 1}
    assert stored["extra_response_metadata"] == {"blocked_cookies": []}
    assert stored["response_provenance"]["protocol"] == "h2"
    assert stored["duration_ms"] == 42.5

    # Dict ingress containing post_data must also drop raw payload.
    stored_dict = ring.upsert("STARTED", {"sequence": 2, "url": "https://a.test", "post_data": "raw"})
    assert "post_data" not in stored_dict
    assert stored_dict["has_post_data"] is True


@pytest.mark.unit
def test_ring_buffer_is_error_rules_and_filters():
    ring = InspectorRingBuffer(maxlen=2000)
    ring.upsert("COMPLETED", _make_txn(1, status=200, error=None, resource_type="xhr"))
    ring.upsert("COMPLETED", _make_txn(2, status=500, error=None, resource_type="fetch"))
    ring.upsert("COMPLETED", _make_txn(3, status=200, error="net::ERR_FAILED", resource_type="document"))
    ring.upsert("FAILED", _make_txn(4, status=None, error=None, resource_type="document"))
    ring.upsert("COMPLETED", _make_txn(5, status=101, error=None, resource_type="websocket", url="wss://example.com/ws"))
    ring.upsert("COMPLETED", _make_txn(6, status=200, error=None, resource_type="other", content_type="text/event-stream"))

    assert ring.get(1)["is_error"] is False
    assert ring.get(2)["is_error"] is True
    assert ring.get(3)["is_error"] is True
    assert ring.get(4)["is_error"] is True

    assert [x["sequence"] for x in ring.list_items(filter_kind="errors")["items"]] == [2, 3, 4]
    assert [x["sequence"] for x in ring.list_items(filter_kind="fetch")["items"]] == [1, 2]
    assert [x["sequence"] for x in ring.list_items(filter_kind="doc")["items"]] == [3, 4]
    assert [x["sequence"] for x in ring.list_items(filter_kind="ws")["items"]] == [5, 6]
    assert [x["sequence"] for x in ring.list_items(query="wss://")["items"]] == [5]
    assert ring.stats_snapshot()["failed"] == 3


@pytest.mark.unit
def test_ring_buffer_eviction_and_no_resurrection():
    ring = InspectorRingBuffer(maxlen=2000)
    for seq in range(1, 2006):
        ring.upsert("COMPLETED", _make_txn(seq, status=500 if seq <= 3 else 200))

    stats = ring.stats_snapshot()
    assert stats["retained"] == 2000
    assert stats["evicted_count"] == 5
    assert stats["requests"] == 2005
    assert stats["failed"] == 3
    assert ring.get(1) is None
    assert ring.get(5) is None
    assert ring.get(6) is not None
    assert ring.get(2005) is not None

    # Evicted entry must never be resurrected by late finalization metadata.
    assert ring.apply_finalized_meta({"sequence": 1, "body_status": "SAVED"}) is None
    assert ring.get(1) is None
    assert ring.apply_finalized_meta({"sequence": 999999, "body_status": "SAVED"}) is None


@pytest.mark.unit
def test_ring_buffer_duration_ms_iso_fallback():
    ring = InspectorRingBuffer(maxlen=10)
    txn = _make_txn(
        1,
        request_time="2026-12-25T12:00:00.000",
        response_time="2026-12-25T12:00:00.120",
        completion_time="2026-12-25T12:00:00.350",
        response_provenance=None,
    )
    assert ring.upsert("COMPLETED", txn)["duration_ms"] == 350.0


@pytest.mark.unit
def test_persistence_worker_on_txn_finalized_runs_outside_cond_and_updates_ring(
    tmp_path: pathlib.Path,
):
    storage = StorageManager(str(tmp_path / "captures"))
    ring = InspectorRingBuffer(maxlen=2000)
    received: List[dict] = []
    cond_held_in_cb: List[bool] = []
    worker_holder: Dict[str, PersistenceWorker] = {}

    def _on_finalized(meta: dict) -> None:
        w = worker_holder["worker"]
        # acquire(blocking=False) succeeds iff _cond's underlying lock is NOT held.
        acquired = w._cond.acquire(blocking=False)
        if acquired:
            w._cond.release()
        cond_held_in_cb.append(not acquired)
        received.append(meta)
        ring.apply_finalized_meta(meta)

    worker = PersistenceWorker(storage, on_txn_finalized=_on_finalized)
    worker_holder["worker"] = worker
    worker.start()
    try:
        txn_body = b'{"ok":true}'
        req_body = b'{"a":1}'
        pred_1 = storage.predict_request_body_path("pw-1")
        pred_2 = storage.predict_request_body_path("pw-2")
        txn1 = _make_txn(1, method="POST", post_data='{"a":1}', post_data_file=pred_1)
        txn2 = _make_txn(2, method="POST", post_data='{"a":1}', post_data_file=pred_2)
        ring.upsert("COMPLETED", txn1)
        ring.upsert("COMPLETED", txn2)

        assert worker.submit(
            WriteTask(kind="request_body", payload=("pw-1", req_body, pred_1), estimated_bytes=len(req_body), seq=1)
        ).accepted
        assert worker.submit(
            WriteTask(kind="stage_resource", payload=(1, txn_body, ".json", "application/json"), estimated_bytes=len(txn_body), seq=1)
        ).accepted
        assert worker.submit(
            WriteTask(kind="finalize_transaction", payload=txn1, estimated_bytes=256, seq=1)
        ).accepted

        # Deduplicated second request body resolves to txn1's canonical path.
        assert worker.submit(
            WriteTask(kind="request_body", payload=("pw-2", req_body, pred_2), estimated_bytes=len(req_body), seq=2)
        ).accepted
        assert worker.submit(
            WriteTask(kind="stage_resource", payload=(2, txn_body, ".json", "application/json"), estimated_bytes=len(txn_body), seq=2)
        ).accepted
        assert worker.submit(
            WriteTask(kind="finalize_transaction", payload=txn2, estimated_bytes=256, seq=2)
        ).accepted

        assert _wait_until(lambda: len(received) == 2)
    finally:
        worker.drain_and_stop(timeout=3.0)
        storage.close_handles()

    assert cond_held_in_cb == [False, False]
    expected_keys = {"sequence", "resource", "body_status", "post_data_file", "request_body_status"}
    assert set(received[0].keys()) == expected_keys
    assert set(received[1].keys()) == expected_keys
    assert "post_data" not in received[0]

    entry1 = ring.get(1)
    entry2 = ring.get(2)
    assert entry1["finalized"] is True
    assert entry1["body_status"] == BodyStatus.SAVED.value
    assert entry1["resource"]["size"] == len(txn_body)
    assert entry1["body_size"] == len(txn_body)
    assert "post_data" not in entry1
    assert entry2["post_data_file"] == entry1["post_data_file"]


@pytest.mark.unit
def test_persistence_worker_callback_exception_does_not_kill_worker(
    tmp_path: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
):
    storage = StorageManager(str(tmp_path / "captures"))
    calls: List[int] = []

    def _boom_then_ok(meta: dict) -> None:
        calls.append(meta["sequence"])
        if meta["sequence"] == 1:
            raise RuntimeError("boom callback")

    worker = PersistenceWorker(storage, on_txn_finalized=_boom_then_ok)
    worker.start()
    try:
        with caplog.at_level(logging.DEBUG, logger="persistence_worker"):
            assert worker.submit(
                WriteTask(kind="finalize_transaction", payload=_make_txn(1), estimated_bytes=128, seq=1)
            ).accepted
            assert worker.submit(
                WriteTask(kind="finalize_transaction", payload=_make_txn(2), estimated_bytes=128, seq=2)
            ).accepted
            assert _wait_until(lambda: calls == [1, 2])
            assert worker.is_alive()
    finally:
        worker.drain_and_stop(timeout=3.0)
        storage.close_handles()

    assert "boom callback" in caplog.text
    assert storage.has_required_write_failure is False


@pytest.mark.unit
def test_put_control_preserves_terminal_states():
    import queue

    q: queue.Queue = queue.Queue(maxsize=2)
    _put_control(q, {"type": "STATE", "state": "STARTING"})
    _put_control(q, {"type": "STATE", "state": "READY"})
    _put_control(q, {"type": "STATE", "state": "RECORDING_STOPPED"})

    items = [q.get_nowait()["state"], q.get_nowait()["state"]]
    assert "RECORDING_STOPPED" in items
    assert "RECORDING_STOPPED" in TERMINAL_CONTROL_STATES


# ---------------------------------------------------------------------------
# Task 2: SessionController fakes & lifecycle/contract tests
# ---------------------------------------------------------------------------


class _LockSpy:
    """Raises immediately if code attempts to acquire recorder.lock."""

    def __enter__(self):
        raise AssertionError("Lock-free counter path must not acquire recorder.lock")

    def __exit__(self, *args):
        return False


class _FakeWorker:
    def __init__(self):
        self.on_txn_finalized = None
        self._alive = False

    def is_alive(self):
        return self._alive


class _FakeRecorder:
    def __init__(self, storage, gui_queue, cfg=None):
        self.storage = storage
        self.gui_queue = gui_queue
        self.cfg = cfg
        self.state = CaptureState.IDLE
        self.persistence_worker = _FakeWorker()
        self.lock = _LockSpy()
        self.prepare_calls: List[Any] = []
        self.start_calls: int = 0

    def prepare_next_session(self, new_storage):
        self.prepare_calls.append(new_storage)
        self.storage = new_storage
        # Mirror real NetworkRecorder creating a brand-new PersistenceWorker.
        self.persistence_worker = _FakeWorker()
        self.state = CaptureState.IDLE

    def start_recording(self):
        self.start_calls += 1
        self.state = CaptureState.RECORDING


class _FakeStorage:
    def __init__(self, base_dir, cfg=None):
        self.base_dir = base_dir
        self.capture_dir = str(pathlib.Path(base_dir) / "session-fake")
        self.cfg = cfg
        self.dedup_hits = 0
        self.dedup_bytes_saved = 0
        self.stats = {"failed": 0}


class _FakeBrowserManager:
    def __init__(self, recorder, control_queue, browser_mode="isolated", cfg=None):
        self.recorder = recorder
        self.control_queue = control_queue
        self.browser_mode = browser_mode
        self.cfg = cfg
        self._alive = False
        self._started = False
        self.stopped = False
        self.joined = False
        self.applied_storages: List[Any] = []
        self._screencast_counter = 7
        self._counters = {k: i + 1 for i, k in enumerate(sorted(_EXPECTED_STREAM_KEYS))}

    def start(self):
        self._started = True
        self._alive = True

    def stop(self):
        self.stopped = True
        self._alive = False

    def join(self, timeout=None):
        self.joined = True

    def is_alive(self):
        return self._alive

    def apply_capabilities(self, storage):
        self.applied_storages.append(storage)

    def get_stream_counters(self):
        return dict(self._counters)


def _make_controller(tmp_path: pathlib.Path, events: List[tuple], **kwargs) -> SessionController:
    base_cfg = AppConfig(output_dir=str(tmp_path / "captures"), headless=True)

    def _default_finalize(recorder, bm, storage, stop_browser=False, join_timeout=10.0):
        recorder.state = CaptureState.SEALED
        if stop_browser and bm is not None:
            bm.stop()
            bm.join(timeout=join_timeout)
        return SessionFinalizeResult(
            ok=True,
            capture_dir=str(getattr(storage, "capture_dir", "") or ""),
            session_status="OK",
            storage_errors=[],
        )

    defaults = dict(
        base_cfg=base_cfg,
        on_event=lambda name, payload: events.append((name, payload)),
        storage_factory=_FakeStorage,
        recorder_factory=_FakeRecorder,
        browser_manager_factory=_FakeBrowserManager,
        finalize_fn=_default_finalize,
        har_export_fn=lambda src, out: {"entries": 3, "output_path": out},
        pump_interval_sec=0.01,
        metrics_interval_sec=0.05,
    )
    defaults.update(kwargs)
    return SessionController(**defaults)


@pytest.mark.unit
def test_init_forces_headless_false_without_mutating_global_config(tmp_path: pathlib.Path):
    orig_headless = global_config.headless
    orig_output_dir = global_config.output_dir
    events: List[tuple] = []
    ctrl = _make_controller(tmp_path, events)

    assert ctrl.cfg.headless is False
    assert global_config.headless is orig_headless
    assert global_config.output_dir == orig_output_dir


@pytest.mark.unit
def test_real_storage_manager_capture_dir_and_dedup_metrics(tmp_path: pathlib.Path):
    events: List[tuple] = []
    storage_holder: List[StorageManager] = []

    def _real_storage_factory(base_dir, cfg=None):
        st = StorageManager(base_dir, cfg=cfg)
        storage_holder.append(st)
        return st

    ctrl = _make_controller(tmp_path, events, storage_factory=_real_storage_factory)
    ctrl.launch_browser(mode="isolated")
    try:
        st = storage_holder[0]
        assert ctrl.get_last_or_active_capture_dir() == st.capture_dir
        assert ctrl.get_last_or_active_capture_dir() != str(tmp_path / "captures")

        st.dedup_hits = 4
        st.dedup_bytes_saved = 8192
        snap = ctrl.get_state_snapshot()
        assert snap["capture_dir"] == st.capture_dir
        assert snap["stats"]["dedup_hits"] == 4
        assert snap["stats"]["dedup_bytes_saved"] == 8192

        # Simulate sealed session fallback to session.json["runtime_metrics"]
        st.write_session_info()
        st.dedup_hits = 0
        st.dedup_bytes_saved = 0
        ctrl.recorder.state = CaptureState.SEALED
        snap_sealed = ctrl.get_state_snapshot()
        assert snap_sealed["stats"]["dedup_hits"] == 4
        assert snap_sealed["stats"]["dedup_bytes_saved"] == 8192
    finally:
        storage_holder[0].close_handles()


@pytest.mark.unit
def test_launch_and_prepare_next_session_reattach_on_txn_finalized(tmp_path: pathlib.Path):
    events: List[tuple] = []
    seq_counter = {"n": 0}

    def _numbered_storage(base_dir, cfg=None):
        seq_counter["n"] += 1
        st = _FakeStorage(base_dir, cfg=cfg)
        st.capture_dir = str(pathlib.Path(base_dir) / f"session-{seq_counter['n']}")
        return st

    ctrl = _make_controller(tmp_path, events, storage_factory=_numbered_storage)
    ctrl.launch_browser(mode="isolated")
    initial_worker = ctrl.recorder.persistence_worker
    assert initial_worker.on_txn_finalized is not None

    # Emit transaction then invoke initial worker's callback.
    ctrl.gui_queue.put(GUIEvent(type="COMPLETED", transaction=_make_txn(1)))
    ctrl.drain_once(force_metrics=True)
    initial_worker.on_txn_finalized(
        {
            "sequence": 1,
            "resource": {"file_path": "resources/1.json", "size": 55, "sha256": "aa", "mime_type": "application/json", "extension": ".json"},
            "body_status": BodyStatus.SAVED.value,
            "post_data_file": "request_bodies/1.bin",
            "request_body_status": BodyStatus.SAVED.value,
        }
    )
    assert ctrl.ring.get(1)["resource"]["size"] == 55
    assert any(name == "txn_finalized" and payload["sequence"] == 1 for name, payload in events)

    # Start recording from SEALED must call prepare_next_session AND re-attach hook on new worker.
    ctrl.recorder.state = CaptureState.SEALED
    events.clear()
    ctrl.start_recording()
    new_worker = ctrl.recorder.persistence_worker
    assert new_worker is not initial_worker
    assert len(ctrl.recorder.prepare_calls) == 1
    assert new_worker.on_txn_finalized is not None
    assert ctrl.browser_manager.applied_storages[-1] is ctrl.storage

    ctrl.gui_queue.put(GUIEvent(type="COMPLETED", transaction=_make_txn(10)))
    ctrl.drain_once()
    new_worker.on_txn_finalized(
        {
            "sequence": 10,
            "resource": {"file_path": "resources/10.json", "size": 99, "sha256": "bb", "mime_type": "application/json", "extension": ".json"},
            "body_status": BodyStatus.SAVED.value,
            "post_data_file": None,
            "request_body_status": None,
        }
    )
    assert ctrl.ring.get(10)["body_size"] == 99
    assert any(name == "txn_finalized" and payload["sequence"] == 10 for name, payload in events)


@pytest.mark.unit
def test_update_settings_isolated_and_busy_guard(tmp_path: pathlib.Path):
    orig_max = global_config.max_screenshots
    events: List[tuple] = []
    ctrl = _make_controller(tmp_path, events)

    updated = ctrl.update_settings({"max_screenshots": 250, "enable_dedup": False})
    assert updated.max_screenshots == 250
    assert updated.enable_dedup is False
    assert ctrl.cfg.max_screenshots == 250
    assert global_config.max_screenshots == orig_max

    ctrl.launch_browser()
    ctrl.start_recording()
    with pytest.raises(SessionBusyError):
        ctrl.update_settings({"max_screenshots": 10})

    # Stopping / resetting also raise SessionBusyError.
    ctrl.recorder.state = CaptureState.IDLE
    ctrl._stopping = True
    with pytest.raises(SessionBusyError):
        ctrl.update_settings({"max_screenshots": 10})
    ctrl._stopping = False
    ctrl._resetting_session = True
    with pytest.raises(SessionBusyError):
        ctrl.update_settings({"max_screenshots": 10})


@pytest.mark.unit
def test_lock_free_counters_and_event_names(tmp_path: pathlib.Path):
    events: List[tuple] = []
    ctrl = _make_controller(tmp_path, events)
    ctrl.launch_browser()
    ctrl.gui_msg_queue.put({"type": "STATE", "state": "READY"})
    ctrl.gui_queue.put({"type": "WS_UPDATED", "stats": 3})
    ctrl.gui_queue.put(GUIEvent(type="STARTED", transaction=_make_txn(1)))
    ctrl.drain_once(force_metrics=True)

    snap = ctrl.get_state_snapshot()
    assert set(snap["counters"].keys()) == _EXPECTED_STREAM_KEYS
    assert snap["screencast_count"] == 7
    assert snap["stats"]["ws_sse"] == 3 + snap["counters"]["sse"]
    assert snap["stats"]["storage"] == (
        snap["counters"]["web_storage"]
        + snap["counters"]["indexeddb"]
        + snap["counters"]["cache_storage"]
        + snap["counters"]["cookies"]
    )

    event_names = {name for name, _ in events}
    assert {"state", "txn", "stats", "counters"}.issubset(event_names)
    counters_ev = next(payload for name, payload in events if name == "counters")
    assert set(counters_ev.keys()) == {"counters", "screencast_count"}
    assert set(counters_ev["counters"].keys()) == _EXPECTED_STREAM_KEYS
    assert counters_ev["screencast_count"] == 7


@pytest.mark.unit
def test_stop_ignores_stale_session_gen_and_new_session_clears(tmp_path: pathlib.Path):
    events: List[tuple] = []
    ctrl = _make_controller(tmp_path, events)
    ctrl.launch_browser()
    ctrl.gui_msg_queue.put({"type": "STATE", "state": "READY"})
    ctrl.drain_once()
    ctrl.start_recording()
    old_gen = ctrl._session_gen
    old_capture_dir = ctrl.storage.capture_dir

    # Inject stale RECORDING_STOPPED with mismatched session_gen; must be ignored.
    ctrl._stopping = True
    ctrl.gui_msg_queue.put(
        {
            "type": "STATE",
            "state": "RECORDING_STOPPED",
            "session_gen": old_gen + 99,
            "storage": ctrl.storage,
            "finalize_result": SessionFinalizeResult(
                ok=True,
                capture_dir=old_capture_dir,
                session_status="OK",
                storage_errors=[],
            ),
        }
    )
    ctrl.drain_once()
    assert ctrl._stopping is True

    # Real stop completes on daemon thread.
    ctrl._stopping = False
    t_stop = ctrl.stop_recording()
    assert t_stop is not None and t_stop.daemon is True
    assert _wait_until(lambda: not t_stop.is_alive())
    ctrl.drain_once()
    assert ctrl._stopping is False
    assert ctrl.get_last_or_active_capture_dir() == old_capture_dir

    # New session runs on daemon thread, saves _last_capture_dir, and resets active refs.
    t_new = ctrl.new_session()
    assert t_new is not None and t_new.daemon is True
    assert _wait_until(lambda: not t_new.is_alive())
    ctrl.drain_once()
    assert ctrl.storage is None
    assert ctrl.recorder is None
    assert ctrl.browser_manager is None
    assert ctrl.get_last_or_active_capture_dir() == old_capture_dir
    assert ctrl.get_state_snapshot()["browser_state"] == "IDLE"


@pytest.mark.unit
def test_export_har_done_and_error_events(tmp_path: pathlib.Path):
    events: List[tuple] = []
    ctrl = _make_controller(tmp_path, events)
    ctrl.launch_browser()
    out_ok = str(tmp_path / "out.har")
    t1 = ctrl.export_har(out_ok)
    assert t1.daemon is True
    assert _wait_until(lambda: not t1.is_alive())
    ctrl.drain_once()
    done = next(payload for name, payload in events if name == "har_done")
    assert set(done.keys()) == {"summary", "src_dir", "output_path"}
    assert done["output_path"] == out_ok

    # Failure emits har_error
    events.clear()
    def _boom(src, out):
        raise RuntimeError("disk full")
    ctrl._har_export_fn = _boom
    t2 = ctrl.export_har(str(tmp_path / "fail.har"))
    assert _wait_until(lambda: not t2.is_alive())
    ctrl.drain_once()
    err = next(payload for name, payload in events if name == "har_error")
    assert set(err.keys()) == {"error", "src_dir", "output_path"}
    assert "disk full" in err["error"]


@pytest.mark.unit
def test_onboarding_banner_lifecycle_and_pump_shutdown(tmp_path: pathlib.Path):
    events: List[tuple] = []
    ctrl = _make_controller(tmp_path, events)
    ctrl.start_pump()
    try:
        ctrl.launch_browser(mode="main_chrome")
        ctrl.gui_msg_queue.put(
            {
                "type": "STATE",
                "state": "WAITING_FOR_CHROME_DEBUG",
                "url": "chrome://inspect/#remote-debugging",
                "user_data_dir": "C:/ChromeProfile",
            }
        )
        assert _wait_until(
            lambda: ctrl.get_state_snapshot()["browser_state"] == "WAITING_FOR_CHROME_DEBUG"
        )
        snap = ctrl.get_state_snapshot()
        assert snap["onboarding"] == {
            "url": "chrome://inspect/#remote-debugging",
            "user_data_dir": "C:/ChromeProfile",
        }

        ctrl.gui_msg_queue.put({"type": "STATE", "state": "READY"})
        assert _wait_until(lambda: ctrl.get_state_snapshot()["browser_state"] == "READY")
        assert ctrl.get_state_snapshot()["onboarding"] is None
    finally:
        ctrl.shutdown(timeout=2.0)

    assert ctrl._pump_thread is None
    assert ctrl.browser_manager.stopped is True
