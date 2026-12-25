"""
record_cli.py — Headless recorder CLI for Browser-Recorder.

Usage:
    python record_cli.py --url <URL> [options]

Options:
    --url           URL to open (required)
    --output-dir    Base directory for captures  [default: captures]
    --duration      Seconds to record            [default: 10]
    --headed        Show the browser window
    --main-chrome   Attach to your main Google Chrome profile
    --pure-cdp      Attach to main Chrome over pure CDP without Runtime.enable
    --no-cdp, --no-dom, --no-interactions, --no-console, --no-dialogs,
    --no-web-storage, --no-indexeddb, --no-indexeddb-mutations,
    --no-cache-storage, --no-cache-storage-bodies, --no-live-cookies,
    --no-sse, --no-workers, --no-messaging, --no-webrtc, --no-timing,
    --no-env-metadata
                    Disable individual v2/v3/v4 capture streams
    --max-indexeddb-size, --max-idb-binary-bytes, --max-idb-mutations,
    --max-cache-storage-body-size, --max-cache-storage-bytes
                    IndexedDB and Cache Storage capture caps (v4.0)
    --screenshot-mode, --screenshot-format, --screenshot-interval-ms,
    --max-screenshots, --max-screenshot-bytes
                    Viewport screenshot options
    --screencast    Enable continuous CDP screencast recording (jpeg/png)
    --screencast-format, --screencast-quality, --screencast-every-nth-frame,
    --max-screencast-frames, --max-screencast-bytes
                    Screencast tuning and cap options
    --dialog-policy Dialog handling policy (auto|observe_cdp|auto_safe|accept|dismiss)
    --export-har    Export finalized capture to a HAR 1.2 file path

Exit codes:
    0  Success (only the capture directory path is printed to stdout).
    1  Browser or startup failure (finalized with FAILED_STARTUP or FAILED_RUNTIME).
    2  Bad CLI arguments (including negative or non-finite --duration).
    3  Storage or finalization failure.
"""

import argparse
import math
import os
import queue
import sys
import time

# ---------------------------------------------------------------------------
# Import config module for AppConfig construction (injected explicitly; global
# singleton is never mutated).
# ---------------------------------------------------------------------------
import config  # noqa: E402


