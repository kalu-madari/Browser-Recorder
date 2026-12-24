"""Unit tests for record_cli.py exit/stdout contract and BrowserManager gating.

Covers:
- SAF-07: --duration validation (exit 2, no directories created), startup failure
  (exit 1, FAILED_STARTUP, 1 SESSION SUMMARY), stdout purity on exit 0, and zero
  print() calls in browser_manager.py.
- SAF-05: required storage write failure surfaces as exit 3 with empty stdout.
- REC-01: BrowserManager maps main_frame pre-gate when IDLE without persisting
  navigation.jsonl, and drops DOM/download/mutation/interaction events outside
  CaptureState.RECORDING (IDLE, DRAINING, SEALED).
"""

import json
import os
import queue
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest

import browser_manager as bm_mod
import config as config_mod
import network_recorder as nr_mod
import record_cli
import storage as storage_mod
from models import CaptureState, SCHEMA_VERSION
from recorder_tests.conftest import FakeFrame, FakePage


def _restore_global_config(monkeypatch: pytest.MonkeyPatch) -> None:
    """Snapshot config.config fields mutated by record_cli.main() for cleanup."""
    for field_name in (
        "output_dir",
        "headless",
        "browser_mode",
        "enable_cdp",
        "enable_dom_snapshots",
        "enable_interactions",
        "extension_path",
        "user_data_dir",
    ):
        monkeypatch.setattr(
            config_mod.config,
            field_name,
            getattr(config_mod.config, field_name),
        )


def _find_single_capture_dir(base_dir: Path) -> Path:
    entries = [p for p in base_dir.iterdir() if p.is_dir() and p.name != "_user_data"]
    assert len(entries) == 1, f"Expected 1 capture dir under {base_dir}, got {entries}"
    return entries[0]


def _count_session_summaries(capture_dir: Path) -> int:
    log_text = (capture_dir / "network_log.txt").read_text(encoding="utf-8")
    return log_text.count("SESSION SUMMARY")


def _make_fake_browser_class(
    *,
    messages: List[Dict[str, Any]],
    alive_after_start: bool = False,
):
    """Build a fake BrowserManager class that never launches a real browser."""

    class _FakeBrowserManager:
        def __init__(
            self,
            recorder,
            gui_msg_queue: queue.Queue,
            start_url: str = None,
            browser_mode: str = None,
            cfg=None,
        ) -> None:
            self.recorder = recorder
            self.gui_msg_queue = gui_msg_queue
            self.start_url = start_url
            self.browser_mode = browser_mode
            self.cfg = cfg
            self._alive = False
            self.stopped = False
            self.joined = False

        def start(self) -> None:
            self._alive = alive_after_start
            for msg in messages:
                self.gui_msg_queue.put(msg)

        def is_alive(self) -> bool:
            return self._alive

        def stop(self) -> None:
            self.stopped = True
            self._alive = False

        def join(self, timeout=None) -> None:
            self.joined = True

    return _FakeBrowserManager


class _FakeDownload:
    def __init__(self, url: str = "http://example.com/file.bin", name: str = "file.bin") -> None:
        self.url = url
        self.suggested_filename = name


class _EvalFrame(FakeFrame):
    """FakeFrame tracking evaluate() calls to verify gating."""

    def __init__(self, guid: str, page: FakePage, url: str = "http://example.com/") -> None:
        super().__init__(guid, page, url=url)
        self.evaluate_calls = 0

    def evaluate(self, script: str):
        self.evaluate_calls += 1
        return "<html><body>hi</body></html>"


class _FramesPage(FakePage):
    """FakePage exposing a frames list for capture_all_frames checks."""

    def __init__(self, page_id: str, frames: List[_EvalFrame]) -> None:
        super().__init__(page_id)
        self.frames = frames
        if frames:
            self.main_frame = frames[0]

    def title(self) -> str:
        return "Example"


@pytest.mark.unit
@pytest.mark.parametrize("bad_duration", ["-1", "nan", "inf", "-inf"])
def test_invalid_duration_exits_2_without_creating_dirs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    bad_duration: str,
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"
    rc = record_cli.main(
        ["--url", "http://example.com", "--output-dir", str(out), f"--duration={bad_duration}"]
    )
    captured = capsys.readouterr()
    assert rc == 2
    assert captured.out == ""
    assert "duration" in captured.err.lower()
    assert not out.exists()


