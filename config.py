import os
import sys
from dataclasses import dataclass, field

# Project root — the directory this file lives in
_HERE = os.path.dirname(os.path.abspath(__file__))

def _default_extension_path() -> str:
    env = os.environ.get("BROWSER_RECORDER_EXTENSION_PATH", "")
    if env:
        return env
    local = os.path.join(_HERE, "extensions", "cookie-editor")
    return local if os.path.isdir(local) else ""

def _default_user_data_dir() -> str:
    env = os.environ.get("BROWSER_RECORDER_USER_DATA_DIR", "")
    return env if env else os.path.join(_HERE, "user_data")

def _default_browser_mode() -> str:
    env = os.environ.get("BROWSER_RECORDER_MODE", "").strip().lower()
    if env in ("main_chrome", "isolated"):
        return env
    return "isolated"

def _default_chrome_channel() -> str:
    return os.environ.get("BROWSER_RECORDER_CHROME_CHANNEL", "").strip() or "chrome"

def chrome_user_data_dir(channel: str = "chrome") -> str:
    env = os.environ.get("BROWSER_RECORDER_CHROME_USER_DATA_DIR", "").strip()
    if env:
        return env
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        folder_map = {
            "chrome": ("Google", "Chrome", "User Data"),
            "chrome-beta": ("Google", "Chrome Beta", "User Data"),
            "chrome-dev": ("Google", "Chrome Dev", "User Data"),
            "chrome-canary": ("Google", "Chrome SxS", "User Data"),
            "msedge": ("Microsoft", "Edge", "User Data"),
        }
        parts = folder_map.get(channel, ("Google", "Chrome", "User Data"))
        return os.path.join(local_app_data, *parts)
    if sys.platform == "darwin":
        app_sup = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
        folder_map = {
            "chrome": ("Google", "Chrome"),
            "chrome-beta": ("Google", "Chrome Beta"),
            "chrome-dev": ("Google", "Chrome Dev"),
            "chrome-canary": ("Google", "Chrome Canary"),
            "msedge": ("Microsoft Edge",),
        }
        return os.path.join(app_sup, *folder_map.get(channel, ("Google", "Chrome")))
    cfg_home = os.environ.get("CHROME_CONFIG_HOME") or os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    if os.environ.get("CHROME_USER_DATA_DIR") and channel == "chrome":
        return os.environ["CHROME_USER_DATA_DIR"]
    folder_map = {
        "chrome": "google-chrome",
        "chrome-beta": "google-chrome-beta",
        "chrome-dev": "google-chrome-unstable",
        "msedge": "microsoft-edge",
    }
    return os.path.join(cfg_home, folder_map.get(channel, "google-chrome"))

