"""Phase 6 tests: Replay v3 backward compatibility and split verdict policy."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional
import pytest

from replay.errors import RecordingCorruption, ReplayWarning, UnsupportedReplayFeature
from replay.loader import RecordingLoader
from replay.session import (
    _BEHAVIORAL_V2_STREAMS,
    _OBSERVATIONAL_V2_STREAMS,
    ReplayResult,
    ReplaySession,
)


def _write_minimal_capture(
    tmp_path: Path,
    *,
    session: Any,
    extra_files: Optional[Dict[str, str]] = None,
) -> Path:
    cap = tmp_path / "cap"
    cap.mkdir(parents=True, exist_ok=True)
    (cap / "session.json").write_text(json.dumps(session), encoding="utf-8")
    (cap / "manifest.jsonl").write_text("", encoding="utf-8")
    (cap / "navigation.jsonl").write_text("", encoding="utf-8")
    if extra_files:
        for name, content in extra_files.items():
            (cap / name).write_text(content, encoding="utf-8")
    return cap


def _build_verdict(session: ReplaySession, *, strict: bool) -> ReplayResult:
    session.strict = strict
    session._load_recording()
    return ReplayResult(
        capture_dir=session.capture_dir,
        fatal_mismatches=list(session._fatal_mismatches),
        warnings=list(session._warnings),
        fulfilled_count=0,
        aborted_count=0,
        pending_transactions=[],
        strict=strict,
        unsupported_features=list(session._unsupported_features),
        truncated_files=list(session.loader.truncated_files),
    )


@pytest.mark.unit
def test_schema_v1_v2_v3_load_and_v4_rejected(tmp_path: Path) -> None:
    # v1 (missing schema_version): warns, still PASS
    c1 = _write_minimal_capture(tmp_path / "v1", session={"session_id": "s1", "browser": "Chromium"})
    s1 = ReplaySession(str(c1), strict=True)
    res1 = _build_verdict(s1, strict=True)
    assert s1.loader.schema_version == 1
    assert any("schema_version=1" in w.message for w in res1.warnings)
    assert res1.verdict == "PASS"

    # v2 and v3: clean, no warning, PASS
    for ver in (2, 3):
        cv = _write_minimal_capture(
            tmp_path / f"v{ver}",
            session={"session_id": f"s{ver}", "browser": "Chromium", "schema_version": ver},
        )
        sv = ReplaySession(str(cv), strict=True)
        resv = _build_verdict(sv, strict=True)
        assert sv.loader.schema_version == ver
        assert resv.warnings == []
        assert resv.unsupported_features == []
        assert resv.verdict == "PASS"

    # v4 / invalid types: rejected with RecordingCorruption
    for bad in (0, 4, "3", True):
        cb = _write_minimal_capture(
            tmp_path / f"bad_{type(bad).__name__}_{bad}",
            session={"session_id": "bad", "browser": "Chromium", "schema_version": bad},
        )
        with pytest.raises(RecordingCorruption):
            RecordingLoader(str(cb)).session_info()


@pytest.mark.unit
@pytest.mark.parametrize("label,filename", _OBSERVATIONAL_V2_STREAMS)
def test_observational_v2_streams_warn_without_failing_strict_replay(
    tmp_path: Path,
    label: str,
    filename: str,
) -> None:
    cap = _write_minimal_capture(
        tmp_path,
        session={"session_id": "obs", "browser": "Chromium", "schema_version": 3},
        extra_files={filename: json.dumps({"sequence": 1, "note": "sample"}) + "\n"},
    )
    session = ReplaySession(str(cap), strict=True)
    res = _build_verdict(session, strict=True)
    assert res.verdict == "PASS"
    assert res.unsupported_features == []
    assert any(isinstance(w, ReplayWarning) and label in w.message for w in res.warnings)


@pytest.mark.unit
@pytest.mark.parametrize("label,filename", _BEHAVIORAL_V2_STREAMS)
def test_behavioral_v2_streams_flag_unsupported_strict_fail_nonstrict_partial(
    tmp_path: Path,
    label: str,
    filename: str,
) -> None:
    cap = _write_minimal_capture(
        tmp_path,
        session={"session_id": "beh", "browser": "Chromium", "schema_version": 3},
        extra_files={filename: json.dumps({"sequence": 1, "event": "x"}) + "\n"},
    )
    s_strict = ReplaySession(str(cap), strict=True)
    r_strict = _build_verdict(s_strict, strict=True)
    assert r_strict.verdict == "FAIL"
    assert any(
        isinstance(u, UnsupportedReplayFeature) and label in u.message
        for u in r_strict.unsupported_features
    )

    s_nonstrict = ReplaySession(str(cap), strict=False)
    r_nonstrict = _build_verdict(s_nonstrict, strict=False)
    assert r_nonstrict.verdict == "PARTIAL"


@pytest.mark.unit
def test_absent_v2_streams_and_empty_workers_capability_pass_cleanly(tmp_path: Path) -> None:
    cap = _write_minimal_capture(
        tmp_path,
        session={
            "session_id": "clean",
            "browser": "Chromium",
            "schema_version": 3,
            "capabilities": {"workers": "supported", "console": "supported"},
        },
    )
    session = ReplaySession(str(cap), strict=True)
    res = _build_verdict(session, strict=True)
    assert res.verdict == "PASS"
    assert res.warnings == []
    assert res.unsupported_features == []


@pytest.mark.unit
@pytest.mark.parametrize("filename", ["console.jsonl", "sse.jsonl"])
def test_truncated_final_line_in_v2_stream_is_tracked(tmp_path: Path, filename: str) -> None:
    cap = _write_minimal_capture(
        tmp_path,
        session={"session_id": "trunc", "browser": "Chromium", "schema_version": 3},
        extra_files={
            filename: json.dumps({"sequence": 1}) + "\n" + '{"sequence": 2, "broken'
        },
    )
    session = ReplaySession(str(cap), strict=True)
    res = _build_verdict(session, strict=True)
    assert len(res.truncated_files) == 1
    assert res.truncated_files[0]["path"].endswith(filename)
    assert res.verdict == "FAIL"
