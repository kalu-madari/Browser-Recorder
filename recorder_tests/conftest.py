"""Shared pytest fixtures and weakref-capable Playwright fakes for recorder_tests/.

Fakes intentionally avoid ``__slots__`` so ``weakref.WeakKeyDictionary`` identity
tracking works identically to Playwright's real ``Frame`` and ``Request`` objects.
"""

from contextlib import suppress
import queue
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

_REPO_ROOT = str(Path(__file__).resolve().parent.parent)
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)


class FakeImpl:
    """Minimal stand-in for Playwright's internal ``_impl_obj``."""

    def __init__(self, guid: str) -> None:
        self._guid = guid


class FakePage:
    """Minimal Playwright ``Page`` double."""

    def __init__(self, page_id: str, *, closed: bool = False) -> None:
        self._page_id = page_id
        self.main_frame: Optional["FakeFrame"] = None
        self._closed = closed

    def is_closed(self) -> bool:
        return self._closed


class FakeFrame:
    """Minimal weakref-capable Playwright ``Frame`` double."""

    def __init__(
        self,
        guid: str,
        page: Optional[FakePage],
        url: str = "http://example.com/",
        name: str = "",
    ) -> None:
        self._impl_obj = FakeImpl(guid)
        self.page = page
        self.url = url
        self.name = name


class FakeRequest:
    """Minimal weakref-capable Playwright ``Request`` double."""

    def __init__(
        self,
        guid: str,
        url: str = "http://example.com/api",
        method: str = "GET",
        frame: Optional[FakeFrame] = None,
        timing: Optional[Dict[str, Any]] = None,
        failure: Optional[str] = "net::ERR_FAILED",
        is_nav: bool = False,
        headers: Optional[Dict[str, str]] = None,
        resource_type: str = "xhr",
        post_data: Optional[str] = None,
        post_data_buffer: Optional[bytes] = None,
        response: Optional["FakeResponse"] = None,
    ) -> None:
        self._impl_obj = FakeImpl(guid)
        self.url = url
        self.method = method
        self.headers = dict(headers) if headers is not None else {}
        self.resource_type = resource_type
        self.frame = frame
        self.timing = timing
        self.failure = failure
        self._is_nav = is_nav
        self.post_data = post_data
        self.post_data_buffer = post_data_buffer
        self._response = response

    def is_navigation_request(self) -> bool:
        return self._is_nav

    def response(self) -> Optional["FakeResponse"]:
        return self._response


class FakeResponse:
    """Minimal Playwright ``Response`` double with optional body exception injection."""

    def __init__(
        self,
        request: FakeRequest,
        status: int = 200,
        status_text: str = "OK",
        headers: Optional[Dict[str, str]] = None,
        body: bytes = b"ok",
        body_error: Optional[BaseException] = None,
    ) -> None:
        self.request = request
        self.status = status
        self.status_text = status_text
        self.headers = dict(headers) if headers is not None else {"content-type": "text/plain"}
        self._body = body
        self._body_error = body_error

    def body(self) -> bytes:
        if self._body_error is not None:
            raise self._body_error
        return self._body


@pytest.fixture
def gui_queue() -> "queue.Queue[Any]":
    """Return a fresh queue mimicking the recorder's UI event queue."""
    return queue.Queue()


@pytest.fixture
def isolated_capture_dir(tmp_path: Path) -> str:
    """Return an isolated temporary capture directory path string."""
    capture_dir = tmp_path / "captures"
    capture_dir.mkdir(parents=True, exist_ok=True)
    return str(capture_dir)


@pytest.fixture(autouse=True)
def _cleanup_persistence_workers(monkeypatch: pytest.MonkeyPatch):
    """Drain and stop any PersistenceWorker threads left alive by a test.

    Prevents dozens of lingering daemon threads from colliding with CPython 3.12
    GC (observed as intermittent Windows fatal exception 0x80000003).
    """
    from persistence_worker import PersistenceWorker

    started: List[Any] = []
    orig_start = PersistenceWorker.start

    def _tracked_start(self: Any) -> None:
        if self not in started:
            started.append(self)
        orig_start(self)

    monkeypatch.setattr(PersistenceWorker, "start", _tracked_start)
    try:
        yield
    finally:
        for worker in reversed(started):
            was_alive = False
            with suppress(Exception):
                was_alive = bool(worker.is_alive())
            if was_alive:
                with suppress(Exception):
                    worker.drain_and_stop(timeout=5.0)
                storage = getattr(worker, "storage", None)
                close_handles = getattr(storage, "close_handles", None)
                if callable(close_handles):
                    with suppress(Exception):
                        close_handles()
