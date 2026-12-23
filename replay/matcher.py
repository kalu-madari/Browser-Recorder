"""
replay/matcher.py — Deterministic network request matcher.

Maps an incoming Playwright route request to a specific recorded
TransactionState dict from the recording.

Matching algorithm
------------------
Primary key (all must match exactly):
    1. Normalised URL  (see _normalise_url)
    2. HTTP method     (uppercased)
    3. Page ID         (canonical recorded page_id)

Secondary discriminator:
    4. Exact binary request body SHA-256 (preferring Phase 1's
       ``post_data_sha256``, falling back to ``loader.load_request_body()``
       for binary ``post_data_file``, then inline ``post_data`` for v1 compat).
       Present-vs-absent body mismatches are rejected with RequestMismatch.

Candidate selection
-------------------
When multiple recorded transactions pass steps 1-4, the engine uses the
recorded sequence order as a strict FIFO tiebreaker.  When no request body
is present on multiple candidates, FIFO is allowed ONLY if all candidates
are interchangeable across status, response body SHA-256, error, and
normalized response headers (see _normalise_headers).

Two-phase API
-------------
``peek()`` / ``peek_failure()`` validate and return a candidate without
mutating the pending pools.  ``commit()`` removes the transaction only
after Playwright confirms route dispatch succeeded.  Failure transactions
sharing a non-empty ``failure_group_id`` are deduplicated together on commit.

Memory discipline
-----------------
``load_transactions()`` compacts each stored entry to ``_COMPACT_FIELDS``,
stripping heavy unneeded fields (``request_headers``, ``initiator``,
``request_cookies``, etc.) to bound RAM per transaction.

Explicitly forbidden
--------------------
- URL-only matching
- URL + method FIFO (without body discrimination when bodies exist)
- Fuzzy / probabilistic matching
- Timing heuristics
- pop(0) FIFO without body and header interchangeability checks
"""

from __future__ import annotations

