"""Phase 16 tests: Continuous CDP screencast recording and optional ffmpeg export.

Covers SCR-01..SCR-03, locked decisions D-01..D-11, and threats T-16-01..T-16-09.
"""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import queue
import shutil
import struct
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
import zlib

import pytest

import browser_manager as bm_mod
from config import AppConfig
import export_screencast_cli
from network_recorder import NetworkRecorder, finalize_capture_session
import record_cli
from replay.errors import RecordingCorruption, ReplayWarning, UnsupportedReplayFeature
from replay.session import _OBSERVATIONAL_V2_STREAMS, ReplayResult, ReplaySession
import screencast_exporter as sc_exp
from storage import StorageManager


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _make_png_bytes(width: int, height: int, rgb: Tuple[int, int, int]) -> bytes:
    """Build a valid RGB PNG using stdlib only (no Pillow dependency)."""
    def _chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    raw_row = bytes([0]) + bytes(rgb) * width
    raw = raw_row * height
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND", b"")
    )


def _snapshot_tree(root: Path) -> Dict[str, Tuple[int, int]]:
    """Capture relative path -> (size, mtime_ns) snapshot to assert read-only access."""
    snap: Dict[str, Tuple[int, int]] = {}
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            full = Path(dirpath) / name
            st = full.stat()
            snap[full.relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)
    return snap


def _write_minimal_capture(
    cap_dir: Path,
    *,
    screencast_rows: Optional[List[Dict[str, Any]]] = None,
    session_extra: Optional[Dict[str, Any]] = None,
) -> Path:
    cap_dir.mkdir(parents=True, exist_ok=True)
    session = {
        "session_id": "sc-test-001",
        "browser": "Chromium",
        "schema_version": 3,
    }
    if session_extra:
        session.update(session_extra)
    (cap_dir / "session.json").write_text(json.dumps(session), encoding="utf-8")
    (cap_dir / "manifest.jsonl").write_text("", encoding="utf-8")
    (cap_dir / "navigation.jsonl").write_text("", encoding="utf-8")
    if screencast_rows is not None:
        lines = [json.dumps(row) for row in screencast_rows]
        (cap_dir / "screencast.jsonl").write_text(
            ("\n".join(lines) + "\n") if lines else "",
            encoding="utf-8",
        )
    return cap_dir


class _FakeCDPSession:
    """Records CDP send/on calls in exact execution order."""

    def __init__(self, *, fail_ack: bool = False, fail_stop: bool = False) -> None:
        self.calls: List[Tuple[str, Any]] = []
        self.listeners: Dict[str, List[Any]] = {}
        self.fail_ack = fail_ack
        self.fail_stop = fail_stop

    def on(self, event_name: str, handler: Any) -> None:
        self.listeners.setdefault(event_name, []).append(handler)
        self.calls.append(("on", event_name))

    def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        self.calls.append(("send", method, params))
        if method == "Page.screencastFrameAck" and self.fail_ack:
            raise RuntimeError("Target closed during ACK")
        if method == "Page.stopScreencast" and self.fail_stop:
            raise RuntimeError("Target closed during stopScreencast")


def _make_bm(tmp_path: Path, cfg: AppConfig):
    storage = StorageManager(str(tmp_path / "captures"), cfg=cfg)
    recorder = NetworkRecorder(storage, None, cfg=cfg)
    ctrl_q: queue.Queue = queue.Queue(maxsize=64)
    bm = bm_mod.BrowserManager(recorder, ctrl_q, browser_mode="isolated", cfg=cfg)
    return storage, recorder, bm


