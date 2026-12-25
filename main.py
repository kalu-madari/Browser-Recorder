"""Browser Recorder desktop entrypoint.

Defaults to the hardened local Web UI (Chrome/Edge ``--app=`` window with
Playwright/browser fallbacks). Legacy Tkinter UI remains available via
``--tk`` or ``BROWSER_RECORDER_UI=tk``, and is also used as a fallback if the
default Web UI encounters an unexpected ``OSError`` when binding port ``0``.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Optional, Sequence


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Browser Recorder desktop UI")
    parser.add_argument(
        "--tk",
        action="store_true",
        help="Launch the legacy Tkinter GUI instead of the local Web UI.",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not open a browser/app window automatically (Web UI mode).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Loopback port for the local Web UI server (default: 0, auto).",
    )
    return parser.parse_args(argv)


def _run_tk_ui(logger: logging.Logger) -> int:
    import tkinter as tk
    from gui import AppGUI

    logger.info("Launching legacy Tkinter UI")
    root = tk.Tk()
    app = AppGUI(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)

    # Simple warning label at bottom
    warn_lbl = tk.Label(
        root,
        text="WARNING: Network captures may contain passwords, cookies, tokens, and other sensitive personal data.",
        fg="#d32f2f",
        bg="#f5f5f5",
        font=("Segoe UI", 9),
    )
    warn_lbl.pack(side=tk.BOTTOM, pady=5)

    root.mainloop()
    logger.info("Application closed")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)

    # Setup application logging
    logging.basicConfig(
        level=logging.INFO,
        filename="application.log",
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    logger = logging.getLogger("main")

    # Check if playwright is installed by importing
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        print("Playwright is not installed. Please install it using:")
        print("pip install playwright")
        sys.exit(1)

    logger.info("Application starting")

    env_ui = os.environ.get("BROWSER_RECORDER_UI", "").strip().lower()
    use_tk = bool(args.tk or env_ui == "tk")
    if use_tk:
        return _run_tk_ui(logger)

    from web_ui import run_web_ui

    try:
        rc = int(run_web_ui(port=args.port, open_window=not args.no_open))
    except OSError as exc:
        if args.port != 0:
            logger.error("Failed to start Web UI on explicit port %d: %s", args.port, exc)
            print(f"Failed to start Web UI on port {args.port}: {exc}", file=sys.stderr)
            return 1
        logger.warning(
            "Web UI failed to start on auto port (%s); falling back to Tkinter UI",
            exc,
        )
        return _run_tk_ui(logger)

    logger.info("Application closed")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
