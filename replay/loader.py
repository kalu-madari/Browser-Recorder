"""
replay/loader.py — Streaming recording reader.

Reads JSONL manifests incrementally without loading the entire recording into
RAM.  Binary bodies are resolved lazily by path when actually needed.

Layout of a recording session directory (all paths relative to capture_dir):
    manifest.jsonl        — network transactions (TransactionState schema)
    navigation.jsonl      — NavigationRecord rows
    interaction.jsonl     — InteractionRecord rows
    mutations.jsonl       — MutationRecord rows (may be absent)
    downloads.jsonl       — DownloadRecord rows (may be absent)
    websocket.jsonl       — WebSocketState / WebSocketFrame rows (may be absent)
    dom.jsonl             — DOMSnapshotRecord rows
    console.jsonl         — optional v2.0 console/pageerror records (may be absent)
    dialogs.jsonl         — optional v2.0 dialog records (may be absent)
    web_storage.jsonl     — optional v2.0 localStorage/sessionStorage records (may be absent)
    indexeddb.jsonl       — optional v2.0 IndexedDB snapshot records (may be absent)
    cache_storage.jsonl   — optional v2.0 Cache Storage records (may be absent)
    cookies.jsonl         — optional v2.0 live cookie change records (may be absent)
    sse.jsonl             — optional v2.0 Server-Sent Events records (may be absent)
    messaging.jsonl       — optional v2.0 postMessage/BroadcastChannel records (may be absent)
    webrtc.jsonl          — optional v2.0 RTCPeerConnection signaling records (may be absent)
    screenshots.jsonl     — optional v2.0 screenshot metadata records (may be absent)
    timing.jsonl          — optional v2.0 Navigation/Resource Timing records (may be absent)
    workers.jsonl         — optional v2.0 Web/Service/Shared Worker records (may be absent)
    session.json          — session metadata
    resources/            — response body files
    request_bodies/       — request body files
    dom/                  — DOM snapshot HTML files

Design constraints:
    - Stream JSONL line-by-line; never load a full manifest at once.
    - Skip blank/whitespace-only lines internally so iterators never yield None
      and trailing blank lines never mask a preceding truncated line.
    - Tolerate a truncated / malformed FINAL non-blank line for crash-recovery
      streaming, while explicitly recording it via on_truncation into
      RecordingLoader.truncated_files (deduplicated).
    - Enforce strict capture-root path containment in resolve_path() (SAF-06)
      with pre-join syntactic rejection and post-join canonical verification.
    - Validate session.json schema_version via models.validate_schema_version().
    - Detect and raise errors for missing / corrupt binary bodies eagerly on
      first access, not at load time.
    - Preserve recorded sequence ordering (records are yielded in file order,
      which is insertion order, which equals increasing sequence for manifests).
    - Do NOT silently discard malformed data.  Raise RecordingLoadError or
      RecordingCorruption with enough context to diagnose the problem.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path, PureWindowsPath
from typing import Callable, Iterator, List, Optional

from models import validate_schema_version
from replay.errors import (
    CorruptBinaryBody,
    MissingBinaryBody,
    RecordingCorruption,
    RecordingLoadError,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _stream_jsonl(
    path: str,
    *,
    label: str,
    on_truncation: Optional[Callable[[dict], None]] = None,
) -> Iterator[dict]:
    """Yield parsed JSON objects from a JSONL file one line at a time.

    Blank/whitespace-only lines are skipped internally so this generator never
    yields None and trailing blank lines cannot mask a preceding truncated JSON
    line.

    The very last non-blank line is allowed to be truncated/malformed — this
    mirrors the documented crash-recovery behaviour of the recorder (a process
    crash can leave an incomplete final JSONL record).  When that happens, a
    warning is logged and ``on_truncation`` is invoked with truncation metadata.
    All other malformed lines raise RecordingCorruption.
    """
    if not os.path.exists(path):
        raise RecordingLoadError(
            f"Required recording file not found: {path}", label=label, path=path
        )

    prev_line: Optional[str] = None
    prev_lineno: int = 0

    with open(path, "r", encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            stripped = raw.strip()
            if not stripped:
                continue
            # Flush the previously buffered non-blank line (now definitely not the last)
            if prev_line is not None:
                yield _parse_line(
                    prev_line, path=path, lineno=prev_lineno, label=label, last=False
                )

            prev_line = stripped
            prev_lineno = lineno

    # Handle the last non-blank line with leniency for truncated JSON
    if prev_line is not None:
        try:
            obj = json.loads(prev_line)
        except json.JSONDecodeError as exc:
            logger.warning(
                "Truncated/malformed final JSONL record in %s (line %d) — skipped",
                path,
                prev_lineno,
            )
            if on_truncation is not None:
                on_truncation(
                    {
                        "label": label,
                        "path": path,
                        "lineno": prev_lineno,
                        "detail": str(exc),
                    }
                )
            return
        if not isinstance(obj, dict):
            raise RecordingCorruption(
                f"Last line is not a JSON object in {label}",
                path=path,
                lineno=prev_lineno,
            )
        yield obj


def _parse_line(line: str, *, path: str, lineno: int, label: str, last: bool) -> dict:
    stripped = line.strip()
    try:
        obj = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise RecordingCorruption(
            f"Malformed JSON on line {lineno} of {label}",
            path=path,
            lineno=lineno,
            detail=str(exc),
        )
    if not isinstance(obj, dict):
        raise RecordingCorruption(
            f"Non-object JSON on line {lineno} of {label}",
            path=path,
            lineno=lineno,
        )
    return obj


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class RecordingLoader:
    """Streaming reader for a single recorded session directory.

    Usage::

        loader = RecordingLoader("/path/to/captures/2026-09-02_12-13-32")
        for txn in loader.iter_transactions():
            ...  # dict matching TransactionState schema

    Binary body resolution::

        body_bytes = loader.load_body(txn["resource"]["file_path"])
        req_bytes  = loader.load_body(txn["post_data_file"])

    Both methods verify the SHA-256 hash when one is recorded.
    """

    def __init__(self, capture_dir: str):
        if not os.path.isdir(capture_dir):
            raise RecordingLoadError(
                f"Capture directory does not exist: {capture_dir}",
                capture_dir=capture_dir,
            )
        self._base_real = Path(capture_dir).resolve(strict=True)
        self.capture_dir = str(self._base_real)
        self._session: Optional[dict] = None
        self.truncated_files: List[dict] = []
        self._truncated_keys: set[tuple[str, str, int]] = set()
        self.schema_version: Optional[int] = None
        self.schema_warning: Optional[str] = None

    def _record_truncation(self, info: dict) -> None:
        """Record a truncated final JSONL line without duplicating repeats."""
        key = (info["label"], info["path"], info["lineno"])
        if key in self._truncated_keys:
            return
        self._truncated_keys.add(key)
        self.truncated_files.append(info)

    # ------------------------------------------------------------------ #
    # Session metadata
    # ------------------------------------------------------------------ #

    def session_info(self) -> dict:
        """Return the session.json metadata dict (cached, schema-validated)."""
        if self._session is None:
            path = os.path.join(self.capture_dir, "session.json")
            if not os.path.exists(path):
                raise RecordingLoadError(
                    "session.json missing from recording",
                    capture_dir=self.capture_dir,
                )
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (json.JSONDecodeError, OSError) as exc:
                raise RecordingCorruption(
                    "session.json is unreadable",
                    capture_dir=self.capture_dir,
                    detail=str(exc),
                )
            if not isinstance(data, dict):
                raise RecordingCorruption(
                    "session.json must be a JSON object",
                    capture_dir=self.capture_dir,
                )
            try:
                version, warning = validate_schema_version(data)
            except ValueError as exc:
                raise RecordingCorruption(
                    str(exc),
                    capture_dir=self.capture_dir,
                    schema_version=data.get("schema_version"),
                )
            self.schema_version = version
            self.schema_warning = warning
            if warning:
                logger.warning("%s", warning)
            self._session = data
        return self._session

    # ------------------------------------------------------------------ #
    # JSONL stream helpers
    # ------------------------------------------------------------------ #

    def _manifest_path(self, name: str) -> str:
        return os.path.join(self.capture_dir, name)

    def _iter_jsonl(self, filename: str) -> Iterator[dict]:
        path = self._manifest_path(filename)
        if not os.path.exists(path):
            return  # optional manifests (mutations, downloads, websocket) may be absent
        yield from _stream_jsonl(
            path, label=filename, on_truncation=self._record_truncation
        )

    # ------------------------------------------------------------------ #
    # Public record iterators — all return dicts matching the model schema
    # ------------------------------------------------------------------ #

    def iter_transactions(self) -> Iterator[dict]:
        """Stream network transactions from manifest.jsonl.

        Records are yielded in file order (= recorded sequence order).
        The sequence field is validated to be a positive integer.
        """
        for record in _stream_jsonl(
            self._manifest_path("manifest.jsonl"),
            label="manifest.jsonl",
            on_truncation=self._record_truncation,
        ):
            self._validate_sequence(record, "manifest.jsonl")
            yield record

    def iter_navigations(self) -> Iterator[dict]:
        """Stream NavigationRecord dicts from navigation.jsonl."""
        yield from self._iter_jsonl("navigation.jsonl")

    def iter_interactions(self) -> Iterator[dict]:
        """Stream InteractionRecord dicts from interaction.jsonl."""
        for record in self._iter_jsonl("interaction.jsonl"):
            self._validate_sequence(record, "interaction.jsonl")
            yield record

    def iter_mutations(self) -> Iterator[dict]:
        """Stream MutationRecord dicts from mutations.jsonl (may not exist)."""
        for record in self._iter_jsonl("mutations.jsonl"):
            self._validate_sequence(record, "mutations.jsonl")
            yield record

    def iter_downloads(self) -> Iterator[dict]:
        """Stream DownloadRecord dicts from downloads.jsonl (may not exist)."""
        yield from self._iter_jsonl("downloads.jsonl")

    def iter_dom_snapshots(self) -> Iterator[dict]:
        """Stream DOMSnapshotRecord dicts from dom.jsonl."""
        yield from self._iter_jsonl("dom.jsonl")

    def iter_websocket_events(self) -> Iterator[dict]:
        """Stream WebSocket connection/frame events from websocket.jsonl."""
        yield from self._iter_jsonl("websocket.jsonl")

    def iter_optional_jsonl(self, filename: str, *, label: str) -> Iterator[dict]:
        """Stream an optional JSONL manifest using path containment and EOF truncation tracking.

        Yields nothing if ``filename`` does not exist (v2.0 manifests are created lazily).
        """
        path = self.resolve_path(filename)
        if not os.path.exists(path):
            return
        yield from _stream_jsonl(
            path,
            label=label,
            on_truncation=self._record_truncation,
        )

    # ------------------------------------------------------------------ #
    # Binary body resolution (lazy, with integrity check)
    # ------------------------------------------------------------------ #

    def resolve_path(self, relative_path: str) -> str:
        """Return the canonical path for a recording-relative file reference.

        Enforces strict capture-root containment (SAF-06) with pre-join
        syntactic checks (including Windows drive, drive-relative, and UNC
        forms) and post-join canonical ``is_relative_to`` verification.
        """
        if not isinstance(relative_path, str) or not relative_path:
            raise RecordingCorruption(
                "Invalid empty or non-string relative path",
                relative_path=relative_path,
            )
        if "\x00" in relative_path:
            raise RecordingCorruption(
                "Path contains null byte",
                relative_path=relative_path,
            )
        if relative_path.startswith(("/", "\\")):
            raise RecordingCorruption(
                "Absolute or UNC path is not allowed",
                relative_path=relative_path,
            )
        if len(relative_path) >= 2 and relative_path[1] == ":":
            raise RecordingCorruption(
                "Drive-qualified or drive-relative path is not allowed",
                relative_path=relative_path,
            )
        if os.path.isabs(relative_path) or PureWindowsPath(relative_path).is_absolute():
            raise RecordingCorruption(
                "Absolute path is not allowed",
                relative_path=relative_path,
            )
        if ".." in relative_path.replace("\\", "/").split("/"):
            raise RecordingCorruption(
                "Parent directory traversal ('..') is not allowed",
                relative_path=relative_path,
            )

        candidate = (self._base_real / relative_path).resolve(strict=False)
        try:
            contained = candidate.is_relative_to(self._base_real)
        except ValueError:
            contained = False
        if not contained:
            raise RecordingCorruption(
                "Path escapes capture directory",
                relative_path=relative_path,
                resolved=str(candidate),
            )
        return str(candidate)

    def body_exists(self, relative_path: Optional[str]) -> bool:
        """Return True if the body file is present on disk."""
        if not relative_path:
            return False
        return os.path.isfile(self.resolve_path(relative_path))

    def load_body(
        self,
        relative_path: str,
        *,
        expected_sha256: Optional[str] = None,
        expected_size: Optional[int] = None,
    ) -> bytes:
        """Load a binary body file and optionally verify its SHA-256.

        Raises MissingBinaryBody if the file does not exist.
        Raises CorruptBinaryBody if the SHA-256 or size does not match.
        """
        if not relative_path:
            raise MissingBinaryBody(
                "Empty body path — no binary body was recorded",
                path=relative_path,
            )

        abs_path = self.resolve_path(relative_path)
        if not os.path.isfile(abs_path):
            raise MissingBinaryBody(
                f"Binary body file not found: {relative_path}",
                path=abs_path,
                relative_path=relative_path,
            )

        try:
            with open(abs_path, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            raise MissingBinaryBody(
                f"Cannot read binary body file: {exc}",
                path=abs_path,
            )

        if expected_sha256:
            actual = hashlib.sha256(data).hexdigest()
            if actual != expected_sha256.lower():
                raise CorruptBinaryBody(
                    f"SHA-256 mismatch for {relative_path}",
                    path=abs_path,
                    expected=expected_sha256,
                    actual=actual,
                )

        if expected_size is not None and len(data) != expected_size:
            raise CorruptBinaryBody(
                f"Size mismatch for {relative_path}",
                path=abs_path,
                expected_size=expected_size,
                actual_size=len(data),
            )

        return data

    def load_response_body(self, txn: dict) -> Optional[bytes]:
        """Load the response body for a transaction, verifying integrity.

        Returns None if the transaction has no recorded body (resource is null).
        Raises MissingBinaryBody / CorruptBinaryBody on integrity failures.
        """
        resource = txn.get("resource")
        if not resource:
            return None
        return self.load_body(
            resource["file_path"],
            expected_sha256=resource.get("sha256"),
            expected_size=resource.get("size"),
        )

    def load_request_body(self, txn: dict) -> Optional[bytes]:
        """Load the request body for a transaction (returns None if none recorded)."""
        post_data_file = txn.get("post_data_file")
        if post_data_file:
            return self.load_body(
                post_data_file,
                expected_sha256=txn.get("post_data_sha256"),
            )
        return None

    # ------------------------------------------------------------------ #
    # Validation helpers
    # ------------------------------------------------------------------ #

    @staticmethod
    def _validate_sequence(record: dict, label: str):
        seq = record.get("sequence")
        if seq is None:
            raise RecordingLoadError(
                f"Record missing 'sequence' field in {label}",
                label=label,
                record_id=record.get("id", record.get("interaction_id", record.get("mutation_id", "?"))),
            )
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise RecordingLoadError(
                f"Invalid sequence value {seq!r} in {label}",
                label=label,
                sequence=seq,
            )
