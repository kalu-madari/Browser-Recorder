"""Cross-platform Chrome/Edge ``--app=`` window launcher for the Web UI.

Security and lifecycle guarantees:
    - Always invokes browser binaries with argv lists and ``shell=False``.
    - Uses a dedicated ``br_ui_profile_*`` temporary ``--user-data-dir`` so
      neither ``user_data/`` nor real user browser profiles are touched.
    - Fallback chain: Chrome -> Edge -> Playwright Chromium -> default browser.
    - Never ties server lifetime to child process exit (Windows Chrome/Edge
      may hand off ``--app=`` to an existing process and exit ``0`` promptly).
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable, Optional
import webbrowser

import config as config_mod

logger = logging.getLogger(__name__)

_UI_PROFILE_PREFIX = "br_ui_profile_"


@dataclass
class LaunchResult:
    mode: str  # "app" | "browser" | "none"
    process: Optional[Any] = None
    profile_dir: Optional[str] = None
    executable: str = ""


def _playwright_cache_dirs() -> list[str]:
    dirs: list[str] = []
    env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if env_path and env_path != "0":
        dirs.append(env_path)
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Local"
        )
        dirs.append(os.path.join(local_app_data, "ms-playwright"))
    elif sys.platform == "darwin":
        dirs.append(os.path.expanduser("~/Library/Caches/ms-playwright"))
    else:
        xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        dirs.append(os.path.join(xdg_cache, "ms-playwright"))
    return dirs


def _playwright_exe_candidates(version_dir: str) -> list[str]:
    if sys.platform == "win32":
        return [
            os.path.join(version_dir, "chrome-win", "chrome.exe"),
            os.path.join(version_dir, "chrome-win64", "chrome.exe"),
        ]
    if sys.platform == "darwin":
        return [
            os.path.join(
                version_dir,
                "chrome-mac",
                "Chromium.app",
                "Contents",
                "MacOS",
                "Chromium",
            ),
            os.path.join(
                version_dir,
                "chrome-mac-arm64",
                "Google Chrome for Testing.app",
                "Contents",
                "MacOS",
                "Google Chrome for Testing",
            ),
            os.path.join(
                version_dir,
                "chrome-mac-x64",
                "Google Chrome for Testing.app",
                "Contents",
                "MacOS",
                "Google Chrome for Testing",
            ),
        ]
    return [
        os.path.join(version_dir, "chrome-linux", "chrome"),
        os.path.join(version_dir, "chrome-linux64", "chrome"),
    ]


def find_playwright_chromium_executable() -> str:
    """Locate a cached Playwright Chromium binary without launching Playwright."""
    for base in _playwright_cache_dirs():
        if not base or not os.path.isdir(base):
            continue
        try:
            entries = sorted(os.listdir(base), reverse=True)
        except OSError:
            continue
        for entry in entries:
            if not entry.startswith("chromium-"):
                continue
            version_dir = os.path.join(base, entry)
            if not os.path.isdir(version_dir):
                continue
            for candidate in _playwright_exe_candidates(version_dir):
                if os.path.isfile(candidate):
                    return candidate
    return ""


def resolve_ui_executable() -> str:
    """Resolve Chrome, Edge, or cached Playwright Chromium for ``--app=`` mode."""
    found = config_mod.find_app_window_executable()
    if found:
        return found
    return find_playwright_chromium_executable()


def cleanup_ui_profile(profile_dir: Optional[str]) -> None:
    """Best-effort removal of a dedicated ``br_ui_profile_*`` temporary dir."""
    if not profile_dir or not isinstance(profile_dir, str):
        return
    base = os.path.basename(os.path.normpath(profile_dir))
    if not base.startswith(_UI_PROFILE_PREFIX):
        return
    shutil.rmtree(profile_dir, ignore_errors=True)


def _is_windows_admin() -> bool:
    """Return True when running with Administrator privileges on Windows."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def launch_app_window(
    url: str,
    *,
    ui_profile_dir: Optional[str] = None,
    popen_fn: Callable[..., Any] = subprocess.Popen,
    webbrowser_open_fn: Callable[[str], Any] = webbrowser.open,
) -> LaunchResult:
    """Launch the Web UI in a standalone ``--app=`` window with safe fallbacks."""
    exe = resolve_ui_executable()
    if exe:
        owns_profile = ui_profile_dir is None
        profile_dir = (
            ui_profile_dir
            if ui_profile_dir is not None
            else tempfile.mkdtemp(prefix=_UI_PROFILE_PREFIX)
        )
        argv = [
            exe,
            f"--app={url}",
            "--window-size=1360,860",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if _is_windows_admin():
            # Chrome/Chromium silently attempts to de-elevate and exits 0 with no
            # window when launched from an Administrator shell without this flag.
            argv.append("--do-not-de-elevate")
            logger.warning(
                "Running elevated on Windows; passing --do-not-de-elevate to UI window "
                "(run from a non-admin terminal to launch Chrome non-elevated)."
            )
        kwargs: dict[str, Any] = {"shell": False}
        if sys.platform == "win32" and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            proc = popen_fn(argv, **kwargs)
            return LaunchResult(
                mode="app",
                process=proc,
                profile_dir=profile_dir,
                executable=exe,
            )
        except OSError as exc:
            logger.debug("Failed to launch app window executable %s: %s", exe, exc)
            if owns_profile:
                cleanup_ui_profile(profile_dir)

    try:
        opened = bool(webbrowser_open_fn(url))
        return LaunchResult(mode="browser" if opened else "none")
    except Exception as exc:
        logger.debug("webbrowser fallback failed: %s", exc)
        return LaunchResult(mode="none")
