from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, Any, Optional, List, Tuple


SCHEMA_VERSION: int = 3


class CaptureState(str, Enum):
    IDLE = "IDLE"
    RECORDING = "RECORDING"
    DRAINING = "DRAINING"
    SEALED = "SEALED"


class BodyStatus(str, Enum):
    PENDING = "PENDING"
    SAVED = "SAVED"
    EMPTY = "EMPTY"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    SKIPPED_DISABLED = "SKIPPED_DISABLED"
    SKIPPED_TOO_LARGE = "SKIPPED_TOO_LARGE"
    UNAVAILABLE = "UNAVAILABLE"
    FAILED_WRITE = "FAILED_WRITE"
    SKIPPED_QUEUE_OVERFLOW = "SKIPPED_QUEUE_OVERFLOW"


def validate_schema_version(session_data: dict) -> Tuple[int, Optional[str]]:
    raw = session_data.get("schema_version")
    if raw is None:
        return (
            1,
            "Legacy unversioned recording (treated as schema_version=1); compatibility defaults apply.",
        )
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"Invalid schema_version type: {type(raw).__name__} ({raw!r})")
    if raw < 1 or raw > SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported schema_version: {raw} (supported range: 1..{SCHEMA_VERSION})"
        )
    return (raw, None)


@dataclass
class StorageWriteResult:
    ok: bool
    path: str = ""
    error: Optional[str] = None
    required: bool = True
    bytes_written: int = 0
    sha256: Optional[str] = None


@dataclass
class SessionFinalizeResult:
    ok: bool
    capture_dir: str
    session_status: str
    storage_errors: List[str] = field(default_factory=list)
    required_failures: int = 0
    already_finalized: bool = False

@dataclass
class WebSocketFrame:
    sequence: int
    websocket_id: str
    timestamp: str
    direction: str
    payload_type: str
    payload_size: int
    payload_file: Optional[str] = None
    payload: Optional[str] = None
    truncated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

@dataclass
class WebSocketState:
    id: str
    page_id: str
    url: str
    created_time: str
    handshake_request_headers: Dict[str, str] = field(default_factory=dict)
    handshake_response_headers: Dict[str, str] = field(default_factory=dict)
    handshake_status: Optional[int] = None
    handshake_status_text: Optional[str] = None
    frames: List[WebSocketFrame] = field(default_factory=list)
    frame_count: int = 0
    total_bytes: int = 0
    dropped_frames: int = 0
    closed_time: Optional[str] = None
    close_code: Optional[int] = None
    close_reason: Optional[str] = None
    status: str = "OPEN"

    def to_dict(self) -> dict:
        d = asdict(self)
        d['frames'] = [f.to_dict() for f in self.frames]
        return d

@dataclass
class ResourceRecord:
    file_path: str
    size: int
    sha256: str
    mime_type: str = "application/octet-stream"
    extension: str = ".bin"

@dataclass
class TransactionState:
    id: str  # Internal unique ID, mapped to id(Playwright Request) or CDP requestId
    sequence: int
    url: str
    method: str
    request_headers: Dict[str, str]
    request_time: str
    resource_type: str
    page_id: str
    frame_id: str
    frame_url: str
    
    post_data: Optional[str] = None
    post_data_file: Optional[str] = None
    post_data_truncated: bool = False
    request_body_status: Optional[str] = None
    request_cookies: List[Dict[str, Any]] = field(default_factory=list)
    initiator: Optional[Dict[str, Any]] = None
    
    # Response fields
    response_time: Optional[str] = None
    status: Optional[int] = None
    status_text: Optional[str] = None
    response_headers: Dict[str, str] = field(default_factory=dict)
    content_type: str = ""
    resource: Optional[ResourceRecord] = None
    
    error: Optional[str] = None
    completed: bool = False
    completion_time: Optional[str] = None

    # State machine fields
    finalized: bool = False          # Guards against duplicate manifest writes
    correlation_state: str = "UNKNOWN"  # PENDING_CDP | PENDING_PW | CDP_CORRELATED | PLAYWRIGHT_ONLY | AMBIGUOUS_COLLISION | CDP_ONLY_FAILED | PLAYWRIGHT_ONLY_FAILED | CDP_ONLY_UNCORRELATED | FINALIZED
    schema_version: int = SCHEMA_VERSION
    body_status: str = BodyStatus.PENDING.value
    failure_group_id: Optional[str] = None
    failure_ambiguity: bool = False
    post_data_sha256: Optional[str] = None
    collision_candidates: Optional[List[int]] = None
    tls_security_details: Optional[Dict[str, Any]] = None
    extra_request_headers: Dict[str, str] = field(default_factory=dict)
    extra_response_headers: Dict[str, str] = field(default_factory=dict)
    extra_response_status_code: Optional[int] = None
    extra_response_headers_text: Optional[str] = None
    extra_request_metadata: Optional[Dict[str, Any]] = None
    extra_response_metadata: Optional[Dict[str, Any]] = None
    response_provenance: Optional[Dict[str, Any]] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        return d

@dataclass
class GUIEvent:
    type: str # "STARTED", "UPDATED", "COMPLETED", "FAILED"
    transaction: TransactionState
    body_size: Optional[int] = None

@dataclass
class DOMSnapshotRecord:
    snapshot_id: str
    page_id: str
    frame_id: str
    url: str
    timestamp: str
    reason: str
    title: str
    html_path: str
    html_sha256: str
    html_size: int
    truncated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

@dataclass
class NavigationRecord:
    navigation_id: str
    page_id: str
    frame_id: str
    timestamp: str
    from_url: Optional[str]
    to_url: str
    type: str
    reason: str
    status: Optional[int]
    success: bool
    document_request_sequence: Optional[int]
    dom_snapshot_id: Optional[str]
    error: Optional[str] = None
    opener_page_id: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)

@dataclass
class InteractionRecord:
    interaction_id: str
    sequence: int
    page_id: str
    frame_id: str
    timestamp: str
    event_type: str
    target_tag: str
    target_selector: str
    target_id: Optional[str] = None
    target_text: Optional[str] = None
    target_value: Optional[str] = None
    value_recorded: bool = False
    coordinates: Optional[Dict[str, int]] = None
    scroll_x: Optional[int] = None
    scroll_y: Optional[int] = None
    key: Optional[str] = None
    modifiers: Optional[Dict[str, bool]] = None
    key_code: Optional[str] = None
    repeat: Optional[bool] = None
    clipboard_data: Optional[str] = None
    files: Optional[List[Dict[str, Any]]] = None
    dom_snapshot_id: Optional[str] = None
    navigation_id: Optional[str] = None
    is_trusted: bool = False
    # Ordered list of data-r-id values for <iframe> elements from the top-level
    # document down to the frame containing this interaction. Empty list means
    # the interaction is in the top-level frame. Used to locate cross-origin
    # (OOPIF) frames during replay without relying on CDP frame_id.
    frame_target_chain: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class MutationRecord:
    mutation_id: str
    sequence: int
    page_id: str
    frame_id: str
    timestamp: str
    mutations: List[Dict[str, Any]]
    
    def to_dict(self) -> dict:
        return asdict(self)

@dataclass
class DownloadRecord:
    download_id: str
    sequence: int
    page_id: str
    frame_id: str
    timestamp: str
    url: str
    suggested_filename: str
    path: Optional[str] = None
    error: Optional[str] = None
    success: bool = False
    size: int = 0
    sha256: Optional[str] = None
    status: str = "UNKNOWN"
    capture_mode: str = "isolated"
    truncated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)