import hashlib
import logging
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from replay.errors import (
    RequestMismatch,
    UnexpectedRequest,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_FAILURE_STATES = frozenset({"CDP_ONLY_FAILED", "PLAYWRIGHT_ONLY_FAILED"})

_IGNORED_COMPARE_HEADERS = frozenset(
    {
        "transfer-encoding",
        "connection",
        "keep-alive",
        "upgrade",
        "content-encoding",
        "content-length",
        "date",
    }
)

_COMPACT_FIELDS = (
    "id",
    "sequence",
    "url",
    "method",
    "page_id",
    "status",
    "response_headers",
    "content_type",
    "resource",
    "error",
    "post_data",
    "post_data_sha256",
    "post_data_file",
    "correlation_state",
    "failure_group_id",
    "failure_ambiguity",
    "body_status",
)


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

def _normalise_url(url: str) -> str:
    """Return a normalised URL for comparison.

    Currently just strips a trailing fragment (#...).  Query parameters and
    paths are preserved exactly so that ?foo=1 and ?foo=2 are distinct.
    """
    if "#" in url:
        url = url.split("#", 1)[0]
    return url


def _normalise_headers(headers: Optional[dict]) -> Dict[str, str]:
    """Lowercase header names and drop hop-by-hop / volatile date headers."""
    if not headers:
        return {}
    return {
        str(k).lower(): str(v)
        for k, v in headers.items()
        if str(k).lower() not in _IGNORED_COMPARE_HEADERS
    }


def _body_sha256(body: Optional[bytes]) -> Optional[str]:
    if not body:
        return None
    return hashlib.sha256(body).hexdigest()


def _compact_txn(txn: dict) -> dict:
    """Retain only matcher- and dispatch-relevant fields to bound RAM."""
    return {field: txn[field] for field in _COMPACT_FIELDS if field in txn}


# ---------------------------------------------------------------------------
# Match key
# ---------------------------------------------------------------------------

MatchKey = Tuple[str, str, Optional[str]]  # (normalised_url, METHOD, page_id)


def _make_key(url: str, method: str, page_id: Optional[str] = None) -> MatchKey:
    return (_normalise_url(url), method.upper(), page_id)


# ---------------------------------------------------------------------------
# RequestMatcher
# ---------------------------------------------------------------------------

class RequestMatcher:
    """Holds pools of pending recorded transactions and matches incoming
    replay requests against them.

    Call ``load_transactions(iter_transactions())`` before replay begins.
    Each recorded transaction may be committed at most once.  Only compact
    fields defined in ``_COMPACT_FIELDS`` are retained per transaction to
    keep memory usage bounded on large captures.
    """

    def __init__(self, loader=None):
        self._loader = loader
        # MatchKey -> list of compact normal txn dicts, sorted by sequence ascending
        self._pool: Dict[MatchKey, List[dict]] = defaultdict(list)
        # MatchKey -> list of compact failure txn dicts, sorted by sequence ascending
        self._failure_pool: Dict[MatchKey, List[dict]] = defaultdict(list)

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #

    def load_transactions(self, txn_iter) -> int:
        """Load all recorded transactions into compact normal/failure pools.

        Returns the total number of transactions loaded.
        """
        count = 0
        failures = 0
        for txn in txn_iter:
            compact = _compact_txn(txn)
            key = _make_key(compact["url"], compact["method"], compact.get("page_id"))
            corr = compact.get("correlation_state", "")
            if corr in _FAILURE_STATES:
                self._failure_pool[key].append(compact)
                failures += 1
            else:
                self._pool[key].append(compact)
            count += 1

        # Sort each bucket by sequence to guarantee FIFO ordering
        for lst in self._pool.values():
            lst.sort(key=lambda t: t["sequence"])
        for lst in self._failure_pool.values():
            lst.sort(key=lambda t: t["sequence"])

        logger.debug(
            "RequestMatcher loaded %d transactions (%d failures)", count, failures
        )
        return count

    # ------------------------------------------------------------------ #
    # Two-phase matching (peek -> dispatch -> commit)
    # ------------------------------------------------------------------ #

    def peek(
        self,
        url: str,
        method: str,
        body: Optional[bytes] = None,
        page_id: Optional[str] = None,
    ) -> dict:
        """Find and validate the best matching normal transaction WITHOUT
        removing it from the pool.

        Raises
        ------
        UnexpectedRequest
            No normal recorded transaction matches this URL + method + page_id.
        RequestMismatch
            Candidates exist but body mismatch, ambiguity, or
            AMBIGUOUS_COLLISION prevents deterministic matching.
        """
        key = _make_key(url, method, page_id)
        normal = self._pool.get(key)

        if not normal:
            if self._failure_pool.get(key):
                raise UnexpectedRequest(
                    url=url,
                    method=method,
                    page_id=page_id,
                    detail="All matching recorded transactions are failures; use failure router",
                )
            raise UnexpectedRequest(url=url, method=method, page_id=page_id)

        incoming_sha = _body_sha256(body)

        if len(normal) == 1:
            candidate = normal[0]
            recorded_sha = _recorded_body_sha256(candidate, self._loader)
            if incoming_sha != recorded_sha:
                raise RequestMismatch(
                    f"Request body mismatch for {method} {url}",
                    url=url,
                    method=method,
                    page_id=page_id,
                    expected_body_sha256=recorded_sha,
                    actual_body_sha256=incoming_sha,
                    sequence=candidate.get("sequence"),
                )
            return self._validate_selected(candidate, url=url, method=method, page_id=page_id)

        # Multiple candidates — use exact binary body SHA to narrow down
        if incoming_sha is not None:
            body_matched = [
                c for c in normal if _recorded_body_sha256(c, self._loader) == incoming_sha
            ]
            if body_matched:
                return self._validate_selected(
                    body_matched[0], url=url, method=method, page_id=page_id
                )
            raise RequestMismatch(
                f"Body mismatch: {method} {url} — body does not match any recorded candidate",
                url=url,
                method=method,
                page_id=page_id,
                actual_body_sha256=incoming_sha,
                candidates=[c.get("sequence") for c in normal],
            )

        # No body on incoming request — only match bodyless candidates
        bodyless = [c for c in normal if _recorded_body_sha256(c, self._loader) is None]
        if not bodyless:
            raise RequestMismatch(
                f"Request body mismatch: {method} {url} — incoming request has no body "
                "but all recorded candidates have bodies",
                url=url,
                method=method,
                page_id=page_id,
                candidates=[c.get("sequence") for c in normal],
            )
        if len(bodyless) == 1:
            return self._validate_selected(
                bodyless[0], url=url, method=method, page_id=page_id
            )

        # Multiple bodyless candidates — allow FIFO only if responses are identical
        if _candidates_interchangeable(bodyless):
            return self._validate_selected(
                bodyless[0], url=url, method=method, page_id=page_id
            )

        raise RequestMismatch(
            f"Ambiguous match: {method} {url} has {len(bodyless)} candidates with "
            "differing responses and no body to discriminate",
            url=url,
            method=method,
            page_id=page_id,
            candidates=[c.get("sequence") for c in bodyless],
        )

    def peek_failure(
        self, url: str, method: str, page_id: Optional[str] = None
    ) -> Optional[dict]:
        """Return the next pending failure transaction for this key WITHOUT
        removing it from ``_failure_pool``.  Returns None if none pending.
        """
        key = _make_key(url, method, page_id)
        failures = self._failure_pool.get(key)
        if not failures:
            return None
        return failures[0]

    def commit(
        self,
        url: str,
        method: str,
        txn: dict,
        page_id: Optional[str] = None,
    ) -> dict:
        """Remove a previously peeked transaction from its pool after
        confirmed dispatch.

        When committing a failure transaction with a non-empty
        ``failure_group_id``, all sibling failure records in the same bucket
        sharing that ``failure_group_id`` are also removed so duplicate CDP /
        Playwright records for one failed attempt do not leave stale pending
        entries.  Distinct retries with different or empty group IDs remain
        pending.
        """
        key = _make_key(url, method, page_id)
        is_failure = txn.get("correlation_state") in _FAILURE_STATES
        pool = self._failure_pool if is_failure else self._pool
        lst = pool.get(key)
        if not lst:
            raise ValueError(
                f"Cannot commit seq={txn.get('sequence')}: bucket not found for {method} {url}"
            )

        # Remove exact entry by object identity first, falling back to equality
        removed_idx: Optional[int] = None
        for idx, candidate in enumerate(lst):
            if candidate is txn:
                removed_idx = idx
                break
        if removed_idx is None:
            for idx, candidate in enumerate(lst):
                if candidate == txn:
                    removed_idx = idx
                    break
        if removed_idx is None:
            raise ValueError(
                f"Cannot commit seq={txn.get('sequence')}: transaction not pending for {method} {url}"
            )

        lst.pop(removed_idx)

        if is_failure:
            group_id = txn.get("failure_group_id")
            if group_id:
                lst[:] = [c for c in lst if c.get("failure_group_id") != group_id]

        if not lst:
            del pool[key]
        return txn

    # ------------------------------------------------------------------ #
    # Backwards-compatible single-step wrappers
    # ------------------------------------------------------------------ #

    def match(
        self,
        url: str,
        method: str,
        body: Optional[bytes] = None,
        page_id: Optional[str] = None,
    ) -> dict:
        """Find and consume the best matching normal recorded transaction."""
        txn = self.peek(url, method, body=body, page_id=page_id)
        return self.commit(url, method, txn, page_id=page_id)

    def match_failure(
        self, url: str, method: str, page_id: Optional[str] = None
    ) -> Optional[dict]:
        """Find and consume the next failure transaction for this key."""
        txn = self.peek_failure(url, method, page_id=page_id)
        if txn is None:
            return None
        return self.commit(url, method, txn, page_id=page_id)

    def pending_count(self) -> int:
        """Return the number of unmatched (pending) recorded transactions."""
        return sum(len(v) for v in self._pool.values()) + sum(
            len(v) for v in self._failure_pool.values()
        )

    def all_pending(self) -> List[dict]:
        """Return all unmatched transactions (sorted by sequence ascending)."""
        result: List[dict] = []
        for lst in self._pool.values():
            result.extend(lst)
        for lst in self._failure_pool.values():
            result.extend(lst)
        result.sort(key=lambda t: t["sequence"])
        return result

    # ------------------------------------------------------------------ #
    # Internal
    # ------------------------------------------------------------------ #

    @staticmethod
    def _validate_selected(
        candidate: dict,
        *,
        url: str,
        method: str,
        page_id: Optional[str],
    ) -> dict:
        if candidate.get("correlation_state") == "AMBIGUOUS_COLLISION":
            raise RequestMismatch(
                f"Cannot replay ambiguously correlated transaction for {method} {url}",
                url=url,
                method=method,
                page_id=page_id,
                sequence=candidate.get("sequence"),
                correlation_state="AMBIGUOUS_COLLISION",
            )
        return candidate


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _recorded_body_sha256(txn: dict, loader=None) -> Optional[str]:
    """Return the lowercase SHA-256 of the recorded request body, if any.

    Precedence:
        1. Phase 1 ``post_data_sha256`` field (exact binary hash).
        2. Binary ``post_data_file`` read via ``loader.load_request_body()``
           (fails closed with RequestMismatch if ``loader`` is None).
        3. Inline ``post_data`` UTF-8 encoded (legacy v1 compatibility).
        4. None (no request body recorded).
    """
    recorded_sha = txn.get("post_data_sha256")
    if recorded_sha:
        return str(recorded_sha).lower()

    if txn.get("post_data_file"):
        if loader is None:
            raise RequestMismatch(
                "Cannot verify binary post_data_file without RecordingLoader or post_data_sha256",
                url=txn.get("url"),
                method=txn.get("method"),
                sequence=txn.get("sequence"),
            )
        raw = loader.load_request_body(txn)
        if raw is None:
            return None
        return hashlib.sha256(raw).hexdigest()

    post_data = txn.get("post_data")
    if post_data:
        return hashlib.sha256(post_data.encode("utf-8", errors="replace")).hexdigest()

    return None


def _candidates_interchangeable(candidates: List[dict]) -> bool:
    """Return True if all candidates have identical responses (safe FIFO)."""
    if len(candidates) <= 1:
        return True
    first = candidates[0]
    ref_status = first.get("status")
    ref_sha = (first.get("resource") or {}).get("sha256")
    ref_error = first.get("error")
    ref_headers = _normalise_headers(first.get("response_headers"))
    for c in candidates[1:]:
        if c.get("status") != ref_status:
            return False
        if (c.get("resource") or {}).get("sha256") != ref_sha:
            return False
        if c.get("error") != ref_error:
            return False
        if _normalise_headers(c.get("response_headers")) != ref_headers:
            return False
    return True
