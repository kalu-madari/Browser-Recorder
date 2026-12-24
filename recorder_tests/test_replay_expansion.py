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


# ---------------------------------------------------------------------------
# Integration helpers: ephemeral 127.0.0.1:0 listener + waiting sessions
# ---------------------------------------------------------------------------

class _RawTcpListener:
    """Ephemeral 127.0.0.1:0 TCP listener proving zero live network traffic."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(16)
        self._sock.settimeout(0.1)
        self._stop = threading.Event()
        self.connections: List[tuple[tuple[str, int], bytes]] = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            data = b""
            try:
                conn.settimeout(0.2)
                data = conn.recv(4096)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass
            with self._lock:
                self.connections.append((addr, data))

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)

    def count(self) -> int:
        with self._lock:
            return len(self.connections)


class _WaitingReplaySession(ReplaySession):
    """ReplaySession subclass that waits for an async JS sentinel before shutdown."""

    def __init__(
        self,
        *args,
        wait_js: str = "() => true",
        result_js: str = "() => window.__RESULT ?? null",
        reload_after_nav: bool = False,
        timeout_ms: int = 5000,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._wait_js = wait_js
        self._result_js = result_js
        self._reload_after_nav = reload_after_nav
        self._timeout_ms = timeout_ms
        self.observed: Any = None
        self.reloaded_observed: Any = None
        self.console_messages: List[str] = []
        self.page_errors: List[str] = []

    def _launch_browser(self) -> None:
        super()._launch_browser()
        self._context.on(
            "console",
            lambda msg: self.console_messages.append(msg.text),
        )

    def _replay_navigations(self) -> None:
        super()._replay_navigations()
        page = self._initial_page
        if page is None:
            return
        try:
            page.wait_for_function(self._wait_js, timeout=self._timeout_ms)
        except Exception as exc:
            self.page_errors.append(f"wait_for_function: {exc}")
        try:
            self.observed = page.evaluate(self._result_js)
        except Exception as exc:
            self.page_errors.append(f"evaluate: {exc}")
        if self._reload_after_nav:
            try:
                page.reload(wait_until="domcontentloaded", timeout=self._timeout_ms)
                self.reloaded_observed = page.evaluate(self._result_js)
            except Exception as exc:
                self.page_errors.append(f"reload: {exc}")


def _extract_console_json(messages: List[str], prefix: str) -> Optional[dict]:
    for msg in messages:
        if msg.startswith(prefix):
            return json.loads(msg[len(prefix) :])
    return None


# ---------------------------------------------------------------------------
# Integration tests (real Chromium, offline, tcp_connections == 0)
# ---------------------------------------------------------------------------

@pytest.mark.integration
def test_seed_storage_and_cookies_once_per_origin_offline(tmp_path: Path) -> None:
    listener = _RawTcpListener()
    listener.start()
    try:
        origin = f"http://127.0.0.1:{listener.port}"
        url_a = f"{origin}/a"
        url_b = f"{origin}/b"

        html_a = (
            "<!doctype html><html><body><script>"
            "const state = {"
            "  cookie: document.cookie,"
            "  lsLen: localStorage.length,"
            "  lsKeys: Object.keys(localStorage).sort(),"
            "  k: localStorage.getItem('k'),"
            "  tok: localStorage.getItem('tok'),"
            "  gone: localStorage.getItem('gone'),"
            "  ssLen: sessionStorage.length,"
            "  ssKeys: Object.keys(sessionStorage).sort(),"
            "  tab: sessionStorage.getItem('tab'),"
            "};"
            "console.log('PAGE_A:' + JSON.stringify(state));"
            "localStorage.setItem('k', 'mutated');"
            "</script></body></html>"
        ).encode("utf-8")
        html_b = (
            "<!doctype html><html><body><script>"
            "window.__RESULT = {"
            "  k: localStorage.getItem('k'),"
            "  tok: localStorage.getItem('tok'),"
            "  lsLen: localStorage.length,"
            "  lsKeys: Object.keys(localStorage).sort(),"
            "  tab: sessionStorage.getItem('tab'),"
            "  cookie: document.cookie,"
            "};"
            "</script></body></html>"
        ).encode("utf-8")

        t1, r1 = _html_txn(1, url_a, html_a)
        t2, r2 = _html_txn(2, url_b, html_b)
        t3, r3 = _html_txn(3, url_b, html_b, rel_path="resources/000003.html")

        session_meta = {
            "session_id": "seed-int",
            "browser": "Chromium",
            "schema_version": 3,
            "context_cookies": [
                {
                    "name": "auth_tok",
                    "value": "raw-unredacted-secret=123",
                    "domain": "127.0.0.1",
                    "path": "/",
                },
                {
                    # Malformed: missing domain and url -> skipped with ReplayWarning
                    "name": "broken_cookie",
                    "value": "should-skip",
                },
            ],
        }
        web_storage_rows = [
            {
                "kind": "mutation",
                "origin": origin,
                "storage": "localStorage",
                "key": "k",
                "value": "pre-snapshot-mutation",
            },
            {
                "kind": "snapshot",
                "origin": origin,
                "storages": {
                    "localStorage": {
                        "k": "initial",
                        "tok": "raw-ls-secret",
                        "gone": None,
                    },
                    "sessionStorage": {"tab": "s-init"},
                },
                "truncated": True,
            },
            {
                "kind": "snapshot",
                "origin": origin,
                "storages": {
                    "localStorage": {"k": "later-overwrite"},
                    "sessionStorage": {"tab": "s-later"},
                },
                "truncated": False,
            },
        ]

        cap = _write_capture(
            tmp_path / "clean",
            session=session_meta,
            txns=[t1, t2, t3],
            navs=[_nav(url_a, seq=1), _nav(url_b, seq=2)],
            resources={**r1, **r2, **r3},
            extra_jsonl={"web_storage.jsonl": _jsonl(web_storage_rows)},
        )

        sess = _WaitingReplaySession(
            str(cap),
            seed_storage=True,
            strict=True,
            reload_after_nav=True,
        )
        res = sess.run()
        assert sess.page_errors == []
        assert listener.count() == 0
        assert res.verdict == "PASS"
        assert not any(
            f.ctx.get("feature") == "web storage" for f in res.unsupported_features
        )
        assert any("broken_cookie" in w.message for w in res.warnings)
        assert any("truncated" in w.message.lower() for w in res.warnings)

        page_a = _extract_console_json(sess.console_messages, "PAGE_A:")
        assert page_a is not None
        assert "auth_tok=raw-unredacted-secret=123" in page_a["cookie"]
        assert page_a["lsLen"] == 2
        assert page_a["lsKeys"] == ["k", "tok"]
        assert page_a["k"] == "initial"
        assert page_a["tok"] == "raw-ls-secret"
        assert page_a["gone"] is None
        assert page_a["ssLen"] == 1
        assert page_a["ssKeys"] == ["tab"]
        assert page_a["tab"] == "s-init"

        # Same-origin navigation and reload must NOT overwrite the runtime mutation
        assert sess.observed["k"] == "mutated"
        assert sess.observed["lsKeys"] == ["k", "tok"]
        assert sess.observed["tab"] == "s-init"
        assert sess.reloaded_observed["k"] == "mutated"
        assert sess.reloaded_observed["lsKeys"] == ["k", "tok"]

        # Companion check: presence of cookies.jsonl keeps replay honest
        cap_with_cookies = _write_capture(
            tmp_path / "with_cookies",
            session=session_meta,
            txns=[t1, t2, t3],
            navs=[_nav(url_a, seq=1), _nav(url_b, seq=2)],
            resources={**r1, **r2, **r3},
            extra_jsonl={
                "web_storage.jsonl": _jsonl(web_storage_rows),
                "cookies.jsonl": _jsonl([{"name": "auth_tok", "value": "diff", "action": "set"}]),
            },
        )
        strict_res = ReplaySession(str(cap_with_cookies), seed_storage=True, strict=True).run()
        assert strict_res.verdict == "FAIL"
        assert any(
            f.ctx.get("feature") == "live cookie changes"
            for f in strict_res.unsupported_features
        )
        non_strict_res = ReplaySession(
            str(cap_with_cookies), seed_storage=True, strict=False
        ).run()
        assert non_strict_res.verdict == "PARTIAL"
        assert listener.count() == 0
    finally:
        listener.stop()


@pytest.mark.integration
def test_replay_sse_live_eventsource_offline_zero_tcp(tmp_path: Path) -> None:
    listener = _RawTcpListener()
    listener.start()
    try:
        origin = f"http://127.0.0.1:{listener.port}"
        page_url = f"{origin}/sse"
        stream_url = f"{origin}/stream"

        html = (
            "<!doctype html><html><body><pre id='out'></pre><script>"
            "window.__SSE_EVENTS = [];"
            "window.__SSE_DONE = false;"
            "const es = new EventSource('/stream');"
            "es.onmessage = (e) => {"
            "  window.__SSE_EVENTS.push({id: e.lastEventId, type: 'message', data: e.data});"
            "};"
            "es.addEventListener('update', (e) => {"
            "  window.__SSE_EVENTS.push({id: e.lastEventId, type: 'update', data: e.data});"
            "});"
            "es.addEventListener('done', (e) => {"
            "  window.__SSE_EVENTS.push({id: e.lastEventId, type: 'done', data: e.data});"
            "  es.close();"
            "  document.getElementById('out').textContent = JSON.stringify(window.__SSE_EVENTS);"
            "  window.__SSE_DONE = true;"
            "});"
            "</script></body></html>"
        ).encode("utf-8")

        t_page, r_page = _html_txn(1, page_url, html)
        t_stream, r_stream = _html_txn(
            2,
            stream_url,
            b"WRONG_BODY",
            rel_path="resources/000002.txt",
            content_type="text/plain",
        )
        sse_rows = [
            {
                "transaction_sequence": 2,
                "event_name": "message",
                "sse_event_id": None,
                "data": "first-line\nsecond-line",
                "truncated": False,
            },
            {
                "transaction_sequence": 2,
                "event_name": "update",
                "sse_event_id": "ev-2",
                "data": "secret-sse-payload",
                "truncated": True,
            },
            {
                "transaction_sequence": 2,
                "event_name": "done",
                "sse_event_id": "ev-3",
                "data": "bye",
                "truncated": False,
            },
        ]

        cap = _write_capture(
            tmp_path / "sse_ok",
            txns=[t_page, t_stream],
            navs=[_nav(page_url, seq=1)],
            resources={**r_page, **r_stream},
            extra_jsonl={"sse.jsonl": _jsonl(sse_rows)},
        )

        sess = _WaitingReplaySession(
            str(cap),
            replay_sse=True,
            strict=True,
            wait_js="() => window.__SSE_DONE === true",
            result_js="() => window.__SSE_EVENTS",
        )
        res = sess.run()
        assert sess.page_errors == []
        assert listener.count() == 0
        assert res.verdict == "PASS"
        assert not any(
            f.ctx.get("feature") == "SSE events" for f in res.unsupported_features
        )
        assert any("truncated" in w.message.lower() for w in res.warnings)
        assert sess.observed == [
            {"id": "", "type": "message", "data": "first-line\nsecond-line"},
            {"id": "ev-2", "type": "update", "data": "secret-sse-payload"},
            {"id": "ev-3", "type": "done", "data": "bye"},
        ]
        assert "WRONG_BODY" not in json.dumps(sess.observed)

        # Uncorrelated SSE row -> FAIL (strict) / PARTIAL (non-strict)
        cap_uncorr = _write_capture(
            tmp_path / "sse_uncorr",
            txns=[t_page, t_stream],
            navs=[_nav(page_url, seq=1)],
            resources={**r_page, **r_stream},
            extra_jsonl={
                "sse.jsonl": _jsonl(
                    sse_rows + [{"transaction_sequence": None, "data": "orphan"}]
                )
            },
        )
        res_uncorr_strict = _WaitingReplaySession(
            str(cap_uncorr),
            replay_sse=True,
            strict=True,
            wait_js="() => window.__SSE_DONE === true",
        ).run()
        assert res_uncorr_strict.verdict == "FAIL"
        assert any(
            f.ctx.get("feature") == "SSE events"
            and f.ctx.get("count") == 1
            for f in res_uncorr_strict.unsupported_features
        )
        res_uncorr_ns = _WaitingReplaySession(
            str(cap_uncorr),
            replay_sse=True,
            strict=False,
            wait_js="() => window.__SSE_DONE === true",
        ).run()
        assert res_uncorr_ns.verdict == "PARTIAL"

        # Default replay_sse=False leaves SSE events unsupported
        res_default = ReplaySession(str(cap), replay_sse=False, strict=True).run()
        assert res_default.verdict == "FAIL"
        assert any(
            f.ctx.get("feature") == "SSE events"
            for f in res_default.unsupported_features
        )
        assert listener.count() == 0
    finally:
        listener.stop()


@pytest.mark.integration
def test_replay_dialogs_deterministic_offline(tmp_path: Path) -> None:
    listener = _RawTcpListener()
    listener.start()
    try:
        origin = f"http://127.0.0.1:{listener.port}"
        page_url = f"{origin}/dialogs"

        html = (
            "<!doctype html><html><body><script>"
            "alert('hi');"
            "const ok = confirm('ok?');"
            "const name = prompt('name?', 'default');"
            "window.__RESULT = {ok: ok, name: name};"
            "window.__DONE = true;"
            "</script></body></html>"
        ).encode("utf-8")
        t_page, r_page = _html_txn(1, page_url, html)
        dialogs_ok = [
            {"type": "alert", "message": "hi", "action": "accepted"},
            {"type": "confirm", "message": "ok?", "action": "dismissed"},
            {
                "type": "prompt",
                "message": "name?",
                "action": "accepted",
                "user_input": "alice-secret",
            },
        ]

        cap = _write_capture(
            tmp_path / "dialogs_ok",
            txns=[t_page],
            navs=[_nav(page_url, seq=1)],
            resources=r_page,
            extra_jsonl={"dialogs.jsonl": _jsonl(dialogs_ok)},
        )
        sess = _WaitingReplaySession(
            str(cap),
            replay_dialogs=True,
            strict=True,
            wait_js="() => window.__DONE === true",
        )
        res = sess.run()
        assert sess.page_errors == []
        assert listener.count() == 0
        assert res.verdict == "PASS"
        assert sess.observed == {"ok": False, "name": "alice-secret"}

        # (a) Unexpected extra live dialog dismissed without hanging
        html_extra = (
            "<!doctype html><html><body><script>"
            "alert('hi');"
            "alert('surprise');"
            "window.__DONE = true;"
            "</script></body></html>"
        ).encode("utf-8")
        t_extra, r_extra = _html_txn(1, page_url, html_extra)
        cap_extra = _write_capture(
            tmp_path / "dialogs_extra",
            txns=[t_extra],
            navs=[_nav(page_url, seq=1)],
            resources=r_extra,
            extra_jsonl={
                "dialogs.jsonl": _jsonl(
                    [{"type": "alert", "message": "hi", "action": "accepted"}]
                )
            },
        )
        res_extra_strict = _WaitingReplaySession(
            str(cap_extra),
            replay_dialogs=True,
            strict=True,
            wait_js="() => window.__DONE === true",
        ).run()
        assert res_extra_strict.verdict == "FAIL"
        assert any("Unexpected live alert dialog" in f.message for f in res_extra_strict.fatal_mismatches)

        res_extra_ns = _WaitingReplaySession(
            str(cap_extra),
            replay_dialogs=True,
            strict=False,
            wait_js="() => window.__DONE === true",
        ).run()
        # Per D-12, unexpected extra live dialog emits ReplayWarning (not ReplayFatal or UnsupportedReplayFeature) in non-strict mode.
        assert res_extra_ns.verdict == "PASS"
        assert res_extra_ns.fatal_mismatches == []
        assert any("Unexpected live alert dialog" in w.message for w in res_extra_ns.warnings)

        # (b) Unconsumed dialogs.jsonl entry -> count == 1 unsupported
        cap_unconsumed = _write_capture(
            tmp_path / "dialogs_unconsumed",
            txns=[t_page],
            navs=[_nav(page_url, seq=1)],
            resources=r_page,
            extra_jsonl={
                "dialogs.jsonl": _jsonl(
                    dialogs_ok + [{"type": "alert", "message": "never-fired", "action": "accepted"}]
                )
            },
        )
        res_unc_strict = _WaitingReplaySession(
            str(cap_unconsumed), replay_dialogs=True, strict=True, wait_js="() => window.__DONE === true"
        ).run()
        assert res_unc_strict.verdict == "FAIL"
        assert any(
            f.ctx.get("feature") == "dialogs" and f.ctx.get("count") == 1
            for f in res_unc_strict.unsupported_features
        )
        res_unc_ns = _WaitingReplaySession(
            str(cap_unconsumed), replay_dialogs=True, strict=False, wait_js="() => window.__DONE === true"
        ).run()
        assert res_unc_ns.verdict == "PARTIAL"

        # (c) Matched error / unknown_open_at_close dismissed without hanging and fail strict replay
        html_err = (
            "<!doctype html><html><body><script>"
            "const c1 = confirm('err-dlg');"
            "const c2 = confirm('open-dlg');"
            "window.__RESULT = {c1: c1, c2: c2};"
            "window.__DONE = true;"
            "</script></body></html>"
        ).encode("utf-8")
        t_err, r_err = _html_txn(1, page_url, html_err)
        cap_err = _write_capture(
            tmp_path / "dialogs_err",
            txns=[t_err],
            navs=[_nav(page_url, seq=1)],
            resources=r_err,
            extra_jsonl={
                "dialogs.jsonl": _jsonl(
                    [
                        {"type": "confirm", "message": "err-dlg", "action": "error"},
                        {"type": "confirm", "message": "open-dlg", "action": "unknown_open_at_close"},
                    ]
                )
            },
        )
        sess_err = _WaitingReplaySession(
            str(cap_err), replay_dialogs=True, strict=True, wait_js="() => window.__DONE === true"
        )
        res_err = sess_err.run()
        assert sess_err.observed == {"c1": False, "c2": False}
        assert res_err.verdict == "FAIL"
        assert len(res_err.fatal_mismatches) == 2
        assert any(
            f.ctx.get("feature") == "dialogs" and f.ctx.get("count") == 2
            for f in res_err.unsupported_features
        )
        res_err_ns = _WaitingReplaySession(
            str(cap_err), replay_dialogs=True, strict=False, wait_js="() => window.__DONE === true"
        ).run()
        assert res_err_ns.verdict == "PARTIAL"
        assert res_err_ns.fatal_mismatches == []
        assert any(
            f.ctx.get("feature") == "dialogs" and f.ctx.get("count") == 2
            for f in res_err_ns.unsupported_features
        )
        assert listener.count() == 0
    finally:
        listener.stop()


@pytest.mark.integration
def test_replay_cli_expansion_exit_codes(tmp_path: Path) -> None:
    listener = _RawTcpListener()
    listener.start()
    try:
        origin = f"http://127.0.0.1:{listener.port}"
        page_url = f"{origin}/combined"
        stream_url = f"{origin}/events"

        # Synchronous XHR guarantees /events completes before domcontentloaded
        # so replay_cli.main() deterministically observes consumed SSE seq 2.
        html = (
            "<!doctype html><html><body><script>"
            "alert('ready');"
            "const xhr = new XMLHttpRequest();"
            "xhr.open('GET', '/events', false);"
            "xhr.send();"
            "window.__OK = localStorage.getItem('k') === 'v' && xhr.responseText.includes('data: ok');"
            "</script></body></html>"
        ).encode("utf-8")
        t1, r1 = _html_txn(1, page_url, html)
        t2, r2 = _html_txn(
            2, stream_url, b"WRONG", rel_path="resources/000002.txt", content_type="text/plain"
        )
        cap = _write_capture(
            tmp_path / "combined",
            session={
                "session_id": "cli-combined",
                "browser": "Chromium",
                "schema_version": 3,
                "context_cookies": [
                    {"name": "c", "value": "val", "domain": "127.0.0.1", "path": "/"}
                ],
            },
            txns=[t1, t2],
            navs=[_nav(page_url, seq=1)],
            resources={**r1, **r2},
            extra_jsonl={
                "web_storage.jsonl": _jsonl(
                    [
                        {
                            "kind": "snapshot",
                            "origin": origin,
                            "storages": {"localStorage": {"k": "v"}},
                        }
                    ]
                ),
                "sse.jsonl": _jsonl(
                    [{"transaction_sequence": 2, "event_name": "message", "data": "ok"}]
                ),
                "dialogs.jsonl": _jsonl(
                    [{"type": "alert", "message": "ready", "action": "accepted"}]
                ),
            },
        )

        # Default flags off -> unsupported features present -> exit 1
        assert replay_cli.main([str(cap)]) == 1
        # All three opt-in flags enabled -> PASS -> exit 0
        assert (
            replay_cli.main(
                [str(cap), "--seed-storage", "--replay-sse", "--replay-dialogs"]
            )
            == 0
        )
        assert listener.count() == 0
    finally:
        listener.stop()
