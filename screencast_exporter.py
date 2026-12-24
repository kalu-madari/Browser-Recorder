"""Optional ffmpeg-on-PATH video exporter for Browser Recorder screencast frames.

Reads ``screencast.jsonl`` and frame artifacts strictly read-only via
``RecordingLoader`` (enforcing SAF-06 capture-root containment), builds a
temporary ffmpeg concat demuxer manifest with clamped ``cdp_timestamp`` frame
durations, invokes ``ffmpeg`` strictly via argv list with ``shell=False``, and
promotes the encoded ``.mp4`` or ``.webm`` output atomically via ``os.replace()``.

Zero bundled binaries and zero third-party Python media dependencies.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
from typing import Dict, List, Optional

from replay.errors import RecordingCorruption
from replay.loader import RecordingLoader

SUPPORTED_EXTENSIONS: Dict[str, str] = {
    ".webm": "libvpx-vp9",
    ".mp4": "libx264",
}

_INSTALL_HINT = (
    "ffmpeg was not found on PATH. Install ffmpeg "
    "(e.g. winget install Gyan.FFmpeg, brew install ffmpeg, or apt install ffmpeg) "
    "to export screencast videos."
)


def _is_finite_number(value: object) -> bool:
    """Return True if value is a finite int/float (excluding bool)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _escape_concat_path(abs_path: str) -> str:
    """Validate and escape an absolute frame path for an ffmpeg concat manifest."""
    if "\r" in abs_path or "\n" in abs_path or "\x00" in abs_path:
        raise RecordingCorruption(
            "Screencast frame path contains forbidden control character",
            path=abs_path,
        )
    normalized = abs_path.replace("\\", "/")
    return normalized.replace("'", "'\\''")


def _compute_frame_durations(
    frames: List[dict],
    *,
    fps: float,
    min_duration: float,
    max_duration: float,
) -> List[float]:
    """Derive clamped per-frame durations from ``cdp_timestamp`` deltas."""
    default_dur = max(min_duration, min(max_duration, 1.0 / fps))
    durations: List[float] = []
    count = len(frames)
    for idx in range(count):
        if idx < count - 1:
            ts_curr = frames[idx].get("cdp_timestamp")
            ts_next = frames[idx + 1].get("cdp_timestamp")
            if _is_finite_number(ts_curr) and _is_finite_number(ts_next):
                delta = float(ts_next) - float(ts_curr)
                if math.isfinite(delta) and delta > 0.0:
                    durations.append(max(min_duration, min(max_duration, delta)))
                    continue
        durations.append(default_dur)
    return durations


def _build_ffmpeg_cmd(
    ffmpeg_bin: str,
    concat_path: str,
    tmp_out: str,
    ext: str,
    codec: str,
) -> List[str]:
    """Build the argv list for ffmpeg concat demuxer encoding."""
    # -safe 0 is required for validated Windows absolute paths inside concat.txt;
    # every entry has already passed RecordingLoader.resolve_path() and _escape_concat_path().
    cmd = [
        ffmpeg_bin,
        "-y",
        "-nostdin",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        concat_path,
    ]
    if ext == ".mp4":
        cmd.extend(
            [
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v",
                codec,
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                tmp_out,
            ]
        )
    else:
        cmd.extend(
            [
                "-c:v",
                codec,
                "-pix_fmt",
                "yuv420p",
                "-b:v",
                "0",
                "-crf",
                "32",
                tmp_out,
            ]
        )
    return cmd


