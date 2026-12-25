import base64
import copy
import os
import queue
import logging
import hashlib
import threading
import weakref
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import time
from collections import defaultdict, deque
from urllib.parse import urlparse
from models import (
    TransactionState,
    ResourceRecord,
    GUIEvent,
    WebSocketFrame,
    WebSocketState,
    CaptureState,
    BodyStatus,
    SCHEMA_VERSION,
    SessionFinalizeResult,
)
from persistence_worker import PersistenceWorker, SubmitResult, WriteTask
from resource_classifier import determine_extension
from storage import StorageManager
from config import AppConfig, config

logger = logging.getLogger(__name__)
# ---------------------------------------------------------------------------
# Intermediate pending records — kept separate until fingerprint proves match
# ---------------------------------------------------------------------------

def _extract_tls_details(resp: dict) -> Optional[Dict[str, Any]]:
    """Extract compact TLS security details from a CDP Network.responseReceived response."""
    if not isinstance(resp, dict):
        return None
    sec = resp.get("securityDetails")
    if not isinstance(sec, dict) or not sec:
        return None
    return {
        "protocol": sec.get("protocol"),
        "cipher": sec.get("cipher"),
        "keyExchange": sec.get("keyExchange"),
        "issuer": sec.get("issuer"),
        "subjectName": sec.get("subjectName"),
        "validFrom": sec.get("validFrom"),
        "validTo": sec.get("validTo"),
    }


_CDP_TIMING_KEYS = (
    "requestTime",
    "proxyStart",
    "proxyEnd",
    "dnsStart",
    "dnsEnd",
    "connectStart",
    "connectEnd",
    "sslStart",
    "sslEnd",
    "workerStart",
    "workerReady",
    "sendStart",
    "sendEnd",
    "pushStart",
    "pushEnd",
    "receiveHeadersStart",
    "receiveHeadersEnd",
)


def _extract_compact_cdp_timing(timing: Optional[dict]) -> Optional[Dict[str, Any]]:
    """Extract compact non-None timing phase fields from CDP response.timing."""
    if not isinstance(timing, dict) or not timing:
        return None
    out: Dict[str, Any] = {}
    for key in _CDP_TIMING_KEYS:
        val = timing.get(key)
        if val is not None:
            out[key] = val
    return out or None


def _extract_response_provenance(resp: dict) -> Optional[Dict[str, Any]]:
    """Extract additive response provenance metadata from CDP Network.responseReceived.response."""
    if not isinstance(resp, dict) or not resp:
        return None
    field_map = (
        ("remoteIPAddress", "remote_ip"),
        ("remotePort", "remote_port"),
        ("protocol", "protocol"),
        ("fromDiskCache", "from_disk_cache"),
        ("fromServiceWorker", "from_service_worker"),
        ("fromPrefetchCache", "from_prefetch_cache"),
        ("connectionReused", "connection_reused"),
        ("connectionId", "connection_id"),
        ("encodedDataLength", "encoded_data_length"),
        ("securityState", "security_state"),
    )
    out: Dict[str, Any] = {}
    for src_key, dst_key in field_map:
        val = resp.get(src_key)
        if val is not None:
            out[dst_key] = val
    compact_timing = _extract_compact_cdp_timing(resp.get("timing"))
    if compact_timing is not None:
        out["timing"] = compact_timing
    return out or None


_MAX_PENDING_EXTRA_INFO: int = 4096


def _extract_set_cookie_list(headers: Dict[str, Any]) -> List[str]:
    """Split newline-joined or list-valued Set-Cookie headers verbatim (unredacted)."""
    if not isinstance(headers, dict):
        return []
    cookies: List[str] = []
    for k, v in headers.items():
        if not isinstance(k, str) or k.lower() != "set-cookie":
            continue
        if isinstance(v, list):
            for item in v:
                if isinstance(item, str) and item:
                    cookies.append(item)
        elif isinstance(v, str) and v:
            for line in v.replace("\r\n", "\n").split("\n"):
                if line:
                    cookies.append(line)
    return cookies


def _build_extra_request_metadata(event: dict) -> Optional[Dict[str, Any]]:
    """Extract verbatim unredacted cookie/security metadata from requestWillBeSentExtraInfo."""
    if not isinstance(event, dict):
        return None
    out: Dict[str, Any] = {}
    if event.get("associatedCookies") is not None:
        out["associated_cookies"] = copy.deepcopy(event["associatedCookies"])
    if event.get("clientSecurityState") is not None:
        out["client_security_state"] = copy.deepcopy(event["clientSecurityState"])
    if event.get("siteHasCookieInOtherPartition") is not None:
        out["site_has_cookie_in_other_partition"] = event["siteHasCookieInOtherPartition"]
    return out or None


