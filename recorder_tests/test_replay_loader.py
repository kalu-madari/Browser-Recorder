"""Unit tests for hardened replay/loader.py and single-pass session loading.

Covers:
    - SAF-06: RecordingLoader.resolve_path() strict capture-root containment
    - REC-14 / RPL-01: session.json schema_version validation
    - RPL-06: Blank-line skipping, EOF truncation reporting, deduplication
    - Request-body SHA-256 integrity check in load_request_body()
    - RPL-07: Single-pass _load_recording() and <10 MB 100k-line streaming
"""

from __future__ import annotations

import hashlib
import json
import os
import tracemalloc
from pathlib import Path
from unittest.mock import patch

import pytest

from replay.errors import CorruptBinaryBody, RecordingCorruption, RecordingLoadError
from replay.loader import RecordingLoader
from replay.session import ReplaySession


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_capture(tmp_path: Path, *, session: object = None) -> Path:
    capture = tmp_path / "capture"
    (capture / "resources").mkdir(parents=True)
    (capture / "request_bodies").mkdir(parents=True)
    (capture / "dom").mkdir(parents=True)
    session_payload = (
        {"session_id": "test-001", "browser": "Chromium", "schema_version": 2}
        if session is None
        else session
    )
    (capture / "session.json").write_text(
        json.dumps(session_payload), encoding="utf-8"
    )
    for name in ("manifest.jsonl", "navigation.jsonl", "interaction.jsonl", "dom.jsonl"):
        (capture / name).write_text("", encoding="utf-8")
    return capture


def _make_txn(
    seq: int,
    *,
    url: str = "http://example.com/",
    method: str = "GET",
    page_id: str = "page-001",
    post_data_file: str | None = None,
    post_data_sha256: str | None = None,
) -> dict:
    return {
        "id": f"tx-{seq:06d}",
        "sequence": seq,
        "url": url,
        "method": method,
        "request_headers": {},
        "request_time": "2026-01-01T00:00:00",
        "resource_type": "document",
        "page_id": page_id,
        "frame_id": "frame-1",
        "frame_url": url,
        "post_data": None,
        "post_data_file": post_data_file,
        "post_data_sha256": post_data_sha256,
        "request_cookies": [],
        "initiator": None,
        "response_time": "2026-01-01T00:00:01",
        "status": 200,
        "status_text": "OK",
        "response_headers": {"content-type": "text/html"},
        "content_type": "text/html",
        "resource": None,
        "error": None,
        "completed": True,
        "completion_time": "2026-01-01T00:00:01",
        "finalized": True,
        "correlation_state": "PLAYWRIGHT_ONLY",
    }


# ---------------------------------------------------------------------------
# SAF-06: Path containment
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_path",
    [
        "",
        None,
        "a\x00b",
        "/etc/passwd",
        "\\windows\\win.ini",
        "\\\\server\\share\\x",
        "//server/share/x",
        "C:\\Windows\\System32",
        "C:foo",
        "../secret",
        "resources/../../secret",
        "resources\\..\\..\\secret",
    ],
)
def test_resolve_path_rejects_traversal(tmp_path: Path, bad_path) -> None:
    capture = _make_capture(tmp_path)
    loader = RecordingLoader(str(capture))
    with pytest.raises(RecordingCorruption):
        loader.resolve_path(bad_path)  # type: ignore[arg-type]