def _parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Headless Browser-Recorder CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--url", required=True, help="URL to open")
    p.add_argument("--output-dir", default="captures", help="Base directory for captures")
    p.add_argument("--duration", type=float, default=10.0, help="Recording duration in seconds")
    p.add_argument("--headed", action="store_true", help="Show the browser window")
    p.add_argument("--main-chrome", action="store_true", help="Attach to your main Google Chrome profile (requires chrome://inspect/#remote-debugging)")
    p.add_argument("--pure-cdp", action="store_true", help="Attach to main Chrome over pure CDP WebSocket without Runtime.enable (avoids disable-devtool false positives; disables DOM/interactions/mutations/downloads)")
    p.add_argument("--no-cdp", action="store_true", help="Disable CDP network capture")
    p.add_argument("--no-dom", action="store_true", help="Disable DOM snapshot capture")
    p.add_argument("--no-interactions", action="store_true", help="Disable interaction capture")
    p.add_argument("--no-console", action="store_true", help="Disable console/pageerror/crash capture")
    p.add_argument("--no-dialogs", action="store_true", help="Disable dialog capture")
    p.add_argument("--no-web-storage", action="store_true", help="Disable localStorage/sessionStorage capture")
    p.add_argument("--no-indexeddb", action="store_true", help="Disable IndexedDB snapshot capture")
    p.add_argument("--no-indexeddb-mutations", action="store_true", help="Disable IndexedDB mutation capture")
    p.add_argument("--no-cache-storage", action="store_true", help="Disable Cache Storage metadata capture")
    p.add_argument("--no-cache-storage-bodies", action="store_true", help="Disable Cache Storage response body capture")
    p.add_argument("--no-live-cookies", action="store_true", help="Disable live cookie jar diff polling")
    p.add_argument("--no-sse", action="store_true", help="Disable Server-Sent Events capture")
    p.add_argument("--no-workers", action="store_true", help="Disable Web/Service/Shared Worker CDP capture")
    p.add_argument("--no-messaging", action="store_true", help="Disable postMessage/BroadcastChannel capture")
    p.add_argument("--no-webrtc", action="store_true", help="Disable WebRTC signaling capture")
    p.add_argument("--no-timing", action="store_true", help="Disable Navigation/Resource Timing and Web Vitals capture")
    p.add_argument("--no-env-metadata", action="store_true", help="Disable session environment metadata capture")
    p.add_argument(
        "--screenshot-mode",
        choices=("off", "navigation", "interaction", "interval"),
        default="off",
        help="Screenshot capture mode (default: off)",
    )
    p.add_argument(
        "--screenshot-format",
        choices=("jpeg", "png"),
        default="jpeg",
        help="Screenshot image format (default: jpeg)",
    )
    p.add_argument("--screenshot-interval-ms", type=int, default=2000, help="Interval in ms when --screenshot-mode=interval (min 100)")
    p.add_argument("--max-screenshots", type=int, default=100, help="Maximum screenshots per session")
    p.add_argument("--max-screenshot-bytes", type=int, default=50 * 1024 * 1024, help="Maximum total screenshot bytes per session")
    p.add_argument("--screencast", action="store_true", default=False, help="Enable continuous CDP screencast recording")
    p.add_argument(
        "--screencast-format",
        choices=("jpeg", "png"),
        default="jpeg",
        help="Screencast image format (default: jpeg)",
    )
    p.add_argument("--screencast-quality", type=int, default=70, help="JPEG quality 0-100 for screencast frames (default: 70)")
    p.add_argument("--screencast-every-nth-frame", type=int, default=2, help="Capture every Nth compositor frame (min 1, default: 2)")
    p.add_argument("--max-screencast-frames", type=int, default=500, help="Maximum screencast frames per session (default: 500)")
    p.add_argument("--max-screencast-bytes", type=int, default=100 * 1024 * 1024, help="Maximum logical decoded screencast bytes per session")
    p.add_argument(
        "--dialog-policy",
        choices=("auto", "observe_cdp", "auto_safe", "accept", "dismiss"),
        default="auto",
        help="Dialog handling policy (default: auto)",
    )
    p.add_argument("--max-indexeddb-size", type=int, default=25 * 1024 * 1024, help="Maximum cumulative IndexedDB snapshot bytes per session")
    p.add_argument("--max-idb-binary-bytes", type=int, default=2 * 1024 * 1024, help="Maximum bytes per IndexedDB binary value (default: 2097152)")
    p.add_argument("--max-idb-mutations", type=int, default=1000, help="Maximum IndexedDB mutation records per session (default: 1000)")
    p.add_argument("--max-cache-storage-body-size", type=int, default=2 * 1024 * 1024, help="Maximum bytes per Cache Storage response body (default: 2097152)")
    p.add_argument("--max-cache-storage-bytes", type=int, default=25 * 1024 * 1024, help="Maximum cumulative Cache Storage body bytes per session (default: 26214400)")
    p.add_argument("--export-har", default=None, help="Export finalized capture to a HAR 1.2 file path (logs summary to stderr)")
    return p.parse_args(argv)


def _validate_args(args: argparse.Namespace) -> str | None:
    if not math.isfinite(args.duration) or args.duration < 0:
        return f"--duration must be a finite non-negative number (got {args.duration!r})"
    if args.screenshot_interval_ms < 100:
        return f"--screenshot-interval-ms must be >= 100 (got {args.screenshot_interval_ms!r})"
    if args.max_screenshots < 0:
        return f"--max-screenshots must be >= 0 (got {args.max_screenshots!r})"
    if args.max_screenshot_bytes < 0:
        return f"--max-screenshot-bytes must be >= 0 (got {args.max_screenshot_bytes!r})"
    if args.screencast_quality < 0 or args.screencast_quality > 100:
        return f"--screencast-quality must be between 0 and 100 (got {args.screencast_quality!r})"
    if args.screencast_every_nth_frame < 1:
        return f"--screencast-every-nth-frame must be >= 1 (got {args.screencast_every_nth_frame!r})"
    if args.max_screencast_frames < 0:
        return f"--max-screencast-frames must be >= 0 (got {args.max_screencast_frames!r})"
    if args.max_screencast_bytes < 0:
        return f"--max-screencast-bytes must be >= 0 (got {args.max_screencast_bytes!r})"
    if args.max_indexeddb_size < 0:
        return f"--max-indexeddb-size must be >= 0 (got {args.max_indexeddb_size!r})"
    if args.max_idb_binary_bytes < 0:
        return f"--max-idb-binary-bytes must be >= 0 (got {args.max_idb_binary_bytes!r})"
    if args.max_idb_mutations < 0:
        return f"--max-idb-mutations must be >= 0 (got {args.max_idb_mutations!r})"
    if args.max_cache_storage_body_size < 0:
        return f"--max-cache-storage-body-size must be >= 0 (got {args.max_cache_storage_body_size!r})"
    if args.max_cache_storage_bytes < 0:
        return f"--max-cache-storage-bytes must be >= 0 (got {args.max_cache_storage_bytes!r})"
    return None