def _start_animated_server() -> Tuple[ThreadingHTTPServer, int]:
    html = (
        "<!doctype html><html><head><title>Screencast Test</title>"
        "<style>"
        "body { margin: 0; font-family: sans-serif; }"
        "#box { width: 200px; height: 200px; background: #1e88e5; transition: transform 0.05s linear; }"
        "</style></head>"
        "<body><div id='box'>frame</div><script>"
        "const box = document.getElementById('box');"
        "const colors = ['#1e88e5', '#e53935', '#43a047', '#fb8c00', '#8e24aa'];"
        "let n = 0;"
        "function tick() {"
        "  n += 1;"
        "  box.style.background = colors[n % colors.length];"
        "  box.style.transform = 'translateX(' + ((n * 17) % 160) + 'px)';"
        "  box.textContent = 'frame ' + n;"
        "  requestAnimationFrame(tick);"
        "}"
        "requestAnimationFrame(tick);"
        "</script></body></html>"
    ).encode("utf-8")

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def _wait_ready(ctrl_q: queue.Queue, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = ctrl_q.get(timeout=0.2)
        except queue.Empty:
            continue
        if isinstance(msg, dict) and msg.get("type") == "STATE":
            if msg.get("state") == "READY":
                return True
            if msg.get("state") in ("FAILED", "ERROR", "STOPPED"):
                return False
    return False


# ---------------------------------------------------------------------------
# Unit tests: config, CLI, capabilities, ACK, caps, dedup, replay warning
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_appconfig_screencast_defaults() -> None:
    cfg = AppConfig()
    assert cfg.enable_screencast is False
    assert cfg.screencast_format == "jpeg"
    assert cfg.screencast_quality == 70
    assert cfg.screencast_every_nth_frame == 2
    assert cfg.max_screencast_frames == 500
    assert cfg.max_screencast_bytes == 100 * 1024 * 1024


@pytest.mark.unit
def test_record_cli_screencast_flags_and_validation() -> None:
    args = record_cli._parse_args(
        [
            "--url",
            "http://127.0.0.1/",
            "--screencast",
            "--screencast-format",
            "png",
            "--screencast-quality",
            "85",
            "--screencast-every-nth-frame",
            "4",
            "--max-screencast-frames",
            "123",
            "--max-screencast-bytes",
            "456789",
        ]
    )
    assert record_cli._validate_args(args) is None
    cfg = record_cli._build_config(args)
    assert cfg.enable_screencast is True
    assert cfg.screencast_format == "png"
    assert cfg.screencast_quality == 85
    assert cfg.screencast_every_nth_frame == 4
    assert cfg.max_screencast_frames == 123
    assert cfg.max_screencast_bytes == 456789

    pure_args = record_cli._parse_args(
        ["--url", "http://127.0.0.1/", "--pure-cdp", "--screencast"]
    )
    assert record_cli._validate_args(pure_args) is None
    assert record_cli._build_config(pure_args).enable_screencast is False

    with pytest.raises(SystemExit) as exc_info:
        record_cli.main(["--url", "http://127.0.0.1/", "--screencast-format", "webp"])
    assert exc_info.value.code == 2

    invalid_argvs = [
        ["--url", "http://127.0.0.1/", "--screencast-quality", "-1"],
        ["--url", "http://127.0.0.1/", "--screencast-quality", "101"],
        ["--url", "http://127.0.0.1/", "--screencast-every-nth-frame", "0"],
        ["--url", "http://127.0.0.1/", "--max-screencast-frames", "-1"],
        ["--url", "http://127.0.0.1/", "--max-screencast-bytes", "-1"],
    ]
    for argv in invalid_argvs:
        assert record_cli.main(argv) == 2, f"Expected exit 2 for {argv}"


@pytest.mark.unit
def test_apply_capabilities_screencast_states(tmp_path: Path) -> None:
    raw_storage = StorageManager(str(tmp_path / "default_caps"))
    try:
        assert raw_storage.capabilities.get("screencast") != "supported"
    finally:
        raw_storage.close_handles()

    cases = [
        (AppConfig(enable_screencast=True, enable_cdp=True), "supported"),
        (AppConfig(enable_screencast=True, enable_cdp=False), "unsupported_no_cdp"),
        (AppConfig(enable_screencast=False, enable_cdp=True), "disabled"),
        (AppConfig(enable_screencast=False, enable_cdp=False), "disabled"),
    ]
    for idx, (cfg, expected) in enumerate(cases):
        storage, _, bm = _make_bm(tmp_path / f"case_{idx}", cfg)
        try:
            bm.apply_capabilities(storage)
            assert storage.capabilities["screencast"] == expected
        finally:
            storage.close_handles()


@pytest.mark.unit
def test_screencast_ack_sent_immediately_before_decode_cap_and_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = AppConfig(enable_screencast=True, max_screencast_frames=1, screencast_format="jpeg")
    storage, recorder, bm = _make_bm(tmp_path, cfg)
    try:
        recorder.start_recording()
        bm.running = True
        cdp = _FakeCDPSession()
        bm.cdp_sessions["page-001"] = cdp
        bm._start_screencast_on_page("page-001", cdp)
        assert ("send", "Page.startScreencast", {"format": "jpeg", "everyNthFrame": 2, "quality": 70}) in cdp.calls

        events: List[str] = []
        orig_send = cdp.send

        def _tracking_send(method: str, params: Optional[Dict[str, Any]] = None) -> None:
            if method == "Page.screencastFrameAck":
                events.append("ack")
            orig_send(method, params)

        cdp.send = _tracking_send  # type: ignore[method-assign]
        orig_b64decode = base64.b64decode

        def _tracking_decode(*args: Any, **kwargs: Any) -> bytes:
            events.append("decode")
            return orig_b64decode(*args, **kwargs)

        monkeypatch.setattr(base64, "b64decode", _tracking_decode)

        valid_b64 = base64.b64encode(b"\xff\xd8\xffvalid-frame").decode("ascii")
        # 1. Normal frame: ACK must precede base64 decode
        bm._on_cdp_screencast_frame(
            "page-001",
            cdp,
            {"sessionId": 1, "data": valid_b64, "metadata": {"timestamp": 1.0, "deviceWidth": 100, "deviceHeight": 80}},
        )
        assert events[:2] == ["ack", "decode"]

        # 2. Malformed base64 frame: ACK still sent (never raises)
        events.clear()
        bm._screencast_counter = 0
        bm._on_cdp_screencast_frame(
            "page-001",
            cdp,
            {"sessionId": 2, "data": "!!!not-base64!!!", "metadata": {}},
        )
        assert events[0] == "ack"

        # 3. Capped frame: ACK still sent even when capped
        events.clear()
        bm._screencast_capped = True
        bm._on_cdp_screencast_frame(
            "page-001",
            cdp,
            {"sessionId": 3, "data": valid_b64, "metadata": {}},
        )
        assert events == ["ack"]

        # 4. Stopped manager (bm.running is False): ACK still sent
        events.clear()
        bm.running = False
        bm._on_cdp_screencast_frame(
            "page-001",
            cdp,
            {"sessionId": 4, "data": valid_b64, "metadata": {}},
        )
        assert events == ["ack"]

        # 5. Guarded ACK/stop errors never propagate
        failing_cdp = _FakeCDPSession(fail_ack=True, fail_stop=True)
        bm.cdp_sessions["page-002"] = failing_cdp
        bm._screencast_active_pages.add("page-002")
        bm._on_cdp_screencast_frame("page-002", failing_cdp, {"sessionId": 5, "data": valid_b64})
        bm._stop_screencast_on_page("page-002")
        assert "page-002" not in bm._screencast_active_pages

        recorder.seal_and_flush()
        storage.finalize()
    finally:
        storage.close_handles()


@pytest.mark.unit
def test_screencast_logical_caps_and_single_truncation_marker(tmp_path: Path) -> None:
    frame_bytes = b"\xff\xd8\xff" + (b"A" * 97)  # exactly 100 bytes
    frame_b64 = base64.b64encode(frame_bytes).decode("ascii")

    # Case A: max_screencast_frames hit with identical frames (Phase 14 dedup reused)
    cfg_frames = AppConfig(
        enable_screencast=True,
        enable_dedup=True,
        max_screencast_frames=2,
        max_screencast_bytes=10 * 1024 * 1024,
    )
    st_f, rec_f, bm_f = _make_bm(tmp_path / "cap_frames", cfg_frames)
    try:
        rec_f.start_recording()
        bm_f.running = True
        cdp_f = _FakeCDPSession()
        bm_f.cdp_sessions["page-001"] = cdp_f
        bm_f._start_screencast_on_page("page-001", cdp_f)
        for sid in range(1, 5):
            bm_f._on_cdp_screencast_frame(
                "page-001",
                cdp_f,
                {"sessionId": sid, "data": frame_b64, "metadata": {"timestamp": float(sid), "deviceWidth": 64, "deviceHeight": 48}},
            )
        assert bm_f._ss_counter == 0
        assert bm_f._ss_bytes_written == 0
        assert any(c[0] == "send" and c[1] == "Page.stopScreencast" for c in cdp_f.calls)
        rec_f.seal_and_flush()
        st_f.finalize()

        rows_f = _read_jsonl(Path(st_f.capture_dir) / "screencast.jsonl")
        normal_f = [r for r in rows_f if not r.get("truncated")]
        markers_f = [r for r in rows_f if r.get("truncated")]
        assert len(normal_f) == 2
        assert normal_f[0]["file_path"] == normal_f[1]["file_path"]
        assert len(markers_f) == 1
        assert markers_f[0]["truncation_reason"] == "max_screencast_frames"
        assert markers_f[0]["file_path"] is None

        session_f = json.loads(Path(st_f.session_path).read_text(encoding="utf-8"))
        assert session_f["runtime_metrics"]["dedup_hits"] >= 1
    finally:
        st_f.close_handles()

    # Case B: max_screencast_bytes counts logical decoded bytes even when deduped on disk
    cfg_bytes = AppConfig(
        enable_screencast=True,
        enable_dedup=True,
        max_screencast_frames=50,
        max_screencast_bytes=250,  # allows 2 x 100B logical frames; 3rd exceeds 250B
    )
    st_b, rec_b, bm_b = _make_bm(tmp_path / "cap_bytes", cfg_bytes)
    try:
        rec_b.start_recording()
        bm_b.running = True
        cdp_b = _FakeCDPSession()
        bm_b.cdp_sessions["page-001"] = cdp_b
        bm_b._start_screencast_on_page("page-001", cdp_b)
        for sid in range(1, 5):
            bm_b._on_cdp_screencast_frame(
                "page-001",
                cdp_b,
                {"sessionId": sid, "data": frame_b64, "metadata": {"timestamp": float(sid), "deviceWidth": 64, "deviceHeight": 48}},
            )
        assert bm_b._ss_counter == 0
        assert bm_b._ss_bytes_written == 0
        assert bm_b._screencast_bytes_written == 200
        assert any(c[0] == "send" and c[1] == "Page.stopScreencast" for c in cdp_b.calls)
        rec_b.seal_and_flush()
        st_b.finalize()

        rows_b = _read_jsonl(Path(st_b.capture_dir) / "screencast.jsonl")
        normal_b = [r for r in rows_b if not r.get("truncated")]
        markers_b = [r for r in rows_b if r.get("truncated")]
        assert len(normal_b) == 2
        assert normal_b[0]["file_path"] == normal_b[1]["file_path"]
        assert len(markers_b) == 1
        assert markers_b[0]["truncation_reason"] == "max_screencast_bytes"
        assert markers_b[0]["file_path"] is None

        session_b = json.loads(Path(st_b.session_path).read_text(encoding="utf-8"))
        assert session_b["runtime_metrics"]["dedup_hits"] >= 1
    finally:
        st_b.close_handles()


@pytest.mark.unit
def test_screencast_manifest_observational_in_replay(tmp_path: Path) -> None:
    assert ("screencast frames", "screencast.jsonl") in _OBSERVATIONAL_V2_STREAMS
    cap = _write_minimal_capture(
        tmp_path / "obs_cap",
        screencast_rows=[
            {
                "frame_id": "sc-000001",
                "page_id": "page-001",
                "timestamp": "2026-12-24T12:00:00",
                "cdp_timestamp": 1.0,
                "session_id": 1,
                "width": 100,
                "height": 80,
                "format": "jpeg",
                "size": 10,
                "file_path": "screencast/page-001_000001.jpg",
                "truncated": False,
            }
        ],
    )
    session = ReplaySession(str(cap), strict=True)
    session._load_recording()
    result = ReplayResult(
        capture_dir=session.capture_dir,
        fatal_mismatches=list(session._fatal_mismatches),
        warnings=list(session._warnings),
        fulfilled_count=0,
        aborted_count=0,
        pending_transactions=[],
        strict=True,
        unsupported_features=list(session._unsupported_features),
        truncated_files=list(session.loader.truncated_files),
    )
    assert result.verdict == "PASS"
    assert not any(isinstance(w, UnsupportedReplayFeature) and "screencast" in w.message for w in result.unsupported_features)
    assert any(
        isinstance(w, ReplayWarning) and not isinstance(w, UnsupportedReplayFeature) and "screencast" in w.message.lower()
        for w in result.warnings
    )


# ---------------------------------------------------------------------------
# Unit tests: screencast_exporter.py & export_screencast_cli.py
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_export_screencast_missing_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cap = _write_minimal_capture(tmp_path / "cap")
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(RuntimeError, match="(?i)ffmpeg"):
        sc_exp.export_screencast_video(str(cap), str(tmp_path / "out.mp4"))
    assert export_screencast_cli.main([str(cap), "-o", str(tmp_path / "out.mp4")]) == 1


@pytest.mark.unit
def test_export_screencast_rejects_bad_extension_and_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: "ffmpeg")
    cap_empty = _write_minimal_capture(tmp_path / "cap_empty", screencast_rows=[])

    with pytest.raises(ValueError, match="Unsupported output extension"):
        sc_exp.export_screencast_video(str(cap_empty), str(tmp_path / "out.avi"))
    assert export_screencast_cli.main([str(cap_empty), "-o", str(tmp_path / "out.avi")]) == 2

    assert export_screencast_cli.main([str(tmp_path / "missing_dir"), "-o", str(tmp_path / "out.mp4")]) == 2

    with pytest.raises(ValueError, match="No screencast frames"):
        sc_exp.export_screencast_video(str(cap_empty), str(tmp_path / "out.mp4"))
    assert export_screencast_cli.main([str(cap_empty), "-o", str(tmp_path / "out.mp4")]) == 2

    cap_only_marker = _write_minimal_capture(
        tmp_path / "cap_marker",
        screencast_rows=[
            {"frame_id": "sc-cap-000000", "page_id": "page-001", "file_path": None, "truncated": True}
        ],
    )
    assert export_screencast_cli.main([str(cap_only_marker), "-o", str(tmp_path / "out.mp4")]) == 2


