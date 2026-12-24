"""Phase 15 tests: Opt-in Strict Mock Mode replay expansion (state, SSE, dialogs).

Covers RPL-08, RPL-09, RPL-10, RPL-11, and locked decisions D-01..D-17:
- Default-off backwards compatibility on ReplaySession and replay_cli
- Earliest per-origin Web Storage snapshot seeding (real storage_probes schema)
- Non-polluting window.name marker guard and JS/prototype escaping (T-15-01)
- Unredacted cookie normalization and per-cookie skip warnings
- Strict transaction_sequence SSE partitioning, CRLF-safe framing (T-15-02),
  precedence over saved resource bodies, and post-fulfill consumption tracking
- (type, message) FIFO dialog replay, unresolved/unexpected handling, and
  closed-dialog exception resilience (T-15-04)
- Honesty matrix for UnsupportedReplayFeature across all v1/v2 streams
- Real-Chromium offline integration tests proving tcp_connections == 0 (T-15-07)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import socket
import threading
from typing import Any, Dict, List, Optional
from unittest.mock import patch

import pytest

from replay.errors import ReplayFatal, ReplayWarning, UnsupportedReplayFeature
from replay.loader import RecordingLoader
from replay.matcher import RequestMatcher
from replay.network import NetworkInterceptor
from replay.pages import PageManager
from replay.session import ReplayResult, ReplaySession
from replay.state import (
    DialogReplayer,
    build_storage_init_script,
    normalize_cookie_for_playwright,
    partition_sse_events,
    select_earliest_storage_snapshots,
    synthesize_sse_body,
)
import replay_cli


# ---------------------------------------------------------------------------
# Shared fixture helpers
# ---------------------------------------------------------------------------

def _write_capture(
    base_dir: Path,
    *,
    session: Optional[Dict[str, Any]] = None,
    txns: Optional[List[dict]] = None,
    navs: Optional[List[dict]] = None,
    resources: Optional[Dict[str, bytes]] = None,
    extra_jsonl: Optional[Dict[str, str]] = None,
) -> Path:
    cap = base_dir / "capture"
    cap.mkdir(parents=True, exist_ok=True)
    session_data = (
        dict(session)
        if session is not None
        else {"session_id": "phase15-test", "browser": "Chromium", "schema_version": 3}
    )
    (cap / "session.json").write_text(json.dumps(session_data), encoding="utf-8")

    for rel, content in (resources or {}).items():
        full = cap / rel
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(content)

    manifest_lines = [json.dumps(t) for t in (txns or [])]
    (cap / "manifest.jsonl").write_text(
        ("\n".join(manifest_lines) + "\n") if manifest_lines else "",
        encoding="utf-8",
    )

    nav_lines = [json.dumps(n) for n in (navs or [])]
    (cap / "navigation.jsonl").write_text(
        ("\n".join(nav_lines) + "\n") if nav_lines else "",
        encoding="utf-8",
    )

    for filename in ("interaction.jsonl", "dom.jsonl"):
        (cap / filename).write_text("", encoding="utf-8")

    for filename, content in (extra_jsonl or {}).items():
        (cap / filename).write_text(content, encoding="utf-8")

    return cap


def _jsonl(rows: List[dict]) -> str:
    return "".join(json.dumps(row) + "\n" for row in rows)


def _html_txn(
    seq: int,
    url: str,
    body: bytes,
    *,
    rel_path: Optional[str] = None,
    page_id: str = "page-001",
    status: int = 200,
    content_type: str = "text/html; charset=utf-8",
    response_headers: Optional[Dict[str, str]] = None,
) -> tuple[dict, dict[str, bytes]]:
    rel = rel_path or f"resources/{seq:06d}.html"
    sha = hashlib.sha256(body).hexdigest()
    headers = (
        dict(response_headers)
        if response_headers is not None
        else {"content-type": content_type}
    )
    txn = {
        "id": f"tx-{seq:06d}",
        "sequence": seq,
        "url": url,
        "method": "GET",
        "request_headers": {},
        "request_time": "2026-01-01T00:00:00",
        "resource_type": "document",
        "page_id": page_id,
        "frame_id": "frame-1",
        "frame_url": url,
        "post_data": None,
        "post_data_file": None,
        "post_data_sha256": None,
        "request_cookies": [],
        "initiator": None,
        "response_time": "2026-01-01T00:00:01",
        "status": status,
        "status_text": "OK",
        "response_headers": headers,
        "content_type": content_type,
        "resource": {
            "file_path": rel,
            "sha256": sha,
            "size": len(body),
            "content_type": content_type,
        },
        "error": None,
        "correlation_state": "CDP_CORRELATED",
    }
    return txn, {rel: body}


def _nav(url: str, *, page_id: str = "page-001", seq: int = 1) -> dict:
    return {
        "sequence": seq,
        "page_id": page_id,
        "from_url": "about:blank",
        "to_url": url,
        "timestamp": "2026-01-01T00:00:00",
    }


def _load_and_finalize(session: ReplaySession) -> ReplayResult:
    session._load_recording()
    session._finalize_expansion_honesty()
    return ReplayResult(
        capture_dir=session.capture_dir,
        fatal_mismatches=list(session._fatal_mismatches),
        warnings=list(session._warnings),
        fulfilled_count=session.interceptor.fulfilled_count if session.interceptor else 0,
        aborted_count=session.interceptor.aborted_count if session.interceptor else 0,
        pending_transactions=session.matcher.all_pending(),
        strict=session.strict,
        unsupported_features=list(session._unsupported_features),
        truncated_files=list(session.loader.truncated_files),
    )


class _FakeRoute:
    def __init__(self, *, fail_fulfill: bool = False) -> None:
        self.fulfilled: Optional[dict] = None
        self.aborted: Optional[str] = None
        self.fail_fulfill = fail_fulfill

    def fulfill(self, **kwargs) -> None:
        if self.fail_fulfill:
            raise RuntimeError("fulfill boom")
        self.fulfilled = kwargs

    def abort(self, reason: str = "failed") -> None:
        self.aborted = reason


class _FakeDialog:
    def __init__(
        self,
        dtype: str,
        message: str,
        *,
        fail_accept: bool = False,
        fail_dismiss: bool = False,
    ) -> None:
        self.type = dtype
        self.message = message
        self.accepted = False
        self.prompt_text: Optional[str] = None
        self.dismissed = False
        self._fail_accept = fail_accept
        self._fail_dismiss = fail_dismiss

    def accept(self, prompt_text: Optional[str] = None) -> None:
        if self._fail_accept:
            raise RuntimeError("Target closed on accept")
        self.accepted = True
        self.prompt_text = prompt_text

    def dismiss(self) -> None:
        if self._fail_dismiss:
            raise RuntimeError("Target closed on dismiss")
        self.dismissed = True


# ---------------------------------------------------------------------------
# Unit tests: D-01 defaults and CLI forwarding
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_replay_session_and_cli_default_off_and_flag_forwarding(tmp_path: Path) -> None:
    cap = _write_capture(tmp_path)

    default_session = ReplaySession(str(cap))
    assert default_session.seed_storage is False
    assert default_session.replay_sse is False
    assert default_session.replay_dialogs is False

    recorded_kwargs: List[dict] = []

    class _StubResult:
        verdict = "PASS"

        def __str__(self) -> str:
            return "ReplayResult: PASS"

    class _StubSession:
        def __init__(self, **kwargs) -> None:
            recorded_kwargs.append(kwargs)

        def run(self) -> _StubResult:
            return _StubResult()

    with patch.object(replay_cli, "ReplaySession", _StubSession):
        assert replay_cli.main([str(cap)]) == 0
        assert (
            replay_cli.main(
                [str(cap), "--seed-storage", "--replay-sse", "--replay-dialogs"]
            )
            == 0
        )

    assert recorded_kwargs[0]["seed_storage"] is False
    assert recorded_kwargs[0]["replay_sse"] is False
    assert recorded_kwargs[0]["replay_dialogs"] is False
    assert recorded_kwargs[1]["seed_storage"] is True
    assert recorded_kwargs[1]["replay_sse"] is True
    assert recorded_kwargs[1]["replay_dialogs"] is True


# ---------------------------------------------------------------------------
# Unit tests: D-02, D-05, D-14 Web Storage snapshot selection
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_select_earliest_storage_snapshots_schema_and_edge_cases() -> None:
    records = [
        # Earlier mutation must be ignored in favor of the first snapshot
        {
            "kind": "mutation",
            "origin": "https://app.test",
            "storage": "localStorage",
            "key": "k",
            "value": "mut-before",
        },
        # Mismatched keys (e.g. {"local": ...}) must NOT be treated as seedable
        {
            "kind": "snapshot",
            "origin": "https://mismatch.test",
            "storages": {"local": {"a": "1"}},
            "truncated": False,
        },
        # Snapshot with only None values is effectively empty -> not seedable
        {
            "kind": "snapshot",
            "origin": "https://only-none.test",
            "storages": {"localStorage": {"gone": None}},
        },
        # Earliest valid snapshot for https://app.test (localStorage only, truncated)
        {
            "kind": "snapshot",
            "origin": "https://app.test",
            "storages": {
                "localStorage": {
                    "token": "Bearer secret-unredacted-jwt",
                    "deleted": None,
                },
            },
            "truncated": True,
        },
        # Later snapshot for same origin must be ignored
        {
            "kind": "snapshot",
            "origin": "https://app.test",
            "storages": {
                "localStorage": {"token": "later-overwrite"},
                "sessionStorage": {"tab": "late"},
            },
            "truncated": False,
        },
        # Valid sessionStorage-only snapshot for second origin
        {
            "kind": "snapshot",
            "origin": "https://other.test",
            "storages": {"sessionStorage": {"sid": "raw-sid-42"}},
            "truncated": False,
        },
        # Non-dict / missing origin ignored safely
        "bad-row",
        {"kind": "snapshot", "origin": "", "storages": {"localStorage": {"a": "1"}}},
    ]

    snapshots, truncated, total_rows = select_earliest_storage_snapshots(records)
    assert total_rows == len(records)
    assert snapshots == {
        "https://app.test": {
            "localStorage": {"token": "Bearer secret-unredacted-jwt"},
            "sessionStorage": {},
        },
        "https://other.test": {
            "localStorage": {},
            "sessionStorage": {"sid": "raw-sid-42"},
        },
    }
    assert "None" not in json.dumps(snapshots)
    assert truncated == ["https://app.test"]


@pytest.mark.unit
def test_storage_mutations_only_or_mismatched_keys_stay_unsupported(tmp_path: Path) -> None:
    cap_mut = _write_capture(
        tmp_path / "mut_only",
        extra_jsonl={
            "web_storage.jsonl": _jsonl(
                [
                    {
                        "kind": "mutation",
                        "origin": "http://127.0.0.1:8000",
                        "storage": "localStorage",
                        "key": "k",
                        "value": "v",
                    }
                ]
            )
        },
    )
    sess_mut = ReplaySession(str(cap_mut), seed_storage=True, strict=True)
    res_mut = _load_and_finalize(sess_mut)
    assert res_mut.verdict == "FAIL"
    assert any(
        f.ctx.get("feature") == "web storage"
        for f in res_mut.unsupported_features
    )

    cap_bad = _write_capture(
        tmp_path / "bad_schema",
        extra_jsonl={
            "web_storage.jsonl": _jsonl(
                [
                    {
                        "kind": "snapshot",
                        "origin": "http://127.0.0.1:8000",
                        "storages": {"local": {"k": "v"}},
                    }
                ]
            )
        },
    )
    sess_bad = ReplaySession(str(cap_bad), seed_storage=True, strict=True)
    res_bad = _load_and_finalize(sess_bad)
    assert res_bad.verdict == "FAIL"
    assert any(
        f.ctx.get("feature") == "web storage"
        for f in res_bad.unsupported_features
    )


# ---------------------------------------------------------------------------
# Unit tests: T-15-01 init script escaping & non-polluting marker
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_build_storage_init_script_escaping_and_proto_safety() -> None:
    snapshots = {
        "https://app.test": {
            "localStorage": {"xss": "</script><img src=x>&boom"},
            "sessionStorage": {"s": "a&b"},
        },
        "__proto__": {"localStorage": {"p": "1"}, "sessionStorage": {}},
        "toString": {"localStorage": {"t": "2"}, "sessionStorage": {}},
    }
    script = build_storage_init_script(snapshots)
    assert "</script>" not in script
    assert "\\u003c/script\\u003e" in script
    assert "\\u003cimg src=x\\u003e\\u0026boom" in script
    assert "Object.prototype.hasOwnProperty.call(SNAPSHOTS, origin)" in script
    assert "__BR_SEEDED_ORIGINS__:" in script
    assert "window.name" in script
    assert "localStorage.setItem('__BR" not in script
    assert 'localStorage.setItem("__BR' not in script


# ---------------------------------------------------------------------------
# Unit tests: D-04, D-05, D-14 cookie normalization
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_normalize_cookie_for_playwright_rules() -> None:
    raw = {
        "name": "session_token",
        "value": "raw-unredacted-value=abc/123",
        "domain": "127.0.0.1",
        "url": "http://127.0.0.1:8080/ignored",
        "path": "/app",
        "httpOnly": True,
        "secure": False,
        "expires": 1999999999.5,
        "sameSite": "no_restriction",
        "partitionKey": {"topLevelSite": "https://example.com"},
        "sourceScheme": "Secure",
        "sourcePort": 443,
        "priority": "High",
        "sameParty": True,
    }
    norm = normalize_cookie_for_playwright(raw)
    assert norm == {
        "name": "session_token",
        "value": "raw-unredacted-value=abc/123",
        "domain": "127.0.0.1",
        "path": "/app",
        "httpOnly": True,
        "secure": False,
        "expires": 1999999999.5,
        "sameSite": "None",
    }
    assert "url" not in norm
    assert "partitionKey" not in norm
    assert "sourceScheme" not in norm

    assert normalize_cookie_for_playwright(
        {"name": "c", "value": "v", "url": "http://127.0.0.1/", "sameSite": "lax"}
    )["sameSite"] == "Lax"
    assert normalize_cookie_for_playwright(
        {"name": "c", "value": "v", "url": "http://127.0.0.1/", "sameSite": "strict"}
    )["sameSite"] == "Strict"
    unknown_ss = normalize_cookie_for_playwright(
        {"name": "c", "value": "v", "url": "http://127.0.0.1/", "sameSite": "weird"}
    )
    assert unknown_ss is not None and "sameSite" not in unknown_ss

    assert normalize_cookie_for_playwright("not-a-dict") is None
    assert normalize_cookie_for_playwright({"name": "", "value": "v", "url": "http://x"}) is None
    assert normalize_cookie_for_playwright({"name": "a", "value": None, "url": "http://x"}) is None
    assert normalize_cookie_for_playwright({"name": "a", "value": "v"}) is None
    # Non-finite expires dropped cleanly
    nan_exp = normalize_cookie_for_playwright(
        {"name": "a", "value": "v", "domain": "x.test", "expires": float("inf")}
    )
    assert nan_exp is not None and "expires" not in nan_exp


@pytest.mark.unit
def test_cookies_jsonl_remains_unsupported_even_with_seed_storage(tmp_path: Path) -> None:
    cap = _write_capture(
        tmp_path,
        session={
            "session_id": "s",
            "browser": "Chromium",
            "schema_version": 3,
            "context_cookies": [
                {"name": "sid", "value": "secret-val", "domain": "127.0.0.1", "path": "/"}
            ],
        },
        extra_jsonl={
            "cookies.jsonl": _jsonl([{"name": "sid", "value": "changed", "action": "set"}]),
            "web_storage.jsonl": _jsonl(
                [
                    {
                        "kind": "snapshot",
                        "origin": "http://127.0.0.1",
                        "storages": {"localStorage": {"k": "v"}},
                    }
                ]
            ),
        },
    )
    sess = ReplaySession(str(cap), seed_storage=True, strict=True)
    res = _load_and_finalize(sess)
    features = [f.ctx.get("feature") for f in res.unsupported_features]
    assert "web storage" not in features
    assert "live cookie changes" in features
    assert res.verdict == "FAIL"


# ---------------------------------------------------------------------------
# Unit tests: D-06..D-09, D-15, T-15-02 SSE partitioning & synthesis
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_partition_sse_events_strict_integer_sequence() -> None:
    rows = [
        {"transaction_sequence": 3, "data": "ok-1"},
        {"transaction_sequence": 3, "data": "ok-2"},
        {"transaction_sequence": None, "data": "uncorr-none"},
        {"transaction_sequence": True, "data": "uncorr-bool"},
        {"transaction_sequence": "3", "data": "uncorr-str"},
        {"data": "uncorr-missing"},
        "bad-row",
    ]
    by_seq, uncorr = partition_sse_events(rows)
    assert list(by_seq.keys()) == [3]
    assert len(by_seq[3]) == 2
    assert uncorr == 5


@pytest.mark.unit
def test_synthesize_sse_body_framing_and_crlf_stripping() -> None:
    payload, truncated = synthesize_sse_body(
        [
            {"event_name": "message", "sse_event_id": None, "data": "default-msg"},
            {"event_name": "", "sse_event_id": "id\r\ninjected: 1", "data": "line1\r\nline2\rline3\nline4"},
            {
                "event_name": "custom\r\nevent",
                "sse_event_id": "9",
                "data": "secret-token-data",
                "truncated": True,
            },
        ]
    )
    text = payload.decode("utf-8")
    assert truncated is True
    assert text == (
        "data: default-msg\n\n"
        "id: idinjected: 1\n"
        "data: line1\n"
        "data: line2\n"
        "data: line3\n"
        "data: line4\n\n"
        "id: 9\n"
        "event: customevent\n"
        "data: secret-token-data\n\n"
    )
    assert "\r" not in text
    assert synthesize_sse_body([]) == (b"", False)


@pytest.mark.unit
def test_network_interceptor_sse_synthesis_precedence_and_post_fulfill(tmp_path: Path) -> None:
    url = "http://127.0.0.1:9999/events"
    txn, resources = _html_txn(
        7,
        url,
        b"WRONG_SAVED_BODY",
        rel_path="resources/000007.txt",
        status=None,  # type: ignore[arg-type]
        content_type="text/plain",
        response_headers={
            "content-type": "text/plain",
            "Content-Type": "application/json",
            "cache-control": "max-age=3600",
            "content-length": "16",
            "content-encoding": "gzip",
            "x-custom": "keep",
        },
    )
    cap = _write_capture(tmp_path, txns=[txn], resources=resources)
    loader = RecordingLoader(str(cap))
    matcher = RequestMatcher(loader=loader)
    matcher.load_transactions(loader.iter_transactions())
    pm = PageManager()
    fatals: List[ReplayFatal] = []
    warnings: List[ReplayWarning] = []

    sse_rows = {
        7: [
            {"event_name": "tick", "sse_event_id": "1", "data": "hello", "truncated": True}
        ]
    }
    interceptor = NetworkInterceptor(
        loader=loader,
        matcher=matcher,
        page_manager=pm,
        on_mismatch=fatals.append,
        strict=True,
        sse_events=sse_rows,
        on_warning=warnings.append,
    )

    peeked = matcher.peek(url, "GET", page_id="page-001")

    # First verify failed fulfill does NOT mark SSE sequence consumed
    failing_route = _FakeRoute(fail_fulfill=True)
    interceptor._fulfill_route(failing_route, peeked, url, "GET", page_id="page-001")
    assert 7 not in interceptor.consumed_sse_sequences
    assert len(fatals) == 1

    # Now verify successful fulfill overrides saved resource body & invalid status -> 200
    ok_route = _FakeRoute()
    interceptor._fulfill_route(ok_route, peeked, url, "GET", page_id="page-001")
    assert ok_route.fulfilled is not None
    assert ok_route.fulfilled["status"] == 200
    assert ok_route.fulfilled["body"] == b"event: tick\nid: 1\ndata: hello\n\n".replace(
        b"event: tick\nid: 1", b"id: 1\nevent: tick"
    )
    assert b"WRONG_SAVED_BODY" not in ok_route.fulfilled["body"]
    hdrs = ok_route.fulfilled["headers"]
    assert hdrs["Content-Type"] == "text/event-stream; charset=utf-8"
    assert hdrs["Cache-Control"] == "no-cache"
    assert "content-type" not in hdrs
    assert "cache-control" not in hdrs
    assert "content-length" not in hdrs
    assert "content-encoding" not in hdrs
    assert hdrs["x-custom"] == "keep"
    assert 7 in interceptor.consumed_sse_sequences
    assert any("truncated" in w.message.lower() for w in warnings)


@pytest.mark.unit
@pytest.mark.parametrize("recorded_status,expected_status", [(200, 200), (201, 201), (204, 200), (500, 200)])
def test_network_interceptor_sse_status_fallback(
    tmp_path: Path, recorded_status: int, expected_status: int
) -> None:
    url = "http://127.0.0.1:9999/s"
    txn, resources = _html_txn(1, url, b"", status=recorded_status, content_type="text/event-stream")
    cap = _write_capture(tmp_path, txns=[txn], resources=resources)
    loader = RecordingLoader(str(cap))
    matcher = RequestMatcher(loader=loader)
    matcher.load_transactions(loader.iter_transactions())
    interceptor = NetworkInterceptor(
        loader=loader,
        matcher=matcher,
        page_manager=PageManager(),
        on_mismatch=lambda e: (_ for _ in ()).throw(e),
        strict=True,
        sse_events={1: [{"data": "x"}]},
    )
    peeked = matcher.peek(url, "GET", page_id="page-001")
    route = _FakeRoute()
    interceptor._fulfill_route(route, peeked, url, "GET", page_id="page-001")
    assert route.fulfilled is not None
    assert route.fulfilled["status"] == expected_status


# ---------------------------------------------------------------------------
# Unit tests: D-10..D-13, D-16, T-15-04 DialogReplayer
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_dialog_replayer_fifo_unredacted_errors_unexpected_and_closed() -> None:
    warnings: List[ReplayWarning] = []
    fatals: List[ReplayFatal] = []
    replayer = DialogReplayer(strict=True, on_warning=warnings.append, on_fatal=fatals.append)
    loaded = replayer.load(
        [
            {"type": "prompt", "message": "Token?", "action": "accepted", "user_input": "secret-tok-1"},
            {"type": "prompt", "message": "Token?", "action": "accepted", "user_input": ""},
            {"type": "confirm", "message": "Delete?", "action": "dismissed"},
            {"type": "beforeunload", "message": "Leave?", "action": "accepted"},
            {"type": "alert", "message": "Err", "action": "error"},
            {"type": "alert", "message": "Open", "action": "unknown_open_at_close"},
            {"type": "alert", "message": "Leftover", "action": "accepted"},
        ]
    )
    assert loaded == 7
    assert replayer.unconsumed_count == 7

    d1 = _FakeDialog("prompt", "Token?")
    replayer.handle_dialog(d1)
    assert d1.accepted is True and d1.prompt_text == "secret-tok-1"

    d2 = _FakeDialog("prompt", "Token?")
    replayer.handle_dialog(d2)
    assert d2.accepted is True and d2.prompt_text == ""

    d3 = _FakeDialog("confirm", "Delete?")
    replayer.handle_dialog(d3)
    assert d3.dismissed is True

    d4 = _FakeDialog("beforeunload", "Leave?")
    replayer.handle_dialog(d4)
    assert d4.accepted is True

    d5 = _FakeDialog("alert", "Err")
    replayer.handle_dialog(d5)
    assert d5.dismissed is True

    d6 = _FakeDialog("alert", "Open")
    replayer.handle_dialog(d6)
    assert d6.dismissed is True

    # Unexpected extra live dialog dismissed with fatal in strict mode
    d_extra = _FakeDialog("alert", "Surprise!")
    replayer.handle_dialog(d_extra)
    assert d_extra.dismissed is True

    assert replayer.unresolved_count == 2
    assert replayer.unconsumed_count == 1
    assert len(warnings) == 2
    assert all("unresolved" in w.message for w in warnings)
    assert len(fatals) == 3
    assert all("Failed to handle live dialog" not in f.message for f in fatals)
    assert any("Unexpected live alert dialog" in f.message for f in fatals)
    assert sum("unresolved" in f.message for f in fatals) == 2
    assert warnings[0].ctx["dialog_message"] == "Err"
    assert warnings[1].ctx["dialog_message"] == "Open"

    # Non-strict mode: unexpected extra dialog emits warning only, and closed dialog never raises
    ns_warnings: List[ReplayWarning] = []
    ns_fatals: List[ReplayFatal] = []
    ns_replayer = DialogReplayer(
        strict=False, on_warning=ns_warnings.append, on_fatal=ns_fatals.append
    )
    ns_replayer.load([{"type": "alert", "message": "Boom", "action": "accepted"}])
    ns_replayer.handle_dialog(_FakeDialog("alert", "Unexpected"))
    ns_replayer.handle_dialog(_FakeDialog("alert", "Boom", fail_accept=True))
    assert ns_fatals == []
    assert len(ns_warnings) == 2
    assert "Unexpected live alert dialog" in ns_warnings[0].message
    assert "Failed to handle live dialog" in ns_warnings[1].message


# ---------------------------------------------------------------------------
# Unit tests: D-14..D-17, RPL-11 honesty matrix
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_honesty_matrix_all_unreplayed_streams_stay_unsupported(tmp_path: Path) -> None:
    extra = {
        "websocket.jsonl": _jsonl([{"sequence": 1, "event": "open"}]),
        "interaction.jsonl": _jsonl([{"sequence": 1, "type": "click"}]),
        "mutations.jsonl": _jsonl([{"sequence": 1, "type": "childList"}]),
        "downloads.jsonl": _jsonl([{"sequence": 1, "url": "http://x/f"}]),
        "webrtc.jsonl": _jsonl([{"event": "ice"}]),
        "indexeddb.jsonl": _jsonl([{"db": "d"}]),
        "cache_storage.jsonl": _jsonl([{"cache": "c"}]),
        "workers.jsonl": _jsonl([{"url": "w.js"}]),
        "messaging.jsonl": _jsonl([{"kind": "postMessage"}]),
        "cookies.jsonl": _jsonl([{"name": "c", "value": "v"}]),
        "web_storage.jsonl": _jsonl(
            [
                {
                    "kind": "snapshot",
                    "origin": "http://127.0.0.1",
                    "storages": {"localStorage": {"k": "v"}},
                }
            ]
        ),
        "sse.jsonl": _jsonl([{"transaction_sequence": 1, "data": "d"}]),
        "dialogs.jsonl": _jsonl([{"type": "alert", "message": "m", "action": "accepted"}]),
    }
    cap = _write_capture(tmp_path, extra_jsonl=extra)

    # All three flags enabled: only web storage clears immediately; SSE/dialogs
    # report unconsumed counts honestly; every other stream stays unsupported.
    sess = ReplaySession(
        str(cap),
        seed_storage=True,
        replay_sse=True,
        replay_dialogs=True,
        strict=True,
    )
    res = _load_and_finalize(sess)
    assert res.verdict == "FAIL"
    feats = {f.ctx.get("feature"): f.ctx.get("count") for f in res.unsupported_features}
    assert "web storage" not in feats
    for expected_feat in (
        "websocket events",
        "interactions",
        "mutations",
        "downloads",
        "WebRTC events",
        "IndexedDB snapshots",
        "Cache Storage snapshots",
        "worker events",
        "cross-context messaging",
        "live cookie changes",
        "SSE events",
        "dialogs",
    ):
        assert expected_feat in feats, f"Missing unsupported feature: {expected_feat}"
    assert feats["SSE events"] == 1
    assert feats["dialogs"] == 1

    # Partial SSE (uncorrelated + unconsumed) and unresolved dialog counts
    cap_partial = _write_capture(
        tmp_path / "partial",
        extra_jsonl={
            "sse.jsonl": _jsonl(
                [
                    {"transaction_sequence": None, "data": "u1"},
                    {"transaction_sequence": None, "data": "u2"},
                    {"transaction_sequence": 99, "data": "c1"},
                ]
            ),
            "dialogs.jsonl": _jsonl(
                [
                    {"type": "alert", "message": "a", "action": "error"},
                    {"type": "alert", "message": "b", "action": "accepted"},
                ]
            ),
        },
    )
    sess_p = ReplaySession(
        str(cap_partial), replay_sse=True, replay_dialogs=True, strict=False
    )
    sess_p._load_recording()
    sess_p._dialog_replayer.handle_dialog(_FakeDialog("alert", "a"))
    sess_p._finalize_expansion_honesty()
    res_p = ReplayResult(
        capture_dir=str(cap_partial),
        fatal_mismatches=list(sess_p._fatal_mismatches),
        warnings=list(sess_p._warnings),
        fulfilled_count=0,
        aborted_count=0,
        pending_transactions=[],
        strict=False,
        unsupported_features=list(sess_p._unsupported_features),
        truncated_files=list(sess_p.loader.truncated_files),
    )
    assert res_p.verdict == "PARTIAL"
    sse_msgs = [
        f.message for f in res_p.unsupported_features if f.ctx.get("feature") == "SSE events"
    ]
    assert any("(2)" in m and "without transaction_sequence" in m for m in sse_msgs)
    assert any("(1)" in m and "not consumed" in m for m in sse_msgs)
    dlg_msgs = [
        f.message for f in res_p.unsupported_features if f.ctx.get("feature") == "dialogs"
    ]
    assert any("(1)" in m and "not consumed" in m for m in dlg_msgs)
    assert any("(1)" in m and "unresolved" in m for m in dlg_msgs)
