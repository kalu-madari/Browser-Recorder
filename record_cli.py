"""
record_cli.py — Headless recorder CLI for Browser-Recorder.

Usage:
    python record_cli.py --url <URL> [options]

Options:
    --url           URL to open (required)
    --output-dir    Base directory for captures  [default: captures]
    --duration      Seconds to record            [default: 10]
    --headed        Show the browser window
    --no-cdp        Disable CDP network capture
    --no-dom        Disable DOM snapshot capture
    --no-interactions
                    Disable interaction event capture

On success the capture directory path is printed to stdout and the process
exits with code 0.  On failure it exits with a non-zero code.
"""

import argparse
import queue
import sys
import time

# ---------------------------------------------------------------------------
# Config must be patched before any other local imports that read it at import
# time.  We import config first, mutate it, then import the rest.
# ---------------------------------------------------------------------------
import config  # noqa: E402


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Headless Browser-Recorder CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--url", required=True, help="URL to open")
    p.add_argument("--output-dir", default="captures", help="Base directory for captures")
    p.add_argument("--duration", type=float, default=10.0, help="Recording duration in seconds")
    p.add_argument("--headed", action="store_true", help="Show the browser window")
    p.add_argument("--no-cdp", action="store_true", help="Disable CDP network capture")
    p.add_argument("--no-dom", action="store_true", help="Disable DOM snapshot capture")
    p.add_argument("--no-interactions", action="store_true", help="Disable interaction capture")
    return p.parse_args()


def main() -> int:
    args = _parse_args()

    # --- Patch global config before importing browser_manager / storage -----
    config.config.output_dir = args.output_dir
    config.config.headless = not args.headed
    config.config.enable_cdp = not args.no_cdp
    config.config.enable_dom_snapshots = not args.no_dom
    config.config.enable_interactions = not args.no_interactions
    config.config.extension_path = None  # not needed for headless CLI

    # Derive a user-data dir next to the output dir so profiles are isolated
    import os
    config.config.user_data_dir = os.path.join(args.output_dir, "_user_data")

    # --- Late imports (after config is set) ----------------------------------
    from storage import StorageManager
    from network_recorder import NetworkRecorder
    from browser_manager import BrowserManager

    gui_msg_queue: queue.Queue = queue.Queue()

    storage = StorageManager(args.output_dir)
    recorder = NetworkRecorder(storage, gui_msg_queue)
    bm = BrowserManager(recorder, gui_msg_queue, args.url)

    recorder.start_recording()
    bm.start()

    # Wait until the browser signals it is READY
    deadline = time.time() + 30  # 30-second startup timeout
    ready = False
    while time.time() < deadline:
        try:
            msg = gui_msg_queue.get(timeout=0.5)
            if isinstance(msg, dict) and msg.get("type") == "STATE" and msg.get("state") == "READY":
                ready = True
                break
        except queue.Empty:
            pass

    if not ready:
        print("ERROR: Browser did not reach READY state within 30 s", file=sys.stderr)
        bm.stop()
        bm.join(timeout=8)
        return 1

    # --- Record for the requested duration ----------------------------------
    print(f"Recording {args.url!r} for {args.duration} s …", file=sys.stderr)
    try:
        time.sleep(args.duration)
    except KeyboardInterrupt:
        print("Interrupted — finalising capture …", file=sys.stderr)

    # --- Tear down ----------------------------------------------------------
    recorder.stop_recording()
    bm.stop()
    bm.join(timeout=8)
    storage.finalize()

    capture_dir = storage.capture_dir
    print(capture_dir)   # stdout — agents capture this path
    return 0


if __name__ == "__main__":
    sys.exit(main())