@pytest.mark.unit
def test_export_screencast_rejects_path_traversal_and_concat_injection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: "ffmpeg")

    bad_paths = [
        "../escape.jpg",
        str((tmp_path / "abs.jpg").resolve()),
    ]
    for idx, bad_rel in enumerate(bad_paths):
        cap = _write_minimal_capture(
            tmp_path / f"trav_{idx}",
            screencast_rows=[{"page_id": "page-001", "file_path": bad_rel, "truncated": False}],
        )
        with pytest.raises(RecordingCorruption):
            sc_exp.export_screencast_video(str(cap), str(tmp_path / f"out_{idx}.mp4"))
        assert export_screencast_cli.main([str(cap), "-o", str(tmp_path / f"out_{idx}.mp4")]) == 2

    # Direct concat injection guard for control characters (\r, \n, \x00)
    for bad_ctrl in ("C:\\cap\\a\nb.jpg", "C:\\cap\\a\rb.jpg", "C:\\cap\\a\x00b.jpg"):
        with pytest.raises(RecordingCorruption):
            sc_exp._escape_concat_path(bad_ctrl)

    # End-to-end rejection when a manifest path contains a newline
    cap_nl = _write_minimal_capture(
        tmp_path / "nl_cap",
        screencast_rows=[{"page_id": "page-001", "file_path": "screencast/a\nb.jpg", "truncated": False}],
    )
    orig_isfile = os.path.isfile
    monkeypatch.setattr(
        os.path,
        "isfile",
        lambda p: True if "a\nb.jpg" in str(p) else orig_isfile(p),
    )
    with pytest.raises(RecordingCorruption):
        sc_exp.export_screencast_video(str(cap_nl), str(tmp_path / "nl_out.mp4"))


