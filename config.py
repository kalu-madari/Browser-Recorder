import os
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

@dataclass
class AppConfig:
    """Runtime configuration for Browser Recorder.

    Security & capture policy:
        Browser Recorder performs **full unredacted capture** of all tabs,
        passwords, auth tokens, cookies, headers, request/response bodies, and
        form/text input values by design. No filtering or redaction flags exist.

    Always-on / unimplemented behavior:
        - Response/request headers, CDP initiators (when ``enable_cdp=True``),
          and all response resource types (images, fonts, media, etc. when
          ``save_response_bodies=True``) are always captured.
        - HAR export and screenshot capture are not implemented.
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
        ``record_text_input_values``.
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
    enable_cdp: bool = True
    enable_dom_snapshots: bool = True
    enable_interactions: bool = True
    enable_stealth_mode: bool = True
    headless: bool = True
    extension_path: str = field(default_factory=_default_extension_path)
    user_data_dir: str = field(default_factory=_default_user_data_dir)

config = AppConfig()