def find_chrome_executable(channel: str = "chrome") -> str:
    env = os.environ.get("BROWSER_RECORDER_CHROME_EXE", "").strip()
    if env and os.path.isfile(env):
        return env
    if sys.platform == "win32":
        candidates = []
        if channel == "msedge":
            for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
                if base:
                    candidates.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
            try:
                import winreg
                for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    try:
                        with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
                            val, _ = winreg.QueryValueEx(key, None)
                            if val:
                                candidates.insert(0, val)
                    except OSError:
                        pass
            except ImportError:
                pass
        else:
            for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"), os.environ.get("LOCALAPPDATA")):
                if base:
                    candidates.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
            try:
                import winreg
                for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    try:
                        with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as key:
                            val, _ = winreg.QueryValueEx(key, None)
                            if val:
                                candidates.insert(0, val)
                    except OSError:
                        pass
            except ImportError:
                pass
        for path in candidates:
            if path and os.path.isfile(path):
                return path
    elif sys.platform == "darwin":
        if channel == "msedge":
            candidates = [
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                os.path.expanduser("~/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ]
        else:
            candidates = [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ]
        for path in candidates:
            if os.path.isfile(path):
                return path
    else:
        import shutil
        names = (
            ("microsoft-edge", "microsoft-edge-stable")
            if channel == "msedge"
            else ("google-chrome", "google-chrome-stable", "chromium-browser", "chromium")
        )
        for name in names:
            found = shutil.which(name)
            if found:
                return found
    return ""


def find_app_window_executable() -> str:
    """Return Chrome or Edge executable path suitable for ``--app=`` mode."""
    for channel in ("chrome", "msedge"):
        found = find_chrome_executable(channel)
        if found:
            return found
    return ""

@dataclass
class AppConfig:
    """Runtime configuration for Browser Recorder.

    Security & capture policy:
        Browser Recorder performs **full unredacted capture** of all tabs,
        passwords, auth tokens, cookies, headers, request/response bodies, and
        form/text input values by design. No filtering or redaction flags exist.

    Always-on / implemented behavior:
        - Response/request headers, CDP initiators (when ``enable_cdp=True``),
          and all response resource types (images, fonts, media, etc. when
          ``save_response_bodies=True``) are always captured.
        - HAR 1.2 export is implemented via ``har_exporter.py``,
          ``export_har_cli.py``, ``record_cli.py --export-har``, and Web UI
          ``/api/session/export-har``.
        - Viewport screenshot capture is controlled by ``screenshot_mode``
          (``"off" | "navigation" | "interaction" | "interval"``), and
          continuous screencast recording is controlled by ``enable_screencast``
          with export via ``export_screencast_cli.py``.
        - ``enable_timing_capture`` gates both Navigation/Resource Timing and
          buffered ``PerformanceObserver`` Web Vitals (``paint``,
          ``largest-contentful-paint``, ``layout-shift``, ``longtask``,
          ``mark``, ``measure``).
        - ``enable_worker_capture``, ``enable_indexeddb_mutations``,
          ``enable_cache_storage_bodies``, ``enable_timing_capture``, and
          ``enable_screencast`` are excluded in ``main_chrome_cdp`` pure-CDP
          mode (``Runtime.enable`` strictly disabled).
        - When ``save_request_bodies=False``, request body text/files are not
          persisted, though ``post_data_sha256`` is still computed (bounded by
          ``max_request_body_size``) for strict replay request matching (L-02).
        - For downloads in ``isolated`` mode, ``max_resource_size`` is enforced
          after ``download.save_as()`` completes (Playwright Sync API exposes no
          streaming abort hook), and ``save_as()`` pauses draining subsequent
          ``command_queue`` items until the download completes or is cancelled.

    Removed dead/misleading flags (had no effect in older configs):
        ``save_headers``, ``save_initiators``, ``save_images``, ``save_fonts``,
        ``save_media``, ``enable_har``, ``enable_screenshots``,
        ``record_text_input_values``. Historical boolean names ``enable_har``
        and ``enable_screenshots`` were replaced by ``export_har_cli.py`` /
        ``--export-har`` and ``screenshot_mode``.
    """

    output_dir: str = "captures"
    max_resource_size: int = 100 * 1024 * 1024  # 100 MB
    max_dom_snapshot_size: int = 50 * 1024 * 1024 # 50 MB
    max_request_body_size: int = 25 * 1024 * 1024  # 25 MB
    max_ws_frame_size: int = 10 * 1024 * 1024  # 10 MB
    max_persist_queue_items: int = 10_000
    max_persist_queue_bytes: int = 256 * 1024 * 1024  # 256 MB
    save_response_bodies: bool = True
    save_request_bodies: bool = True
    save_cookies: bool = True
    enable_dedup: bool = True
    enable_cdp: bool = True
    enable_dom_snapshots: bool = True
    enable_interactions: bool = True
    enable_console_capture: bool = True
    enable_dialog_capture: bool = True
    dialog_policy: str = "auto"  # auto | observe_cdp | auto_safe | accept | dismiss
    enable_web_storage_capture: bool = True
    enable_indexeddb_capture: bool = True
    enable_indexeddb_mutations: bool = True
    enable_cache_storage_capture: bool = True
    enable_cache_storage_bodies: bool = True
    enable_live_cookies: bool = True
    max_indexeddb_size: int = 25 * 1024 * 1024  # 25 MB
    max_idb_binary_bytes: int = 2 * 1024 * 1024  # 2 MB
    max_idb_mutations: int = 1000
    max_cache_storage_body_size: int = 2 * 1024 * 1024  # 2 MB
    max_cache_storage_bytes: int = 25 * 1024 * 1024  # 25 MB
    enable_sse_capture: bool = True
    enable_worker_capture: bool = True
    enable_messaging_capture: bool = True
    enable_webrtc_capture: bool = True
    screenshot_mode: str = "off"  # off | navigation | interaction | interval
    screenshot_format: str = "jpeg"  # jpeg | png
    screenshot_interval_ms: int = 2000
    max_screenshots: int = 100
    max_screenshot_bytes: int = 50 * 1024 * 1024  # 50 MB
    enable_screencast: bool = False
    screencast_format: str = "jpeg"  # jpeg | png
    screencast_quality: int = 70
    screencast_every_nth_frame: int = 2
    max_screencast_frames: int = 500
    max_screencast_bytes: int = 100 * 1024 * 1024  # 100 MB
    enable_timing_capture: bool = True
    enable_env_metadata: bool = True
    enable_stealth_mode: bool = True
    headless: bool = True
    browser_mode: str = field(default_factory=_default_browser_mode)
    chrome_channel: str = field(default_factory=_default_chrome_channel)
    extension_path: str = field(default_factory=_default_extension_path)
    user_data_dir: str = field(default_factory=_default_user_data_dir)

config = AppConfig()