@pytest.mark.unit
def test_escape_concat_path_and_duration_clamping() -> None:
    escaped = sc_exp._escape_concat_path(r"C:\Users\O'Brien\my capture\frame'1.jpg")
    assert escaped == "C:/Users/O'\\''Brien/my capture/frame'\\''1.jpg"
    assert "\\" not in escaped.replace("'\\''", "")

    frames = [
        {"cdp_timestamp": 10.0},
        {"cdp_timestamp": 10.25},        # normal 0.25s
        {"cdp_timestamp": 10.25},        # zero -> fallback 0.1s (fps=10)
        {"cdp_timestamp": 9.0},          # negative -> fallback 0.1s
        {"cdp_timestamp": float("nan")}, # NaN -> fallback 0.1s
        {"cdp_timestamp": float("inf")}, # inf -> fallback 0.1s
        {"cdp_timestamp": 1000.0},       # huge -> clamped / fallback
        {"cdp_timestamp": 1000.001},     # tiny positive 0.001s -> clamped min 0.02s
        {"cdp_timestamp": 1050.0},       # huge positive 49.999s -> clamped max 5.0s
    ]
    durs = sc_exp._compute_frame_durations(frames, fps=10.0, min_duration=0.02, max_duration=5.0)
    assert len(durs) == len(frames)
    assert math.isclose(durs[0], 0.25)
    assert math.isclose(durs[1], 0.1)
    assert math.isclose(durs[2], 0.1)
    assert math.isclose(durs[3], 0.1)
    assert math.isclose(durs[4], 0.1)
    assert math.isclose(durs[5], 0.1)
    assert math.isclose(durs[6], 0.02)
    assert math.isclose(durs[7], 5.0)
    assert math.isclose(durs[8], 0.1)  # final frame uses fallback