@pytest.mark.unit
def test_resolve_path_allows_valid_relative_path(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    loader = RecordingLoader(str(capture))
    resolved = Path(loader.resolve_path("resources/000001.html"))
    base_real = capture.resolve(strict=True)
    assert resolved.is_relative_to(base_real)
    assert resolved == base_real / "resources" / "000001.html"


@pytest.mark.unit
def test_resolve_path_rejects_symlink_escape(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("secret", encoding="utf-8")
    link = capture / "resources" / "escape.txt"
    try:
        os.symlink(outside, link)
    except OSError as exc:
        pytest.skip(f"OS denied symlink creation: {exc}")

    loader = RecordingLoader(str(capture))
    with pytest.raises(RecordingCorruption):
        loader.resolve_path("resources/escape.txt")


# ---------------------------------------------------------------------------
# REC-14 / RPL-01: schema_version validation
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_session_info_legacy_unversioned_v1_warns(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path, session={"session_id": "legacy", "browser": "Chromium"})
    loader = RecordingLoader(str(capture))
    info = loader.session_info()
    assert info["session_id"] == "legacy"
    assert loader.schema_version == 1
    assert loader.schema_warning is not None
    assert "schema_version=1" in loader.schema_warning


@pytest.mark.unit
def test_session_info_valid_schema_v2(tmp_path: Path) -> None:
    capture = _make_capture(
        tmp_path,
        session={"session_id": "modern", "browser": "Chromium", "schema_version": 2},
    )
    loader = RecordingLoader(str(capture))
    info = loader.session_info()
    assert info["schema_version"] == 2
    assert loader.schema_version == 2
    assert loader.schema_warning is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_session",
    [
        {"session_id": "bad", "schema_version": 0},
        {"session_id": "bad", "schema_version": 3},
        {"session_id": "bad", "schema_version": "2"},
        {"session_id": "bad", "schema_version": True},
        ["not", "a", "dict"],
    ],
)
def test_session_info_rejects_invalid_schema_version(
    tmp_path: Path, bad_session
) -> None:
    capture = _make_capture(tmp_path, session=bad_session)
    loader = RecordingLoader(str(capture))
    with pytest.raises(RecordingCorruption):
        loader.session_info()


# ---------------------------------------------------------------------------
# RPL-06: Blank lines, EOF truncation reporting, deduplication
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_stream_skips_blank_lines_without_yielding_none(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    manifest = capture / "manifest.jsonl"
    manifest.write_text(
        "\n"
        "   \n"
        + json.dumps(_make_txn(1))
        + "\n\n\t\n"
        + json.dumps(_make_txn(2))
        + "\n   \n\n",
        encoding="utf-8",
    )
    loader = RecordingLoader(str(capture))
    records = list(loader.iter_transactions())
    assert len(records) == 2
    assert all(r is not None for r in records)
    assert [r["sequence"] for r in records] == [1, 2]
    assert loader.truncated_files == []


@pytest.mark.unit
def test_trailing_blank_lines_do_not_mask_truncated_final_line(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    manifest = capture / "manifest.jsonl"
    manifest.write_text(
        json.dumps(_make_txn(1)) + "\n"
        '{"sequence": 2, "truncated":\n'
        "\n"
        "   \n",
        encoding="utf-8",
    )
    loader = RecordingLoader(str(capture))
    records = list(loader.iter_transactions())
    assert [r["sequence"] for r in records] == [1]
    assert len(loader.truncated_files) == 1
    entry = loader.truncated_files[0]
    assert entry["label"] == "manifest.jsonl"
    assert entry["lineno"] == 2
    assert entry["detail"]


@pytest.mark.unit
def test_truncated_files_deduplicated_on_reiteration(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    nav_file = capture / "navigation.jsonl"
    nav_file.write_text(
        json.dumps({"navigation_id": "nav-1", "page_id": "p1", "to_url": "http://example.com/"})
        + "\n"
        '{"navigation_id": "nav-2", "BROKEN',
        encoding="utf-8",
    )
    loader = RecordingLoader(str(capture))
    first = list(loader.iter_navigations())
    second = list(loader.iter_navigations())
    assert len(first) == 1
    assert len(second) == 1
    assert len(loader.truncated_files) == 1
    assert loader.truncated_files[0]["label"] == "navigation.jsonl"
    assert loader.truncated_files[0]["lineno"] == 2


@pytest.mark.unit
def test_non_final_malformed_json_raises_corruption(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    (capture / "manifest.jsonl").write_text(
        json.dumps(_make_txn(1)) + "\n"
        "{bad json\n"
        + json.dumps(_make_txn(2)) + "\n",
        encoding="utf-8",
    )
    loader = RecordingLoader(str(capture))
    with pytest.raises(RecordingCorruption):
        list(loader.iter_transactions())


@pytest.mark.unit
def test_final_non_dict_json_raises_corruption(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    (capture / "manifest.jsonl").write_text(
        json.dumps(_make_txn(1)) + "\n"
        "[1, 2, 3]\n",
        encoding="utf-8",
    )
    loader = RecordingLoader(str(capture))
    with pytest.raises(RecordingCorruption):
        list(loader.iter_transactions())


@pytest.mark.unit
def test_boolean_sequence_rejected(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    bad = _make_txn(1)
    bad["sequence"] = True
    (capture / "manifest.jsonl").write_text(json.dumps(bad) + "\n", encoding="utf-8")
    loader = RecordingLoader(str(capture))
    with pytest.raises(RecordingLoadError):
        list(loader.iter_transactions())


# ---------------------------------------------------------------------------
# Request-body SHA-256 verification
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_load_request_body_verifies_sha256(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    payload = b'{"hello": "world"}'
    digest = hashlib.sha256(payload).hexdigest()
    (capture / "request_bodies" / "req_1.bin").write_bytes(payload)

    loader = RecordingLoader(str(capture))
    ok_txn = _make_txn(1, post_data_file="request_bodies/req_1.bin", post_data_sha256=digest.upper())
    assert loader.load_request_body(ok_txn) == payload

    bad_txn = _make_txn(2, post_data_file="request_bodies/req_1.bin", post_data_sha256="0" * 64)
    with pytest.raises(CorruptBinaryBody):
        loader.load_request_body(bad_txn)


# ---------------------------------------------------------------------------
# RPL-07: Single-pass loading & streaming memory bound
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_replay_session_load_recording_is_single_pass(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    (capture / "manifest.jsonl").write_text(
        "\n".join(
            [
                json.dumps(_make_txn(1, url="http://example.com/", page_id="page-1")),
                json.dumps(_make_txn(2, url="http://example.com/a", page_id="page-1")),
                json.dumps(_make_txn(3, url="http://example.com/b", page_id="page-2")),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (capture / "navigation.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"navigation_id": "n1", "page_id": "page-1", "to_url": "http://example.com/"}),
                json.dumps({"navigation_id": "n2", "page_id": "page-3", "to_url": "http://example.com/popup"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    session = ReplaySession(str(capture))
    orig_iter_txns = session.loader.iter_transactions
    orig_iter_navs = session.loader.iter_navigations

    with (
        patch.object(session.loader, "iter_transactions", wraps=orig_iter_txns) as spy_txns,
        patch.object(session.loader, "iter_navigations", wraps=orig_iter_navs) as spy_navs,
    ):
        session._load_recording()

    assert spy_txns.call_count == 1
    assert spy_navs.call_count == 1
    assert session.page_manager.all_recorded_page_ids == ["page-1", "page-2", "page-3"]
    assert len(session.matcher.all_pending()) == 3
    assert session.coordinator.pending_sequences() == [1, 2, 3]
    assert len(session._nav_records) == 2


@pytest.mark.unit
def test_streaming_loader_100k_lines_under_10mb_peak(tmp_path: Path) -> None:
    capture = _make_capture(tmp_path)
    manifest = capture / "manifest.jsonl"
    line_count = 100_000
    with manifest.open("w", encoding="utf-8") as fh:
        for i in range(1, line_count + 1):
            fh.write(
                f'{{"id":"tx-{i}","sequence":{i},"url":"http://example.com/{i}",'
                f'"method":"GET","page_id":"p1"}}\n'
            )

    loader = RecordingLoader(str(capture))
    tracemalloc.start()
    try:
        seen = 0
        for txn in loader.iter_transactions():
            seen += 1
            last_seq = txn["sequence"]
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert seen == line_count
    assert last_seq == line_count
    assert peak < 10 * 1024 * 1024, f"Peak memory {peak} bytes exceeded 10 MB"