def export_screencast_video(
    capture_dir: str,
    output_path: str,
    *,
    page_id: Optional[str] = None,
    fps: float = 10.0,
    min_duration: float = 0.02,
    max_duration: float = 5.0,
) -> dict:
    """Export captured screencast frames for a single page to ``.mp4`` or ``.webm``.

    Args:
        capture_dir: Path to the recorded session directory (opened read-only).
        output_path: Destination video path ending in ``.mp4`` or ``.webm``.
        page_id: Optional page identifier to filter; defaults to the first page
            that has recorded frames.
        fps: Fallback frame rate when ``cdp_timestamp`` deltas are unavailable.
        min_duration: Lower clamp bound for per-frame duration in seconds.
        max_duration: Upper clamp bound for per-frame duration in seconds.

    Returns:
        Summary dict with ``output_path``, ``page_id``, ``frames``, ``codec``,
        ``container``, and ``bytes_written``.
    """
    ext = os.path.splitext(output_path)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        supported = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise ValueError(
            f"Unsupported output extension {ext!r}; supported extensions: {supported}"
        )
    codec = SUPPORTED_EXTENSIONS[ext]

    if not _is_finite_number(fps) or float(fps) <= 0.0:
        raise ValueError(f"fps must be a finite positive number, got {fps!r}")
    if (
        not _is_finite_number(min_duration)
        or not _is_finite_number(max_duration)
        or float(min_duration) <= 0.0
        or float(min_duration) > float(max_duration)
    ):
        raise ValueError(
            "min_duration and max_duration must be finite with 0 < min_duration <= max_duration"
        )

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is None:
        raise RuntimeError(_INSTALL_HINT)

    loader = RecordingLoader(capture_dir)
    kept_rows: List[dict] = []
    for row in loader.iter_optional_jsonl("screencast.jsonl", label="screencast.jsonl"):
        if row.get("truncated"):
            continue
        file_path = row.get("file_path")
        if isinstance(file_path, str) and file_path:
            kept_rows.append(row)

    if not kept_rows:
        raise ValueError("No screencast frames found in screencast.jsonl")

    selected_page_id = kept_rows[0].get("page_id") if page_id is None else page_id
    selected_rows = [row for row in kept_rows if row.get("page_id") == selected_page_id]
    if not selected_rows:
        raise ValueError(
            f"No screencast frames found for page_id={selected_page_id!r}"
        )

    resolved_frames: List[dict] = []
    for row in selected_rows:
        abs_frame = loader.resolve_path(row["file_path"])
        if not os.path.isfile(abs_frame):
            raise RecordingCorruption(
                f"Screencast frame file not found: {row['file_path']}",
                relative_path=row["file_path"],
                resolved=abs_frame,
            )
        escaped = _escape_concat_path(abs_frame)
        resolved_frames.append(
            {
                "escaped_path": escaped,
                "cdp_timestamp": row.get("cdp_timestamp"),
            }
        )

    durations = _compute_frame_durations(
        resolved_frames,
        fps=float(fps),
        min_duration=float(min_duration),
        max_duration=float(max_duration),
    )

    abs_out = os.path.abspath(output_path)
    out_parent = os.path.dirname(abs_out)
    os.makedirs(out_parent, exist_ok=True)

    tmp_out: Optional[str] = None
    try:
        with tempfile.TemporaryDirectory(prefix="screencast_concat_") as tmp_dir:
            concat_path = os.path.join(tmp_dir, "concat.txt")
            with open(concat_path, "w", encoding="utf-8", newline="\n") as fh:
                for frame, dur in zip(resolved_frames, durations):
                    fh.write(f"file '{frame['escaped_path']}'\n")
                    fh.write(f"duration {dur:.6f}\n")
                # Repeat the final file line without a duration per ffmpeg concat
                # demuxer semantics so the last frame holds its full duration.
                fh.write(f"file '{resolved_frames[-1]['escaped_path']}'\n")

            with tempfile.NamedTemporaryFile(
                dir=out_parent,
                prefix=".screencast_export_",
                suffix=ext,
                delete=False,
            ) as tmp_fh:
                tmp_out = tmp_fh.name

            cmd = _build_ffmpeg_cmd(ffmpeg_bin, concat_path, tmp_out, ext, codec)
            proc = subprocess.run(
                cmd,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if proc.returncode != 0:
                stderr_tail = (proc.stderr or "").strip()[-1000:]
                raise RuntimeError(
                    f"ffmpeg failed (exit {proc.returncode}): {stderr_tail}"
                )
            if not os.path.isfile(tmp_out) or os.path.getsize(tmp_out) == 0:
                raise RuntimeError("ffmpeg produced an empty output file")

        os.replace(tmp_out, abs_out)
        tmp_out = None
    finally:
        if tmp_out is not None and os.path.exists(tmp_out):
            try:
                os.unlink(tmp_out)
            except OSError:
                pass

    return {
        "output_path": abs_out,
        "page_id": selected_page_id,
        "frames": len(resolved_frames),
        "codec": codec,
        "container": ext,
        "bytes_written": os.path.getsize(abs_out),
    }