@pytest.mark.unit
def test_export_screencast_atomic_cleanup_on_ffmpeg_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cap = tmp_path / "cap"
    sc_dir = cap / "screencast"
    sc_dir.mkdir(parents=True)
    (sc_dir / "page-001_000001.png").write_bytes(_make_png_bytes(4, 4, (255, 0, 0)))
    _write_minimal_capture(
        cap,
        screencast_rows=[
            {"page_id": "page-001", "file_path": "screencast/page-001_000001.png", "cdp_timestamp": 1.0, "truncated": False}
        ],
    )
    out_dir = tmp_path / "dest"
    out_dir.mkdir()
    out_file = out_dir / "final.mp4"

    monkeypatch.setattr(shutil, "which", lambda _name: "ffmpeg")

    def _fake_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess:
        assert kwargs.get("shell") is False
        assert "-nostdin" in cmd
        Path(cmd[-1]).write_bytes(b"partial-corrupt-output")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="simulated encode error")

    monkeypatch.setattr(subprocess, "run", _fake_run)

    with pytest.raises(RuntimeError, match="simulated encode error"):
        sc_exp.export_screencast_video(str(cap), str(out_file))

    assert not out_file.exists()
    leftovers = [p.name for p in out_dir.iterdir() if p.name.startswith(".screencast_export_")]
    assert leftovers == []


