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
    --no-cdp        Disable CDP network capture
    --no-dom        Disable DOM snapshot capture
    --no-interactions
                    Disable interaction event capture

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
# Config must be patched before any other local imports that read it at import
# time.  We import config first, mutate it, then import the rest.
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
    p.add_argument("--no-cdp", action="store_true", help="Disable CDP network capture")
    p.add_argument("--no-dom", action="store_true", help="Disable DOM snapshot capture")
    p.add_argument("--no-interactions", action="store_true", help="Disable interaction capture")
    return p.parse_args(argv)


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

    if not math.isfinite(args.duration) or args.duration < 0:
        print(
            f"ERROR: --duration must be a finite non-negative number (got {args.duration!r})",
            file=sys.stderr,
        )
        return 2

    # --- Build explicit AppConfig and mirror onto global singleton ----------
    # Phase 4 (REC-13) will remove remaining singleton reads in browser_manager.py;
    # until then, mirror unconditionally so all CLI flags govern runtime behavior.
    cfg = config.AppConfig(
        output_dir=args.output_dir,
        headless=False if args.main_chrome else (not args.headed),
        browser_mode="main_chrome" if args.main_chrome else "isolated",
        enable_cdp=not args.no_cdp,
        enable_dom_snapshots=not args.no_dom,
        enable_interactions=not args.no_interactions,
        extension_path="",  # not needed for headless CLI
        user_data_dir=os.path.join(args.output_dir, "_user_data"),
    )
    config.config.output_dir = cfg.output_dir
    config.config.headless = cfg.headless
    config.config.browser_mode = cfg.browser_mode
    config.config.enable_cdp = cfg.enable_cdp
    config.config.enable_dom_snapshots = cfg.enable_dom_snapshots
    config.config.enable_interactions = cfg.enable_interactions
    config.config.extension_path = cfg.extension_path
    config.config.user_data_dir = cfg.user_data_dir

    # --- Late imports (after config is set) ----------------------------------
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

    startup_timeout = 120 if args.main_chrome else 30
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
        # Preserve teardown ordering: begin_drain -> wait_for_inflight -> stop/join
        # -> drain trailing STATE=ERROR -> seal_and_flush -> storage.finalize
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

    print(storage.capture_dir)   # stdout — agents capture this path
    return 0


if __name__ == "__main__":
    sys.exit(main())