def _build_extra_response_metadata(
    event: dict, raw_headers: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """Extract verbatim unredacted Set-Cookie/blocked/partition metadata from responseReceivedExtraInfo."""
    if not isinstance(event, dict):
        return None
    out: Dict[str, Any] = {}
    set_cookies = _extract_set_cookie_list(raw_headers)
    if set_cookies:
        out["set_cookie_list"] = set_cookies
    if event.get("blockedCookies") is not None:
        out["blocked_cookies"] = copy.deepcopy(event["blockedCookies"])
    if event.get("exemptedCookies") is not None:
        out["exempted_cookies"] = copy.deepcopy(event["exemptedCookies"])
    if event.get("resourceIPAddressSpace") is not None:
        out["resource_ip_address_space"] = event["resourceIPAddressSpace"]
    if event.get("cookiePartitionKey") is not None:
        out["cookie_partition_key"] = copy.deepcopy(event["cookiePartitionKey"])
    if event.get("cookiePartitionKeyOpaque") is not None:
        out["cookie_partition_key_opaque"] = event["cookiePartitionKeyOpaque"]
    return out or None


def _merge_redirect_hops(
    provenance: Optional[Dict[str, Any]],
    redirect_hops: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Return a deep-copied provenance dict with redirect_hops attached when non-empty."""
    out = copy.deepcopy(provenance) if provenance is not None else None
    if redirect_hops:
        if out is None:
            out = {}
        out["redirect_hops"] = copy.deepcopy(redirect_hops)
    return out


@dataclass
class PendingCDPRecord:
    """
    Holds data that arrived via CDP Network.requestWillBeSent.
    Intentionally kept isolated from any Playwright data until the timing
    fingerprint in handle_response/handle_request_finished proves which
    Playwright Request object corresponds to this CDP requestId.
    """
    request_id: str
    sequence: int
    url: str
    method: str
    request_headers: dict
    initiator: Optional[dict]
    resource_type: str
    page_id: str
    frame_id: str
    request_time: str
    fp: Optional[str] = None
    loader_id: Optional[str] = None
    encoded_data_length: Optional[int] = None
    response_status: Optional[int] = None
    response_status_text: Optional[str] = None
    response_headers: Dict[str, str] = field(default_factory=dict)
    content_type: str = ""
    response_time: Optional[str] = None
    loading_finished: bool = False
    loading_finished_monotonic: Optional[float] = None
    completion_time: Optional[str] = None
    tls_security_details: Optional[Dict[str, Any]] = None
    hop_index: int = 0
    response_provenance: Optional[Dict[str, Any]] = None
    extra_request_headers: Dict[str, str] = field(default_factory=dict)
    extra_response_headers: Dict[str, str] = field(default_factory=dict)
    extra_response_status_code: Optional[int] = None
    extra_response_headers_text: Optional[str] = None
    extra_request_metadata: Optional[Dict[str, Any]] = None
    extra_response_metadata: Optional[Dict[str, Any]] = None
    redirect_hops: List[Dict[str, Any]] = field(default_factory=list)
@dataclass
class PendingPWRecord:
    """
    Holds data that arrived via Playwright handle_request.
    Intentionally kept isolated from any CDP transaction until the timing
    fingerprint proves which CDP requestId this Playwright Request belongs to.

    No CDP requestId is stored here. No FIFO lookup is performed.
    """
    pw_id: str           # weakref-assigned token (e.g. "pw-000001")
    page_id: str
    pw_frame: Any
    url: str
    method: str
    request_headers: dict
    resource_type: str
    frame_url: str
    request_cookies: list
    post_data: Optional[str]
    post_data_file: Optional[str]
    request_time: str
    request_obj: Any     # the Playwright Request object, for body reads in fallback

    post_data_sha256: Optional[str] = None
    post_data_truncated: bool = False
    request_body_status: Optional[str] = None
    collision_candidates: Optional[List[int]] = None
    pending_response_obj: Any = None
    pending_response_status: Optional[int] = None
    pending_response_status_text: Optional[str] = None
    pending_response_headers: Optional[Dict[str, str]] = None
    pending_response_content_type: str = ""
    pending_response_time: Optional[str] = None
    ambiguous_collision: bool = False

    # Stashed response data (in case handle_response fires before CDP fingerprint)
    response_status: Optional[int] = None
    response_status_text: Optional[str] = None
    response_headers: Optional[dict] = None
    content_type: Optional[str] = None


@dataclass
class _FailureEntry:
    monotonic_ts: float
    page_id: str
    method: str
    norm_url: str
    failure_group_id: str
    source_kind: str  # "CDP" or "PW"
    paired: bool = False


def _should_expect_body(method: str, status: Optional[int]) -> bool:
    if (method or "").upper() == "HEAD":
        return False
    if status in (None, 204, 205, 304, 301, 302, 303, 307, 308):
        return False
    if 100 <= status < 200:
        return False
    return True


def _parse_content_length(headers: Dict[str, str]) -> Optional[int]:
    """Parse Content-Length case-insensitively, returning max valid non-negative int.

    Returns 0 for ``Content-Length: 0`` (never None) and ignores malformed or
    negative values.
    """
    if not headers:
        return None
    valid: List[int] = []
    for key, raw_val in headers.items():
        if str(key).lower() != "content-length" or raw_val is None:
            continue
        for part in str(raw_val).split(","):
            s = part.strip()
            if not s or s.startswith(("+", "-")):
                continue
            try:
                val = int(s)
            except (ValueError, TypeError):
                continue
            if val >= 0:
                valid.append(val)
    return max(valid) if valid else None


def _read_bounded_request_body(
    request,
    cfg: AppConfig,
) -> Tuple[Optional[str], Optional[bytes], Optional[str], bool]:
    """Read request body bounded by cfg.max_request_body_size.

    Returns (post_data_text, raw_post_bytes, post_data_sha256, truncated).
    Never hashes a truncated or oversized body.
    """
    max_bytes = int(cfg.max_request_body_size)
    raw_post_bytes: Optional[bytes] = None
    post_data: Optional[str] = None
    req_url = getattr(request, "url", "")

    try:
        buf = request.post_data_buffer
        if buf:
            raw_post_bytes = bytes(buf)
    except Exception:
        pass

    if raw_post_bytes is not None and len(raw_post_bytes) > max_bytes:
        logger.warning(
            "Request body exceeded max_request_body_size (%d > %d) for %s; dropping",
            len(raw_post_bytes),
            max_bytes,
            req_url,
        )
        return (None, None, None, True)

    encoded_post_data: Optional[bytes] = None
    if cfg.save_request_bodies:
        try:
            post_data = request.post_data
        except Exception:
            post_data = None
        if post_data:
            if len(post_data) > max_bytes:
                logger.warning(
                    "Request post_data exceeded max_request_body_size (>%d) for %s; dropping",
                    max_bytes,
                    req_url,
                )
                return (None, None, None, True)
            encoded_post_data = post_data.encode("utf-8")
            if len(encoded_post_data) > max_bytes:
                logger.warning(
                    "Request post_data exceeded max_request_body_size (%d > %d) for %s; dropping",
                    len(encoded_post_data),
                    max_bytes,
                    req_url,
                )
                return (None, None, None, True)

    if raw_post_bytes is None and encoded_post_data:
        raw_post_bytes = encoded_post_data

    post_data_sha256 = (
        hashlib.sha256(raw_post_bytes).hexdigest() if raw_post_bytes else None
    )
    return (post_data, raw_post_bytes, post_data_sha256, False)


def _snapshot_txn(txn: TransactionState) -> TransactionState:
    """Create an immutable copy of TransactionState safe for worker serialization."""
    res_copy = (
        ResourceRecord(
            file_path=txn.resource.file_path,
            size=txn.resource.size,
            sha256=txn.resource.sha256,
            mime_type=txn.resource.mime_type,
            extension=txn.resource.extension,
        )
        if txn.resource is not None
        else None
    )
    return TransactionState(
        id=txn.id,
        sequence=txn.sequence,
        url=txn.url,
        method=txn.method,
        request_headers=dict(txn.request_headers) if txn.request_headers else {},
        request_time=txn.request_time,
        resource_type=txn.resource_type,
        page_id=txn.page_id,
        frame_id=txn.frame_id,
        frame_url=txn.frame_url,
        post_data=txn.post_data,
        post_data_file=txn.post_data_file,
        post_data_truncated=txn.post_data_truncated,
        request_body_status=txn.request_body_status,
        request_cookies=[
            dict(c) if isinstance(c, dict) else c for c in (txn.request_cookies or [])
        ],
        initiator=copy.deepcopy(txn.initiator) if txn.initiator is not None else None,
        response_time=txn.response_time,
        status=txn.status,
        status_text=txn.status_text,
        response_headers=dict(txn.response_headers) if txn.response_headers else {},
        content_type=txn.content_type,
        resource=res_copy,
        error=txn.error,
        completed=txn.completed,
        completion_time=txn.completion_time,
        finalized=txn.finalized,
        correlation_state=txn.correlation_state,
        schema_version=txn.schema_version,
        body_status=txn.body_status,
        failure_group_id=txn.failure_group_id,
        failure_ambiguity=txn.failure_ambiguity,
        post_data_sha256=txn.post_data_sha256,
        collision_candidates=(
            list(txn.collision_candidates)
            if txn.collision_candidates is not None
            else None
        ),
        tls_security_details=(
            copy.deepcopy(txn.tls_security_details)
            if txn.tls_security_details is not None
            else None
        ),
        extra_request_headers=(
            dict(txn.extra_request_headers) if txn.extra_request_headers else {}
        ),
        extra_response_headers=(
            dict(txn.extra_response_headers) if txn.extra_response_headers else {}
        ),
        extra_response_status_code=txn.extra_response_status_code,
        extra_response_headers_text=txn.extra_response_headers_text,
        extra_request_metadata=(
            copy.deepcopy(txn.extra_request_metadata)
            if txn.extra_request_metadata is not None
            else None
        ),
        extra_response_metadata=(
            copy.deepcopy(txn.extra_response_metadata)
            if txn.extra_response_metadata is not None
            else None
        ),
        response_provenance=(
            copy.deepcopy(txn.response_provenance)
            if txn.response_provenance is not None
            else None
        ),
    )


def _snapshot_ws_state(ws_state: WebSocketState) -> WebSocketState:
    """Create an O(1) immutable snapshot of WebSocketState with frames=[]."""
    return WebSocketState(
        id=ws_state.id,
        page_id=ws_state.page_id,
        url=ws_state.url,
        created_time=ws_state.created_time,
        handshake_request_headers=dict(ws_state.handshake_request_headers) if ws_state.handshake_request_headers else {},
        handshake_response_headers=dict(ws_state.handshake_response_headers) if ws_state.handshake_response_headers else {},
        handshake_status=ws_state.handshake_status,
        handshake_status_text=ws_state.handshake_status_text,
        frames=[],
        frame_count=ws_state.frame_count,
        total_bytes=ws_state.total_bytes,
        dropped_frames=ws_state.dropped_frames,
        closed_time=ws_state.closed_time,
        close_code=ws_state.close_code,
        close_reason=ws_state.close_reason,
        status=ws_state.status,
    )


def _extract_post_data_bytes(request, fallback_post_data: Optional[str] = None) -> Optional[bytes]:
    try:
        buf = request.post_data_buffer
        if buf:
            return bytes(buf)
    except Exception:
        pass
    if fallback_post_data:
        return fallback_post_data.encode("utf-8")
    return None
def _format_milestone(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        return f
    except (ValueError, TypeError):
        return None
def compute_cdp_timing_fingerprint(timing: Optional[dict]) -> Optional[str]:
    """
    Compute timing fingerprint from CDP Network.responseReceived timing dict.
    Returns None if timing is absent, non-dict, or lacks positive timing milestones.
    """
    if not timing or not isinstance(timing, dict):
        return None
    milestones = [
        _format_milestone(timing.get("dnsStart")),
        _format_milestone(timing.get("dnsEnd")),
        _format_milestone(timing.get("connectStart")),
        _format_milestone(timing.get("connectEnd")),
        _format_milestone(timing.get("sendStart")),
        _format_milestone(timing.get("receiveHeadersEnd")),
    ]
    # Check if at least one meaningful positive timing milestone exists
    if not any(m is not None and m >= 0 for m in milestones):
        return None
    return "_".join(f"{m:.3f}" if m is not None else "None" for m in milestones)
def compute_pw_timing_fingerprint(timing: Optional[dict]) -> Optional[str]:
    """
    Compute timing fingerprint from Playwright request.timing dict.
    Returns None if timing is absent, non-dict, or lacks positive timing milestones.
    """
    if not timing or not isinstance(timing, dict):
        return None
    milestones = [
        _format_milestone(timing.get("domainLookupStart")),
        _format_milestone(timing.get("domainLookupEnd")),
        _format_milestone(timing.get("connectStart")),
        _format_milestone(timing.get("connectEnd")),
        _format_milestone(timing.get("requestStart")),
        _format_milestone(timing.get("responseStart")),
    ]
    if not any(m is not None and m >= 0 for m in milestones):
        return None
    return "_".join(f"{m:.3f}" if m is not None else "None" for m in milestones)
class FrameRegistry:
    def __init__(self):
        self.lock = threading.RLock()
        self._mapping: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()
        self._page_frames: Dict[str, "weakref.WeakSet[Any]"] = {}
        self._frame_to_page: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()

    def map_frame(self, pw_frame, cdp_frame_id: str):
        if not pw_frame or not cdp_frame_id:
            return
        page = getattr(pw_frame, "page", None)
        page_id = getattr(page, "_page_id", None) if page else None
        with self.lock:
            try:
                self._mapping[pw_frame] = cdp_frame_id
                if page_id:
                    self._frame_to_page[pw_frame] = page_id
                    frame_set = self._page_frames.get(page_id)
                    if frame_set is None:
                        frame_set = weakref.WeakSet()
                        self._page_frames[page_id] = frame_set
                    frame_set.add(pw_frame)
            except TypeError as exc:
                logger.debug(f"Frame object is not weak-referenceable: {exc}")

    def remove_frame(self, pw_frame):
        if not pw_frame:
            return
        with self.lock:
            try:
                self._mapping.pop(pw_frame, None)
                page_id = self._frame_to_page.pop(pw_frame, None)
                if not page_id:
                    page = getattr(pw_frame, "page", None)
                    page_id = getattr(page, "_page_id", None) if page else None
                if page_id:
                    frame_set = self._page_frames.get(page_id)
                    if frame_set is not None:
                        frame_set.discard(pw_frame)
                        if not frame_set:
                            del self._page_frames[page_id]
            except TypeError:
                pass

    def handle_page_close(self, page_id: str):
        with self.lock:
            frames = self._page_frames.pop(page_id, None)
            if frames:
                for frame in list(frames):
                    self._mapping.pop(frame, None)
                    self._frame_to_page.pop(frame, None)

    def get_cdp_frame_id(self, pw_frame):
        if not pw_frame:
            return None
        with self.lock:
            try:
                return self._mapping.get(pw_frame) or "unknown"
            except TypeError:
                return "unknown"
class NetworkRecorder:
    def __init__(
        self,
        storage: StorageManager,
        gui_queue: Optional[queue.Queue] = None,
        cfg: Optional[AppConfig] = None,
        drain_timeout: float = 5.0,
        failure_group_window_sec: float = 2.0,
        persistence_worker: Optional[PersistenceWorker] = None,
        cdp_only_grace_sec: float = 5.0,
    ):
        self.storage = storage
        self.gui_queue = gui_queue
        self.cfg = cfg if cfg is not None else config
        self.drain_timeout = drain_timeout
        self.failure_group_window_sec = failure_group_window_sec
        self.cdp_only_grace_sec = cdp_only_grace_sec
        self.seq_counter = 0
        self.lock = threading.RLock()
        self._state: CaptureState = CaptureState.IDLE
        self.frame_registry = FrameRegistry()
        self._pw_req_ids: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()
        self._pw_id_counter: int = 0

        if persistence_worker is not None:
            self.persistence_worker: Optional[PersistenceWorker] = persistence_worker
        elif storage is not None:
            self.persistence_worker = PersistenceWorker(storage, cfg=self.cfg)
            self.persistence_worker.start()
        else:
            self.persistence_worker = None

        # -------------------------------------------------------------------
        # State-machine maps
        # -------------------------------------------------------------------

        # CDP-only pending: requestId -> PendingCDPRecord
        # Populated by attach_cdp_request. Never enriched with Playwright data.
        self.pending_cdp: Dict[str, PendingCDPRecord] = {}

        # Playwright-only pending: pw_id -> PendingPWRecord
        # Populated by handle_request. No CDP requestId assigned.
        self.pending_pw: Dict[str, PendingPWRecord] = {}

        # CDP timing fingerprint -> list of requestIds that produced that fingerprint.
        # Populated by attach_cdp_response. Consumed at correlation time.
        self.cdp_timing_fps: Dict[str, List[str]] = defaultdict(list)

        # In-flight correlated transactions (CDP_CORRELATED state).
        # Keyed by CDP requestId. Populated by handle_response after fingerprint match.
        # Consumed by handle_request_finished.
        self.active_transactions: Dict[str, TransactionState] = {}

        # After handle_response correlates, record pw_id -> cdp_id so that
        # handle_request_finished can retrieve the transaction without re-doing
        # the fingerprint lookup.
        self.pw_to_active: Dict[str, str] = {}

        # Bounded FIFO set of recently finalized pw_ids so a late duplicate
        # handle_response() after requestfinished/requestfailed cannot match a
        # second identical CDP record and orphan an active transaction.
        self._max_finalized_pw_ids: int = 4096
        self._finalized_pw_ids: Dict[str, None] = {}

        # CDP encodedDataLength keyed by CDP requestId (keeps TransactionState clean)
        self._cdp_encoded_lengths: Dict[str, int] = {}

        # Sequence numbers with an accepted stage_resource task in flight
        self._staged_body_seqs: set = set()

        # Response body byte sizes captured on read so GUIEvent(COMPLETED) shows Size
        self._response_body_sizes: Dict[int, int] = {}

        # Count of popped transactions / page-close flushes currently finalizing off-lock
        self._inflight_submissions: int = 0

        # Navigation correlation: CDP loaderId -> sequence number of document request
        self.loader_to_seq: Dict[str, int] = {}

        # WebSocket state (O(1) per connection — ws_state.frames always stays [])
        self.active_websockets: Dict[str, WebSocketState] = {}

        # Recorded hostnames (for scoping exported context cookies)
        self.recorded_hosts: set = set()

        # Recent failure ring buffer (populated by Task 2 _assign_failure_group)
        self._recent_failures: deque = deque(maxlen=256)

        # Separate oversize WS frame drop counter so worker metrics + oversize don't double-count
        self._oversize_ws_frames: int = 0
        self._oversize_response_bodies: int = 0

        # Hop-aware CDP extraInfo correlation state (NET-03); pending_cdp stays keyed by request_id
        self._max_pending_extra_info: int = _MAX_PENDING_EXTRA_INFO
        self._cdp_cur_hop: Dict[str, int] = {}
        self._cdp_extra_req_cursor: Dict[str, int] = {}
        self._cdp_extra_resp_cursor: Dict[str, int] = {}
        self._pending_extra_req: Dict[Tuple[str, int], dict] = {}
        self._pending_extra_resp: Dict[Tuple[str, int], dict] = {}
        self._active_hop_index: Dict[str, int] = {}

        # -------------------------------------------------------------------
        # Instrumentation counters (readable by tests)
        # -------------------------------------------------------------------
        self.counters: Dict[str, int] = {
            # By construction, speculative_assignments stays 0.
            "speculative_assignments": 0,
            # Non-zero would mean a correlation was overwritten after assignment.
            "correlation_corrections": 0,
            # Non-zero would mean identity changed after enrichment was written.
            "post_correlation_identity_changes": 0,
            # Non-zero means Playwright data was attached before fingerprint proof.
            "premature_enrichments": 0,
            # Non-zero means _finalize_txn was called on an already-finalized txn.
            "duplicate_finalizations": 0,
            # Non-zero means request id vs response echo id mismatch detected.
            "cross_wired": 0,
            # Non-zero means multiple CDP requests produced an identical timing fingerprint.
            "fingerprint_collisions": 0,
            "fp_duplicate_registrations": 0,
            # Phase 3 resource & queue drop counters
            "dropped_ui_events": 0,
            "dropped_request_bodies": 0,
            "dropped_ws_frames": 0,
            "dropped_bodies": 0,
        }

    # -----------------------------------------------------------------------
    # Lifecycle control & worker helpers
    # -----------------------------------------------------------------------

    @property
    def ui_event_queue(self) -> Optional[queue.Queue]:
        return self.gui_queue

    @property
    def dropped_ui_events(self) -> int:
        with self.lock:
            return self.counters["dropped_ui_events"]

    def _emit_ui_event(self, event_factory) -> None:
        """Emit a UI event onto the bounded ui_event_queue (None = zero-alloc null sink)."""
        q = self.gui_queue
        if q is None:
            return
        ev = event_factory()
        for attempt in range(2):
            try:
                q.put_nowait(ev)
                return
            except queue.Full:
                evicted = False
                if attempt == 0:
                    try:
                        q.get_nowait()
                        evicted = True
                    except queue.Empty:
                        pass
                if evicted or attempt == 1:
                    with self.lock:
                        self.counters["dropped_ui_events"] += 1

    def submit_storage_task(
        self,
        task: WriteTask,
        *,
        block_timeout: Optional[float] = None,
        record_drop: bool = True,
    ) -> SubmitResult:
        """Submit a storage write task onto the single-consumer PersistenceWorker."""
        with self.lock:
            worker = self.persistence_worker
            storage = self.storage
        if worker is None:
            if storage is not None and task.required:
                storage.record_write_failure(
                    f"PersistenceWorker unavailable for task {task.kind}",
                    path=task.kind,
                    required=True,
                )
            return SubmitResult(accepted=False, reason="CLOSED")
        if record_drop:
            return worker.submit(task, block_timeout=block_timeout)
        return worker.submit(task, block_timeout=block_timeout, record_drop=False)

    def flush_persistence(self, timeout: float = 10.0) -> bool:
        """Flush all previously queued tasks on PersistenceWorker."""
        with self.lock:
            worker = self.persistence_worker
            storage = self.storage
        if worker is None:
            if storage is None:
                return True
            return storage.flush_handles().ok
        return worker.flush(timeout=timeout)

    @property
    def state(self) -> CaptureState:
        with self.lock:
            return self._state

    @property
    def recording(self) -> bool:
        with self.lock:
            return self._state == CaptureState.RECORDING

    def can_admit_new(self) -> bool:
        with self.lock:
            return self._state == CaptureState.RECORDING

    def get_pw_request_id(self, request) -> str:
        with self.lock:
            existing = self._pw_req_ids.get(request)
            if existing is not None:
                return existing
            self._pw_id_counter += 1
            pw_id = f"pw-{self._pw_id_counter:06d}"
            self._pw_req_ids[request] = pw_id
            return pw_id

    def _lookup_pw_request_id(self, request) -> Optional[str]:
        with self.lock:
            try:
                return self._pw_req_ids.get(request)
            except TypeError:
                return None

    def _mark_pw_finalized(self, pw_id: str) -> None:
        """Record a finalized pw_id (bounded FIFO) while holding self.lock."""
        if pw_id in self._finalized_pw_ids:
            return
        if len(self._finalized_pw_ids) >= self._max_finalized_pw_ids:
            del self._finalized_pw_ids[next(iter(self._finalized_pw_ids))]
        self._finalized_pw_ids[pw_id] = None

    def get_next_seq(self):
        with self.lock:
            self.seq_counter += 1
            return self.seq_counter

    def start_recording(self):
        with self.lock:
            if self._state == CaptureState.SEALED:
                raise RuntimeError(
                    "Cannot start_recording() on a SEALED NetworkRecorder; call prepare_next_session(new_storage) first."
                )
            if self._state == CaptureState.DRAINING:
                raise RuntimeError(
                    "Cannot start_recording() while NetworkRecorder is DRAINING."
                )
            if self._state == CaptureState.RECORDING:
                return
            self.loader_to_seq.clear()
            self.recorded_hosts.clear()
            self._state = CaptureState.RECORDING

    def begin_drain(self) -> bool:
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return False
            self._state = CaptureState.DRAINING
            return True

    def wait_for_inflight(self, timeout: Optional[float] = None) -> bool:
        wait_limit = self.drain_timeout if timeout is None else timeout
        start_wait = time.monotonic()
        while True:
            with self.lock:
                if (
                    not self.active_transactions
                    and not self.pending_cdp
                    and not self.pending_pw
                    and self._inflight_submissions == 0
                ):
                    return True
            remaining = wait_limit - (time.monotonic() - start_wait)
            if remaining <= 0:
                return False
            time.sleep(min(0.05, remaining))

    def seal_and_flush(self) -> None:
        tasks_to_submit: List[WriteTask] = []
        with self.lock:
            if self._state == CaptureState.SEALED:
                return
            self._state = CaptureState.SEALED
            logger.info("Sealing recording. Flushing pending records...")
            worker = self.persistence_worker
            storage = self.storage

            # Flush in-flight CDP_CORRELATED transactions (requestfinished never arrived)
            for txn in list(self.active_transactions.values()):
                if not txn.finalized:
                    if (
                        txn.body_status == BodyStatus.PENDING.value
                        and txn.sequence not in self._staged_body_seqs
                    ):
                        txn.body_status = BodyStatus.UNAVAILABLE.value
                    txn.error = "INCOMPLETE (Recording stopped before requestfinished)"
                    txn.completed = True
                    txn.completion_time = datetime.now().isoformat()
                    txn.finalized = True
                    self._staged_body_seqs.discard(txn.sequence)
                    self._response_body_sizes.pop(txn.sequence, None)
                    if storage:
                        snap = _snapshot_txn(txn)
                        tasks_to_submit.append(
                            WriteTask(
                                kind="finalize_transaction",
                                payload=snap,
                                estimated_bytes=1024,
                                required=True,
                                seq=snap.sequence,
                            )
                        )
            self.active_transactions.clear()
            self.pw_to_active.clear()

            # Flush remaining CDP-only orphans (no Playwright counterpart / no timing proof)
            for request_id, cdp_rec in list(self.pending_cdp.items()):
                if cdp_rec.loading_finished:
                    txn = self._build_cdp_only_txn(cdp_rec, finalized=True)
                    if txn.url:
                        host = urlparse(txn.url).hostname
                        if host:
                            self.recorded_hosts.add(host.lower())
                else:
                    txn = TransactionState(
                        id=request_id,
                        sequence=cdp_rec.sequence,
                        url=cdp_rec.url,
                        method=cdp_rec.method,
                        request_headers=dict(cdp_rec.request_headers) if cdp_rec.request_headers else {},
                        request_time=cdp_rec.request_time,
                        resource_type=cdp_rec.resource_type,
                        page_id=cdp_rec.page_id,
                        frame_id=cdp_rec.frame_id,
                        frame_url="",
                        initiator=copy.deepcopy(cdp_rec.initiator) if cdp_rec.initiator is not None else None,
                        tls_security_details=(
                            copy.deepcopy(cdp_rec.tls_security_details)
                            if cdp_rec.tls_security_details is not None
                            else None
                        ),
                        extra_request_headers=(
                            dict(cdp_rec.extra_request_headers)
                            if cdp_rec.extra_request_headers
                            else {}
                        ),
                        extra_response_headers=(
                            dict(cdp_rec.extra_response_headers)
                            if cdp_rec.extra_response_headers
                            else {}
                        ),
                        extra_response_status_code=cdp_rec.extra_response_status_code,
                        extra_response_headers_text=cdp_rec.extra_response_headers_text,
                        extra_request_metadata=(
                            copy.deepcopy(cdp_rec.extra_request_metadata)
                            if cdp_rec.extra_request_metadata is not None
                            else None
                        ),
                        extra_response_metadata=(
                            copy.deepcopy(cdp_rec.extra_response_metadata)
                            if cdp_rec.extra_response_metadata is not None
                            else None
                        ),
                        response_provenance=_merge_redirect_hops(
                            cdp_rec.response_provenance, cdp_rec.redirect_hops
                        ),
                        error="INCOMPLETE (CDP-only: no Playwright event observed)",
                        completed=True,
                        completion_time=datetime.now().isoformat(),
                        correlation_state="FINALIZED",
                        finalized=True,
                        schema_version=SCHEMA_VERSION,
                        body_status=BodyStatus.UNAVAILABLE.value,
                    )
                if storage:
                    tasks_to_submit.append(
                        WriteTask(
                            kind="finalize_transaction",
                            payload=txn,
                            estimated_bytes=1024,
                            required=True,
                            seq=txn.sequence,
                        )
                    )
            self.pending_cdp.clear()

            # Flush remaining Playwright-only orphans (no CDP fingerprint observed)
            for pw_id, pw_rec in list(self.pending_pw.items()):
                self.seq_counter += 1
                txn = TransactionState(
                    id=pw_id if str(pw_id).startswith("pw-") else f"pw-{pw_id}",
                    sequence=self.seq_counter,
                    url=pw_rec.url,
                    method=pw_rec.method,
                    request_headers=dict(pw_rec.request_headers) if pw_rec.request_headers else {},
                    request_time=pw_rec.request_time,
                    resource_type=pw_rec.resource_type,
                    page_id=pw_rec.page_id,
                    frame_id=self.frame_registry.get_cdp_frame_id(pw_rec.pw_frame) if getattr(pw_rec, "pw_frame", None) else "unknown",
                    frame_url=pw_rec.frame_url,
                    post_data=pw_rec.post_data,
                    post_data_file=pw_rec.post_data_file,
                    post_data_truncated=pw_rec.post_data_truncated,
                    request_body_status=pw_rec.request_body_status,
                    post_data_sha256=pw_rec.post_data_sha256,
                    request_cookies=[
                        dict(c) if isinstance(c, dict) else c for c in (pw_rec.request_cookies or [])
                    ],
                    error="INCOMPLETE (Playwright-only: no CDP fingerprint observed)",
                    completed=True,
                    completion_time=datetime.now().isoformat(),
                    correlation_state="FINALIZED",
                    finalized=True,
                    schema_version=SCHEMA_VERSION,
                    body_status=BodyStatus.UNAVAILABLE.value,
                )
                if storage:
                    tasks_to_submit.append(
                        WriteTask(
                            kind="finalize_transaction",
                            payload=txn,
                            estimated_bytes=1024,
                            required=True,
                            seq=txn.sequence,
                        )
                    )
            self.pending_pw.clear()

            # Clear per-session caches after flushing; preserve frame_registry (REC-12)
            self.cdp_timing_fps.clear()
            self.loader_to_seq.clear()
            self.recorded_hosts.clear()
            self._finalized_pw_ids.clear()
            self._cdp_encoded_lengths.clear()
            self._staged_body_seqs.clear()
            self._response_body_sizes.clear()
            self._cdp_cur_hop.clear()
            self._cdp_extra_req_cursor.clear()
            self._cdp_extra_resp_cursor.clear()
            self._pending_extra_req.clear()
            self._pending_extra_resp.clear()
            self._active_hop_index.clear()

            # Finalize open websockets (immutable snapshots, off-lock submission)
            for ws_id, ws_state in list(self.active_websockets.items()):
                if ws_state.status == "OPEN":
                    ws_state.status = "OPEN_AT_CAPTURE_END"
                    if storage:
                        tasks_to_submit.append(
                            WriteTask(
                                kind="ws_state",
                                payload=_snapshot_ws_state(ws_state),
                                estimated_bytes=512,
                                required=True,
                            )
                        )
            self.active_websockets.clear()

            dropped_ui = self.counters["dropped_ui_events"]
            dropped_req = self.counters["dropped_request_bodies"]
            oversize_ws = self._oversize_ws_frames
            oversize_bodies = self._oversize_response_bodies

        # Strictly outside self.lock: submit snapshots and drain PersistenceWorker.
        if worker is not None:
            for task in tasks_to_submit:
                worker.submit(task)
            worker.drain_and_stop(timeout=30.0)
            if storage is not None:
                worker_metrics = worker.get_metrics()
                merged_metrics = dict(worker_metrics)
                merged_metrics["dropped_ui_events"] = dropped_ui
                merged_metrics["dropped_request_bodies"] = dropped_req
                merged_metrics["dropped_bodies"] = (
                    worker_metrics.get("dropped_bodies", 0) + oversize_bodies
                )
                merged_metrics["dropped_ws_frames"] = (
                    worker_metrics.get("dropped_ws_frames", 0) + oversize_ws
                )
                storage.update_runtime_metrics(merged_metrics)
        elif storage is not None:
            storage.update_runtime_metrics({
                "dropped_ui_events": dropped_ui,
                "dropped_request_bodies": dropped_req,
                "dropped_bodies": oversize_bodies,
                "dropped_ws_frames": oversize_ws,
            })

    def prepare_next_session(self, new_storage: StorageManager) -> None:
        with self.lock:
            if self._state not in (CaptureState.IDLE, CaptureState.SEALED):
                raise RuntimeError(
                    f"Cannot prepare_next_session() from state {self._state.value}; seal first."
                )
            prev_worker = self.persistence_worker

        # Stop previous worker strictly outside self.lock to prevent deadlock.
        if prev_worker is not None and prev_worker.is_alive():
            prev_worker.drain_and_stop(timeout=30.0)

        new_worker: Optional[PersistenceWorker] = None
        if new_storage is not None:
            new_worker = PersistenceWorker(new_storage, cfg=self.cfg)
            new_worker.start()

        bad_state: Optional[str] = None
        with self.lock:
            if self._state not in (CaptureState.IDLE, CaptureState.SEALED):
                bad_state = self._state.value
            else:
                self.storage = new_storage
                self.persistence_worker = new_worker
                self.seq_counter = 0
                self._pw_id_counter = 0
                self._pw_req_ids = weakref.WeakKeyDictionary()
                self.pending_cdp.clear()
                self.pending_pw.clear()
                self.cdp_timing_fps.clear()
                self.active_transactions.clear()
                self.pw_to_active.clear()
                self._finalized_pw_ids.clear()
                self._cdp_encoded_lengths.clear()
                self._staged_body_seqs.clear()
                self._response_body_sizes.clear()
                self._cdp_cur_hop.clear()
                self._cdp_extra_req_cursor.clear()
                self._cdp_extra_resp_cursor.clear()
                self._pending_extra_req.clear()
                self._pending_extra_resp.clear()
                self._active_hop_index.clear()
                self._inflight_submissions = 0
                self.loader_to_seq.clear()
                self.active_websockets.clear()
                self.recorded_hosts.clear()
                self._recent_failures.clear()
                self._oversize_ws_frames = 0
                self._oversize_response_bodies = 0
                for key in self.counters:
                    self.counters[key] = 0
                # Preserve live self.frame_registry across Stop -> Start on same browser (REC-12)
                self._state = CaptureState.IDLE
        if bad_state is not None:
            if new_worker is not None:
                new_worker.drain_and_stop(timeout=5.0)
            raise RuntimeError(
                f"Cannot prepare_next_session() from state {bad_state}; seal first."
            )

    
    def handle_page_close(self, page_id: str):
        tasks_to_submit: List[WriteTask] = []
        ui_completed_txns: List[TransactionState] = []
        with self.lock:
            storage = self.storage
            # Clean up pending CDP requests (preserve completed CDP-only records)
            for req_id, rec in list(self.pending_cdp.items()):
                if rec.page_id == page_id:
                    del self.pending_cdp[req_id]
                    self._cdp_encoded_lengths.pop(req_id, None)
                    self._remove_cdp_fp_locked(rec)
                    self._cleanup_cdp_hop_state_locked(req_id)
                    if rec.loading_finished:
                        txn = self._build_cdp_only_txn(rec, finalized=True)
                        if txn.url:
                            host = urlparse(txn.url).hostname
                            if host:
                                self.recorded_hosts.add(host.lower())
                        if storage:
                            tasks_to_submit.append(
                                WriteTask(
                                    kind="finalize_transaction",
                                    payload=txn,
                                    estimated_bytes=1024,
                                    required=True,
                                    seq=txn.sequence,
                                )
                            )
                        if self.gui_queue is not None:
                            ui_completed_txns.append(txn)

            # Clean up active correlated transactions belonging to the closed page
            for cdp_id, txn in list(self.active_transactions.items()):
                if txn.page_id == page_id:
                    del self.active_transactions[cdp_id]
                    self._cdp_encoded_lengths.pop(cdp_id, None)
                    self._active_hop_index.pop(cdp_id, None)
                    self._cleanup_cdp_hop_state_locked(cdp_id)
                    for mapped_pw_id, mapped_cdp_id in list(self.pw_to_active.items()):
                        if mapped_cdp_id == cdp_id:
                            del self.pw_to_active[mapped_pw_id]
                    if not txn.finalized:
                        if (
                            txn.body_status == BodyStatus.PENDING.value
                            and txn.sequence not in self._staged_body_seqs
                        ):
                            txn.body_status = BodyStatus.UNAVAILABLE.value
                        txn.error = "INCOMPLETE (Page Closed)"
                        txn.completed = True
                        txn.completion_time = datetime.now().isoformat()
                        txn.finalized = True
                        self._staged_body_seqs.discard(txn.sequence)
                        self._response_body_sizes.pop(txn.sequence, None)
                        if storage:
                            snap = _snapshot_txn(txn)
                            tasks_to_submit.append(
                                WriteTask(
                                    kind="finalize_transaction",
                                    payload=snap,
                                    estimated_bytes=1024,
                                    required=True,
                                    seq=snap.sequence,
                                )
                            )

            # Clean up pending Playwright requests belonging to the closed page
            for pw_id, pw_rec in list(self.pending_pw.items()):
                if pw_rec.page_id == page_id:
                    del self.pending_pw[pw_id]
                    self.pw_to_active.pop(pw_id, None)
                    
            # Clean up active websockets
            for ws_id, ws_state in list(self.active_websockets.items()):
                if ws_state.page_id == page_id:
                    ws_state.status = "CLOSED"
                    ws_state.closed_time = datetime.now().isoformat()
                    ws_state.close_reason = "Page Closed"
                    if storage:
                        tasks_to_submit.append(
                            WriteTask(
                                kind="ws_state",
                                payload=_snapshot_ws_state(ws_state),
                                estimated_bytes=512,
                                required=True,
                            )
                        )
                    del self.active_websockets[ws_id]
            self.frame_registry.handle_page_close(page_id)
            if tasks_to_submit:
                self._inflight_submissions += 1

        if tasks_to_submit:
            try:
                for task in tasks_to_submit:
                    self.submit_storage_task(task)
            finally:
                with self.lock:
                    self._inflight_submissions = max(0, self._inflight_submissions - 1)
        for txn_snap in ui_completed_txns:
            self._emit_ui_event(
                lambda s=txn_snap: GUIEvent(type="COMPLETED", transaction=s)
            )

    def stop_recording(
        self,
        drain_timeout: Optional[float] = None,
        finalize_storage: bool = True,
    ) -> Optional[SessionFinalizeResult]:
        if self.begin_drain():
            self.wait_for_inflight(drain_timeout)
        self.seal_and_flush()
        if finalize_storage and self.storage:
            return self.storage.finalize()
        return None

    # -----------------------------------------------------------------------
    # CDP event handlers
    # -----------------------------------------------------------------------

    def _put_pending_extra_locked(
        self,
        buf: Dict[Tuple[str, int], dict],
        key: Tuple[str, int],
        event: dict,
    ) -> None:
        if self._max_pending_extra_info <= 0:
            return
        if key not in buf:
            while len(buf) >= self._max_pending_extra_info:
                del buf[next(iter(buf))]
        buf[key] = event

    def _apply_extra_req_to_target_locked(self, target: Any, event: dict) -> None:
        raw_headers = event.get("headers")
        target.extra_request_headers = (
            dict(raw_headers) if isinstance(raw_headers, dict) else {}
        )
        meta = _build_extra_request_metadata(event)
        if meta is not None:
            target.extra_request_metadata = meta

    def _apply_extra_resp_to_target_locked(self, target: Any, event: dict) -> None:
        raw_headers = event.get("headers")
        headers = dict(raw_headers) if isinstance(raw_headers, dict) else {}
        target.extra_response_headers = headers
        if event.get("statusCode") is not None:
            target.extra_response_status_code = event.get("statusCode")
        if event.get("headersText") is not None:
            target.extra_response_headers_text = event.get("headersText")
        meta = _build_extra_response_metadata(event, headers)
        if meta is not None:
            target.extra_response_metadata = meta

    def _cleanup_cdp_hop_state_locked(self, request_id: str) -> None:
        if request_id not in self.pending_cdp and request_id not in self.active_transactions:
            self._active_hop_index.pop(request_id, None)
            self._cdp_cur_hop.pop(request_id, None)
            self._cdp_extra_req_cursor.pop(request_id, None)
            self._cdp_extra_resp_cursor.pop(request_id, None)

    def attach_cdp_request_extra_info(self, event: dict) -> None:
        """Correlate CDP Network.requestWillBeSentExtraInfo by (requestId, hop_index)."""
        if not isinstance(event, dict):
            return
        request_id = event.get("requestId")
        if not request_id:
            return
        with self.lock:
            if self._state not in (CaptureState.RECORDING, CaptureState.DRAINING):
                return
            hop = self._cdp_extra_req_cursor.get(request_id, 0)
            self._cdp_extra_req_cursor[request_id] = hop + 1
            if (
                request_id in self.active_transactions
                and self._active_hop_index.get(request_id) == hop
            ):
                self._apply_extra_req_to_target_locked(
                    self.active_transactions[request_id], event
                )
            elif (
                request_id in self.pending_cdp
                and self.pending_cdp[request_id].hop_index == hop
            ):
                self._apply_extra_req_to_target_locked(
                    self.pending_cdp[request_id], event
                )
            else:
                self._put_pending_extra_locked(
                    self._pending_extra_req, (request_id, hop), event
                )

    def attach_cdp_response_extra_info(self, event: dict) -> None:
        """Correlate CDP Network.responseReceivedExtraInfo by (requestId, hop_index)."""
        if not isinstance(event, dict):
            return
        request_id = event.get("requestId")
        if not request_id:
            return
        with self.lock:
            if self._state not in (CaptureState.RECORDING, CaptureState.DRAINING):
                return
            hop = self._cdp_extra_resp_cursor.get(request_id, 0)
            self._cdp_extra_resp_cursor[request_id] = hop + 1
            if (
                request_id in self.active_transactions
                and self._active_hop_index.get(request_id) == hop
            ):
                self._apply_extra_resp_to_target_locked(
                    self.active_transactions[request_id], event
                )
            elif (
                request_id in self.pending_cdp
                and self.pending_cdp[request_id].hop_index == hop
            ):
                self._apply_extra_resp_to_target_locked(
                    self.pending_cdp[request_id], event
                )
            else:
                self._put_pending_extra_locked(
                    self._pending_extra_resp, (request_id, hop), event
                )

    def attach_cdp_request(self, url: str, method: str, request_id: str,
                           initiator: dict, event: dict, page_id: str):
        """
        Called when CDP Network.requestWillBeSent fires.

        Creates a PendingCDPRecord. Does NOT associate with any Playwright
        Request. Does NOT perform FIFO queue lookup. Does NOT enrich with
        post_data, cookies, or Playwright-side headers.
        """
        if not self.can_admit_new():
            return
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            self.seq_counter += 1
            seq = self.seq_counter
            ts = datetime.now().isoformat()
            req_data = event.get("request", {})
            loader_id = event.get("loaderId")
            redirect_resp = event.get("redirectResponse")
            is_redirect = isinstance(redirect_resp, dict)

            archived_hops: List[Dict[str, Any]] = []
            if is_redirect:
                prev_rec = self.pending_cdp.get(request_id)
                hop = self._cdp_cur_hop.get(request_id, 0) + 1
                if prev_rec is not None:
                    self._remove_cdp_fp_locked(prev_rec)
                    redir_headers = (
                        dict(redirect_resp["headers"])
                        if isinstance(redirect_resp.get("headers"), dict)
                        else dict(prev_rec.response_headers)
                        if prev_rec.response_headers
                        else {}
                    )
                    location = None
                    for hk, hv in redir_headers.items():
                        if isinstance(hk, str) and hk.lower() == "location":
                            location = hv
                            break
                    hop_entry: Dict[str, Any] = {
                        "hop_index": prev_rec.hop_index,
                        "url": prev_rec.url,
                        "status": redirect_resp.get("status", prev_rec.response_status),
                        "response_headers": redir_headers,
                    }
                    if location is not None:
                        hop_entry["location"] = location
                    if prev_rec.extra_response_headers:
                        hop_entry["extra_response_headers"] = dict(
                            prev_rec.extra_response_headers
                        )
                    if prev_rec.extra_response_status_code is not None:
                        hop_entry["extra_response_status_code"] = (
                            prev_rec.extra_response_status_code
                        )
                    if (
                        isinstance(prev_rec.extra_response_metadata, dict)
                        and prev_rec.extra_response_metadata.get("set_cookie_list")
                    ):
                        hop_entry["set_cookie_list"] = list(
                            prev_rec.extra_response_metadata["set_cookie_list"]
                        )
                    archived_hops = list(prev_rec.redirect_hops) + [hop_entry]
                    if event.get("redirectHasExtraInfo") is False:
                        if self._cdp_extra_resp_cursor.get(request_id, 0) < hop:
                            self._cdp_extra_resp_cursor[request_id] = hop
                        if (
                            self._cdp_extra_req_cursor.get(request_id, 0) < hop
                            and not prev_rec.extra_request_headers
                        ):
                            self._cdp_extra_req_cursor[request_id] = hop
                elif event.get("redirectHasExtraInfo") is False:
                    if self._cdp_extra_resp_cursor.get(request_id, 0) < hop:
                        self._cdp_extra_resp_cursor[request_id] = hop
                    if self._cdp_extra_req_cursor.get(request_id, 0) < hop:
                        self._cdp_extra_req_cursor[request_id] = hop
            else:
                hop = self._cdp_cur_hop.get(request_id, 0)

            self._cdp_cur_hop[request_id] = hop

            record = PendingCDPRecord(
                request_id=request_id,
                sequence=seq,
                url=url,
                method=method,
                request_headers=req_data.get("headers", {}),
                initiator=initiator,
                resource_type=event.get("type", "Fetch"),
                page_id=page_id,
                frame_id=event.get('frameId', 'unknown'),
                fp=None,
                request_time=ts,
                loader_id=loader_id,
                hop_index=hop,
                redirect_hops=archived_hops,
            )
            self.pending_cdp[request_id] = record

            orphan_req = self._pending_extra_req.pop((request_id, hop), None)
            if orphan_req is not None:
                self._apply_extra_req_to_target_locked(record, orphan_req)
            orphan_resp = self._pending_extra_resp.pop((request_id, hop), None)
            if orphan_resp is not None:
                self._apply_extra_resp_to_target_locked(record, orphan_resp)

            # Navigation correlation bookkeeping (unchanged behaviour)
            if loader_id and event.get("type") == "Document":
                self.loader_to_seq[loader_id] = seq

            # Emit a GUI STARTED event with partial CDP data so the UI shows activity.
            # This transaction object is ephemeral — it is not persisted.
            # Zero allocation when gui_queue is None (CLI null sink).
            should_emit = self.gui_queue is not None
            if should_emit:
                req_headers_copy = dict(record.request_headers) if record.request_headers else {}
                res_type = record.resource_type
                frame_id = record.frame_id
                init_copy = copy.deepcopy(initiator) if initiator is not None else None

        if should_emit:
            self._emit_ui_event(
                lambda: GUIEvent(
                    type="STARTED",
                    transaction=TransactionState(
                        id=request_id,
                        sequence=seq,
                        url=url,
                        method=method,
                        request_headers=req_headers_copy,
                        request_time=ts,
                        resource_type=res_type,
                        page_id=page_id,
                        frame_id=frame_id,
                        frame_url="",
                        initiator=init_copy,
                        correlation_state="PENDING_CDP",
                    ),
                )
            )

    
    def _match_cdp_by_fingerprint(
        self, fp: str, url: str, method: str, page_id: str
    ) -> Tuple[str, Optional[str], List[int]]:
        """Match a CDP pending record inside fp bucket by (url, method, page_id).

        Caller MUST hold self.lock. Does not mutate the bucket on NONE or AMBIGUOUS.
        """
        bucket = self.cdp_timing_fps.get(fp)
        if not bucket:
            return ("NONE", None, [])
        method_upper = (method or "").upper()
        matches: List[str] = []
        for cid in bucket:
            rec = self.pending_cdp.get(cid)
            if rec is None:
                continue
            if (
                rec.url == url
                and (rec.method or "").upper() == method_upper
                and rec.page_id == page_id
            ):
                matches.append(cid)
        if not matches:
            return ("NONE", None, [])
        if len(matches) > 1:
            self.counters["fingerprint_collisions"] += 1
            seqs = [self.pending_cdp[cid].sequence for cid in matches]
            return ("AMBIGUOUS", None, seqs)
        chosen = matches[0]
        bucket.remove(chosen)
        if not bucket:
            del self.cdp_timing_fps[fp]
        return ("MATCH", chosen, [])

    def _assign_failure_group(
        self,
        page_id: str,
        method: str,
        url: str,
        source_kind: str,
        seq: int,
    ) -> Tuple[str, bool]:
        """Link opposite-source failures 1:1 within (page_id, method, norm_url, window).

        Caller MUST hold self.lock.
        """
        now = time.monotonic()
        norm_url = (url or "").split("#", 1)[0]
        method_upper = (method or "").upper()
        opposite = "PW" if source_kind == "CDP" else "CDP"
        candidates = [
            entry
            for entry in self._recent_failures
            if not entry.paired
            and entry.source_kind == opposite
            and entry.page_id == page_id
            and entry.method == method_upper
            and entry.norm_url == norm_url
            and (now - entry.monotonic_ts) <= self.failure_group_window_sec
        ]
        if not candidates:
            gid = f"fg-{seq:06d}"
            self._recent_failures.append(
                _FailureEntry(
                    monotonic_ts=now,
                    page_id=page_id,
                    method=method_upper,
                    norm_url=norm_url,
                    failure_group_id=gid,
                    source_kind=source_kind,
                    paired=False,
                )
            )
            return (gid, False)
        if len(candidates) == 1:
            match = candidates[0]
            match.paired = True
            return (match.failure_group_id, False)
        earliest = candidates[0]
        earliest.paired = True
        return (earliest.failure_group_id, True)

    def _submit_request_body(
        self,
        pw_id: str,
        raw_post_bytes: bytes,
    ) -> Tuple[Optional[str], bool, Optional[str]]:
        """Submit a raw request body to PersistenceWorker using a predicted path.

        Returns (post_data_file, post_data_truncated, request_body_status).
        """
        if not self.storage:
            return (None, True, BodyStatus.FAILED_WRITE.value)
        rel_path = self.storage.predict_request_body_path(pw_id)
        res = self.submit_storage_task(
            WriteTask(
                kind="request_body",
                payload=(pw_id, raw_post_bytes, rel_path),
                estimated_bytes=len(raw_post_bytes),
                required=False,
            )
        )
        if res.accepted:
            return (rel_path, False, None)
        if res.reason == "TOO_LARGE":
            status = BodyStatus.SKIPPED_TOO_LARGE.value
        else:
            status = BodyStatus.SKIPPED_QUEUE_OVERFLOW.value
        with self.lock:
            self.counters["dropped_bodies"] += 1
            self.counters["dropped_request_bodies"] += 1
            worker = self.persistence_worker
        if worker is not None:
            worker.mark_req_body_status(rel_path, status)
        return (None, True, status)

    def _persist_fallback_request_body(
        self,
        txn: TransactionState,
        pw_id: str,
        raw_post: Optional[bytes],
    ) -> None:
        """Queue raw binary fallback POST body off-lock only after txn admission."""
        if (
            self.cfg.save_request_bodies
            and not txn.post_data
            and not txn.post_data_file
            and not txn.post_data_truncated
            and raw_post
            and self.storage
        ):
            rel_path, truncated, req_status = self._submit_request_body(pw_id, raw_post)
            txn.post_data_file = rel_path
            if truncated:
                txn.post_data_truncated = True
                txn.request_body_status = req_status

    def _finalize_response_body(self, txn: TransactionState, response_obj) -> None:
        """Read (bounded) and enqueue a transaction's response body strictly off-lock."""
        if not self.cfg.save_response_bodies:
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.SKIPPED_DISABLED.value
            return
        if not _should_expect_body(txn.method, txn.status):
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.NOT_APPLICABLE.value
            return
        with self.lock:
            if (
                txn.finalized
                or txn.resource is not None
                or txn.sequence in self._staged_body_seqs
                or txn.body_status in (
                    BodyStatus.SAVED.value,
                    BodyStatus.EMPTY.value,
                    BodyStatus.SKIPPED_TOO_LARGE.value,
                    BodyStatus.SKIPPED_QUEUE_OVERFLOW.value,
                    BodyStatus.FAILED_WRITE.value,
                )
            ):
                return
            enc_len = self._cdp_encoded_lengths.get(txn.id)
            resp_headers = dict(txn.response_headers) if txn.response_headers else {}

        # Tier 1: Preflight cutoffs BEFORE calling response_obj.body()
        max_res_size = int(self.cfg.max_resource_size)
        content_len = _parse_content_length(resp_headers)
        if (content_len is not None and content_len > max_res_size) or (
            enc_len is not None and enc_len > max_res_size
        ):
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.SKIPPED_TOO_LARGE.value
                    self.counters["dropped_bodies"] += 1
                    self._oversize_response_bodies += 1
            return

        if response_obj is None:
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.UNAVAILABLE.value
            return
        try:
            body = response_obj.body()
        except Exception as e:
            logger.debug(f"Response body unavailable for {txn.url}: {e}")
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.UNAVAILABLE.value
            return
        if body == b"":
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.EMPTY.value
            return
        # Tier 2: Post-read cap (guards compressed/chunked responses)
        if len(body) > max_res_size:
            body = None
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.SKIPPED_TOO_LARGE.value
                    self.counters["dropped_bodies"] += 1
                    self._oversize_response_bodies += 1
            return

        if not self.storage:
            with self.lock:
                if not txn.finalized:
                    txn.body_status = BodyStatus.FAILED_WRITE.value
            return

        ext = determine_extension(txn.url, txn.content_type, txn.resource_type)
        # Tier 3: Enqueue onto single-consumer PersistenceWorker (off-lock)
        res = self.submit_storage_task(
            WriteTask(
                kind="stage_resource",
                payload=(txn.sequence, body, ext, txn.content_type),
                estimated_bytes=len(body),
                required=False,
                seq=txn.sequence,
            )
        )
        with self.lock:
            if txn.finalized:
                return
            if res.accepted:
                self._staged_body_seqs.add(txn.sequence)
                self._response_body_sizes[txn.sequence] = len(body)
            elif res.reason == "TOO_LARGE":
                txn.body_status = BodyStatus.SKIPPED_TOO_LARGE.value
                self.counters["dropped_bodies"] += 1
            else:
                txn.body_status = BodyStatus.SKIPPED_QUEUE_OVERFLOW.value
                self.counters["dropped_bodies"] += 1

    def _remove_cdp_fp_locked(self, cdp_rec: PendingCDPRecord) -> None:
        if cdp_rec.fp and cdp_rec.fp in self.cdp_timing_fps:
            bucket = self.cdp_timing_fps[cdp_rec.fp]
            if cdp_rec.request_id in bucket:
                bucket.remove(cdp_rec.request_id)
            if not bucket:
                del self.cdp_timing_fps[cdp_rec.fp]

    def _build_cdp_only_txn(
        self,
        cdp_rec: PendingCDPRecord,
        *,
        finalized: bool = False,
    ) -> TransactionState:
        if (cdp_rec.method or "").upper() == "HEAD":
            body_status = BodyStatus.NOT_APPLICABLE.value
        elif cdp_rec.response_status is None:
            body_status = BodyStatus.UNAVAILABLE.value
        elif not _should_expect_body(cdp_rec.method, cdp_rec.response_status):
            body_status = BodyStatus.NOT_APPLICABLE.value
        else:
            body_status = BodyStatus.UNAVAILABLE.value
        return TransactionState(
            id=cdp_rec.request_id,
            sequence=cdp_rec.sequence,
            url=cdp_rec.url,
            method=cdp_rec.method,
            request_headers=dict(cdp_rec.request_headers) if cdp_rec.request_headers else {},
            request_time=cdp_rec.request_time,
            resource_type=cdp_rec.resource_type,
            page_id=cdp_rec.page_id,
            frame_id=cdp_rec.frame_id,
            frame_url="",
            initiator=copy.deepcopy(cdp_rec.initiator) if cdp_rec.initiator is not None else None,
            response_time=cdp_rec.response_time,
            status=cdp_rec.response_status,
            status_text=cdp_rec.response_status_text,
            response_headers=dict(cdp_rec.response_headers) if cdp_rec.response_headers else {},
            content_type=cdp_rec.content_type or "",
            tls_security_details=(
                copy.deepcopy(cdp_rec.tls_security_details)
                if cdp_rec.tls_security_details is not None
                else None
            ),
            extra_request_headers=(
                dict(cdp_rec.extra_request_headers)
                if cdp_rec.extra_request_headers
                else {}
            ),
            extra_response_headers=(
                dict(cdp_rec.extra_response_headers)
                if cdp_rec.extra_response_headers
                else {}
            ),
            extra_response_status_code=cdp_rec.extra_response_status_code,
            extra_response_headers_text=cdp_rec.extra_response_headers_text,
            extra_request_metadata=(
                copy.deepcopy(cdp_rec.extra_request_metadata)
                if cdp_rec.extra_request_metadata is not None
                else None
            ),
            extra_response_metadata=(
                copy.deepcopy(cdp_rec.extra_response_metadata)
                if cdp_rec.extra_response_metadata is not None
                else None
            ),
            response_provenance=_merge_redirect_hops(
                cdp_rec.response_provenance, cdp_rec.redirect_hops
            ),
            error=None,
            completed=True,
            completion_time=cdp_rec.completion_time or datetime.now().isoformat(),
            finalized=finalized,
            correlation_state="CDP_ONLY_UNCORRELATED",
            schema_version=SCHEMA_VERSION,
            body_status=body_status,
        )

    def reconcile_cdp_only(
        self,
        *,
        now: Optional[float] = None,
        force: bool = False,
        max_batch: int = 256,
        page_id: Optional[str] = None,
    ) -> int:
        """Finalize completed CDP-only pending records past the grace window."""
        now_ts = time.monotonic() if now is None else now
        batch: List[TransactionState] = []
        with self.lock:
            if self._state not in (CaptureState.RECORDING, CaptureState.DRAINING) and not force:
                return 0
            for req_id, cdp_rec in list(self.pending_cdp.items()):
                if not force and len(batch) >= max_batch:
                    break
                if not cdp_rec.loading_finished:
                    continue
                if page_id is not None and cdp_rec.page_id != page_id:
                    continue
                if (
                    not force
                    and (now_ts - (cdp_rec.loading_finished_monotonic or 0.0))
                    < self.cdp_only_grace_sec
                ):
                    continue
                # Defer non-forced reconciliation when an in-flight Playwright record
                # matches (page_id, method, url) so delayed PW callbacks can still
                # correlate instead of splitting into duplicate CDP_ONLY_UNCORRELATED
                # + PLAYWRIGHT_ONLY entries in Replay's FIFO matcher pool (H-03).
                if not force and self.pending_pw:
                    cdp_method = (cdp_rec.method or "").upper()
                    has_matching_pw = any(
                        pw_rec.page_id == cdp_rec.page_id
                        and (pw_rec.method or "").upper() == cdp_method
                        and pw_rec.url == cdp_rec.url
                        for pw_rec in self.pending_pw.values()
                    )
                    if has_matching_pw:
                        continue
                del self.pending_cdp[req_id]
                self._cdp_encoded_lengths.pop(req_id, None)
                self._remove_cdp_fp_locked(cdp_rec)
                self._cleanup_cdp_hop_state_locked(req_id)
                # MUST pass finalized=False because _finalize_txn() skips finalized=True
                # transactions as duplicate_finalizations.
                batch.append(self._build_cdp_only_txn(cdp_rec, finalized=False))
            if batch:
                self._inflight_submissions += len(batch)

        if batch:
            try:
                for txn in batch:
                    self._finalize_txn(txn)
            finally:
                with self.lock:
                    self._inflight_submissions = max(0, self._inflight_submissions - len(batch))
        return len(batch)

    def attach_cdp_loading_finished(
        self,
        request_id: str,
        error: str = None,
        encoded_data_length: Optional[int] = None,
    ):
        if not error:
            if not request_id:
                return
            valid_length: Optional[int] = None
            if (
                encoded_data_length is not None
                and not isinstance(encoded_data_length, bool)
            ):
                try:
                    parsed = int(encoded_data_length)
                    if parsed >= 0:
                        valid_length = parsed
                except (ValueError, TypeError):
                    valid_length = None
            fin_mono = time.monotonic()
            fin_iso = datetime.now().isoformat()
            with self.lock:
                if self._state in (CaptureState.RECORDING, CaptureState.DRAINING):
                    cdp_rec = self.pending_cdp.get(request_id)
                    if cdp_rec is not None:
                        cdp_rec.loading_finished = True
                        cdp_rec.loading_finished_monotonic = fin_mono
                        cdp_rec.completion_time = fin_iso
                        if valid_length is not None:
                            cdp_rec.encoded_data_length = valid_length
                            self._cdp_encoded_lengths[request_id] = valid_length
                    elif valid_length is not None and request_id in self.active_transactions:
                        self._cdp_encoded_lengths[request_id] = valid_length
            return

        txn: Optional[TransactionState] = None
        with self.lock:
            if self._state == CaptureState.RECORDING:
                pass
            elif self._state == CaptureState.DRAINING and request_id in self.pending_cdp:
                pass
            else:
                return
            self._cdp_encoded_lengths.pop(request_id, None)
            cdp_rec = self.pending_cdp.pop(request_id, None)
            self._active_hop_index.pop(request_id, None)
            self._cleanup_cdp_hop_state_locked(request_id)
            if cdp_rec:
                self._remove_cdp_fp_locked(cdp_rec)
                gid, is_amb = self._assign_failure_group(
                    cdp_rec.page_id,
                    cdp_rec.method,
                    cdp_rec.url,
                    "CDP",
                    cdp_rec.sequence,
                )
                txn = TransactionState(
                    id=request_id,
                    sequence=cdp_rec.sequence,
                    url=cdp_rec.url,
                    method=cdp_rec.method,
                    request_headers=dict(cdp_rec.request_headers) if cdp_rec.request_headers else {},
                    request_time=cdp_rec.request_time,
                    resource_type=cdp_rec.resource_type,
                    page_id=cdp_rec.page_id,
                    frame_id=cdp_rec.frame_id,
                    frame_url="",
                    post_data=None,
                    post_data_file=None,
                    request_cookies=[],
                    initiator=copy.deepcopy(cdp_rec.initiator) if cdp_rec.initiator is not None else None,
                    tls_security_details=(
                        copy.deepcopy(cdp_rec.tls_security_details)
                        if cdp_rec.tls_security_details is not None
                        else None
                    ),
                    extra_request_headers=(
                        dict(cdp_rec.extra_request_headers)
                        if cdp_rec.extra_request_headers
                        else {}
                    ),
                    extra_response_headers=(
                        dict(cdp_rec.extra_response_headers)
                        if cdp_rec.extra_response_headers
                        else {}
                    ),
                    extra_response_status_code=cdp_rec.extra_response_status_code,
                    extra_response_headers_text=cdp_rec.extra_response_headers_text,
                    extra_request_metadata=(
                        copy.deepcopy(cdp_rec.extra_request_metadata)
                        if cdp_rec.extra_request_metadata is not None
                        else None
                    ),
                    extra_response_metadata=(
                        copy.deepcopy(cdp_rec.extra_response_metadata)
                        if cdp_rec.extra_response_metadata is not None
                        else None
                    ),
                    response_provenance=_merge_redirect_hops(
                        cdp_rec.response_provenance, cdp_rec.redirect_hops
                    ),
                    error=error,
                    correlation_state="CDP_ONLY_FAILED",
                    schema_version=SCHEMA_VERSION,
                    failure_group_id=gid,
                    failure_ambiguity=is_amb,
                    body_status=BodyStatus.NOT_APPLICABLE.value,
                )
                txn.completed = True
                txn.completion_time = datetime.now().isoformat()
                self._inflight_submissions += 1

        if txn is not None:
            try:
                self._finalize_txn(txn)
            finally:
                with self.lock:
                    self._inflight_submissions = max(0, self._inflight_submissions - 1)

    def attach_cdp_response(self, event: dict):
        """
        Called when CDP Network.responseReceived fires.

        Extracts the server-side timing dictionary from the CDP response and
        stores it keyed by its fingerprint so that handle_response can look
        it up when the Playwright timing values arrive.
        """
        request_id = event.get("requestId")
        resp = event.get("response", {})
        if not request_id:
            return
        raw_headers = resp.get("headers")
        headers = dict(raw_headers) if isinstance(raw_headers, dict) else {}
        content_type = ""
        for hk, hv in headers.items():
            if isinstance(hk, str) and hk.lower() == "content-type":
                content_type = str(hv)
                break
        if not content_type:
            content_type = str(resp.get("mimeType") or "")
        resp_time = datetime.now().isoformat()
        tls_details = _extract_tls_details(resp)
        provenance = _extract_response_provenance(resp)
        t = resp.get("timing")
        fp = compute_cdp_timing_fingerprint(t) if t else None
        with self.lock:
            if self._state not in (CaptureState.RECORDING, CaptureState.DRAINING):
                return
            cdp_rec = self.pending_cdp.get(request_id)
            if cdp_rec is None:
                return
            cdp_rec.response_status = resp.get("status")
            cdp_rec.response_status_text = resp.get("statusText")
            cdp_rec.response_headers = headers
            cdp_rec.content_type = content_type
            cdp_rec.response_time = resp_time
            if tls_details is not None:
                cdp_rec.tls_security_details = tls_details
            if provenance is not None or cdp_rec.redirect_hops:
                cdp_rec.response_provenance = _merge_redirect_hops(
                    provenance if provenance is not None else cdp_rec.response_provenance,
                    cdp_rec.redirect_hops,
                )
            if fp:
                bucket = self.cdp_timing_fps.get(fp)
                if bucket and request_id in bucket:
                    return
                if cdp_rec.fp and cdp_rec.fp != fp:
                    self._remove_cdp_fp_locked(cdp_rec)
                if bucket:
                    self.counters["fp_duplicate_registrations"] += 1
                self.cdp_timing_fps[fp].append(request_id)
                cdp_rec.fp = fp

    # -----------------------------------------------------------------------
    # Playwright event handlers
    # -----------------------------------------------------------------------

    def handle_request(self, request, page_id: str):
        """
        Called when Playwright fires the 'request' event.

        Creates a PendingPWRecord. Does NOT assign a CDP requestId.
        Does NOT perform FIFO queue lookup. Playwright data stays isolated
        until the timing fingerprint proves which CDP requestId it belongs to.
        """
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            pw_id = self.get_pw_request_id(request)
        ts = datetime.now().isoformat()

        # Read bounded request body off-lock on the Playwright thread.
        post_data, raw_post_bytes, post_data_sha256, post_data_truncated = (
            _read_bounded_request_body(request, self.cfg)
        )
        post_data_file = None
        request_body_status: Optional[str] = None
        if post_data_truncated:
            request_body_status = BodyStatus.SKIPPED_TOO_LARGE.value
            with self.lock:
                self.counters["dropped_request_bodies"] += 1
        elif (
            self.cfg.save_request_bodies
            and not post_data
            and raw_post_bytes
            and self.storage
            and self.can_admit_new()
        ):
            post_data_file, req_dropped, req_status = self._submit_request_body(
                pw_id, raw_post_bytes
            )
            if req_dropped:
                post_data_truncated = True
                request_body_status = req_status

        req_headers = dict(request.headers)
        req_frame = request.frame
        req_frame_url = req_frame.url if req_frame else ""
        req_url = request.url
        req_method = request.method
        req_resource_type = request.resource_type

        cookies = []
        cookie_header = req_headers.get("cookie", "")
        if cookie_header:
            cookies = [
                {
                    "name": c.split("=", 1)[0].strip(),
                    "value": c.split("=", 1)[1].strip() if "=" in c else "",
                }
                for c in cookie_header.split(";")
            ]

        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            record = PendingPWRecord(
                pw_id=pw_id,
                page_id=page_id,
                pw_frame=req_frame,
                url=req_url,
                method=req_method,
                request_headers=req_headers,
                resource_type=req_resource_type,
                frame_url=req_frame_url,
                request_cookies=cookies,
                post_data=post_data,
                post_data_file=post_data_file,
                request_time=ts,
                request_obj=request,
                post_data_sha256=post_data_sha256,
                post_data_truncated=post_data_truncated,
                request_body_status=request_body_status,
            )
            self.pending_pw[pw_id] = record

    def handle_response(self, response):
        """
        Called when Playwright fires the 'response' event.

        Attempts timing fingerprint correlation. On exact match:
          - Removes PendingCDPRecord and PendingPWRecord from their maps.
          - Merges them into a TransactionState (CDP_CORRELATED).
          - Stores the merged transaction in active_transactions.
          - Records pw_to_active so handle_request_finished can retrieve it.

        No Playwright data is written to any CDP transaction before this point.
        The merge (or unmatched metadata stash) is atomic under self.lock.

        All Playwright IPC reads occur outside self.lock.
        """
        req = response.request
        with self.lock:
            if self._state == CaptureState.RECORDING:
                pw_id = self.get_pw_request_id(req)
            elif self._state == CaptureState.DRAINING:
                pw_id = self._lookup_pw_request_id(req)
                if pw_id is None or (pw_id not in self.pending_pw and pw_id not in self.pw_to_active):
                    return
            else:
                return
        ts = datetime.now().isoformat()

        # Extract Playwright properties off-lock before acquiring self.lock.
        t = req.timing
        fp = compute_pw_timing_fingerprint(t) if t else None
        resp_headers = dict(response.headers)
        content_type = resp_headers.get("content-type", "")
        resp_status = response.status
        resp_status_text = response.status_text
        req_url_fallback = req.url
        req_method_fallback = req.method
        req_page_id_fallback = self._resolve_page_id(req)

        txn: Optional[TransactionState] = None
        ambiguous_seqs: Optional[List[int]] = None

        with self.lock:
            if self._state == CaptureState.RECORDING:
                pass
            elif self._state == CaptureState.DRAINING and (pw_id in self.pending_pw or pw_id in self.pw_to_active):
                pass
            else:
                return

            if pw_id in self.pw_to_active or pw_id in self._finalized_pw_ids:
                return

            if fp:
                pw_peek = self.pending_pw.get(pw_id)
                req_url = pw_peek.url if pw_peek else req_url_fallback
                req_method = pw_peek.method if pw_peek else req_method_fallback
                req_page_id = pw_peek.page_id if pw_peek else req_page_id_fallback
                match_status, cdp_id, collision_seqs = self._match_cdp_by_fingerprint(
                    fp, req_url, req_method, req_page_id
                )
                if match_status == "AMBIGUOUS":
                    ambiguous_seqs = collision_seqs
                elif match_status == "MATCH" and cdp_id is not None:
                    cdp_rec = self.pending_cdp.pop(cdp_id, None)
                    pw_rec = self.pending_pw.pop(pw_id, None)
                    if cdp_rec and pw_rec and pw_rec.pw_frame and cdp_rec.frame_id:
                        self.frame_registry.map_frame(pw_rec.pw_frame, cdp_rec.frame_id)

                    if cdp_rec:
                        # Merge: Playwright headers supplement CDP headers
                        merged_headers = dict(cdp_rec.request_headers)
                        if pw_rec:
                            merged_headers.update(pw_rec.request_headers)

                        txn = TransactionState(
                            id=cdp_rec.request_id,
                            sequence=cdp_rec.sequence,
                            url=cdp_rec.url,
                            method=cdp_rec.method,
                            request_headers=merged_headers,
                            request_time=cdp_rec.request_time,
                            resource_type=pw_rec.resource_type if pw_rec else cdp_rec.resource_type,
                            page_id=cdp_rec.page_id,
                            frame_id=cdp_rec.frame_id,
                            frame_url=pw_rec.frame_url if pw_rec else "",
                            initiator=copy.deepcopy(cdp_rec.initiator) if cdp_rec.initiator is not None else None,
                            tls_security_details=(
                                copy.deepcopy(cdp_rec.tls_security_details)
                                if cdp_rec.tls_security_details is not None
                                else None
                            ),
                            extra_request_headers=(
                                dict(cdp_rec.extra_request_headers)
                                if cdp_rec.extra_request_headers
                                else {}
                            ),
                            extra_response_headers=(
                                dict(cdp_rec.extra_response_headers)
                                if cdp_rec.extra_response_headers
                                else {}
                            ),
                            extra_response_status_code=cdp_rec.extra_response_status_code,
                            extra_response_headers_text=cdp_rec.extra_response_headers_text,
                            extra_request_metadata=(
                                copy.deepcopy(cdp_rec.extra_request_metadata)
                                if cdp_rec.extra_request_metadata is not None
                                else None
                            ),
                            extra_response_metadata=(
                                copy.deepcopy(cdp_rec.extra_response_metadata)
                                if cdp_rec.extra_response_metadata is not None
                                else None
                            ),
                            response_provenance=_merge_redirect_hops(
                                cdp_rec.response_provenance, cdp_rec.redirect_hops
                            ),
                            post_data=pw_rec.post_data if pw_rec else None,
                            post_data_file=pw_rec.post_data_file if pw_rec else None,
                            post_data_sha256=pw_rec.post_data_sha256 if pw_rec else None,
                            post_data_truncated=pw_rec.post_data_truncated if pw_rec else False,
                            request_body_status=pw_rec.request_body_status if pw_rec else None,
                            request_cookies=pw_rec.request_cookies if pw_rec else [],
                            response_time=ts,
                            status=resp_status,
                            status_text=resp_status_text,
                            response_headers=resp_headers,
                            content_type=content_type,
                            correlation_state="CDP_CORRELATED",
                            schema_version=SCHEMA_VERSION,
                        )
                        self.active_transactions[cdp_id] = txn
                        self.pw_to_active[pw_id] = cdp_id
                        self._active_hop_index[cdp_id] = cdp_rec.hop_index

            if txn is None:
                # Fingerprint did not match uniquely (AMBIGUOUS, not yet arrived, or no timing).
                # Stash response metadata on pending_pw within the SAME lock window.
                pw_rec = self.pending_pw.get(pw_id)
                if pw_rec:
                    pw_rec.response_status = resp_status
                    pw_rec.response_status_text = resp_status_text
                    pw_rec.response_headers = resp_headers
                    pw_rec.content_type = content_type
                    pw_rec.pending_response_obj = response
                    pw_rec.pending_response_status = resp_status
                    pw_rec.pending_response_status_text = resp_status_text
                    pw_rec.pending_response_headers = resp_headers
                    pw_rec.pending_response_content_type = content_type
                    pw_rec.pending_response_time = ts
                    if ambiguous_seqs is not None:
                        pw_rec.ambiguous_collision = True
                        pw_rec.collision_candidates = list(ambiguous_seqs)
                return

        # Response body read — outside the lock via shared helper
        self._finalize_response_body(txn, response)

        if self.gui_queue is not None:
            with self.lock:
                ui_snap = _snapshot_txn(txn)
            self._emit_ui_event(lambda: GUIEvent(type="UPDATED", transaction=ui_snap))

    def handle_request_finished(self, request):
        """
        Called when Playwright fires the 'requestfinished' event.

        Deterministic 3-path resolution:
        1. CDP_CORRELATED via handle_response: pw_to_active has an entry.
           Retrieve and finalize the transaction.
        2. Fingerprint present but handle_response didn't run first (e.g. CDP
           responseReceived arrived between Playwright response and requestfinished):
           correlate here via exact timing fingerprint.
        3. No timing proof: PLAYWRIGHT_ONLY fallback. Build transaction from PendingPWRecord
           without speculative CDP ID guessing.
        """
        with self.lock:
            if self._state == CaptureState.RECORDING:
                pw_id = self.get_pw_request_id(request)
            elif self._state == CaptureState.DRAINING:
                pw_id = self._lookup_pw_request_id(request)
                if pw_id is None or (pw_id not in self.pending_pw and pw_id not in self.pw_to_active):
                    return
            else:
                return
            need_pw_fallback = (
                pw_id not in self.pw_to_active and pw_id not in self.pending_pw
            )
        ts = datetime.now().isoformat()

        # Extract Playwright request properties off-lock before acquiring self.lock.
        t = getattr(request, "timing", None)
        fp = compute_pw_timing_fingerprint(t) if t else None
        req_url_fallback = request.url
        req_method_fallback = request.method
        req_frame = getattr(request, "frame", None)
        req_page_id_fallback = self._resolve_page_id(request)
        fallback_headers: Dict[str, Any] = {}
        fallback_frame_url = ""
        fallback_resource_type = "other"
        fallback_post_data: Optional[str] = None
        fallback_post_data_sha256: Optional[str] = None
        fallback_post_data_truncated: bool = False
        fallback_request_body_status: Optional[str] = None
        raw_post: Optional[bytes] = None
        if need_pw_fallback:
            fallback_headers = dict(request.headers)
            fallback_frame_url = req_frame.url if req_frame else ""
            fallback_resource_type = request.resource_type
            (
                fallback_post_data,
                raw_post,
                fallback_post_data_sha256,
                fallback_post_data_truncated,
            ) = _read_bounded_request_body(request, self.cfg)
            if fallback_post_data_truncated:
                fallback_request_body_status = BodyStatus.SKIPPED_TOO_LARGE.value
                with self.lock:
                    self.counters["dropped_request_bodies"] += 1

        txn: Optional[TransactionState] = None
        response_obj_for_body: Any = None
        used_fallback_body = False
        is_ambiguous = False
        ambiguous_candidates: Optional[List[int]] = None
        body_already_staged = False

        with self.lock:
            if self._state == CaptureState.RECORDING:
                pass
            elif self._state == CaptureState.DRAINING and (pw_id in self.pending_pw or pw_id in self.pw_to_active):
                pass
            else:
                return

            # Path 1: already correlated by handle_response
            cdp_id = self.pw_to_active.pop(pw_id, None)
            if cdp_id:
                txn = self.active_transactions.pop(cdp_id, None)
                self._active_hop_index.pop(cdp_id, None)
                self._cleanup_cdp_hop_state_locked(cdp_id)

            # Path 2: fingerprint present but handle_response didn't correlate yet
            if txn is None:
                pw_peek = self.pending_pw.get(pw_id)
                if pw_peek is not None and pw_peek.ambiguous_collision:
                    is_ambiguous = True
                    ambiguous_candidates = list(pw_peek.collision_candidates or [])
                elif fp:
                    req_url = pw_peek.url if pw_peek else req_url_fallback
                    req_method = pw_peek.method if pw_peek else req_method_fallback
                    req_page_id = pw_peek.page_id if pw_peek else req_page_id_fallback
                    match_status, cdp_id, collision_seqs = self._match_cdp_by_fingerprint(
                        fp, req_url, req_method, req_page_id
                    )
                    if match_status == "AMBIGUOUS":
                        is_ambiguous = True
                        ambiguous_candidates = list(collision_seqs)
                    elif match_status == "MATCH" and cdp_id is not None:
                        cdp_rec = self.pending_cdp.pop(cdp_id, None)
                        pw_rec = self.pending_pw.pop(pw_id, None)
                        self._cleanup_cdp_hop_state_locked(cdp_id)
                        if cdp_rec and pw_rec and pw_rec.pw_frame and cdp_rec.frame_id:
                            self.frame_registry.map_frame(pw_rec.pw_frame, cdp_rec.frame_id)

                        if cdp_rec:
                            merged_headers = dict(cdp_rec.request_headers)
                            if pw_rec:
                                merged_headers.update(pw_rec.request_headers)
                            else:
                                merged_headers.update(fallback_headers)
                                used_fallback_body = True

                            txn = TransactionState(
                                id=cdp_rec.request_id,
                                sequence=cdp_rec.sequence,
                                url=cdp_rec.url,
                                method=cdp_rec.method,
                                request_headers=merged_headers,
                                request_time=cdp_rec.request_time,
                                resource_type=pw_rec.resource_type if pw_rec else cdp_rec.resource_type,
                                page_id=cdp_rec.page_id,
                                frame_id=cdp_rec.frame_id,
                                frame_url=pw_rec.frame_url if pw_rec else fallback_frame_url,
                                initiator=copy.deepcopy(cdp_rec.initiator) if cdp_rec.initiator is not None else None,
                                tls_security_details=(
                                    copy.deepcopy(cdp_rec.tls_security_details)
                                    if cdp_rec.tls_security_details is not None
                                    else None
                                ),
                                extra_request_headers=(
                                    dict(cdp_rec.extra_request_headers)
                                    if cdp_rec.extra_request_headers
                                    else {}
                                ),
                                extra_response_headers=(
                                    dict(cdp_rec.extra_response_headers)
                                    if cdp_rec.extra_response_headers
                                    else {}
                                ),
                                extra_response_status_code=cdp_rec.extra_response_status_code,
                                extra_response_headers_text=cdp_rec.extra_response_headers_text,
                                extra_request_metadata=(
                                    copy.deepcopy(cdp_rec.extra_request_metadata)
                                    if cdp_rec.extra_request_metadata is not None
                                    else None
                                ),
                                extra_response_metadata=(
                                    copy.deepcopy(cdp_rec.extra_response_metadata)
                                    if cdp_rec.extra_response_metadata is not None
                                    else None
                                ),
                                response_provenance=_merge_redirect_hops(
                                    cdp_rec.response_provenance, cdp_rec.redirect_hops
                                ),
                                post_data=pw_rec.post_data if pw_rec else fallback_post_data,
                                post_data_file=pw_rec.post_data_file if pw_rec else None,
                                post_data_sha256=pw_rec.post_data_sha256 if pw_rec else fallback_post_data_sha256,
                                post_data_truncated=pw_rec.post_data_truncated if pw_rec else fallback_post_data_truncated,
                                request_body_status=pw_rec.request_body_status if pw_rec else fallback_request_body_status,
                                request_cookies=pw_rec.request_cookies if pw_rec else [],
                                correlation_state="CDP_CORRELATED",
                                schema_version=SCHEMA_VERSION,
                            )
                            if pw_rec and pw_rec.pending_response_status is not None:
                                txn.status = pw_rec.pending_response_status
                                txn.status_text = pw_rec.pending_response_status_text
                                txn.response_headers = pw_rec.pending_response_headers or {}
                                txn.content_type = pw_rec.pending_response_content_type or ""
                                txn.response_time = pw_rec.pending_response_time
                                response_obj_for_body = pw_rec.pending_response_obj
                            elif pw_rec and pw_rec.response_status is not None:
                                txn.status = pw_rec.response_status
                                txn.status_text = pw_rec.response_status_text
                                txn.response_headers = pw_rec.response_headers or {}
                                txn.content_type = pw_rec.content_type or ""

            # Path 3: Deterministic PLAYWRIGHT_ONLY / AMBIGUOUS_COLLISION fallback
            if txn is None:
                pw_rec = self.pending_pw.pop(pw_id, None)
                self.seq_counter += 1
                seq = self.seq_counter

                if pw_rec:
                    post_data = pw_rec.post_data
                    post_data_file = pw_rec.post_data_file
                    post_data_sha256 = pw_rec.post_data_sha256
                    post_data_truncated = pw_rec.post_data_truncated
                    request_body_status = pw_rec.request_body_status
                    req_headers = pw_rec.request_headers
                    req_cookies = pw_rec.request_cookies
                    frame_url = pw_rec.frame_url
                    resource_type = pw_rec.resource_type
                    req_time = pw_rec.request_time
                    if pw_rec.ambiguous_collision:
                        is_ambiguous = True
                        ambiguous_candidates = list(
                            pw_rec.collision_candidates or ambiguous_candidates or []
                        )
                else:
                    post_data = fallback_post_data
                    post_data_file = None
                    post_data_sha256 = fallback_post_data_sha256
                    post_data_truncated = fallback_post_data_truncated
                    request_body_status = fallback_request_body_status
                    req_headers = fallback_headers
                    req_cookies = []
                    frame_url = fallback_frame_url
                    resource_type = fallback_resource_type
                    req_time = ts
                    used_fallback_body = True

                txn = TransactionState(
                    id=pw_id if str(pw_id).startswith("pw-") else f"pw-{pw_id}",
                    sequence=seq,
                    url=req_url_fallback,
                    method=req_method_fallback,
                    request_headers=req_headers,
                    request_time=req_time,
                    resource_type=resource_type,
                    page_id=pw_rec.page_id if pw_rec else req_page_id_fallback,
                    frame_id=self.frame_registry.get_cdp_frame_id(pw_rec.pw_frame) if (pw_rec and getattr(pw_rec, "pw_frame", None)) else (self.frame_registry.get_cdp_frame_id(req_frame) if req_frame else "unknown"),
                    frame_url=frame_url,
                    post_data=post_data,
                    post_data_file=post_data_file,
                    post_data_sha256=post_data_sha256,
                    post_data_truncated=post_data_truncated,
                    request_body_status=request_body_status,
                    request_cookies=req_cookies,
                    correlation_state="AMBIGUOUS_COLLISION" if is_ambiguous else "PLAYWRIGHT_ONLY",
                    schema_version=SCHEMA_VERSION,
                    collision_candidates=ambiguous_candidates if is_ambiguous else None,
                )

                # Get response metadata for Path 3
                if pw_rec and pw_rec.pending_response_status is not None:
                    txn.status = pw_rec.pending_response_status
                    txn.status_text = pw_rec.pending_response_status_text
                    txn.response_headers = pw_rec.pending_response_headers or {}
                    txn.content_type = pw_rec.pending_response_content_type or ""
                    txn.response_time = pw_rec.pending_response_time
                    response_obj_for_body = pw_rec.pending_response_obj
                elif pw_rec and pw_rec.response_status is not None:
                    txn.status = pw_rec.response_status
                    txn.status_text = pw_rec.response_status_text
                    txn.response_headers = pw_rec.response_headers or {}
                    txn.content_type = pw_rec.content_type or ""

            if txn is not None:
                body_already_staged = txn.sequence in self._staged_body_seqs
                self._mark_pw_finalized(pw_id)
                self._inflight_submissions += 1

        if txn is None:
            return

        try:
            if used_fallback_body:
                self._persist_fallback_request_body(txn, pw_id, raw_post)

            # Shared off-lock response lookup and body finalization for Path 1, Path 2, and Path 3
            if (
                not body_already_staged
                and response_obj_for_body is None
                and txn.body_status == BodyStatus.PENDING.value
            ):
                try:
                    response_obj_for_body = request.response()
                except Exception:
                    response_obj_for_body = None
                if response_obj_for_body is not None and txn.status is None:
                    try:
                        resp_headers = dict(response_obj_for_body.headers)
                        txn.status = response_obj_for_body.status
                        txn.status_text = response_obj_for_body.status_text
                        txn.response_headers = resp_headers
                        txn.content_type = resp_headers.get("content-type", "")
                    except Exception:
                        pass

            txn.response_time = txn.response_time or ts
            txn.completed = True
            txn.completion_time = ts

            if not body_already_staged:
                self._finalize_response_body(txn, response_obj_for_body)

            if not txn.error and txn.body_status == BodyStatus.UNAVAILABLE.value:
                txn.error = "Body unavailable"

            self._finalize_txn(txn)
        finally:
            with self.lock:
                self._inflight_submissions = max(0, self._inflight_submissions - 1)

    def handle_request_failed(self, request):
        """
        Called when Playwright fires the 'requestfailed' event.

        Follows the same deterministic correlation paths as handle_request_finished,
        but sets txn.error = request.failure and skips body reads.
        """
        with self.lock:
            if self._state == CaptureState.RECORDING:
                pw_id = self.get_pw_request_id(request)
            elif self._state == CaptureState.DRAINING:
                pw_id = self._lookup_pw_request_id(request)
                if pw_id is None or (pw_id not in self.pending_pw and pw_id not in self.pw_to_active):
                    return
            else:
                return
            need_pw_fallback = (
                pw_id not in self.pw_to_active and pw_id not in self.pending_pw
            )
        ts = datetime.now().isoformat()

        # Extract Playwright request properties off-lock before acquiring self.lock.
        t = getattr(request, "timing", None)
        fp = compute_pw_timing_fingerprint(t) if t else None
        req_url_fallback = request.url
        req_method_fallback = request.method
        req_frame = getattr(request, "frame", None)
        req_page_id_fallback = self._resolve_page_id(request)
        failure_reason = request.failure
        fallback_headers: Dict[str, Any] = {}
        fallback_frame_url = ""
        fallback_resource_type = "other"
        fallback_post_data: Optional[str] = None
        fallback_post_data_sha256: Optional[str] = None
        fallback_post_data_truncated: bool = False
        fallback_request_body_status: Optional[str] = None
        raw_post: Optional[bytes] = None
        if need_pw_fallback:
            fallback_headers = dict(request.headers)
            fallback_frame_url = req_frame.url if req_frame else ""
            fallback_resource_type = request.resource_type
            (
                fallback_post_data,
                raw_post,
                fallback_post_data_sha256,
                fallback_post_data_truncated,
            ) = _read_bounded_request_body(request, self.cfg)
            if fallback_post_data_truncated:
                fallback_request_body_status = BodyStatus.SKIPPED_TOO_LARGE.value
                with self.lock:
                    self.counters["dropped_request_bodies"] += 1

        txn: Optional[TransactionState] = None
        used_fallback_body = False
        is_ambiguous = False
        ambiguous_candidates: Optional[List[int]] = None

        with self.lock:
            if self._state == CaptureState.RECORDING:
                pass
            elif self._state == CaptureState.DRAINING and (pw_id in self.pending_pw or pw_id in self.pw_to_active):
                pass
            else:
                return

            # Path 1: already correlated
            cdp_id = self.pw_to_active.pop(pw_id, None)
            if cdp_id:
                txn = self.active_transactions.pop(cdp_id, None)
                self._active_hop_index.pop(cdp_id, None)
                self._cleanup_cdp_hop_state_locked(cdp_id)

            # Path 2: fingerprint-based correlation (rare for failures, but possible)
            if txn is None:
                pw_peek = self.pending_pw.get(pw_id)
                if pw_peek is not None and pw_peek.ambiguous_collision:
                    is_ambiguous = True
                    ambiguous_candidates = list(pw_peek.collision_candidates or [])
                elif fp:
                    req_url = pw_peek.url if pw_peek else req_url_fallback
                    req_method = pw_peek.method if pw_peek else req_method_fallback
                    req_page_id = pw_peek.page_id if pw_peek else req_page_id_fallback
                    match_status, cdp_id, collision_seqs = self._match_cdp_by_fingerprint(
                        fp, req_url, req_method, req_page_id
                    )
                    if match_status == "AMBIGUOUS":
                        is_ambiguous = True
                        ambiguous_candidates = list(collision_seqs)
                    elif match_status == "MATCH" and cdp_id is not None:
                        cdp_rec = self.pending_cdp.pop(cdp_id, None)
                        pw_rec = self.pending_pw.pop(pw_id, None)
                        self._cleanup_cdp_hop_state_locked(cdp_id)
                        if cdp_rec and pw_rec and pw_rec.pw_frame and cdp_rec.frame_id:
                            self.frame_registry.map_frame(pw_rec.pw_frame, cdp_rec.frame_id)
                        if cdp_rec:
                            merged_headers = dict(cdp_rec.request_headers)
                            if pw_rec:
                                merged_headers.update(pw_rec.request_headers)
                            else:
                                merged_headers.update(fallback_headers)
                                used_fallback_body = True
                            txn = TransactionState(
                                id=cdp_rec.request_id,
                                sequence=cdp_rec.sequence,
                                url=cdp_rec.url,
                                method=cdp_rec.method,
                                request_headers=merged_headers,
                                request_time=cdp_rec.request_time,
                                resource_type=pw_rec.resource_type if pw_rec else cdp_rec.resource_type,
                                page_id=cdp_rec.page_id,
                                frame_id=cdp_rec.frame_id,
                                frame_url=pw_rec.frame_url if pw_rec else fallback_frame_url,
                                initiator=copy.deepcopy(cdp_rec.initiator) if cdp_rec.initiator is not None else None,
                                tls_security_details=(
                                    copy.deepcopy(cdp_rec.tls_security_details)
                                    if cdp_rec.tls_security_details is not None
                                    else None
                                ),
                                extra_request_headers=(
                                    dict(cdp_rec.extra_request_headers)
                                    if cdp_rec.extra_request_headers
                                    else {}
                                ),
                                extra_response_headers=(
                                    dict(cdp_rec.extra_response_headers)
                                    if cdp_rec.extra_response_headers
                                    else {}
                                ),
                                extra_response_status_code=cdp_rec.extra_response_status_code,
                                extra_response_headers_text=cdp_rec.extra_response_headers_text,
                                extra_request_metadata=(
                                    copy.deepcopy(cdp_rec.extra_request_metadata)
                                    if cdp_rec.extra_request_metadata is not None
                                    else None
                                ),
                                extra_response_metadata=(
                                    copy.deepcopy(cdp_rec.extra_response_metadata)
                                    if cdp_rec.extra_response_metadata is not None
                                    else None
                                ),
                                response_provenance=_merge_redirect_hops(
                                    cdp_rec.response_provenance, cdp_rec.redirect_hops
                                ),
                                post_data=pw_rec.post_data if pw_rec else fallback_post_data,
                                post_data_file=pw_rec.post_data_file if pw_rec else None,
                                post_data_sha256=pw_rec.post_data_sha256 if pw_rec else fallback_post_data_sha256,
                                post_data_truncated=pw_rec.post_data_truncated if pw_rec else fallback_post_data_truncated,
                                request_body_status=pw_rec.request_body_status if pw_rec else fallback_request_body_status,
                                request_cookies=pw_rec.request_cookies if pw_rec else [],
                                correlation_state="CDP_CORRELATED",
                                schema_version=SCHEMA_VERSION,
                            )

            # Path 3: Deterministic PLAYWRIGHT_ONLY_FAILED / AMBIGUOUS_COLLISION fallback
            if txn is None:
                pw_rec = self.pending_pw.pop(pw_id, None)
                self.seq_counter += 1
                seq = self.seq_counter
                corr_state = "AMBIGUOUS_COLLISION" if is_ambiguous else "PLAYWRIGHT_ONLY_FAILED"
                if pw_rec:
                    if pw_rec.ambiguous_collision:
                        is_ambiguous = True
                        corr_state = "AMBIGUOUS_COLLISION"
                        ambiguous_candidates = list(
                            pw_rec.collision_candidates or ambiguous_candidates or []
                        )
                    txn = TransactionState(
                        id=pw_id if str(pw_id).startswith("pw-") else f"pw-{pw_id}",
                        sequence=seq,
                        url=pw_rec.url,
                        method=pw_rec.method,
                        request_headers=pw_rec.request_headers,
                        request_time=pw_rec.request_time,
                        resource_type=pw_rec.resource_type,
                        page_id=pw_rec.page_id,
                        frame_id=self.frame_registry.get_cdp_frame_id(pw_rec.pw_frame) if getattr(pw_rec, "pw_frame", None) else "unknown",
                        frame_url=pw_rec.frame_url,
                        post_data=pw_rec.post_data,
                        post_data_file=pw_rec.post_data_file,
                        post_data_sha256=pw_rec.post_data_sha256,
                        post_data_truncated=pw_rec.post_data_truncated,
                        request_body_status=pw_rec.request_body_status,
                        request_cookies=pw_rec.request_cookies,
                        correlation_state=corr_state,
                        schema_version=SCHEMA_VERSION,
                        collision_candidates=ambiguous_candidates if is_ambiguous else None,
                    )
                else:
                    used_fallback_body = True
                    txn = TransactionState(
                        id=pw_id if str(pw_id).startswith("pw-") else f"pw-{pw_id}",
                        sequence=seq,
                        url=req_url_fallback,
                        method=req_method_fallback,
                        request_headers=fallback_headers,
                        request_time=ts,
                        resource_type=fallback_resource_type,
                        page_id=req_page_id_fallback,
                        frame_id=self.frame_registry.get_cdp_frame_id(req_frame) if req_frame else "unknown",
                        frame_url=fallback_frame_url,
                        post_data=fallback_post_data,
                        post_data_file=None,
                        post_data_sha256=fallback_post_data_sha256,
                        post_data_truncated=fallback_post_data_truncated,
                        request_body_status=fallback_request_body_status,
                        correlation_state=corr_state,
                        schema_version=SCHEMA_VERSION,
                        collision_candidates=ambiguous_candidates if is_ambiguous else None,
                    )

            if txn is not None and txn.correlation_state == "PLAYWRIGHT_ONLY_FAILED":
                gid, is_amb = self._assign_failure_group(
                    txn.page_id,
                    txn.method,
                    txn.url,
                    "PW",
                    txn.sequence,
                )
                txn.failure_group_id = gid
                txn.failure_ambiguity = is_amb

            if txn is not None:
                self._mark_pw_finalized(pw_id)
                self._inflight_submissions += 1

        if txn is None:
            return

        try:
            if used_fallback_body:
                self._persist_fallback_request_body(txn, pw_id, raw_post)

            txn.completed = True
            txn.completion_time = ts
            if txn.correlation_state in ("CDP_CORRELATED", "FINALIZED", None):
                txn.correlation_state = "FAILED_CORRELATED"
            elif txn.correlation_state == "PLAYWRIGHT_ONLY":
                txn.correlation_state = "PLAYWRIGHT_ONLY_FAILED"
                
            txn.error = failure_reason
            if txn.body_status == BodyStatus.PENDING.value:
                txn.body_status = BodyStatus.NOT_APPLICABLE.value

            self._finalize_txn(txn)

            # Navigation failure bookkeeping
            if request.is_navigation_request():
                from models import NavigationRecord
                req_frame = getattr(request, "frame", None)
                frame_id = "unknown"
                if req_frame is not None:
                    try:
                        main_frame = req_frame.page.main_frame if req_frame.page else None
                    except Exception:
                        main_frame = None
                    frame_id = (
                        "main"
                        if req_frame == main_frame
                        else (req_frame.name or f"frame-{id(req_frame)}")
                    )
                nav_id = f"nav_fail_{txn.sequence:06d}"
                nav_record = NavigationRecord(
                    navigation_id=nav_id,
                    page_id=txn.page_id,
                    frame_id=frame_id,
                    timestamp=ts,
                    from_url=None,
                    to_url=request.url,
                    type="document_navigation",
                    reason="Navigation",
                    status=None,
                    success=False,
                    document_request_sequence=txn.sequence,
                    dom_snapshot_id=None,
                    error=failure_reason,
                )
                if self.storage:
                    self.submit_storage_task(
                        WriteTask(
                            kind="navigation",
                            payload=nav_record,
                            estimated_bytes=512,
                            required=True,
                            seq=txn.sequence,
                        )
                    )
        finally:
            with self.lock:
                self._inflight_submissions = max(0, self._inflight_submissions - 1)

    @staticmethod
    def _resolve_page_id(request) -> str:
        try:
            frame = getattr(request, "frame", None)
            if frame and frame.page:
                return getattr(frame.page, "_page_id", "") or ""
        except Exception:
            pass
        return ""

    # -----------------------------------------------------------------------
    # Finalization (idempotent)
    # -----------------------------------------------------------------------

    def _finalize_txn(self, txn: TransactionState):
        """
        Enqueue txn to PersistenceWorker for manifest emission exactly once.
        If called on an already-finalized transaction, increments the
        duplicate_finalizations counter and returns without writing.
        """
        with self.lock:
            if txn.finalized:
                self.counters["duplicate_finalizations"] += 1
                return
            txn.finalized = True
            self._staged_body_seqs.discard(txn.sequence)
            body_size = self._response_body_sizes.pop(txn.sequence, None)
            self._cdp_encoded_lengths.pop(txn.id, None)
            if txn.url:
                host = urlparse(txn.url).hostname
                if host:
                    self.recorded_hosts.add(host.lower())
            storage = self.storage
            txn_snap = _snapshot_txn(txn) if (storage or self.gui_queue is not None) else None

        if storage and txn_snap is not None:
            self.submit_storage_task(
                WriteTask(
                    kind="finalize_transaction",
                    payload=txn_snap,
                    estimated_bytes=1024,
                    required=True,
                    seq=txn_snap.sequence,
                )
            )
        if txn_snap is not None and self.gui_queue is not None:
            self._emit_ui_event(
                lambda: GUIEvent(
                    type="COMPLETED",
                    transaction=_snapshot_txn(txn_snap),
                    body_size=body_size,
                )
            )

    # -----------------------------------------------------------------------
    # WebSocket event handlers (O(1) memory per connection — ws_state.frames=[])
    # -----------------------------------------------------------------------

    def attach_cdp_websocket(self, url: str, request_id: str, page_id: str, event: dict):
        ws_snap: Optional[WebSocketState] = None
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            ts = datetime.now().isoformat()
            ws_state = WebSocketState(
                id=request_id, page_id=page_id, url=url, created_time=ts
            )
            self.active_websockets[request_id] = ws_state
            if self.storage:
                ws_snap = _snapshot_ws_state(ws_state)

        if ws_snap is not None:
            self.submit_storage_task(
                WriteTask(
                    kind="ws_state",
                    payload=ws_snap,
                    estimated_bytes=512,
                    required=True,
                )
            )

    def attach_cdp_websocket_handshake(
        self,
        request_id: str,
        is_request: bool,
        headers: dict,
        status: int = None,
        status_text: str = None,
    ):
        ws_snap: Optional[WebSocketState] = None
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            ws_state = self.active_websockets.get(request_id)
            if not ws_state:
                return
            if is_request:
                ws_state.handshake_request_headers = dict(headers) if headers else {}
            else:
                ws_state.handshake_response_headers = dict(headers) if headers else {}
                if status is not None:
                    ws_state.handshake_status = status
                    ws_state.handshake_status_text = status_text
            if self.storage:
                ws_snap = _snapshot_ws_state(ws_state)

        if ws_snap is not None:
            self.submit_storage_task(
                WriteTask(
                    kind="ws_state",
                    payload=ws_snap,
                    estimated_bytes=512,
                    required=True,
                )
            )

    def attach_cdp_websocket_close(
        self, request_id: str, ts_close: str, reason: str = None, code: int = None
    ):
        ws_snap: Optional[WebSocketState] = None
        with self.lock:
            if self._state == CaptureState.RECORDING:
                pass
            elif self._state == CaptureState.DRAINING and request_id in self.active_websockets:
                pass
            else:
                return
            ws_state = self.active_websockets.get(request_id)
            if not ws_state:
                return
            ws_state.closed_time = ts_close
            if code:
                ws_state.close_code = code
            if reason:
                ws_state.close_reason = reason
            ws_state.status = "CLOSED"
            if self.storage:
                ws_snap = _snapshot_ws_state(ws_state)
            del self.active_websockets[request_id]

        if ws_snap is not None:
            self.submit_storage_task(
                WriteTask(
                    kind="ws_state",
                    payload=ws_snap,
                    estimated_bytes=512,
                    required=True,
                )
            )

    def attach_cdp_websocket_frame(self, request_id: str, direction: str, response: dict):
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            ws_state = self.active_websockets.get(request_id)
            if not ws_state:
                return
            self.seq_counter += 1
            seq = self.seq_counter

        ts = datetime.now().isoformat()
        opcode = response.get("opcode", 1)
        payload_data = response.get("payloadData", "")
        if payload_data is None:
            payload_data = ""

        is_text = opcode == 1
        payload_type = "text" if is_text else "binary"
        max_ws_size = int(self.cfg.max_ws_frame_size)

        raw_bytes: Optional[bytes] = None
        payload_str: Optional[str] = None
        truncated = False
        payload_size = 0

        # Preflight size caps BEFORE base64.b64decode() or UTF-8 encoding
        if is_text:
            if len(payload_data) > max_ws_size:
                truncated = True
                payload_size = len(payload_data)
            else:
                encoded = payload_data.encode("utf-8")
                payload_size = len(encoded)
                if payload_size > max_ws_size:
                    truncated = True
                else:
                    raw_bytes = encoded
                    payload_str = payload_data
        else:
            est_decoded = (len(payload_data) * 3) // 4
            if est_decoded > max_ws_size + 3:
                truncated = True
                payload_size = est_decoded
            else:
                try:
                    decoded = base64.b64decode(payload_data)
                except Exception:
                    decoded = payload_data.encode("utf-8")
                payload_size = len(decoded)
                if payload_size > max_ws_size:
                    truncated = True
                else:
                    raw_bytes = decoded

        raw_bytes_for_disk: Optional[bytes] = None
        if (
            self.cfg.save_response_bodies
            and not truncated
            and raw_bytes is not None
            and (not is_text or payload_size >= 1000)
        ):
            raw_bytes_for_disk = raw_bytes
            payload_str = None

        frame = WebSocketFrame(
            sequence=seq,
            websocket_id=request_id,
            timestamp=ts,
            direction=direction,
            payload_type=payload_type,
            payload_size=payload_size,
            payload_file=None,
            payload=payload_str,
            truncated=truncated,
        )

        ws_state_snap: Optional[WebSocketState] = None
        active_ws_count = 0
        has_storage = False
        with self.lock:
            if self._state != CaptureState.RECORDING:
                return
            ws_state = self.active_websockets.get(request_id)
            if not ws_state:
                return
            # O(1) retention: never append to ws_state.frames
            ws_state.frame_count += 1
            ws_state.total_bytes += payload_size
            if truncated:
                ws_state.dropped_frames += 1
                self.counters["dropped_ws_frames"] += 1
                self._oversize_ws_frames += 1
            active_ws_count = len(self.active_websockets)
            has_storage = self.storage is not None
            if has_storage:
                ws_state_snap = _snapshot_ws_state(ws_state)

        if has_storage and ws_state_snap is not None:
            est_bytes = (
                len(raw_bytes_for_disk)
                if raw_bytes_for_disk is not None
                else len(payload_str or "") + 256
            )
            res = self.submit_storage_task(
                WriteTask(
                    kind="ws_frame",
                    payload=(ws_state_snap, frame, raw_bytes_for_disk, is_text),
                    estimated_bytes=est_bytes,
                    required=(raw_bytes_for_disk is None),
                    seq=seq,
                )
            )
            if not res.accepted and raw_bytes_for_disk is not None:
                if res.reason in ("QUEUE_OVERFLOW", "TOO_LARGE"):
                    # Overflow retry: emit metadata-only row with truncated=True
                    # (worker.dropped_ws_frames was already incremented on the first submit)
                    frame.truncated = True
                    frame.payload = None
                    frame.payload_file = None
                    with self.lock:
                        self.counters["dropped_ws_frames"] += 1
                        live_ws = self.active_websockets.get(request_id)
                        if live_ws is not None:
                            live_ws.dropped_frames += 1
                            retry_snap = _snapshot_ws_state(live_ws)
                        else:
                            ws_state_snap.dropped_frames += 1
                            retry_snap = ws_state_snap
                    self.submit_storage_task(
                        WriteTask(
                            kind="ws_frame",
                            payload=(retry_snap, frame, None, is_text),
                            estimated_bytes=256,
                            required=True,
                            seq=seq,
                        ),
                        record_drop=False,
                    )
            self._emit_ui_event(
                lambda: {"type": "WS_UPDATED", "stats": active_ws_count}
            )


def finalize_capture_session(
    recorder: NetworkRecorder,
    browser_manager: Any = None,
    storage: Optional[StorageManager] = None,
    *,
    stop_browser: bool = True,
    drain_timeout: Optional[float] = None,
    join_timeout: float = 10.0,
    cookie_timeout: float = 3.0,
    snapshot_timeout: float = 3.0,
    startup_failed: bool = False,
    session_status_override: Optional[str] = None,
) -> SessionFinalizeResult:
    """Execute the single idempotent capture teardown sequence.

    Captures bounded final Stop-time storage/timing/cookie snapshots while still
    RECORDING, then drains in-flight work, stops/joins BrowserManager (or
    snapshots cookies on the Playwright thread when stop_browser=False) BEFORE
    calling seal_and_flush() so main_chrome cookie scoping still observes
    recorder.recorded_hosts.
    """
    target_storage = storage if storage is not None else recorder.storage
    # 0. Capture final Stop-time snapshots strictly before entering DRAINING
    if (
        not startup_failed
        and recorder.can_admit_new()
        and browser_manager is not None
        and getattr(browser_manager, "is_alive", lambda: False)()
        and callable(getattr(browser_manager, "snapshot_final_state", None))
    ):
        try:
            browser_manager.snapshot_final_state(timeout=snapshot_timeout)
        except Exception as exc:
            logger.debug("Pre-drain snapshot_final_state skipped/failed: %s", exc)
    # 1. Stop admitting new requests/WS events
    recorder.begin_drain()
    # 2. Drain already-tracked in-flight transactions (skip on startup failure)
    if not startup_failed and recorder.state == CaptureState.DRAINING:
        recorder.wait_for_inflight(drain_timeout)
    # 3. Stop/join BrowserManager OR snapshot cookies on PW thread while recorded_hosts is intact
    if stop_browser and browser_manager is not None:
        browser_manager.stop()
        if getattr(browser_manager, "is_alive", None) and browser_manager.is_alive():
            browser_manager.join(timeout=join_timeout)
    elif (
        not stop_browser
        and not startup_failed
        and browser_manager is not None
        and getattr(browser_manager, "is_alive", lambda: False)()
        and callable(getattr(browser_manager, "snapshot_cookies", None))
    ):
        browser_manager.snapshot_cookies(timeout=cookie_timeout)
    # 4. Seal recorder, flush orphans, drain PersistenceWorker, and clear per-session sets
    recorder.seal_and_flush()
    if (
        target_storage is not None
        and browser_manager is not None
        and callable(getattr(browser_manager, "take_command_metrics", None))
    ):
        cmd_metrics = browser_manager.take_command_metrics()
        if cmd_metrics:
            with target_storage.lock:
                merged_cmd = {
                    k: int(target_storage.runtime_metrics.get(k, 0) or 0) + int(v or 0)
                    for k, v in cmd_metrics.items()
                }
            target_storage.update_runtime_metrics(merged_cmd)
    # 5. Idempotent storage finalization
    status_override = (
        "FAILED_STARTUP" if startup_failed else session_status_override
    )
    return target_storage.finalize(session_status_override=status_override)