# ---------------------------------------------------------------------------
# Integration tests: real Chromium CDP screencast + real ffmpeg muxing
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_real_chromium_cdp_screencast_capture(tmp_path: Path) -> None:
    server, port = _start_animated_server()
    cfg = AppConfig(
        output_dir=str(tmp_path / "captures"),
        headless=True,
        browser_mode="isolated",
        extension_path="",
        user_data_dir=str(tmp_path / "profile"),
        enable_dom_snapshots=False,
        enable_interactions=False,
        enable_web_storage_capture=False,
        enable_indexeddb_capture=False,
        enable_cache_storage_capture=False,
        enable_live_cookies=False,
        enable_sse_capture=False,
        enable_worker_capture=False,
        enable_messaging_capture=False,
        enable_webrtc_capture=False,
        enable_screencast=True,
        screencast_format="jpeg",
        screencast_quality=60,
        screencast_every_nth_frame=1,
        max_screencast_frames=5,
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
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and bm._screencast_counter < 1:
            time.sleep(0.1)
        time.sleep(0.5)
        result = finalize_capture_session(
            recorder, bm, storage, stop_browser=True, drain_timeout=5.0, join_timeout=15.0
        )
    finally:
        server.shutdown()
        server.server_close()

    assert result.ok is True, f"Finalize failed: {result.storage_errors}"
    cap_dir = Path(storage.capture_dir)
    session = json.loads((cap_dir / "session.json").read_text(encoding="utf-8"))
    assert session["capabilities"]["screencast"] == "supported"

    rows = _read_jsonl(cap_dir / "screencast.jsonl")
    normal_rows = [r for r in rows if not r.get("truncated")]
    assert normal_rows, "Expected at least one captured CDP screencast frame"
    assert len(normal_rows) <= 5
    for row in normal_rows:
        assert row["file_path"]
        frame_file = cap_dir / Path(*row["file_path"].split("/"))
        assert frame_file.is_file()
        assert frame_file.stat().st_size == row["size"]
        assert frame_file.read_bytes().startswith(b"\xff\xd8\xff")

    # Verify ReplaySession treats screencast.jsonl strictly as observational ReplayWarning
    replay = ReplaySession(str(cap_dir), strict=True)
    replay._load_recording()
    assert any(
        isinstance(w, ReplayWarning) and not isinstance(w, UnsupportedReplayFeature) and "screencast" in w.message.lower()
        for w in replay._warnings
    )


@pytest.mark.integration
@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_export_screencast_real_ffmpeg_mp4_and_webm(tmp_path: Path) -> None:
    cap = tmp_path / "capture_src"
    sc_dir = cap / "screencast"
    sc_dir.mkdir(parents=True)

    # Odd dimensions (17x15) validate the MP4 even-dimension scale filter.
    p1 = sc_dir / "page-001_000001.png"
    p2 = sc_dir / "page-001_000002.png"
    p3 = sc_dir / "page-002_000001.png"
    p1.write_bytes(_make_png_bytes(17, 15, (220, 40, 40)))
    p2.write_bytes(_make_png_bytes(17, 15, (40, 180, 70)))
    p3.write_bytes(_make_png_bytes(17, 15, (40, 90, 220)))

    _write_minimal_capture(
        cap,
        screencast_rows=[
            {"frame_id": "sc-000001", "page_id": "page-001", "cdp_timestamp": 100.0, "file_path": "screencast/page-001_000001.png", "truncated": False},
            {"frame_id": "sc-000002", "page_id": "page-001", "cdp_timestamp": 100.1, "file_path": "screencast/page-001_000002.png", "truncated": False},
            {"frame_id": "sc-000003", "page_id": "page-002", "cdp_timestamp": 100.2, "file_path": "screencast/page-002_000001.png", "truncated": False},
            {"frame_id": "sc-cap-000003", "page_id": "page-001", "cdp_timestamp": 100.3, "file_path": None, "truncated": True, "truncation_reason": "max_screencast_frames"},
        ],
    )
    before = _snapshot_tree(cap)

    out_dir = tmp_path / "out dir with 'quote'"
    mp4_out = out_dir / "clip.mp4"
    webm_out = out_dir / "clip.webm"

    assert export_screencast_cli.main([str(cap), "-o", str(mp4_out)]) == 0
    assert mp4_out.is_file() and mp4_out.stat().st_size > 0

    assert export_screencast_cli.main([str(cap), "-o", str(webm_out), "--page-id", "page-002", "--fps", "5"]) == 0
    assert webm_out.is_file() and webm_out.stat().st_size > 0

    assert _snapshot_tree(cap) == before