@pytest.mark.unit
def test_argparse_space_separated_neg_inf_exits_2_without_creating_dirs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as exc_info:
        record_cli.main(
            ["--url", "http://example.com", "--output-dir", str(out), "--duration", "-inf"]
        )
    captured = capsys.readouterr()
    assert exc_info.value.code == 2
    assert captured.out == ""
    assert not out.exists()


@pytest.mark.unit
@pytest.mark.parametrize(
    "messages",
    [
        [{"type": "STATE", "state": "ERROR", "error": "Chromium launch failed"}],
        [],
    ],
    ids=["state_error", "thread_exited_without_ready"],
)
def test_startup_failure_exits_1_with_failed_startup_summary(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    messages: List[Dict[str, Any]],
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"
    monkeypatch.setattr(
        bm_mod,
        "BrowserManager",
        _make_fake_browser_class(messages=messages, alive_after_start=False),
    )

    rc = record_cli.main(
        ["--url", "http://example.com", "--output-dir", str(out), "--duration", "0.05"]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert captured.err.strip() != ""

    capture_dir = _find_single_capture_dir(out)
    session_data = json.loads((capture_dir / "session.json").read_text(encoding="utf-8"))
    assert session_data["session_status"] == "FAILED_STARTUP"
    assert _count_session_summaries(capture_dir) == 1


@pytest.mark.unit
def test_runtime_browser_error_exits_1_with_failed_runtime_summary(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"
    monkeypatch.setattr(
        bm_mod,
        "BrowserManager",
        _make_fake_browser_class(
            messages=[
                {"type": "STATE", "state": "READY"},
                {"type": "STATE", "state": "ERROR", "error": "Tab crashed mid-recording"},
            ],
            alive_after_start=True,
        ),
    )

    rc = record_cli.main(
        ["--url", "http://example.com", "--output-dir", str(out), "--duration", "2.0"]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert "Tab crashed mid-recording" in captured.err

    capture_dir = _find_single_capture_dir(out)
    session_data = json.loads((capture_dir / "session.json").read_text(encoding="utf-8"))
    assert session_data["session_status"] == "FAILED_RUNTIME"
    assert _count_session_summaries(capture_dir) == 1


@pytest.mark.unit
def test_trailing_state_error_behind_gui_events_exits_1_failed_runtime(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"
    seen_separate_queues = []

    class _TrailingErrorBM:
        def __init__(self, recorder, state_queue, start_url=None, browser_mode=None, cfg=None) -> None:
            self.recorder = recorder
            self.state_queue = state_queue
            self._alive = False
            seen_separate_queues.append(recorder.gui_queue is None)

        def start(self) -> None:
            self._alive = True
            # Headless CLI uses None null sink so WS/UI events never share or flood state_queue
            assert self.recorder.gui_queue is None
            assert self.recorder.ui_event_queue is None
            self.state_queue.put({"type": "STATE", "state": "READY"})

        def is_alive(self) -> bool:
            return self._alive

        def stop(self) -> None:
            # Emit a trailing ERROR during teardown after --duration has expired
            self.state_queue.put({"type": "STATE", "state": "ERROR", "error": "Late teardown crash"})
            self._alive = False

        def join(self, timeout=None) -> None:
            pass

    monkeypatch.setattr(bm_mod, "BrowserManager", _TrailingErrorBM)

    rc = record_cli.main(
        ["--url", "http://example.com", "--output-dir", str(out), "--duration", "0.02"]
    )
    captured = capsys.readouterr()
    assert seen_separate_queues == [True]
    assert rc == 1
    assert captured.out == ""
    assert "Late teardown crash" in captured.err

    capture_dir = _find_single_capture_dir(out)
    session_data = json.loads((capture_dir / "session.json").read_text(encoding="utf-8"))
    assert session_data["session_status"] == "FAILED_RUNTIME"
    assert _count_session_summaries(capture_dir) == 1


@pytest.mark.unit
def test_browser_failure_also_prints_storage_errors_to_stderr(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"

    class _FailingStorageManager(storage_mod.StorageManager):
        def __init__(self, base_dir: str, cfg=None) -> None:
            super().__init__(base_dir, cfg=cfg)
            self._record_write_result(
                storage_mod.StorageWriteResult(
                    ok=False,
                    path=self.manifest_path,
                    error="manifest write failed during crash",
                    required=True,
                )
            )

    monkeypatch.setattr(storage_mod, "StorageManager", _FailingStorageManager)
    monkeypatch.setattr(
        bm_mod,
        "BrowserManager",
        _make_fake_browser_class(
            messages=[{"type": "STATE", "state": "ERROR", "error": "Launch boom"}],
            alive_after_start=False,
        ),
    )

    rc = record_cli.main(
        ["--url", "http://example.com", "--output-dir", str(out), "--duration", "0.05"]
    )
    captured = capsys.readouterr()
    assert rc == 1
    assert captured.out == ""
    assert "Launch boom" in captured.err
    assert "manifest write failed during crash" in captured.err


@pytest.mark.unit
def test_storage_failure_exits_3_with_empty_stdout(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _restore_global_config(monkeypatch)
    out = tmp_path / "out"

    class _FailingStorageManager(storage_mod.StorageManager):
        def __init__(self, base_dir: str, cfg=None) -> None:
            super().__init__(base_dir, cfg=cfg)
            self._record_write_result(
                storage_mod.StorageWriteResult(
                    ok=False,
                    path=self.manifest_path,
                    error="disk full simulated",
                    required=True,
                )
            )

    monkeypatch.setattr(storage_mod, "StorageManager", _FailingStorageManager)
    monkeypatch.setattr(
        bm_mod,
        "BrowserManager",
        _make_fake_browser_class(
            messages=[{"type": "STATE", "state": "READY"}],
            alive_after_start=True,
        ),
    )

    rc = record_cli.main(
        ["--url", "http://example.com", "--output-dir", str(out), "--duration", "0.05"]
    )
    captured = capsys.readouterr()
    assert rc == 3
    assert captured.out == ""
    assert "disk full simulated" in captured.err


@pytest.mark.unit
def test_clean_run_exits_0_with_capture_dir_only_on_stdout(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _restore_global_config(monkeypatch)
    snapshot_fields = (
        "enable_cdp",
        "enable_dom_snapshots",
        "enable_interactions",
        "output_dir",
        "headless",
        "browser_mode",
        "extension_path",
        "user_data_dir",
    )
    before = {k: getattr(config_mod.config, k) for k in snapshot_fields}
    captured_cfg = {}

    base_fake_cls = _make_fake_browser_class(
        messages=[{"type": "STATE", "state": "READY"}],
        alive_after_start=True,
    )

    class _CapturingFakeBrowser(base_fake_cls):
        def __init__(self, *args, **kwargs):
            captured_cfg["cfg"] = kwargs.get("cfg")
            super().__init__(*args, **kwargs)

    out = tmp_path / "out"
    monkeypatch.setattr(bm_mod, "BrowserManager", _CapturingFakeBrowser)

    rc = record_cli.main(
        [
            "--url",
            "http://example.com",
            "--output-dir",
            str(out),
            "--duration",
            "0.05",
            "--no-cdp",
            "--no-dom",
            "--no-interactions",
        ]
    )
    captured = capsys.readouterr()
    assert rc == 0
    assert "DEBUG:" not in captured.out
    lines = captured.out.splitlines()
    assert len(lines) == 1
    capture_dir = Path(lines[0])
    assert capture_dir.is_dir()
    assert capture_dir.parent == out

    injected = captured_cfg["cfg"]
    assert injected is not None
    assert injected.enable_cdp is False
    assert injected.enable_dom_snapshots is False
    assert injected.enable_interactions is False
    after = {k: getattr(config_mod.config, k) for k in snapshot_fields}
    assert after == before

    session_data = json.loads((capture_dir / "session.json").read_text(encoding="utf-8"))
    assert session_data["schema_version"] == SCHEMA_VERSION
    assert session_data["schema_version"] == 3
    assert session_data["session_status"] == "OK"
    assert _count_session_summaries(capture_dir) == 1


@pytest.mark.unit
def test_navigation_maps_main_frame_before_gate_when_idle(
    isolated_capture_dir: str,
    gui_queue: queue.Queue,
) -> None:
    cfg = config_mod.AppConfig(output_dir=isolated_capture_dir)
    storage = storage_mod.StorageManager(isolated_capture_dir, cfg=cfg)
    recorder = nr_mod.NetworkRecorder(storage, gui_queue, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, gui_queue, cfg=cfg)

    page = FakePage("page-001")
    main_frame = FakeFrame("f-main", page, url="http://example.com/")
    page.main_frame = main_frame
    bm.pages_by_id["page-001"] = page
    bm.primary_page = page

    assert recorder.state == CaptureState.IDLE
    bm._handle_navigation_event(
        "page-001",
        {"frame": {"id": "CDP-MAIN-1", "url": "http://example.com/start"}, "type": "Typed"},
        is_within_document=False,
    )

    assert recorder.frame_registry.get_cdp_frame_id(main_frame) == "CDP-MAIN-1"
    nav_path = Path(storage.navigation_manifest_path)
    assert nav_path.read_text(encoding="utf-8").strip() == ""
    assert bm.command_queue.empty()


@pytest.mark.unit
def test_navigation_for_closed_unknown_page_does_not_corrupt_primary_frame(
    isolated_capture_dir: str,
    gui_queue: queue.Queue,
) -> None:
    cfg = config_mod.AppConfig(output_dir=isolated_capture_dir)
    storage = storage_mod.StorageManager(isolated_capture_dir, cfg=cfg)
    recorder = nr_mod.NetworkRecorder(storage, gui_queue, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, gui_queue, cfg=cfg)

    primary = FakePage("page-001")
    primary_frame = FakeFrame("f-primary", primary, url="http://example.com/")
    primary.main_frame = primary_frame
    bm.pages_by_id["page-001"] = primary
    bm.primary_page = primary
    recorder.frame_registry.map_frame(primary_frame, "CDP-PRIMARY")

    # Simulate stale queued navigation event for a secondary page already removed
    bm._handle_navigation_event(
        "page-closed-002",
        {"frame": {"id": "CDP-DEAD-TAB", "url": "http://closed.example/"}, "type": "Link"},
        is_within_document=False,
    )

    assert recorder.frame_registry.get_cdp_frame_id(primary_frame) == "CDP-PRIMARY"


@pytest.mark.unit
@pytest.mark.parametrize(
    "target_state",
    [CaptureState.IDLE, CaptureState.DRAINING, CaptureState.SEALED],
)
def test_browser_manager_drops_non_network_events_outside_recording(
    isolated_capture_dir: str,
    gui_queue: queue.Queue,
    target_state: CaptureState,
) -> None:
    cfg = config_mod.AppConfig(output_dir=isolated_capture_dir, enable_dom_snapshots=True)
    storage = storage_mod.StorageManager(isolated_capture_dir, cfg=cfg)
    recorder = nr_mod.NetworkRecorder(storage, gui_queue, cfg=cfg)
    bm = bm_mod.BrowserManager(recorder, gui_queue, cfg=cfg)

    page = _FramesPage("page-001", [])
    frame = _EvalFrame("f-1", page, url="http://example.com/")
    page.frames = [frame]
    page.main_frame = frame
    bm.pages_by_id["page-001"] = page
    bm.primary_page = page

    if target_state == CaptureState.DRAINING:
        recorder.start_recording()
        recorder.begin_drain()
    elif target_state == CaptureState.SEALED:
        recorder.start_recording()
        recorder.seal_and_flush()
    assert recorder.state == target_state

    # Enqueue hooks should drop outside RECORDING
    bm._on_download("page-001", _FakeDownload())
    bm._on_mutation({"page": page, "frame": frame}, [{"type": "childList"}])
    bm._on_interaction({"page": page, "frame": frame}, {"event_type": "click"})
    assert bm.command_queue.empty()

    # Handler methods should also drop outside RECORDING
    bm.capture_frame_dom(frame, "page-001", "manual")
    bm.capture_all_frames(page, "page-001", "manual")
    bm._handle_download("page-001", _FakeDownload())
    bm._handle_mutation({"page": page, "frame": frame}, [{"type": "childList"}])
    bm._handle_interaction({"page": page, "frame": frame}, {"event_type": "click"})

    assert frame.evaluate_calls == 0
    assert Path(storage.dom_manifest_path).read_text(encoding="utf-8").strip() == ""
    assert Path(storage.interaction_manifest_path).read_text(encoding="utf-8").strip() == ""
    assert not os.path.exists(os.path.join(storage.capture_dir, "downloads.jsonl"))
    assert not os.path.exists(os.path.join(storage.capture_dir, "mutations.jsonl"))


@pytest.mark.unit
def test_browser_manager_has_no_print_calls() -> None:
    bm_path = Path(bm_mod.__file__)
    src = bm_path.read_text(encoding="utf-8")
    matches = re.findall(r"\bprint\s*\(", src)
    assert matches == [], f"Unexpected print() calls found in browser_manager.py: {matches}"
