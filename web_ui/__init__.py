"""Hardened zero-dependency local Web UI package for Browser Recorder.

Serves an authenticated loopback HTTP/SSE API and vanilla ES-module SPA backed
by ``session_controller.SessionController``.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = ["run_web_ui"]


def run_web_ui(
    *,
    port: int = 0,
    open_window: bool = True,
    controller: Optional[Any] = None,
    shutdown_event: Optional[Any] = None,
) -> int:
    """Start the local Web UI server lazily without importing UI modules eagerly."""
    from web_ui.server import run_web_ui as _run_web_ui

    return _run_web_ui(
        port=port,
        open_window=open_window,
        controller=controller,
        shutdown_event=shutdown_event,
    )
