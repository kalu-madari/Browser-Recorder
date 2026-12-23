"""Smoke tests verifying the isolated Browser Recorder pytest harness."""

import configparser
import importlib.metadata
import weakref
from pathlib import Path

import pytest

from conftest import FakeFrame, FakePage, FakeRequest

REPO_ROOT = Path(__file__).resolve().parent.parent
RECORDER_INI = REPO_ROOT / "pytest-recorder.ini"


@pytest.mark.unit
def test_isolated_recorder_collection(pytestconfig: pytest.Config) -> None:
    """Ensure no root pytest.ini exists and testpaths isolates recorder_tests/."""
    assert not (REPO_ROOT / "pytest.ini").exists(), "root pytest.ini must not exist"
    assert not (Path(__file__).resolve().parent / "__init__.py").exists(), (
        "recorder_tests/__init__.py must not exist"
    )
    assert RECORDER_INI.is_file()

    parser = configparser.ConfigParser()
    parser.read(RECORDER_INI, encoding="utf-8")
    assert parser.get("pytest", "testpaths") == "recorder_tests"
    assert parser.get("pytest", "timeout_method") == "thread"

    inipath = Path(pytestconfig.inipath) if pytestconfig.inipath else None
    assert inipath == RECORDER_INI
    assert list(pytestconfig.getini("testpaths")) == ["recorder_tests"]


@pytest.mark.unit
def test_pytest_timeout_version_and_thread_method(pytestconfig: pytest.Config) -> None:
    """Confirm pytest-timeout 2.4.0 plugin is active with Windows-safe thread method."""
    assert pytestconfig.pluginmanager.hasplugin("timeout")
    assert importlib.metadata.version("pytest-timeout") == "2.4.0"
    assert pytestconfig.getini("timeout_method") == "thread"
    assert pytestconfig.getini("timeout") == "60"


@pytest.mark.unit
def test_fakes_support_weakrefs() -> None:
    """Confirm FakeFrame and FakeRequest can be stored in WeakKeyDictionary."""
    page = FakePage("page-001")
    frame = FakeFrame("frame-guid-1", page)
    request = FakeRequest("req-guid-1", frame=frame)

    frame_map: "weakref.WeakKeyDictionary[FakeFrame, str]" = weakref.WeakKeyDictionary()
    req_map: "weakref.WeakKeyDictionary[FakeRequest, str]" = weakref.WeakKeyDictionary()

    frame_map[frame] = "CDP-FRAME-1"
    req_map[request] = "tx-1"

    assert frame_map[frame] == "CDP-FRAME-1"
    assert req_map[request] == "tx-1"
    assert weakref.ref(frame)() is frame
    assert weakref.ref(request)() is request
