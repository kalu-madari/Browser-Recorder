"""Standalone CLI to export Browser Recorder screencast frames to MP4 or WebM via ffmpeg.

Usage:
    python export_screencast_cli.py <capture_dir> -o <output.webm|output.mp4> [--page-id ID] [--fps N]

Exit codes:
    0  Export succeeded
    1  ffmpeg, write, or unexpected error
    2  Invalid/missing capture directory, unsupported extension, or empty screencast
"""

from __future__ import annotations

import argparse
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from replay.errors import RecordingCorruption  # noqa: E402
from screencast_exporter import export_screencast_video  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Export Browser Recorder screencast frames to .mp4 or .webm via ffmpeg on PATH."
    )
    parser.add_argument("capture_dir", help="Path to the Browser Recorder capture directory.")
    parser.add_argument(
        "-o",
        "--output",
        required=True,
        help="Destination video file path (.mp4 or .webm).",
    )
    parser.add_argument(
        "--page-id",
        default=None,
        help="Optional page_id to export (default: first recorded page with frames).",
    )
    parser.add_argument(
        "--fps",
        type=float,
        default=10.0,
        help="Fallback frame rate when cdp_timestamp deltas are absent (default: 10.0).",
    )
    args = parser.parse_args(argv)

    if not os.path.isdir(args.capture_dir):
        print(f"Invalid capture directory: {args.capture_dir}", file=sys.stderr)
        return 2

    try:
        summary = export_screencast_video(
            args.capture_dir,
            args.output,
            page_id=args.page_id,
            fps=args.fps,
        )
    except (RecordingCorruption, FileNotFoundError, ValueError) as exc:
        print(f"Invalid screencast export request: {exc}", file=sys.stderr)
        return 2
    except (RuntimeError, OSError) as exc:
        print(f"Screencast export failed: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Screencast export failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"Exported screencast to {summary['output_path']} "
        f"(page_id={summary['page_id']}, frames={summary['frames']}, "
        f"codec={summary['codec']}, bytes={summary['bytes_written']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
