"""Standalone CLI to export a Browser Recorder v1/v2/v3 capture directory to HAR 1.2 JSON.

Usage:
    python export_har_cli.py <capture_dir> -o <output.har> [--no-bodies] [--max-body-bytes N]

Exit codes:
    0  Export succeeded
    1  Write or unexpected error
    2  Invalid or missing capture directory
"""

from __future__ import annotations

import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from har_exporter import export_capture_to_har  # noqa: E402
from replay.errors import RecordingCorruption  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a Browser Recorder capture directory (v1/v2/v3) to HAR 1.2 JSON."
    )
    parser.add_argument("capture_dir", help="Path to the Browser Recorder capture directory.")
    parser.add_argument("-o", "--output", required=True, help="Destination .har file path.")
    parser.add_argument(
        "--no-bodies",
        action="store_true",
        help="Omit inline response bodies from HAR entries.",
    )
    parser.add_argument(
        "--max-body-bytes",
        type=int,
        default=5 * 1024 * 1024,
        help="Maximum response body size in bytes to inline (default: 5242880).",
    )
    args = parser.parse_args(argv)

    if not os.path.isdir(args.capture_dir):
        print(f"Invalid capture directory: {args.capture_dir}", file=sys.stderr)
        return 2

    try:
        summary = export_capture_to_har(
            args.capture_dir,
            args.output,
            include_bodies=not args.no_bodies,
            max_body_bytes=args.max_body_bytes,
        )
    except (RecordingCorruption, FileNotFoundError, ValueError) as exc:
        print(f"Invalid capture directory: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Failed to write HAR output: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"HAR export failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"Exported HAR 1.2 to {summary['output_path']} "
        f"(pages={summary['pages']}, entries={summary['entries']}, "
        f"ws={summary['websocket_events']}, bytes={summary['bytes_written']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
