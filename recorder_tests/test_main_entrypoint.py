"""Unit tests for main.py UI dispatch, flags, env var override, and fallback."""

from __future__ import annotations

import sys
import types

import pytest

import main as main_mod


def _install_fake_tk_and_gui(monkeypatch, calls):
    fake_tk = types.ModuleType("tkinter")

    class _FakeRoot:
        def __init__(self):
            calls.append(("tk_init",))

        def protocol(self, name, handler):
            calls.append(("tk_protocol", name, callable(handler)))

        def mainloop(self):
            calls.append(("tk_mainloop",))

    class _FakeLabel:
        def __init__(self, root, **kwargs):
            calls.append(("tk_label", kwargs.get("text", "")))

        def pack(self, **kwargs):
            calls.append(("tk_label_pack", kwargs.get("side")))

    fake_tk.Tk = _FakeRoot
    fake_tk.Label = _FakeLabel
    fake_tk.BOTTOM = "bottom"

    fake_gui = types.ModuleType("gui")

    class _FakeAppGUI:
        def __init__(self, root):
            calls.append(("app_gui", root))

        def on_closing(self):
            calls.append(("on_closing",))

    fake_gui.AppGUI = _FakeAppGUI

    monkeypatch.setitem(sys.modules, "tkinter", fake_tk)
    monkeypatch.setitem(sys.modules, "gui", fake_gui)


def test_default_launches_web_ui(monkeypatch):
    calls = []
    monkeypatch.delenv("BROWSER_RECORDER_UI", raising=False)
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **kw: None)

    fake_web_ui = types.ModuleType("web_ui")

    def _fake_run_web_ui(*, port=0, open_window=True):
        calls.append(("web_ui", port, open_window))
        return 0

    fake_web_ui.run_web_ui = _fake_run_web_ui
    monkeypatch.setitem(sys.modules, "web_ui", fake_web_ui)

    rc = main_mod.main([])
    assert rc == 0
    assert calls == [("web_ui", 0, True)]


def test_no_open_and_port_flags(monkeypatch):
    calls = []
    monkeypatch.delenv("BROWSER_RECORDER_UI", raising=False)
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **kw: None)

    fake_web_ui = types.ModuleType("web_ui")

    def _fake_run_web_ui(*, port=0, open_window=True):
        calls.append(("web_ui", port, open_window))
        return 0

    fake_web_ui.run_web_ui = _fake_run_web_ui
    monkeypatch.setitem(sys.modules, "web_ui", fake_web_ui)

    rc = main_mod.main(["--no-open", "--port", "8765"])
    assert rc == 0
    assert calls == [("web_ui", 8765, False)]


def test_tk_flag_launches_legacy_gui_without_importing_web_ui(monkeypatch):
    calls = []
    monkeypatch.delenv("BROWSER_RECORDER_UI", raising=False)
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **kw: None)
    _install_fake_tk_and_gui(monkeypatch, calls)

    monkeypatch.delitem(sys.modules, "web_ui", raising=False)

    rc = main_mod.main(["--tk"])
    assert rc == 0
    assert "web_ui" not in sys.modules
    assert any(c[0] == "app_gui" for c in calls)
    assert any(c[0] == "tk_mainloop" for c in calls)


def test_env_var_tk_launches_legacy_gui(monkeypatch):
    calls = []
    monkeypatch.setenv("BROWSER_RECORDER_UI", "tk")
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **kw: None)
    _install_fake_tk_and_gui(monkeypatch, calls)

    rc = main_mod.main([])
    assert rc == 0
    assert any(c[0] == "app_gui" for c in calls)


def test_port_zero_oserror_falls_back_to_tk(monkeypatch):
    calls = []
    monkeypatch.delenv("BROWSER_RECORDER_UI", raising=False)
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **kw: None)
    _install_fake_tk_and_gui(monkeypatch, calls)

    fake_web_ui = types.ModuleType("web_ui")

    def _boom(*, port=0, open_window=True):
        raise OSError("ephemeral bind failed")

    fake_web_ui.run_web_ui = _boom
    monkeypatch.setitem(sys.modules, "web_ui", fake_web_ui)

    rc = main_mod.main([])
    assert rc == 0
    assert any(c[0] == "app_gui" for c in calls)


def test_explicit_port_oserror_returns_nonzero_without_fallback(monkeypatch, capsys):
    calls = []
    monkeypatch.delenv("BROWSER_RECORDER_UI", raising=False)
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **kw: None)
    _install_fake_tk_and_gui(monkeypatch, calls)

    fake_web_ui = types.ModuleType("web_ui")

    def _boom(*, port=0, open_window=True):
        raise OSError("address already in use")

    fake_web_ui.run_web_ui = _boom
    monkeypatch.setitem(sys.modules, "web_ui", fake_web_ui)

    rc = main_mod.main(["--port", "9999"])
    assert rc == 1
    assert not any(c[0] == "app_gui" for c in calls)
    assert "9999" in capsys.readouterr().err
