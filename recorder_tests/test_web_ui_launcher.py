"""Unit tests for cross-platform browser discovery and Web UI launcher (WUI-03)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
import threading
import time
import types
import pytest

import config as config_mod
from session_controller import SessionController
import web_ui.launcher as launcher_mod
from web_ui import run_web_ui


class _FakeWinregKey:
    def __init__(self, value: str):
        self._value = value

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class _FakeWinreg:
    HKEY_LOCAL_MACHINE = 1
    HKEY_CURRENT_USER = 2

    def __init__(self, mapping: dict[str, str]):
        self._mapping = mapping

    def OpenKey(self, _root, subkey: str):
        if subkey in self._mapping:
            return _FakeWinregKey(self._mapping[subkey])
        raise OSError("not found")

    def QueryValueEx(self, key: _FakeWinregKey, _name):
        return key._value, 1


class _ImmediateExitProc:
    """Simulates Windows Chrome/Edge absorbing --app= and exiting 0 immediately."""

    def __init__(self, returncode: int = 0):
        self.returncode = returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


@pytest.mark.unit
def test_find_chrome_executable_msedge_win32_winreg(tmp_path: Path, monkeypatch) -> None:
    edge_exe = tmp_path / "msedge.exe"
    edge_exe.write_bytes(b"mz")
    fake_winreg = _FakeWinreg(
        {r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe": str(edge_exe)}
    )
    monkeypatch.delenv("BROWSER_RECORDER_CHROME_EXE", raising=False)
    monkeypatch.delenv("PROGRAMFILES", raising=False)
    monkeypatch.delenv("PROGRAMFILES(X86)", raising=False)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)

    assert config_mod.find_chrome_executable("msedge") == str(edge_exe)


@pytest.mark.unit
def test_find_chrome_executable_msedge_darwin(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_RECORDER_CHROME_EXE", raising=False)
    monkeypatch.setattr(sys, "platform", "darwin")
    edge_path = "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
    monkeypatch.setattr(os.path, "isfile", lambda p: p == edge_path)

    assert config_mod.find_chrome_executable("msedge") == edge_path


@pytest.mark.unit
def test_find_chrome_executable_msedge_linux(monkeypatch) -> None:
    monkeypatch.delenv("BROWSER_RECORDER_CHROME_EXE", raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: "/usr/bin/microsoft-edge-stable" if name == "microsoft-edge-stable" else None,
    )

    assert config_mod.find_chrome_executable("msedge") == "/usr/bin/microsoft-edge-stable"


@pytest.mark.unit
def test_find_app_window_executable_prefers_chrome_over_edge(monkeypatch) -> None:
    calls: list[str] = []

    def _fake_find(channel: str = "chrome") -> str:
        calls.append(channel)
        if channel == "chrome":
            return "/bin/chrome"
        if channel == "msedge":
            return "/bin/msedge"
        return ""

    monkeypatch.setattr(config_mod, "find_chrome_executable", _fake_find)
    assert config_mod.find_app_window_executable() == "/bin/chrome"
    assert calls == ["chrome"]

    calls.clear()

    def _only_edge(channel: str = "chrome") -> str:
        calls.append(channel)
        return "/bin/msedge" if channel == "msedge" else ""

    monkeypatch.setattr(config_mod, "find_chrome_executable", _only_edge)
    assert config_mod.find_app_window_executable() == "/bin/msedge"
    assert calls == ["chrome", "msedge"]


@pytest.mark.unit
def test_launch_app_window_uses_shell_false_and_dedicated_profile(monkeypatch) -> None:
    recorded: dict = {}

    def _fake_popen(argv, **kwargs):
        recorded["argv"] = list(argv)
        recorded["kwargs"] = dict(kwargs)
        return _ImmediateExitProc(0)

    monkeypatch.setattr(launcher_mod, "resolve_ui_executable", lambda: "/bin/chrome")
    url = "http://127.0.0.1:12345/#token=secret"
    res = launcher_mod.launch_app_window(
        url,
        popen_fn=_fake_popen,
        webbrowser_open_fn=lambda _u: (_ for _ in ()).throw(AssertionError("should not fallback")),
    )
    try:
        assert res.mode == "app"
        assert res.executable == "/bin/chrome"
        assert res.profile_dir is not None
        assert os.path.basename(res.profile_dir).startswith("br_ui_profile_")
        assert "user_data" not in os.path.basename(res.profile_dir)
        assert recorded["kwargs"]["shell"] is False
        assert recorded["argv"][0] == "/bin/chrome"
        assert f"--app={url}" in recorded["argv"]
        assert f"--user-data-dir={res.profile_dir}" in recorded["argv"]
    finally:
        launcher_mod.cleanup_ui_profile(res.profile_dir)
    assert not os.path.exists(res.profile_dir)


@pytest.mark.unit
def test_launcher_fallback_playwright_chromium_and_webbrowser(tmp_path: Path, monkeypatch) -> None:
    pw_root = tmp_path / "pw_cache"
    if sys.platform == "win32":
        exe = pw_root / "chromium-1255" / "chrome-win64" / "chrome.exe"
    elif sys.platform == "darwin":
        exe = pw_root / "chromium-1255" / "chrome-mac" / "Chromium.app" / "Contents" / "MacOS" / "Chromium"
    else:
        exe = pw_root / "chromium-1255" / "chrome-linux64" / "chrome"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_bytes(b"bin")

    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(pw_root))
    monkeypatch.setattr(config_mod, "find_app_window_executable", lambda: "")
    assert launcher_mod.resolve_ui_executable() == str(exe)

    # When no executable exists, falls back to webbrowser.open.
    monkeypatch.setattr(launcher_mod, "resolve_ui_executable", lambda: "")
    opened_urls: list[str] = []
    res = launcher_mod.launch_app_window(
        "http://127.0.0.1:9999/#token=abc",
        webbrowser_open_fn=lambda u: (opened_urls.append(u), True)[1],
    )
    assert res.mode == "browser"
    assert opened_urls == ["http://127.0.0.1:9999/#token=abc"]


@pytest.mark.unit
def test_cleanup_ui_profile_ignores_non_prefixed_dirs(tmp_path: Path) -> None:
    other = tmp_path / "user_data"
    other.mkdir()
    marker = other / "keep.txt"
    marker.write_text("safe", encoding="utf-8")

    launcher_mod.cleanup_ui_profile(str(other))
    assert marker.exists()


@pytest.mark.unit
def test_run_web_ui_survives_child_handoff_exit_zero(monkeypatch) -> None:
    shutdown_event = threading.Event()
    controller = SessionController()
    launched_profiles: list[str] = []

    def _fake_launch(url: str, **_kwargs):
        assert "/#token=" in url
        return launcher_mod.LaunchResult(
            mode="app",
            process=_ImmediateExitProc(0),
            profile_dir=None,
            executable="/bin/chrome",
        )

    monkeypatch.setattr(launcher_mod, "launch_app_window", _fake_launch)

    result_holder: list[int] = []

    def _runner():
        result_holder.append(
            run_web_ui(
                port=0,
                open_window=True,
                controller=controller,
                shutdown_event=shutdown_event,
            )
        )

    t = threading.Thread(target=_runner, daemon=True)
    t.start()

    # Wait briefly past immediate child exit(0); server must STILL be alive.
    time.sleep(0.35)
    assert t.is_alive(), "run_web_ui exited prematurely on child handoff exit 0"

    shutdown_event.set()
    t.join(timeout=5.0)
    assert not t.is_alive()
    assert result_holder == [0]
    assert launched_profiles == []


@pytest.mark.unit
def test_launch_app_window_passes_do_not_de_elevate_only_when_win_admin(monkeypatch) -> None:
    captured: list[list[str]] = []

    def _fake_popen(argv, **_kwargs):
        captured.append(list(argv))
        return _ImmediateExitProc(0)

    monkeypatch.setattr(launcher_mod, "resolve_ui_executable", lambda: "/bin/chrome")
    monkeypatch.setattr(launcher_mod, "_is_windows_admin", lambda: True)
    res_admin = launcher_mod.launch_app_window("http://127.0.0.1:1234/#token=x", popen_fn=_fake_popen)
    try:
        assert "--do-not-de-elevate" in captured[-1]
    finally:
        launcher_mod.cleanup_ui_profile(res_admin.profile_dir)

    monkeypatch.setattr(launcher_mod, "_is_windows_admin", lambda: False)
    res_user = launcher_mod.launch_app_window("http://127.0.0.1:1234/#token=x", popen_fn=_fake_popen)
    try:
        assert "--do-not-de-elevate" not in captured[-1]
    finally:
        launcher_mod.cleanup_ui_profile(res_user.profile_dir)