def _build_config(args: argparse.Namespace) -> config.AppConfig:
    selected_mode = (
        "main_chrome_cdp"
        if args.pure_cdp
        else ("main_chrome" if args.main_chrome else "isolated")
    )
    is_pure = bool(args.pure_cdp)
    return config.AppConfig(
        output_dir=args.output_dir,
        headless=False if (args.main_chrome or args.pure_cdp) else (not args.headed),
        browser_mode=selected_mode,
        enable_cdp=not args.no_cdp,
        enable_dom_snapshots=False if is_pure else (not args.no_dom),
        enable_interactions=False if is_pure else (not args.no_interactions),
        enable_console_capture=False if is_pure else (not args.no_console),
        enable_dialog_capture=False if is_pure else (not args.no_dialogs),
        dialog_policy=args.dialog_policy,
        enable_web_storage_capture=False if is_pure else (not args.no_web_storage),
        enable_indexeddb_capture=False if is_pure else (not args.no_indexeddb),
        enable_indexeddb_mutations=False if is_pure else (not args.no_indexeddb_mutations),
        enable_cache_storage_capture=False if is_pure else (not args.no_cache_storage),
        enable_cache_storage_bodies=False if is_pure else (not args.no_cache_storage_bodies),
        enable_live_cookies=False if is_pure else (not args.no_live_cookies),
        max_indexeddb_size=args.max_indexeddb_size,
        max_idb_binary_bytes=args.max_idb_binary_bytes,
        max_idb_mutations=args.max_idb_mutations,
        max_cache_storage_body_size=args.max_cache_storage_body_size,
        max_cache_storage_bytes=args.max_cache_storage_bytes,
        enable_sse_capture=False if is_pure else (not args.no_sse),
        enable_worker_capture=False if is_pure else (not args.no_workers),
        enable_messaging_capture=False if is_pure else (not args.no_messaging),
        enable_webrtc_capture=False if is_pure else (not args.no_webrtc),
        screenshot_mode="off" if is_pure else args.screenshot_mode,
        screenshot_format=args.screenshot_format,
        screenshot_interval_ms=args.screenshot_interval_ms,
        max_screenshots=args.max_screenshots,
        max_screenshot_bytes=args.max_screenshot_bytes,
        enable_screencast=False if is_pure else args.screencast,
        screencast_format=args.screencast_format,
        screencast_quality=args.screencast_quality,
        screencast_every_nth_frame=args.screencast_every_nth_frame,
        max_screencast_frames=args.max_screencast_frames,
        max_screencast_bytes=args.max_screencast_bytes,
        enable_timing_capture=False if is_pure else (not args.no_timing),
        enable_env_metadata=False if is_pure else (not args.no_env_metadata),
        extension_path="",  # not needed for headless CLI
        user_data_dir=os.path.join(args.output_dir, "_user_data"),
    )


def _drain_state_errors(state_queue: queue.Queue) -> bool:
    """Drain remaining browser STATE messages and report whether any ERROR was seen."""
    saw_err = False
    while True:
        try:
            msg = state_queue.get_nowait()
        except queue.Empty:
            break
        if isinstance(msg, dict) and msg.get("type") == "STATE" and msg.get("state") == "ERROR":
            saw_err = True
            print(
                f"ERROR: {msg.get('error') or 'Browser error during recording'}",
                file=sys.stderr,
            )
    return saw_err


