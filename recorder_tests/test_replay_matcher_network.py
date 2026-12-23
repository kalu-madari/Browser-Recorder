"""Unit tests for hardened replay/matcher.py and replay/network.py.

Covers:
    - RPL-04: Binary post_data_sha256 matching, post_data_file fallback via
      RecordingLoader, fail-closed without loader, present-vs-absent body
      rejection, AMBIGUOUS_COLLISION rejection, normalized response-header
      interchangeability, compact field stripping.
    - REC-05 / RPL-04: failure_group_id deduplication without collapsing
      distinct retries.
    - RPL-05: Two-phase peek -> dispatch -> commit, strict HTTP status
      validation (no 200 coercion), 204/304 no-body enforcement, fatal
      propagation of route.fulfill()/route.abort() exceptions.
    - RPL-02: SequenceCoordinator.notify() strictly post-dispatch and
      duplicate-sequence ReplaySequenceMismatch surfacing.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from replay.coordinator import SequenceCoordinator
from replay.errors import (
    ReplayFatal,
    ReplaySequenceMismatch,
    RequestMismatch,
    ResponseMismatch,
)
from replay.loader import RecordingLoader
from replay.matcher import (
    RequestMatcher,
    _candidates_interchangeable,
    _normalise_headers,
)
from replay.network import NetworkInterceptor
from replay.pages import PageManager


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_capture(tmp_path: Path) -> Path:
    capture = tmp_path / "capture"
    (capture / "resources").mkdir(parents=True)
    (capture / "request_bodies").mkdir(parents=True)
    (capture / "dom").mkdir(parents=True)
    (capture / "session.json").write_text(
        json.dumps({"session_id": "test-02", "browser": "Chromium", "schema_version": 2}),
        encoding="utf-8",
    )
    for name in ("manifest.jsonl", "navigation.jsonl", "interaction.jsonl", "dom.jsonl"):
        (capture / name).write_text("", encoding="utf-8")
    return capture


def _write_file(capture: Path, rel_path: str, data: bytes) -> str:
    full = capture / rel_path
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _make_txn(
    seq: int,
    *,
    url: str = "http://example.com/",
    method: str = "GET",
    page_id: str = "page-001",
    status: object = 200,
    response_headers: dict | None = None,
    resource: dict | None = None,
    error: str | None = None,
    post_data: str | None = None,
    post_data_sha256: str | None = None,
    post_data_file: str | None = None,
    corr: str = "PLAYWRIGHT_ONLY",
    failure_group_id: str | None = None,
    **extra,
) -> dict:
    txn = {
        "id": f"tx-{seq:06d}",
        "sequence": seq,
        "url": url,
        "method": method,
        "page_id": page_id,
        "status": status,
        "response_headers": (
            {"content-type": "text/plain"}
            if response_headers is None
            else response_headers
        ),
        "content_type": "text/plain",
        "resource": resource,
        "error": error,
        "post_data": post_data,
        "post_data_sha256": post_data_sha256,
        "post_data_file": post_data_file,
        "correlation_state": corr,
        "failure_group_id": failure_group_id,
    }
    txn.update(extra)
    return txn


class _FakeFrame:
    def __init__(self, page):
        self.page = page


class _FakeRequest:
    def __init__(self, url: str, method: str = "GET", body: bytes | None = None, page=None):
        self.url = url
        self.method = method
        self.post_data_buffer = body
        if page is not None:
            self.frame = _FakeFrame(page)


class _FakeRoute:
    def __init__(
        self,
        *,
        fulfill_exc: Exception | None = None,
        abort_exc: Exception | None = None,
    ):
        self.fulfill_exc = fulfill_exc
        self.abort_exc = abort_exc
        self.fulfilled_calls: list[dict] = []
        self.aborted_calls: list[str] = []
        self.continued = False

    def fulfill(self, **kwargs):
        if self.fulfill_exc is not None:
            raise self.fulfill_exc
        self.fulfilled_calls.append(kwargs)

    def abort(self, reason: str = "failed"):
        if self.abort_exc is not None:
            raise self.abort_exc
        self.aborted_calls.append(reason)

    def continue_(self):
        self.continued = True


def _build_interceptor(
    tmp_path: Path,
    txns: list[dict],
    *,
    strict: bool = True,
    with_coordinator: bool = True,
):
    capture = _make_capture(tmp_path)
    loader = RecordingLoader(str(capture))
    matcher = RequestMatcher(loader=loader)
    matcher.load_transactions(iter(txns))
    page = object()
    pm = PageManager()
    pm.register_page("page-001", page)
    mismatches: list[ReplayFatal] = []
    coordinator = SequenceCoordinator() if with_coordinator else None
    if coordinator is not None:
        coordinator.load_sequences([t["sequence"] for t in txns])
    interceptor = NetworkInterceptor(
        loader=loader,
        matcher=matcher,
        page_manager=pm,
        on_mismatch=mismatches.append,
        strict=strict,
        coordinator=coordinator,
    )
    return capture, interceptor, matcher, coordinator, mismatches, page


# ---------------------------------------------------------------------------
# RPL-04: RequestMatcher binary body, headers, compaction, ambiguity
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_post_data_sha256_binary_match_without_inline_post_data():
    payload = b"\x00\x01\xfe\xffbinary-body"
    sha = hashlib.sha256(payload).hexdigest().upper()  # uppercase verifies case-folding
    txn = _make_txn(
        1,
        url="http://example.com/upload",
        method="POST",
        post_data=None,
        post_data_sha256=sha,
    )
    matcher = RequestMatcher()
    matcher.load_transactions(iter([txn]))

    matched = matcher.peek(
        "http://example.com/upload", "POST", body=payload, page_id="page-001"
    )
    assert matched["sequence"] == 1
    assert matcher.pending_count() == 1

    with pytest.raises(RequestMismatch):
        matcher.peek(
            "http://example.com/upload",
            "POST",
            body=b"\x00\x01\xfe\x00wrong",
            page_id="page-001",
        )


@pytest.mark.unit
def test_post_data_file_fallback_via_loader_when_sha_absent(tmp_path: Path):
    capture = _make_capture(tmp_path)
    payload = b"\x89PNG\r\n\x1a\nraw"
    _write_file(capture, "request_bodies/000001.bin", payload)

    txn = _make_txn(
        1,
        url="http://example.com/bin",
        method="POST",
        post_data=None,
        post_data_sha256=None,
        post_data_file="request_bodies/000001.bin",
    )
    loader = RecordingLoader(str(capture))
    matcher = RequestMatcher(loader=loader)
    matcher.load_transactions(iter([txn]))

    assert matcher.peek("http://example.com/bin", "POST", body=payload, page_id="page-001")["sequence"] == 1
    with pytest.raises(RequestMismatch):
        matcher.peek("http://example.com/bin", "POST", body=b"other", page_id="page-001")


@pytest.mark.unit
def test_post_data_file_without_sha_and_no_loader_fails_closed():
    txn = _make_txn(
        1,
        url="http://example.com/bin",
        method="POST",
        post_data=None,
        post_data_sha256=None,
        post_data_file="request_bodies/000001.bin",
    )
    matcher = RequestMatcher(loader=None)
    matcher.load_transactions(iter([txn]))

    with pytest.raises(RequestMismatch, match="post_data_file"):
        matcher.peek("http://example.com/bin", "POST", body=b"anything", page_id="page-001")


@pytest.mark.unit
def test_missing_vs_present_request_body_rejected():
    txn_with_body = _make_txn(
        1,
        url="http://example.com/a",
        method="POST",
        post_data="expected",
    )
    txn_no_body = _make_txn(
        2,
        url="http://example.com/b",
        method="POST",
        post_data=None,
    )
    matcher = RequestMatcher()
    matcher.load_transactions(iter([txn_with_body, txn_no_body]))

    # Recorded has body, incoming has None / b""
    with pytest.raises(RequestMismatch):
        matcher.peek("http://example.com/a", "POST", body=None, page_id="page-001")
    with pytest.raises(RequestMismatch):
        matcher.peek("http://example.com/a", "POST", body=b"", page_id="page-001")

    # Recorded has no body, incoming has non-empty body
    with pytest.raises(RequestMismatch):
        matcher.peek("http://example.com/b", "POST", body=b"unexpected", page_id="page-001")


@pytest.mark.unit
def test_multi_candidate_incoming_bodyless_rejects_when_all_have_bodies():
    t1 = _make_txn(1, url="http://example.com/m", method="POST", post_data="a")
    t2 = _make_txn(2, url="http://example.com/m", method="POST", post_data="b")
    matcher = RequestMatcher()
    matcher.load_transactions(iter([t1, t2]))

    with pytest.raises(RequestMismatch):
        matcher.peek("http://example.com/m", "POST", body=None, page_id="page-001")


@pytest.mark.unit
def test_ambiguous_collision_transaction_rejected():
    txn = _make_txn(
        1,
        url="http://example.com/collide",
        method="GET",
        corr="AMBIGUOUS_COLLISION",
    )
    matcher = RequestMatcher()
    matcher.load_transactions(iter([txn]))

    with pytest.raises(RequestMismatch) as exc_info:
        matcher.peek("http://example.com/collide", "GET", page_id="page-001")
    assert exc_info.value.ctx.get("correlation_state") == "AMBIGUOUS_COLLISION"


@pytest.mark.unit
def test_normalise_headers_and_interchangeability_policy():
    raw = {
        "Content-Type": "application/json",
        "Date": "Wed, 01 Jan 2026 00:00:00 GMT",
        "Content-Length": "42",
        "Content-Encoding": "gzip",
        "Transfer-Encoding": "chunked",
        "Connection": "keep-alive",
        "Keep-Alive": "timeout=5",
        "Upgrade": "h2c",
        "X-Custom": "abc",
    }
    assert _normalise_headers(raw) == {
        "content-type": "application/json",
        "x-custom": "abc",
    }

    t1 = _make_txn(
        1,
        resource={"sha256": "deadbeef"},
        response_headers={"Content-Type": "text/html", "Date": "t1", "Content-Length": "10"},
    )
    t2 = _make_txn(
        2,
        resource={"sha256": "deadbeef"},
        response_headers={"content-type": "text/html", "date": "t2", "content-length": "20"},
    )
    assert _candidates_interchangeable([t1, t2]) is True

    t3 = _make_txn(
        3,
        resource={"sha256": "deadbeef"},
        response_headers={"content-type": "text/html", "set-cookie": "s=1"},
    )
    assert _candidates_interchangeable([t1, t3]) is False


@pytest.mark.unit
def test_matcher_strips_heavy_unneeded_fields():
    txn = _make_txn(
        1,
        request_headers={"authorization": "Bearer secret", "x-big": "x" * 1000},
        initiator={"type": "script", "stack": {}},
        request_cookies=[{"name": "sid", "value": "123"}],
        extra_blob="ignored",
    )
    matcher = RequestMatcher()
    matcher.load_transactions(iter([txn]))

    pending = matcher.all_pending()
    assert len(pending) == 1
    stored = pending[0]
    for stripped in ("request_headers", "initiator", "request_cookies", "extra_blob"):
        assert stripped not in stored
    assert stored["sequence"] == 1
    assert stored["url"] == "http://example.com/"


# ---------------------------------------------------------------------------
# failure_group_id deduplication
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_failure_group_id_deduplicates_siblings_preserving_distinct_retry():
    f1 = _make_txn(
        1,
        url="http://example.com/fail",
        method="GET",
        corr="CDP_ONLY_FAILED",
        failure_group_id="fg-1",
        error="net::ERR_CONNECTION_REFUSED",
    )
    f2 = _make_txn(
        2,
        url="http://example.com/fail",
        method="GET",
        corr="PLAYWRIGHT_ONLY_FAILED",
        failure_group_id="fg-1",
        error="net::ERR_CONNECTION_REFUSED",
    )
    f_retry = _make_txn(
        3,
        url="http://example.com/fail",
        method="GET",
        corr="CDP_ONLY_FAILED",
        failure_group_id="fg-2",
        error="net::ERR_TIMED_OUT",
    )
    matcher = RequestMatcher()
    matcher.load_transactions(iter([f1, f2, f_retry]))
    assert matcher.pending_count() == 3

    peeked = matcher.peek_failure("http://example.com/fail", "GET", page_id="page-001")
    assert peeked is not None and peeked["sequence"] == 1
    assert matcher.pending_count() == 3  # peek must not mutate

    matcher.commit("http://example.com/fail", "GET", peeked, page_id="page-001")
    assert matcher.pending_count() == 1
    remaining = matcher.all_pending()
    assert [t["sequence"] for t in remaining] == [3]

    retry = matcher.peek_failure("http://example.com/fail", "GET", page_id="page-001")
    assert retry is not None and retry["sequence"] == 3
    matcher.commit("http://example.com/fail", "GET", retry, page_id="page-001")
    assert matcher.pending_count() == 0


@pytest.mark.unit
def test_failure_without_group_id_does_not_collapse_siblings():
    f1 = _make_txn(1, url="http://example.com/fail", corr="CDP_ONLY_FAILED", failure_group_id=None)
    f2 = _make_txn(2, url="http://example.com/fail", corr="CDP_ONLY_FAILED", failure_group_id=None)
    matcher = RequestMatcher()
    matcher.load_transactions(iter([f1, f2]))

    p1 = matcher.peek_failure("http://example.com/fail", "GET", page_id="page-001")
    assert p1 is not None and p1["sequence"] == 1
    matcher.commit("http://example.com/fail", "GET", p1, page_id="page-001")
    assert matcher.pending_count() == 1
    assert matcher.all_pending()[0]["sequence"] == 2


# ---------------------------------------------------------------------------
# RPL-05: Two-phase dispatch, status validation, 204/304, fatal dispatch errors
# ---------------------------------------------------------------------------

@pytest.mark.unit
@pytest.mark.parametrize("bad_status", [None, 0, 99, 600, "200", True, False])
def test_invalid_status_emits_response_mismatch_without_commit_or_notify(
    tmp_path: Path, bad_status
):
    txn = _make_txn(1, status=bad_status)
    _, interceptor, matcher, coordinator, mismatches, page = _build_interceptor(
        tmp_path, [txn]
    )
    route = _FakeRoute()
    req = _FakeRequest("http://example.com/", "GET", page=page)

    interceptor.handle_route(route, req)

    assert len(mismatches) == 1
    assert isinstance(mismatches[0], ResponseMismatch)
    assert route.fulfilled_calls == []
    assert matcher.pending_count() == 1
    assert interceptor.fulfilled_count == 0
    assert coordinator is not None and coordinator.completed_count() == 0


@pytest.mark.unit
@pytest.mark.parametrize("status", [204, 304])
def test_204_and_304_omit_body_kwarg(tmp_path: Path, status: int):
    txn = _make_txn(1, status=status, resource=None)
    _, interceptor, matcher, coordinator, mismatches, page = _build_interceptor(
        tmp_path, [txn]
    )
    route = _FakeRoute()
    req = _FakeRequest("http://example.com/", "GET", page=page)

    interceptor.handle_route(route, req)

    assert mismatches == []
    assert len(route.fulfilled_calls) == 1
    call = route.fulfilled_calls[0]
    assert call["status"] == status
    assert "body" not in call
    assert matcher.pending_count() == 0
    assert interceptor.fulfilled_count == 1
    assert coordinator is not None and coordinator.is_completed(1)


@pytest.mark.unit
@pytest.mark.parametrize("status", [204, 304])
def test_non_empty_body_on_204_or_304_emits_response_mismatch(tmp_path: Path, status: int):
    capture = tmp_path / "capture"
    (capture / "resources").mkdir(parents=True)
    body = b"illegal-body"
    sha = _write_file(capture, "resources/000001.txt", body)
    (capture / "session.json").write_text(
        json.dumps({"session_id": "test-02", "browser": "Chromium", "schema_version": 2}),
        encoding="utf-8",
    )
    for name in ("manifest.jsonl", "navigation.jsonl", "interaction.jsonl", "dom.jsonl"):
        (capture / name).write_text("", encoding="utf-8")

    txn = _make_txn(
        1,
        status=status,
        resource={"file_path": "resources/000001.txt", "size": len(body), "sha256": sha},
    )
    loader = RecordingLoader(str(capture))
    matcher = RequestMatcher(loader=loader)
    matcher.load_transactions(iter([txn]))
    page = object()
    pm = PageManager()
    pm.register_page("page-001", page)
    coordinator = SequenceCoordinator()
    coordinator.load_sequences([1])
    mismatches: list[ReplayFatal] = []
    interceptor = NetworkInterceptor(
        loader=loader,
        matcher=matcher,
        page_manager=pm,
        on_mismatch=mismatches.append,
        strict=True,
        coordinator=coordinator,
    )

    route = _FakeRoute()
    req = _FakeRequest("http://example.com/", "GET", page=page)
    interceptor.handle_route(route, req)

    assert len(mismatches) == 1
    assert isinstance(mismatches[0], ResponseMismatch)
    assert route.fulfilled_calls == []
    assert matcher.pending_count() == 1
    assert coordinator.completed_count() == 0


@pytest.mark.unit
def test_two_phase_commit_skips_on_fulfill_error(tmp_path: Path):
    txn = _make_txn(1, status=200, resource=None)
    _, interceptor, matcher, coordinator, mismatches, page = _build_interceptor(
        tmp_path, [txn]
    )
    route = _FakeRoute(fulfill_exc=RuntimeError("target closed"))
    req = _FakeRequest("http://example.com/", "GET", page=page)

    interceptor.handle_route(route, req)

    assert len(mismatches) == 1
    assert isinstance(mismatches[0], ReplayFatal)
    assert "route.fulfill failed" in str(mismatches[0])
    assert matcher.pending_count() == 1
    assert interceptor.fulfilled_count == 0
    assert coordinator is not None and coordinator.completed_count() == 0


@pytest.mark.unit
def test_two_phase_commit_skips_on_abort_error(tmp_path: Path):
    txn = _make_txn(
        1,
        url="http://example.com/fail",
        corr="CDP_ONLY_FAILED",
        failure_group_id="fg-err",
        error="net::ERR_FAILED",
    )
    _, interceptor, matcher, coordinator, mismatches, page = _build_interceptor(
        tmp_path, [txn]
    )
    route = _FakeRoute(abort_exc=RuntimeError("abort exploded"))
    req = _FakeRequest("http://example.com/fail", "GET", page=page)

    interceptor.handle_route(route, req)

    assert len(mismatches) == 1
    assert isinstance(mismatches[0], ReplayFatal)
    assert "route.abort failed" in str(mismatches[0])
    assert matcher.pending_count() == 1
    assert interceptor.aborted_count == 0
    assert coordinator is not None and coordinator.completed_count() == 0


# ---------------------------------------------------------------------------
# RPL-02: SequenceCoordinator wiring
# ---------------------------------------------------------------------------

@pytest.mark.unit
def test_coordinator_notified_once_on_confirmed_fulfill_and_abort(tmp_path: Path):
    t_ok = _make_txn(1, url="http://example.com/ok", status=200, resource=None)
    t_fail_a = _make_txn(
        2,
        url="http://example.com/fail",
        corr="CDP_ONLY_FAILED",
        failure_group_id="fg-1",
    )
    t_fail_b = _make_txn(
        3,
        url="http://example.com/fail",
        corr="PLAYWRIGHT_ONLY_FAILED",
        failure_group_id="fg-1",
    )
    _, interceptor, matcher, coordinator, mismatches, page = _build_interceptor(
        tmp_path, [t_ok, t_fail_a, t_fail_b]
    )

    r1 = _FakeRoute()
    interceptor.handle_route(r1, _FakeRequest("http://example.com/ok", "GET", page=page))

    r2 = _FakeRoute()
    interceptor.handle_route(r2, _FakeRequest("http://example.com/fail", "GET", page=page))

    assert mismatches == []
    assert matcher.pending_count() == 0
    assert interceptor.fulfilled_count == 1
    assert interceptor.aborted_count == 1
    assert coordinator is not None
    assert coordinator.is_completed(1) is True
    assert coordinator.is_completed(2) is True
    assert coordinator.completed_count() == 2


@pytest.mark.unit
def test_coordinator_duplicate_sequence_surfaces_mismatch(tmp_path: Path):
    t1 = _make_txn(1, url="http://example.com/ok", status=200, resource=None)
    _, interceptor, matcher, coordinator, mismatches, page = _build_interceptor(
        tmp_path, [t1]
    )
    assert coordinator is not None
    # Pre-mark sequence 1 completed to simulate duplicate completion
    coordinator.notify(1)

    route = _FakeRoute()
    interceptor.handle_route(route, _FakeRequest("http://example.com/ok", "GET", page=page))

    assert len(mismatches) == 1
    assert isinstance(mismatches[0], ReplaySequenceMismatch)
