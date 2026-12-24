"""
replay/network.py — Playwright network interceptor for replay.

In STRICT MOCK MODE, every incoming request from the replay browser must be:

    1. Peeked against a recorded transaction by the RequestMatcher.
    2. Fulfilled with the recorded response (status, headers, body) OR aborted
       with the recorded failure reason.
    3. Committed in the matcher and notified to SequenceCoordinator strictly
       AFTER confirmed route.fulfill() / route.abort() success.

Any request that cannot be matched raises UnexpectedRequest (fatal).
No request is ever forwarded to the real network.

Security contract
-----------------
Strict Mock Mode is enforced at the route level.  The catch-all route
`**/*` is installed BEFORE any page is created.  This means EVERY request
— including requests made by browser internals (extension pages, etc.) —
passes through this handler.  Browser-internal URLs (chrome-extension://,
data:, about:, etc.) are detected and allowed through as benign.

Supported recorded correlation states
--------------------------------------
    PLAYWRIGHT_ONLY         — normal Playwright-recorded response
    CDP_CORRELATED          — Playwright + CDP correlated response
    CDP_ONLY_FAILED         — recorded network failure (aborted by network)
    PLAYWRIGHT_ONLY_FAILED  — recorded network failure (aborted by Playwright)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Callable, List, Optional

from replay.errors import (
    MissingResponseBody,
    ReplayFatal,
    ReplaySequenceMismatch,
    ReplayWarning,
    ResponseMismatch,
    UnexpectedRequest,
)
from replay.loader import RecordingLoader
from replay.matcher import RequestMatcher
from replay.state import synthesize_sse_body

if TYPE_CHECKING:
    from replay.coordinator import SequenceCoordinator
    from replay.pages import PageManager

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Benign / browser-internal URL prefixes that bypass strict matching
# ---------------------------------------------------------------------------

_BYPASS_PREFIXES = (
    "chrome-extension://",
    "chrome://",
    "devtools://",
    "data:",
    "about:",
    "blob:",
)


def _is_internal(url: str) -> bool:
    return any(url.startswith(p) for p in _BYPASS_PREFIXES)


def _validate_status(status) -> bool:
    """Return True iff status is a valid HTTP status integer in 100..599."""
    return isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599


# ---------------------------------------------------------------------------
# Abort reasons — mapping from recorded failure state to Playwright abort code
# ---------------------------------------------------------------------------

# Playwright route.abort() accepts a limited set of error codes.
# CDP network errors map imperfectly to these.  We use "failed" as the
# default because it is the safest / most generic.

_ABORT_CODE = "failed"  # default Playwright abort reason for all recorded failures

_STRIP_RESPONSE_HEADERS = frozenset(
    {
        "transfer-encoding",
        "connection",
        "keep-alive",
        "upgrade",
        "content-encoding",
        "content-length",
    }
)


# ---------------------------------------------------------------------------
# NetworkInterceptor
# ---------------------------------------------------------------------------

class NetworkInterceptor:
    """Installs a Playwright route handler that replays recorded responses.

    Parameters
    ----------
    loader:       The RecordingLoader for the current session.
    matcher:      Pre-loaded RequestMatcher for the current session.
    page_manager: The PageManager for resolving live pages to recorded page_ids.
    on_mismatch:  Callable invoked with a ReplayFatal when an unrecoverable
                  mismatch or dispatch failure occurs.
    strict:       If True (default), any unmatched request raises UnexpectedRequest.
                  If False, unexpected requests are logged and allowed through.
                  WARNING: non-strict mode should only be used for debugging.
    coordinator:  Optional SequenceCoordinator notified strictly after confirmed
                  route.fulfill() / route.abort() dispatch.
    sse_events:   Optional mapping of integer transaction_sequence -> list of
                  recorded sse.jsonl event dicts for opt-in SSE synthesis.
    on_warning:   Optional callable invoked with a ReplayWarning (e.g. when a
                  fulfilled SSE event stream contains truncated=True rows).
    """

    def __init__(
        self,
        loader: RecordingLoader,
        matcher: RequestMatcher,
        page_manager: "PageManager",
        on_mismatch: Callable[[ReplayFatal], None],
        strict: bool = True,
        coordinator: Optional["SequenceCoordinator"] = None,
        sse_events: Optional[dict[int, list[dict]]] = None,
        on_warning: Optional[Callable[[ReplayWarning], None]] = None,
    ):
        self.loader = loader
        self.matcher = matcher
        self.page_manager = page_manager
        self.on_mismatch = on_mismatch
        self.strict = strict
        self.coordinator = coordinator
        self._sse_events: dict[int, list[dict]] = (
            dict(sse_events) if sse_events else {}
        )
        self._on_warning = on_warning
        self._consumed_sse_seqs: set[int] = set()
        self._fulfilled: List[int] = []   # matched sequence numbers (audit trail)
        self._aborted: List[int] = []     # aborted sequence numbers

    # ------------------------------------------------------------------ #
    # Playwright route handler
    # ------------------------------------------------------------------ #

    def handle_route(self, route, request):
        """Called by Playwright for every intercepted request."""
        url = request.url
        method = request.method.upper()

        # --- Browser-internal URLs: always allow through ---
        if _is_internal(url):
            try:
                route.continue_()
            except Exception:
                pass
            return

        # --- Determine page context ---
        page_id = None
        try:
            page = request.frame.page
            page_id = self.page_manager.get_page_id(page)
        except Exception:
            pass

        # --- Read request body (may be empty) ---
        try:
            post_data = request.post_data_buffer  # raw bytes, may be None
        except Exception:
            post_data = None

        # --- Phase 1: peek failure transaction (do NOT commit yet) ---
        corr_fail = self._try_match_failure(url, method, page_id)
        if corr_fail is not None:
            self._abort_route(route, corr_fail, url, method, page_id=page_id)
            return

        # --- Phase 1: peek normal transaction (do NOT commit yet) ---
        try:
            txn = self.matcher.peek(url, method, body=post_data, page_id=page_id)
        except UnexpectedRequest as exc:
            self.on_mismatch(exc)
            if self.strict:
                # Block the request hard — return a 502 to avoid browser hang
                try:
                    route.fulfill(
                        status=502,
                        headers={"content-type": "text/plain"},
                        body=f"[REPLAY] Unexpected request: {method} {url}".encode(),
                    )
                except Exception:
                    try:
                        route.abort("failed")
                    except Exception:
                        pass
            else:
                try:
                    route.continue_()
                except Exception:
                    pass
            return
        except ReplayFatal as exc:
            self.on_mismatch(exc)
            try:
                route.abort("failed")
            except Exception:
                pass
            return

        # --- Phase 2 & 3: dispatch and commit ---
        self._fulfill_route(route, txn, url, method, page_id=page_id)

    # ------------------------------------------------------------------ #
    # Internal: coordinator notification
    # ------------------------------------------------------------------ #

    def _notify_coordinator(self, seq: int) -> None:
        """Notify SequenceCoordinator of a completed sequence post-dispatch."""
        if self.coordinator is None:
            return
        try:
            self.coordinator.notify(seq)
        except ReplaySequenceMismatch as exc:
            self.on_mismatch(exc)

    # ------------------------------------------------------------------ #
    # Internal: fulfill
    # ------------------------------------------------------------------ #

    def _fulfill_route(
        self,
        route,
        txn: dict,
        url: str,
        method: str,
        *,
        page_id: Optional[str] = None,
    ):
        """Fulfill a route with the recorded response, then commit & notify."""
        seq = txn.get("sequence", -1)
        status = txn.get("status")

        # Evaluate correlated SSE synthesis strictly by transaction_sequence
        # BEFORE _validate_status(status) so valid-2xx-else-200 fallback works
        # even when a recorded SSE transaction has status=None or non-100..599.
        sse_rows = (
            self._sse_events.get(seq)
            if isinstance(seq, int) and not isinstance(seq, bool)
            else None
        )
        if sse_rows:
            body, any_truncated = synthesize_sse_body(sse_rows)
            sse_status = (
                status
                if (
                    isinstance(status, int)
                    and not isinstance(status, bool)
                    and 200 <= status <= 299
                    and status != 204
                )
                else 200
            )
            sse_headers = {
                k: v
                for k, v in (txn.get("response_headers") or {}).items()
                if k.lower() not in _STRIP_RESPONSE_HEADERS
                and k.lower() not in ("content-type", "cache-control")
            }
            sse_headers["Content-Type"] = "text/event-stream; charset=utf-8"
            sse_headers["Cache-Control"] = "no-cache"

            try:
                route.fulfill(status=sse_status, headers=sse_headers, body=body)
            except Exception as exc:
                self.on_mismatch(
                    ReplayFatal(
                        f"route.fulfill failed for SSE seq={seq} {method} {url}: {exc}",
                        url=url,
                        method=method,
                        sequence=seq,
                        detail=str(exc),
                    )
                )
                return

            # Phase 3: commit, notify, and mark SSE consumed strictly AFTER
            # confirmed route.fulfill().
            self.matcher.commit(url, method, txn, page_id=page_id)
            self._fulfilled.append(seq)
            self._notify_coordinator(seq)
            self._consumed_sse_seqs.add(seq)
            if any_truncated and self._on_warning is not None:
                self._on_warning(
                    ReplayWarning(
                        f"Fulfilled truncated SSE event stream for {method} {url} (sequence={seq})",
                        feature="SSE events",
                        url=url,
                        method=method,
                        sequence=seq,
                    )
                )
            logger.debug(
                "Fulfilled SSE seq=%d  %s %s  status=%d  events=%d",
                seq,
                method,
                url,
                sse_status,
                len(sse_rows),
            )
            return

        if not _validate_status(status):
            self.on_mismatch(
                ResponseMismatch(
                    f"Invalid recorded status {status!r} for {method} {url} (seq={seq})",
                    url=url,
                    method=method,
                    sequence=seq,
                    status=status,
                )
            )
            try:
                route.abort("failed")
            except Exception:
                pass
            return

        headers = dict(txn.get("response_headers") or {})

        # Load response body
        body: bytes = b""
        resource = txn.get("resource")
        if resource:
            try:
                loaded = self.loader.load_response_body(txn)
                body = loaded if loaded is not None else b""
            except Exception as exc:
                err = MissingResponseBody(
                    f"Cannot load response body for {method} {url} (seq={seq})",
                    url=url,
                    method=method,
                    sequence=seq,
                    detail=str(exc),
                )
                self.on_mismatch(err)
                try:
                    route.abort("failed")
                except Exception:
                    pass
                return

        # Remove hop-by-hop headers and encoding/length headers since stored
        # bodies are already decoded and Playwright computes length itself.
        headers = {
            k: v for k, v in headers.items() if k.lower() not in _STRIP_RESPONSE_HEADERS
        }

        # Ensure content-type is set if recorded
        content_type = txn.get("content_type") or ""
        if content_type and "content-type" not in {k.lower() for k in headers}:
            headers["Content-Type"] = content_type

        fulfill_kwargs = {
            "status": status,
            "headers": headers,
        }

        if status in (204, 304):
            if len(body) > 0:
                self.on_mismatch(
                    ResponseMismatch(
                        f"Non-empty body recorded for status {status} (seq={seq})",
                        url=url,
                        method=method,
                        sequence=seq,
                        status=status,
                        body_size=len(body),
                    )
                )
                try:
                    route.abort("failed")
                except Exception:
                    pass
                return
        else:
            fulfill_kwargs["body"] = body if body else b""

        try:
            route.fulfill(**fulfill_kwargs)
        except Exception as exc:
            self.on_mismatch(
                ReplayFatal(
                    f"route.fulfill failed for seq={seq} {method} {url}: {exc}",
                    url=url,
                    method=method,
                    sequence=seq,
                    detail=str(exc),
                )
            )
            return

        # Phase 3: commit and notify strictly AFTER confirmed route.fulfill()
        self.matcher.commit(url, method, txn, page_id=page_id)
        self._fulfilled.append(seq)
        self._notify_coordinator(seq)
        logger.debug("Fulfilled seq=%d  %s %s  status=%d", seq, method, url, status)

    # ------------------------------------------------------------------ #
    # Internal: failure matching + abort
    # ------------------------------------------------------------------ #

    def _try_match_failure(
        self, url: str, method: str, page_id: Optional[str] = None
    ) -> Optional[dict]:
        """Peek a failure txn if one is pending for this key, else None."""
        return self.matcher.peek_failure(url, method, page_id)

    def _abort_route(
        self,
        route,
        txn: dict,
        url: str,
        method: str,
        *,
        page_id: Optional[str] = None,
    ):
        """Abort a route to reproduce a recorded failure, then commit & notify."""
        seq = txn.get("sequence", -1)
        corr = txn.get("correlation_state", "")
        abort_reason = _ABORT_CODE

        # Note: Playwright's abort() reasons are limited.  We use "failed" for
        # all recorded network failures.  This is an acknowledged limitation.
        if corr not in ("CDP_ONLY_FAILED", "PLAYWRIGHT_ONLY_FAILED"):
            logger.warning(
                "Aborting seq=%d with unexpected correlation_state=%r", seq, corr
            )

        try:
            route.abort(abort_reason)
        except Exception as exc:
            self.on_mismatch(
                ReplayFatal(
                    f"route.abort failed for seq={seq} {method} {url}: {exc}",
                    url=url,
                    method=method,
                    sequence=seq,
                    detail=str(exc),
                )
            )
            return

        # Phase 3: commit and notify strictly AFTER confirmed route.abort()
        self.matcher.commit(url, method, txn, page_id=page_id)
        self._aborted.append(seq)
        self._notify_coordinator(seq)
        logger.debug("Aborted seq=%d  %s %s  corr=%s", seq, method, url, corr)

    # ------------------------------------------------------------------ #
    # Statistics
    # ------------------------------------------------------------------ #

    @property
    def fulfilled_count(self) -> int:
        return len(self._fulfilled)

    @property
    def aborted_count(self) -> int:
        return len(self._aborted)

    @property
    def consumed_sse_sequences(self) -> set[int]:
        return set(self._consumed_sse_seqs)