def main(argv=None) -> int:
    args = _parse_args(argv)

    err = _validate_args(args)
    if err:
        print(f"ERROR: {err}", file=sys.stderr)
        return 2

    # --- Build explicit AppConfig and inject directly (never mutate global) --
    cfg = _build_config(args)

    # --- Imports -------------------------------------------------------------
    from storage import StorageManager
    from network_recorder import NetworkRecorder, finalize_capture_session
    from browser_manager import BrowserManager

    state_queue: queue.Queue = queue.Queue(maxsize=256)
    recorder_event_queue = None

    try:
        storage = StorageManager(args.output_dir, cfg=cfg)
    except OSError as exc:
        print(f"ERROR: Failed to initialize capture storage: {exc}", file=sys.stderr)
        return 3

    recorder = NetworkRecorder(storage, None, cfg=cfg)
    bm = BrowserManager(recorder, state_queue, args.url, browser_mode=cfg.browser_mode, cfg=cfg)

    startup_timeout = 120 if (args.main_chrome or args.pure_cdp) else 30
    ready = False
    saw_error = False
    browser_failed = False
    runtime_browser_error = False
    finalize_result = None

    try:
        recorder.start_recording()
        bm.start()

        # Wait until the browser signals it is READY
        deadline = time.monotonic() + startup_timeout
        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            timeout = min(0.5, max(0.05, remaining))
            try:
                msg = state_queue.get(timeout=timeout)
                if isinstance(msg, dict) and msg.get("type") == "STATE":
                    state = msg.get("state")
                    if state == "WAITING_FOR_CHROME_DEBUG":
                        print(
                            "Waiting for Chrome remote debugging: open chrome://inspect/#remote-debugging "
                            "in Chrome and enable 'Allow remote debugging for this browser instance'.",
                            file=sys.stderr,
                        )
                    elif state == "CONNECTING_CHROME":
                        print("Connecting to Chrome (click 'Allow' in Chrome if prompted)...", file=sys.stderr)
                    elif state == "READY":
                        ready = True
                        break
                    elif state == "ERROR":
                        saw_error = True
                        print(f"ERROR: {msg.get('error') or 'Browser failed to start'}", file=sys.stderr)
                        break
                    elif state == "CLOSED":
                        break
            except queue.Empty:
                if not bm.is_alive():
                    break

        if not ready:
            browser_failed = True
            if not saw_error:
                print(
                    f"ERROR: Browser did not reach READY state within {startup_timeout} s",
                    file=sys.stderr,
                )
        else:
            # --- Record for the requested duration --------------------------
            print(f"Recording {args.url!r} for {args.duration} s …", file=sys.stderr)
            end_at = time.monotonic() + args.duration
            while time.monotonic() < end_at:
                remaining = end_at - time.monotonic()
                timeout = min(0.1, max(0.0, remaining))
                try:
                    msg = state_queue.get(timeout=timeout)
                    if isinstance(msg, dict) and msg.get("type") == "STATE":
                        state = msg.get("state")
                        if state == "ERROR":
                            runtime_browser_error = True
                            print(f"ERROR: {msg.get('error') or 'Browser error during recording'}", file=sys.stderr)
                            break
                        if state == "CLOSED":
                            break
                except queue.Empty:
                    if not bm.is_alive():
                        break
    except KeyboardInterrupt:
        print("Interrupted — finalising capture …", file=sys.stderr)
        if not ready:
            browser_failed = True
    finally:
        # Preserve teardown ordering: final Stop snapshot -> begin_drain -> wait_for_inflight
        # -> stop/join -> drain trailing STATE=ERROR -> seal_and_flush -> storage.finalize
        if (
            not browser_failed
            and getattr(bm, "is_alive", lambda: False)()
            and callable(getattr(bm, "snapshot_final_state", None))
        ):
            bm.snapshot_final_state(timeout=3.0)
        recorder.begin_drain()
        if not browser_failed:
            recorder.wait_for_inflight()
        bm.stop()
        if getattr(bm, "is_alive", None) and bm.is_alive():
            bm.join(timeout=10.0)
        if _drain_state_errors(state_queue) and not browser_failed:
            runtime_browser_error = True
        if callable(getattr(bm, "drain_pending_terminal_states", None)):
            for pending_msg in bm.drain_pending_terminal_states():
                if (
                    isinstance(pending_msg, dict)
                    and pending_msg.get("type") == "STATE"
                    and pending_msg.get("state") == "ERROR"
                    and not browser_failed
                ):
                    runtime_browser_error = True
        finalize_result = finalize_capture_session(
            recorder,
            bm,
            storage,
            stop_browser=False,
            drain_timeout=0.0,
            startup_failed=browser_failed,
            session_status_override=(
                "FAILED_RUNTIME" if runtime_browser_error and not browser_failed else None
            ),
        )

    if browser_failed or runtime_browser_error:
        if finalize_result is not None and finalize_result.storage_errors:
            for err in finalize_result.storage_errors:
                print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if finalize_result is None or not finalize_result.ok:
        errors = (
            list(finalize_result.storage_errors)
            if finalize_result is not None and finalize_result.storage_errors
            else ["Storage finalization failed"]
        )
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 3

    if args.export_har:
        try:
            from har_exporter import export_capture_to_har
            har_summary = export_capture_to_har(storage.capture_dir, args.export_har)
            print(
                f"Exported HAR 1.2 to {har_summary['output_path']} "
                f"(pages={har_summary['pages']}, entries={har_summary['entries']}, "
                f"ws={har_summary['websocket_events']})",
                file=sys.stderr,
            )
        except Exception as exc:
            print(f"ERROR: HAR export failed: {exc}", file=sys.stderr)
            return 3

    print(storage.capture_dir)   # stdout — agents capture this path
    return 0


if __name__ == "__main__":
    sys.exit(main())
