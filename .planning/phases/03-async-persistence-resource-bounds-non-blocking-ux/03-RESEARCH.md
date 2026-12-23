# Phase 3: Async Persistence, Resource Bounds & Non-Blocking UX - Research

**Researched:** 2026-12-23
**Domain:** Multi-threaded Python 3.12 / Playwright Sync API `1.65.2` + CDP recording, bounded single-consumer async persistence, memory/queue bounds, and non-blocking Tkinter UX (Windows-primary)
**Confidence:** HIGH (all source lines, Playwright `1.65.2` APIs, existing tests, and line endings verified directly in this session; CDP streaming spike deferred as conditional)

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| **REC-06** | Move blocking disk I/O off `NetworkRecorder.lock` and Playwright event callbacks onto a bounded single-consumer `PersistenceWorker` while keeping Playwright Sync API reads strictly on the Playwright thread (off-lock). | Section 3 (`persistence_worker.py` API, `WriteTask` union, causal worker-local resource-to-manifest resolution, item/byte budgets, drain/shutdown, sticky error propagation into `StorageManager` / `SessionFinalizeResult` / CLI exit `3`). |
| **SAF-02** | Enforce size limits before unbounded RAM accumulation via preflight `Content-Length`/`encodedDataLength` cutoff, post-read response cap, explicit request-body cap, chunked worker disk write/hash, and path/ID sanitization. | Section 4 (preflight `Content-Length` + CDP `encodedDataLength`, post-read cap, `max_request_body_size = 25 MB`, `max_ws_frame_size = 10 MB`, `BodyStatus.SKIPPED_QUEUE_OVERFLOW`, 64 KB `memoryview` chunked write/SHA-256, `SAF-09` sanitization verification, deferred CDP streaming spike `S2`). |
| **SAF-03** | Persist WebSocket frames incrementally to disk and drop unbounded in-memory `WebSocketState.frames` retention (`O(1)` memory per connection). | Section 5 (immutable WS state/frame snapshots enqueued to `PersistenceWorker`, `ws_state.frames` stays empty, `frame_count`/`total_bytes`/`dropped_frames` counters, 100% compatible `websocket.jsonl` format with `replay/loader.py`). |
| **SAF-04** | Separate `control_queue` (low-volume lifecycle), bounded `ui_event_queue` (`maxsize=4096` with drop counter in GUI; `None` null sink in CLI), and bounded `command_queue` (`maxsize=8192`); replace O(N) GUI Treeview eviction with O(1) `deque`. | Section 6 (3-queue topology, deadlock-free non-blocking enqueue on Playwright thread, evict-oldest drop policy with `dropped_ui_events` counter, `None` CLI sink, `collections.deque` Treeview eviction, constructor backward compatibility). |
| **SAF-08** | Make Tkinter Stop and New Session non-blocking by offloading stop/flush wait off the Tk thread while gating `new_session()` on full drain + thread exit and keeping cookie snapshots on the Playwright thread via `command_queue`. | Section 7 (`_stopping`/`_resetting_session`/`_closing` UI state machine, background stop/finalize/close workers, `BrowserManager.snapshot_cookies()` via `command_queue`, `new_session()` full drain + worker + browser join, `control_queue`-only UI delivery, safe `after_cancel()` on close). |
</phase_requirements>

## Project Constraints (from GEMINI.md)

- **Compatibility:** Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy:** Preserve full unredacted capture of every tab, password, token, cookie, and input value.
- **Repo Boundary:** Do **not** edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies:** Keep runtime dependencies minimal and pinned (Playwright + explicit dev/test group; **no** new third-party dependencies for Phase 3 — stdlib only: `threading`, `collections.deque`, `queue`, `hashlib`, `copy`, `json`, `os`).
- **Safety:** Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.
- **Test Harness:** Run Browser Recorder tests strictly via `pytest -c pytest-recorder.ini` (collects `recorder_tests/`, excludes `gcode`'s `tests/`, `timeout_method = thread`).
- **Line Endings:** Preserve current on-disk line endings of every modified file (Section 2.6 inventory).
- **Schema Compatibility:** Keep `SCHEMA_VERSION = 2` and do not break Phase 2 `replay/` loading (`replay/loader.py`, `replay/session.py`).

## 1. Executive Summary & Architectural Strategy

Phase 1 locked the `IDLE -> RECORDING -> DRAINING -> SEALED` lifecycle, `WeakKeyDictionary` identities, safe timing-fingerprint correlation, `BodyStatus`, `failure_group_id`, `post_data_sha256`, exclusive session directories, and `StorageWriteResult` / `SessionFinalizeResult` error propagation. Phase 2 locked strict offline replay isolation and path safety against `SCHEMA_VERSION = 2`. However, **every disk write, SHA-256 hash, and JSON serialization still runs synchronously inside `NetworkRecorder` and `BrowserManager` callbacks** (many while holding `StorageManager.lock` and even `NetworkRecorder.lock`), opening and closing each file per record. Additionally, response and request bodies lack preflight/explicit size caps, `WebSocketState.frames` grows unboundedly in RAM, `command_queue` and `gui_queue` / `gui_msg_queue` are unbounded, `record_cli.py` allocates a useless unbounded `recorder_event_queue`, and `gui.py` blocks the Tkinter main thread synchronously on Stop, `ERROR`/`CLOSED`, and Window Close — while `new_session()` uses a `3.0s` join timeout shorter than the `5.0s` drain timeout.

Phase 3 removes all of these bottlenecks **without changing Playwright's Sync API threading model** and **without adding any external packages**:

- **Primary recommendation:** Introduce a small, stdlib-only single-consumer `persistence_worker.py` module backed by a `collections.deque` + `threading.Condition` enforcing both item (`10_000`) and byte (`256 MB`) budgets; keep **all** Playwright Sync API reads (`response.body()`, `request.post_data_buffer`, `context.cookies()`) strictly on `BrowserManager.run()` outside `NetworkRecorder.lock`; enforce preflight/post-read/request-body/WS-frame caps before unbounded RAM accumulation; drop `ws_state.frames` accumulation to `O(1)` memory per socket; enforce the 3-queue topology (`control_queue`, bounded `ui_event_queue` / `None` in CLI, bounded `command_queue`) with `deque`-backed Treeview eviction; and route Tkinter Stop/New Session/Close asynchronously via background worker threads + `command_queue` cookie snapshots while keeping all Tk widget mutations strictly inside `poll_queues()`.

```mermaid
flowchart TB
    subgraph UI["UI / Entry Points"]
        TK["gui.py: AppGUI (Tk main thread)<br/>deque Treeview (O(1) eviction)"]
        CLI["record_cli.py: main()<br/>ui_event_queue = None"]
    end

    subgraph Queues["3-Queue Topology (SAF-04)"]
        CTRL["control_queue (maxsize=256)<br/>STARTING / READY / ERROR / CLOSED /<br/>RECORDING_STOPPED / NEW_SESSION_READY"]
        UIQ["ui_event_queue (GUI: maxsize=4096,<br/>evict-oldest + dropped_ui_events;<br/>CLI: None null sink)"]
        CMD["command_queue (maxsize=8192)<br/>non-blocking drop on PW callbacks;<br/>includes snapshot_cookies"]
    end

    subgraph PWThread["Playwright Thread — BrowserManager.run()"]
        BM["BrowserManager<br/>(CDP + PW callbacks; all Playwright<br/>IPC off NetworkRecorder.lock)"]
        NR["NetworkRecorder<br/>(CaptureState + RLock metadata only;<br/>zero disk I/O / SHA-256 / open())"]
    end

    subgraph Persist["Single-Consumer Async Persistence (REC-06)"]
        PW["persistence_worker.py<br/>PersistenceWorker (daemon thread)<br/>deque + Condition<br/>max_items=10_000, max_bytes=256 MiB"]
        ST["storage.py: StorageManager<br/>lazy buffered append handles +<br/>64 KiB chunked atomic write/SHA-256"]
    end

    TK -->|"actions / snapshot_cookies (via bg worker)"| CMD
    TK -.->|"async Stop / New Session / Close workers"| BM
    CLI -->|"stop"| BM
    BM --> CTRL --> TK
    CTRL --> CLI
    NR --> UIQ --> TK
    BM --> NR
    NR -->|"immutable snapshots + capped bytes"| PW
    BM -->|"DOM / nav / interaction / mutation / download"| PW
    PW -->|"FIFO single consumer;<br/>resource -> manifest causal order"| ST
    ST -->|"sticky StorageWriteResult"| PW
    PW -->|"drained before storage.finalize()"| ST
```

### Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Playwright IPC (`response.body`, `post_data_buffer`, `context.cookies`, `frame.evaluate`) | Playwright Thread (`BrowserManager.run()`) | — | Sync API binds every object to its greenlet thread; calling off-thread raises `greenlet.error` `[VERIFIED: browser_manager.py:180-541]`. |
| Capture state gating, correlation, preflight/post-read caps, `O(1)` WS counters | Recorder Core (`NetworkRecorder`, short `RLock`) | — | Zero disk I/O, zero hashing, zero Playwright IPC under `self.lock`. |
| Queued disk writes, chunked SHA-256, causal resource-before-manifest ordering, backpressure | Background Worker (`persistence_worker.py`) | `StorageManager` | Single consumer guarantees FIFO ordering and removes disk latency from Playwright and lock paths. |
| Exclusive session dir, lazy buffered file handles, atomic temp+`os.replace`, sticky errors, idempotent `finalize()` | Storage (`storage.py`) | `PersistenceWorker` | Owns all filesystem handles and `SessionFinalizeResult` truth contract. |
| Queue bounding, drop accounting, CLI null sink | Entry Points + `NetworkRecorder` / `BrowserManager` | — | Prevents unbounded RAM growth in both GUI and headless CLI. |
| Async Stop/New Session/Close orchestration & `O(1)` Treeview | GUI (`gui.py`, Tk main thread + daemon coordinator threads) | `BrowserManager.snapshot_cookies()` | Zero blocking waits on the Tk thread; zero widget calls from background threads. |

---

## 2. Current Codebase Audit

Every finding below was verified directly by reading source files in this session.

### 2.1 Blocking Disk I/O & Lock Hold Sites (`REC-06`)

- **`network_recorder.py`** (runs on Playwright callbacks / caller threads, **zero** worker thread today):
  - `network_recorder.py:415`, `437`, `460`: `seal_and_flush()` calls `self.storage.finalize_transaction(txn)` **while holding `self.lock`**.
  - `network_recorder.py:472`: `seal_and_flush()` calls `self.storage.write_websocket_state(ws_state)` **while holding `self.lock`**.
  - `network_recorder.py:517`, `536`: `handle_page_close()` calls `self.storage.finalize_transaction(txn)` and `self.storage.write_websocket_state(ws_state)` **while holding `self.lock`**.
  - `network_recorder.py:723`: `_persist_fallback_request_body()` calls `self.storage.save_request_body(pw_id, raw_post)` synchronously (off-lock, on Playwright thread).
  - `network_recorder.py:777`: `_finalize_response_body()` calls `self.storage.save_resource(txn.sequence, body, ext)` synchronously (off-lock, on Playwright thread).
  - `network_recorder.py:905`: `handle_request()` calls `self.storage.save_request_body(pw_id, raw_post_bytes)` synchronously on Playwright thread.
  - `network_recorder.py:1508`: `handle_request_failed()` calls `self.storage.save_navigation_record(nav_record)` synchronously on Playwright thread.
  - `network_recorder.py:1585`: `_finalize_txn()` calls `self.storage.finalize_transaction(txn)` synchronously on Playwright thread.
  - `network_recorder.py:1602`, `1626`, `1648`: `attach_cdp_websocket`, `attach_cdp_websocket_handshake`, `attach_cdp_websocket_close` call `self.storage.write_websocket_state(ws_state)` **while holding `self.lock`**.
  - `network_recorder.py:1686`: `attach_cdp_websocket_frame()` calls `self.storage.save_websocket_frame(request_id, seq, raw_bytes, is_text)` synchronously on Playwright thread.
  - `network_recorder.py:1715`: `attach_cdp_websocket_frame()` calls `self.storage.write_websocket_frame(ws_state, frame)` **while holding `self.lock`**.
- **`browser_manager.py`** (all run synchronously on `BrowserManager.run()` Playwright thread):
  - `browser_manager.py:752`: `self.recorder.storage.save_navigation_record(record)`
  - `browser_manager.py:833`: `self.recorder.storage.save_dom_snapshot(record, html_bytes)`
  - `browser_manager.py:903`: `self.recorder.storage.save_download_record(record)`
  - `browser_manager.py:948`: `self.recorder.storage.save_interaction_record(...)` / `save_mutation_record(record)`
  - `browser_manager.py:1045`: `self.recorder.storage.save_interaction_record(record)`
- **`storage.py`** (opens and closes files on **every** write + single-shot `f.write(body)` + `hashlib.sha256(body)` in RAM):
  - `save_resource` (`storage.py:117-160`): `with open(temp_path, "wb") as f: f.write(body)` then `hashlib.sha256(body).hexdigest()`.
  - `save_request_body` (`storage.py:162-197`): same single-shot write + hash.
  - `save_dom_snapshot` (`storage.py:216-305`): same single-shot write + hash, then `open(self.dom_manifest_path, "a")`.
  - `save_navigation_record` (`storage.py:307-360`): opens/closes `navigation.jsonl` and `navigation_log.txt` every call.
  - `save_mutation_record` (`storage.py:362-379`): opens/closes `mutations.jsonl` every call.
  - `save_download_record` (`storage.py:381-398`): opens/closes `downloads.jsonl` every call.
  - `save_interaction_record` (`storage.py:400-455`): opens/closes `interaction.jsonl` and `interaction_log.txt` every call.
  - `_write_to_manifest` / `_write_to_log` (`storage.py:478-547`): opens/closes `manifest.jsonl` and `network_log.txt` every call.
  - `save_websocket_frame` (`storage.py:610-646`): single-shot write + hash.
  - `_write_websocket_to_manifest` / `_write_websocket_to_log` / `_write_websocket_frame_to_log` (`storage.py:662-752`): opens/closes `websocket.jsonl` and `websocket_log.txt` every call.

### 2.2 Unbounded Memory & Missing Size Caps (`SAF-02`, `SAF-03`)

- **`config.py:112-113`**: Defines only `max_resource_size: int = 100 * 1024 * 1024` and `max_dom_snapshot_size: int = 50 * 1024 * 1024`. **No** `max_request_body_size`, **no** `max_ws_frame_size`, **no** `max_persist_queue_items`, **no** `max_persist_queue_bytes` exist.
- **`models.py:16-24`**: `BodyStatus` verbatim values:
  ```python
  class BodyStatus(str, Enum):
      PENDING = "PENDING"
      SAVED = "SAVED"
      EMPTY = "EMPTY"
      NOT_APPLICABLE = "NOT_APPLICABLE"
      SKIPPED_DISABLED = "SKIPPED_DISABLED"
      SKIPPED_TOO_LARGE = "SKIPPED_TOO_LARGE"
      UNAVAILABLE = "UNAVAILABLE"
      FAILED_WRITE = "FAILED_WRITE"
  ```
  Missing `SKIPPED_QUEUE_OVERFLOW = "SKIPPED_QUEUE_OVERFLOW"`. `[VERIFIED: models.py:16-24]`
- **`network_recorder.py:760-773`**: Calls `body = response_obj.body()` **without** any preflight `Content-Length` header check or CDP `encodedDataLength` check; only checks `len(body) > self.cfg.max_resource_size` **after** pulling the entire response into Python RAM (`network_recorder.py:771`).
- **`browser_manager.py:655`**: `cdp.on("Network.loadingFinished", lambda event: self.recorder.attach_cdp_loading_finished(event.get("requestId")))` drops `event.get("encodedDataLength")`.
- **`network_recorder.py:890-910`, `1118-1127`, `1347-1356`**: Request body reads (`request.post_data_buffer`, `request.post_data`) have **zero** size cap before copying bytes, hashing, or calling `save_request_body()`.
- **`network_recorder.py:1665-1695`**: `attach_cdp_websocket_frame()` decodes `base64.b64decode(payload_data)` with **zero** frame-size cap, and retains full `payload_str` for text frames `< 1000` bytes (or any size if `save_response_bodies=False`!).
- **`network_recorder.py:1713`**: `ws_state.frames.append(frame)` retains every `WebSocketFrame` in RAM forever on open sockets (`O(total_frames)` memory).
- **`models.py:84`**: `frames: List[WebSocketFrame] = field(default_factory=list)` (still present; `storage.py:669` already calls `d.pop("frames", None)` when writing `"type": "connection"` rows to `websocket.jsonl`!).

### 2.3 Unbounded Queues & O(N) Treeview Eviction (`SAF-04`)

- **`gui.py:40-41`**: `self.gui_queue = queue.Queue()` and `self.gui_msg_queue = queue.Queue()` — both **unbounded**.
- **`record_cli.py:108-109`**: `state_queue: queue.Queue = queue.Queue()` and `recorder_event_queue: queue.Queue = queue.Queue()` — **unbounded** and `recorder_event_queue` is **never drained** in headless CLI mode, leaking every `GUIEvent` (which holds full `TransactionState` references!).
- **`browser_manager.py:99`**: `self.command_queue = queue.Queue()` — **unbounded**.
- **`gui.py:394-398`**: Treeview row eviction runs `oldest_seq = min(self.tree_item_map.keys())` — **`O(N)` scan** on every insert beyond 2,000 rows.
- **`network_recorder.py:476`**: `self.gui_queue.put({"type": "COMPLETED"})` sends a control-style dict onto the UI event queue (and `gui.py:375` ignores all `dict` events anyway).

### 2.4 Synchronous Blocking Tkinter UX & `new_session()` Race (`SAF-08`)

- **`gui.py:230-243`**: `stop_recording()` calls `self.recorder.stop_recording()` **synchronously on the Tkinter main thread** (blocks up to `drain_timeout = 5.0s` + disk flush). It also calls `stop_recording()` **without** collecting `context.cookies()` from the live browser (`stop_browser=False`), leaving `context_cookies: []` in `session.json` when the user clicks Stop before closing Chrome.
- **`gui.py:342`, `351`**: `poll_queues()` calls `self.stop_recording()` synchronously when `state == "ERROR"` or `state == "CLOSED"`.
- **`gui.py:245-279`**: `new_session()` spawns a thread, **but** passes `join_timeout=3.0` (`gui.py:263`, `267`), which is shorter than `NetworkRecorder.drain_timeout=5.0`! When `prev_browser_manager.is_alive()` is still true, `_reset_ui_for_new_session()` shows `"Browser: Still Closing"` instead of waiting for full drain + worker + browser exit. It also uses `self.root.after(0, ...)` from the background thread (`gui.py:270-273`).
- **`gui.py:428-445`**: `on_closing()` calls `finalize_capture_session(..., join_timeout=1.0)` **synchronously on the Tk thread**.
- **`gui.py:370`**: `self.root.after(50, self.poll_queues)` never saves or cancels its timer ID on close.
- **`main.py:26`**: `root.protocol("WM_DELETE_WINDOW", app.on_closing)` binds window close to `app.on_closing`.

### 2.5 Replay WebSocket Disk Format Compatibility Check

- **`storage.py:665-674`** `[VERIFIED: storage.py:665-674]`:
  - Connection row: `d = ws_state.to_dict(); d["type"] = "connection"; d.pop("frames", None)`
  - Frame row: `d = frame.to_dict(); d["type"] = "frame"`
- **`replay/loader.py:293-295`** `[VERIFIED: replay/loader.py:293-295]`: `iter_websocket_events()` yields raw dicts from `websocket.jsonl`.
- **`replay/session.py:178`**: Consumes `("websocket events", self.loader.iter_websocket_events())` solely to detect presence of recorded WebSocket activity.
- **Conclusion:** Removing `ws_state.frames.append(frame)` requires **zero** change to `replay/loader.py` or `replay/session.py`.

### 2.6 Current On-Disk Line Ending Inventory

Verified via raw byte count this session:

| File | Current On-Disk Line Ending | Counts |
|------|-----------------------------|--------|
| `config.py` | **LF** | `crlf=0, lf_only=135` |
| `models.py` | **CRLF** | `crlf=247, lf_only=0` |
| `resource_classifier.py` | **CRLF** | `crlf=107, lf_only=0` |
| `storage.py` | **CRLF** | `crlf=844, lf_only=0` |
| `network_recorder.py` | **CRLF** | `crlf=1754, lf_only=0` |
| `browser_manager.py` | **CRLF** | `crlf=1046, lf_only=0` |
| `record_cli.py` | **CRLF** | `crlf=237, lf_only=0` |
| `gui.py` | **CRLF** | `crlf=445, lf_only=0` |
| `test_recorder_unit.py` | **LF** | `crlf=0, lf_only=244` |
| New `persistence_worker.py` & new `recorder_tests/*.py` | **LF** | Matches Phase 1/2 new-file convention |

> **Note:** `git status --short` shows `README.md` and `config.py` still carry pre-existing uncommitted WIP edits. Preserve them verbatim when adding Phase 3 fields to `config.py`.

---

## 3. Exact Design Decisions for `REC-06` (`PersistenceWorker`)

### 3.1 Module Location & Dependencies

Create a small, focused, stdlib-only module **`persistence_worker.py`** at repo root (~220–260 lines):
- Imports only: `collections.deque`, `dataclasses`, `hashlib`, `logging`, `threading`, `time`, `typing`, `config.AppConfig`, `models.BodyStatus`, `models.ResourceRecord`, `models.StorageWriteResult`, `storage.StorageManager`.
- Zero Playwright imports; zero `NetworkRecorder` imports (preserves acyclic DAG: `config/models/classifier → storage → persistence_worker → network_recorder → browser_manager → record_cli/gui`).

### 3.2 `WriteTask` & Job Kinds

Use a frozen `@dataclass(frozen=True)` snapshot so producers cannot mutate payloads after submission:

```python
@dataclass(frozen=True)
class WriteTask:
    kind: str
    # Supported kinds:
    #   "stage_resource"        -> payload: (seq, body_bytes, ext, mime_type) [binary, large]
    #   "finalize_transaction"  -> payload: TransactionState snapshot (deepcopy/copied fields)
    #   "resource_and_finalize" -> payload: (TransactionState snapshot, body_bytes, ext) [atomic!]
    #   "request_body"          -> payload: (req_id, body_bytes) [for Path 3/standalone; see causal note below]
    #   "dom_snapshot"          -> payload: (DOMSnapshotRecord snapshot, html_bytes)
    #   "navigation"            -> payload: NavigationRecord snapshot
    #   "mutation"              -> payload: MutationRecord snapshot
    #   "download"              -> payload: DownloadRecord snapshot
    #   "interaction"           -> payload: InteractionRecord snapshot
    #   "ws_state"              -> payload: WebSocketState snapshot (frames always empty!)
    #   "ws_frame"              -> payload: (ws_state_snapshot, WebSocketFrame snapshot, Optional[bytes] raw_bytes, bool is_text)
    #   "flush_barrier"         -> payload: threading.Event (set after all prior tasks complete)
    payload: Any
    estimated_bytes: int
    required: bool = True
    seq: Optional[int] = None
```

### 3.3 Causal Resource-Before-Manifest Ordering (Zero Race, Zero Blocking)

Single-consumer FIFO execution guarantees strict causal order on disk **without** blocking the Playwright thread for SHA-256 or disk writes:

1. **Response bodies:**
   - **Path 1 (`handle_response`):** Submits `kind="stage_resource"` with `(txn.sequence, body_bytes, ext, txn.content_type)` immediately after `response.body()` returns off-lock. The worker writes `resources/<seq><ext>` atomically (64 KiB chunked write + incremental SHA-256) and stores the result in its **worker-local** dict `self._staged_resources[seq] = (Optional[ResourceRecord], BodyStatus.value)`.
   - Later, when `_finalize_txn(txn)` submits `kind="finalize_transaction"` (with `txn.sequence`), the worker pops `self._staged_resources.pop(txn.sequence, None)`:
     - If present and `ResourceRecord` succeeded: attaches `txn.resource` and sets `txn.body_status = BodyStatus.SAVED.value` (if still pending/pending-write) **before** calling `storage.finalize_transaction(txn)`.
     - If present and write failed (`BodyStatus.FAILED_WRITE.value`): leaves `txn.resource = None`, sets `txn.body_status = BodyStatus.FAILED_WRITE.value`, and propagates the sticky error on `StorageManager`.
     - If a `stage_resource` task was **dropped due to queue overflow**, the producer records `self._overflow_seqs.add(seq)` (or sets `txn.body_status = BodyStatus.SKIPPED_QUEUE_OVERFLOW.value` immediately) — better yet: mark `txn.body_status = BodyStatus.SKIPPED_QUEUE_OVERFLOW.value` directly on the live `txn` (under `recorder.lock`) **and** store `seq` in worker-local `self._staged_resources` only when accepted, so the finalized manifest row truthfully shows `SKIPPED_QUEUE_OVERFLOW` with `resource: null`!
   - **Path 2 & Path 3 (`handle_request_finished`):** `_finalize_response_body(txn, response_obj)` reads `body` off-lock right before `_finalize_txn(txn)` runs; it submits `stage_resource` (or directly bundles `(txn, body, ext)` as `kind="resource_and_finalize"` so one single queue item handles both write + manifest!). Note: `stage_resource` before `finalize_transaction` also works identically for Path 1/2/3 — one uniform mechanism with **zero** divergence! Just ensure `finalize_transaction` never overwrites an explicit `BodyStatus.EMPTY`, `NOT_APPLICABLE`, `SKIPPED_DISABLED`, `SKIPPED_TOO_LARGE`, `SKIPPED_QUEUE_OVERFLOW`, or `UNAVAILABLE`!
   - **Orphan cleanup on worker stop:** After draining all queued tasks in `drain_and_stop()`, clear `self._staged_resources` (if a Path-1 `handle_response` staged a resource whose `txn` was finalized with a different path, avoid retaining bytes; `self._staged_resources` holds only tiny `ResourceRecord` metadata objects — never raw `bytes` — once each `stage_resource` completes!).
2. **Request bodies (`request_bodies/<safe_req_id>_request.bin`):**
   - Because `req_id` (`pw_id`) is known before `finalize_transaction`, the producer computes the **exact** deterministic relative path using `storage.predict_request_body_path(pw_id)` (using the exact same `sanitize_filename_component(pw_id, fallback="req")`, zero disk I/O!) and enqueues `kind="request_body"` `(pw_id, raw_post_bytes)`.
   - On the single FIFO worker, `save_request_body()` runs **before** any subsequent `finalize_transaction` referencing that `pw_id`!
   - **Subtle failure truthfulness (`SAF-05`):** What if `save_request_body()` fails on disk (e.g., disk full) or is dropped on queue overflow? Track `self._failed_req_bodies: set[str]` / `self._req_body_results: dict[str, StorageWriteResult]` on the worker. When `finalize_transaction` executes:
     - If `txn.post_data_file` was optimistically set to the predicted path and `pw_id` failed/overflowed: clear `txn.post_data_file = None` (and set `txn.post_data_truncated = True` / `txn.request_body_status = "FAILED_WRITE"` or `"SKIPPED_QUEUE_OVERFLOW"`), AND `StorageManager` already latches sticky `has_required_write_failure = True` on disk failure!
     - This prevents a dangling `post_data_file` path in `manifest.jsonl` while preserving `O(1)` producer enqueue!
3. **WebSocket frame payloads (`websocket/<safe_ws_id>/<seq>.<ext>`):**
   - Enqueue a **single** `kind="ws_frame"` task containing `(ws_state_snapshot, frame_snapshot, raw_bytes_or_None, is_text)`.
   - Inside the single consumer thread: if `raw_bytes is not None`, call `storage.save_websocket_frame(ws_id, seq, raw_bytes, is_text)` **first**; only if `res.ok` attach `frame.payload_file = res.path` and clear `frame.payload = None` (else leave `frame.payload = None` and record sticky error — never emit a dangling `payload_file`!). Then call `storage.write_websocket_frame(ws_state_snapshot, frame)`.
   - Zero race, zero dangling path, zero disk I/O on the Playwright thread!

### 3.4 Bounds, Backpressure & Drop Policy

New fields in `config.py` (`AppConfig`):
```python
max_request_body_size: int = 25 * 1024 * 1024      # 25 MiB per request body (SAF-02)
max_ws_frame_size: int = 10 * 1024 * 1024          # 10 MiB per WS frame payload (SAF-02/SAF-03)
max_persist_queue_items: int = 10_000              # REC-06
max_persist_queue_bytes: int = 256 * 1024 * 1024   # 256 MiB hard queued-bytes ceiling (REC-06)
```

Exact admission policy inside `PersistenceWorker.submit(task, *, block_timeout: float = 2.0) -> SubmitResult`:
- Guarded by `self._cond = threading.Condition(threading.Lock())`, tracking `self._queue: deque[WriteTask]`, `self._queued_bytes: int = 0`, `self._accepting: bool = True`, `self._worker_error: Optional[str] = None`.
- **If `not self._accepting` or worker thread crashed (`self._worker_error`):**
  - Do **not** silently succeed! If `task.required`, record `StorageWriteResult(ok=False, required=True, error=...)` directly on `StorageManager` (under `storage.lock`) so `has_required_write_failure = True` propagates to `SessionFinalizeResult` and CLI exit `3`.
  - Return `SubmitResult(accepted=False, reason="CLOSED" | "WORKER_CRASHED")`.
- **Large binary payloads (`stage_resource`, `request_body`, or `ws_frame` with `raw_bytes`):**
  - If `task.estimated_bytes > self.max_bytes`: reject immediately without waiting (`reason="TOO_LARGE"`), increment `dropped_bodies` (or `dropped_ws_frames`), drop bytes immediately.
  - Otherwise, if `len(self._queue) >= self.max_items` or `self._queued_bytes + task.estimated_bytes > self.max_bytes`: wait on `self._cond.wait(remaining)` up to `block_timeout` (only if not on the worker thread itself!).
  - If still full when timeout expires: **do not OOM** — reject bytes (`reason="QUEUE_OVERFLOW"`), increment `dropped_bodies` / `dropped_ws_frames`, and let caller record explicit `BodyStatus.SKIPPED_QUEUE_OVERFLOW.value` (for responses) or drop payload bytes while still emitting metadata (for WS frames / request bodies). **Never** silently lose the transaction row!
  - Note: For `ws_frame` overflow, submit metadata-only retry (`raw_bytes=None, payload=None, truncated=True`) as a small task so frame sequence/count remains truthful.
- **Required metadata / small tasks (`finalize_transaction`, `navigation`, `dom_snapshot`, `interaction`, `mutation`, `download`, `ws_state`):**
  - Wait on `self._cond.wait(remaining)` up to a longer bounded timeout (e.g., `5.0s`) for queue space. If still full or closed, record a required `StorageWriteResult(ok=False, required=True, error="Persistence queue overflow/closed")` on `StorageManager` so `finalize()` fails honestly (exit `3` in CLI).
- **Note on `stage_resource` overflow vs `REC-06` honesty:**
  - Should `SKIPPED_QUEUE_OVERFLOW` flip `has_required_write_failure = True`? Keep it as a **tracked metric** (`dropped_bodies` in `session.json` + `storage_errors` warning, `BodyStatus.SKIPPED_QUEUE_OVERFLOW` in `manifest.jsonl`) OR fail required write? Follow the Phase 1 policy-skip distinction (`01-02-SUMMARY.md`): `max_resource_size` skips are policy skips (`required=False`), whereas **worker crash / closed-while-accepting / disk write `OSError` / metadata-task drop** MUST flip `has_required_write_failure = True` (`required=True`)! Expose `dropped_bodies`, `dropped_ws_frames`, and `dropped_tasks` prominently in `session.json` and `SessionFinalizeResult` so overflow is never hidden.

### 3.5 Lazy Long-Lived Buffered File Handles in `StorageManager`

Current `storage.py` calls `open(..., "a")` and closes the OS file handle on **every single event** (~thousands of syscalls/sec under load on Windows NTFS). Upgrade `StorageManager` to keep lazy append handles:
- `init_files()` keeps exclusive `"x"` creation and closes immediately (preserves `test_init_files_uses_exclusive_create` `[VERIFIED: recorder_tests/test_storage_contract.py:85-93]`).
- `_get_append_handle(path: str)` opens `open(path, "a", encoding="utf-8", buffering=65536)` **lazily on first write** and caches in `self._open_handles: Dict[str, TextIO]`.
  - Keeping lazy open preserves `test_required_manifest_write_failure_is_sticky_and_fails_finalize` (`builtins.open` monkeypatched after `__init__`!) `[VERIFIED: recorder_tests/test_storage_contract.py:293-325]`.
  - Avoids holding idle file descriptors for `mutations.jsonl` / `downloads.jsonl` / `websocket.jsonl` when unused.
- Flush cached handles inside `flush_handles()` (called by `PersistenceWorker` on `flush_barrier`, periodically every e.g. 0.5s / 256 writes, and before closing) and close **all** cached handles deterministically in `StorageManager.close_handles()` invoked during `StorageManager.finalize()` (inside a `try/finally` so a flush/close `OSError` is recorded as a required write error!).
- Note: On `test_required_manifest_write_failure_is_sticky_and_fails_finalize`, when `seq=1` fails inside `open()`, nothing is cached; when `builtins.open` is restored for `seq=2`, the handle opens cleanly and succeeds. For `test_non_required_log_write_failure_does_not_fail_finalize`, `network_log.txt` fails to open on `seq=1` and on summary write, matching existing assertions verbatim!

### 3.6 Worker Crash, Shutdown & Drain Sequence

1. **Worker run loop:** Wraps each task execution in `try/except Exception as exc`:
   - Records `StorageWriteResult(ok=False, required=task.required, error=f"PersistenceWorker task {task.kind} failed: {exc}")` on `StorageManager` under `storage.lock`.
   - Continues draining remaining tasks (does **not** kill the thread on one bad record!).
   - Wraps the outer loop itself in `try/except BaseException` to latch `self._worker_error`, mark `has_required_write_failure = True` on `StorageManager`, wake all waiters (`self._cond.notify_all()`), and signal any pending `flush_barrier` events so callers **never deadlock** on a crashed worker.
2. **`flush(timeout: float = 10.0) -> bool`:** Enqueues a `flush_barrier` `threading.Event` and calls `event.wait(timeout)`. Note: raises/returns `False` immediately if called from the worker thread itself (self-deadlock guard) or if worker is dead.
3. **`drain_and_stop(timeout: float = 30.0) -> bool`:**
   - Under `self._cond`: set `self._accepting = False`, `self._stop_requested = True`, `notify_all()`.
   - Join worker thread with `timeout` (`self._thread.join(timeout=timeout)`).
   - If still alive after timeout: record required failure `StorageWriteResult(ok=False, required=True, error="PersistenceWorker did not drain within timeout")` on `StorageManager` and return `False`.
   - Otherwise call `self.storage.flush_handles()` and return `self._worker_error is None`.
4. **Teardown order inside `finalize_capture_session()`:**
   1. `recorder.begin_drain()` (stops new admissions)
   2. `recorder.wait_for_inflight(drain_timeout)` (skip if `startup_failed`)
   3. If `stop_browser` and `browser_manager`: `bm.stop()`, `bm.join(timeout=join_timeout)` (while `recorded_hosts` is intact)
      Else if `browser_manager` and `browser_manager.is_alive()`: `browser_manager.snapshot_cookies()` (via `command_queue` on Playwright thread, while `recorded_hosts` is intact)
   4. `recorder.seal_and_flush()`:
      - Enqueues final orphan transactions & open `ws_state` snapshots to `PersistenceWorker` (do **not** hold `recorder.lock` during `drain_and_stop()`!)
      - Calls `self.persistence_worker.drain_and_stop(timeout=30.0)`
      - Clears `loader_to_seq`, `recorded_hosts`, `_finalized_pw_ids` (preserves `frame_registry`!)
   5. `target_storage.finalize(session_status_override=...)`:
      - Flushes & closes all lazy buffered handles
      - Writes `SESSION SUMMARY` once (recording `dropped_ui_events`, `dropped_bodies`, `dropped_ws_frames`, `dropped_commands`)
      - Atomically writes `session.json` (with `session_status="FAILED_STORAGE"` if any required error or worker crash/timeout occurred)
      - Returns `SessionFinalizeResult`

> **Critical deadlock rule:** `seal_and_flush()` MUST release `self.lock` **before** calling `self.persistence_worker.drain_and_stop()`, because a worker task or `submit()` error path could observe `storage.lock` (strict lock ordering: never hold `storage.lock` while acquiring `recorder.lock`, and never hold `recorder.lock` while waiting for `PersistenceWorker` to drain!).

### 3.7 `NetworkRecorder` Integration & Unit Test Compatibility

- Signature:
  ```python
  class NetworkRecorder:
      def __init__(
          self,
          storage: StorageManager,
          gui_queue: Optional[queue.Queue] = None,
          cfg: Optional[AppConfig] = None,
          drain_timeout: float = 5.0,
          failure_group_window_sec: float = 2.0,
          persistence_worker: Optional[PersistenceWorker] = None,
      ):
  ```
- When `persistence_worker is None`, `NetworkRecorder` **automatically constructs and starts a real `PersistenceWorker(storage, cfg=self.cfg)`** — guaranteeing **100%** of disk writes run off-thread in production GUI, CLI, and direct callers (zero silent sync bypass).
- Expose `recorder.flush_persistence(timeout: float = 10.0) -> bool` for deterministic test assertions mid-session and `recorder.persistence_worker` property/attribute.
- In `prepare_next_session(new_storage)`: assert previous worker is stopped (or call `drain_and_stop()`), create a fresh `PersistenceWorker(new_storage, cfg=self.cfg)` and start it.
- Note on `BrowserManager` direct writes (`navigation`, `dom_snapshot`, `download`, `mutation`, `interaction`): route them through `self.recorder.submit_storage_task(...)` (or `self.recorder.persistence_worker`) so **every** writer shares the single consumer thread and FIFO ordering (`storage.py` handles are never accessed concurrently from two threads!).

---

## 4. Exact Design Decisions for `SAF-02` (Size Bounds, Chunked Write/Hash & Sanitization)

### 4.1 3-Tier Response Body Size Cap (Before Unbounded RAM)

1. **Tier 1 — Preflight cutoffs (BEFORE calling `response.body()`):**
   - Helper `_parse_content_length(headers: Dict[str, str]) -> Optional[int]`:
     - Case-insensitive lookup for `"content-length"` (HTTP/2 lowercase or mixed-case).
     - Handle comma-separated duplicates safely (take max valid non-negative int; ignore malformed/negative values).
     - If `parsed_len is not None and parsed_len > self.cfg.max_resource_size`: skip `response.body()` entirely, set `txn.body_status = BodyStatus.SKIPPED_TOO_LARGE.value`.
   - CDP `Network.loadingFinished.encodedDataLength`:
     - Update `browser_manager.py:655`:
       ```python
       cdp.on(
           "Network.loadingFinished",
           lambda event: self.recorder.attach_cdp_loading_finished(
               event.get("requestId"),
               encoded_data_length=event.get("encodedDataLength"),
           ),
       )
       ```
     - Store `encoded_data_length: Optional[int]` on `PendingCDPRecord` (and copy onto `TransactionState` or pass into `_finalize_response_body()`).
     - On `attach_cdp_loading_finished(request_id, error=None, encoded_data_length=None)`: when `error is None` and `encoded_data_length is not None`, record it on `pending_cdp[request_id]` OR `active_transactions[request_id]` (if already correlated!). Note: check `if encoded_data_length > self.cfg.max_resource_size` in `_finalize_response_body()` before calling `response_obj.body()`.
2. **Tier 2 — Post-read cap (handles compressed/chunked responses where wire size < decompressed size):**
   - Immediately after `body = response_obj.body()`, check `if len(body) > self.cfg.max_resource_size:` → immediately drop `body = None` (no SHA-256, no worker enqueue!) and set `txn.body_status = BodyStatus.SKIPPED_TOO_LARGE.value`.
3. **Tier 3 — Chunked worker disk write & incremental SHA-256:**
   - Replace single-shot `f.write(body)` + `hashlib.sha256(body)` in `storage.py` (`save_resource`, `save_request_body`, `save_dom_snapshot`, `save_websocket_frame`) with a single shared helper:
     ```python
     def _write_bytes_atomic_chunked(
         filepath: str,
         data: bytes,
         *,
         chunk_size: int = 65536,
     ) -> Tuple[int, str]:
         temp_path = filepath + ".tmp"
         hasher = hashlib.sha256()
         view = memoryview(data)
         total = len(view)
         try:
             with open(temp_path, "wb") as f:
                 for offset in range(0, total, chunk_size):
                     chunk = view[offset:offset + chunk_size]
                     f.write(chunk)
                     hasher.update(chunk)
             os.replace(temp_path, filepath)
             return total, hasher.hexdigest()
         except Exception:
             try:
                 if os.path.exists(temp_path):
                     os.remove(temp_path)
             except OSError:
                 pass
             raise
     ```
   - Using `memoryview` avoids slicing copies of multi-megabyte buffers during write & hash.

### 4.2 Explicit Request-Body Cap (`max_request_body_size`)

Apply at **all three** request-body extraction sites (`handle_request` at `network_recorder.py:890-910`, `handle_request_finished` Path 2/3 at `1118-1127`, `handle_request_failed` Path 2/3 at `1347-1356`) via one shared helper `_read_bounded_request_body(request, cfg)`:

- Read `request.post_data_buffer` (or `request.post_data` fallback).
- Measure exact byte length (`len(raw_post_bytes)` or `len(post_data.encode("utf-8"))`).
- **If length `> cfg.max_request_body_size` (default `25 MiB`):**
  - Drop `raw_post_bytes = None`, `post_data = None`, `post_data_file = None`.
  - **CRITICAL:** Set **`post_data_sha256 = None`** (never hash a truncated/dropped body — `replay/matcher.py` trusts `post_data_sha256` as exact full-body equality!).
  - Set `post_data_truncated = True` (optional defaulted field on `TransactionState` — **no** `SCHEMA_VERSION` bump needed since `replay/loader.py` accepts extra optional fields).
  - Increment `self.counters["dropped_request_bodies"]`.
  - Log a warning with URL & byte size.
- **If `len <= cfg.max_request_body_size`:** compute exact SHA-256 and submit to `PersistenceWorker` (if binary / `not post_data`).
- **Important Note:** Also check `StorageManager.save_request_body()` itself: enforce `if len(body) > self.cfg.max_request_body_size:` returning policy-skip `StorageWriteResult(ok=False, error="exceeded max_request_body_size", required=False)` (mirroring `save_resource()`).

### 4.3 WebSocket Frame Size Cap (`max_ws_frame_size`)

In `attach_cdp_websocket_frame()` (`network_recorder.py:1651-1719`):
- **Preflight BEFORE `base64.b64decode()`** (binary frames): estimated decoded size is `(len(payload_data) * 3) // 4`; if estimated decoded size `> self.cfg.max_ws_frame_size + 3`, skip decoding!
- **Preflight BEFORE `.encode("utf-8")`** (text frames): if `len(payload_data) > self.cfg.max_ws_frame_size` (ASCII lower bound is 1 byte/char), skip encoding!
- **Post-decode exact check:** if `len(raw_bytes) > self.cfg.max_ws_frame_size`, drop `raw_bytes = None`, `payload_str = None`, set `truncated = True`, record `payload_size = exact_or_estimated_len`, increment `ws_state.dropped_frames`, and still emit metadata row to `websocket.jsonl`.
- **Also fix existing bug:** For text frames `< 1000` bytes when `save_response_bodies=True` or any text frame when `save_response_bodies=False`, `payload_str` previously bypassed `save_websocket_frame` size capping completely. The preflight check above fixes both cases!
- Enforce `if len(payload) > self.cfg.max_ws_frame_size:` inside `StorageManager.save_websocket_frame()` as defense-in-depth (policy skip `required=False`).

### 4.4 Path & ID Sanitization Audit

Already hardened in Phase 1 (`SAF-09`):
- `storage.py:126` (`save_resource`): uses `_sanitize_extension(ext) or ".bin"`.
- `storage.py:163` (`save_request_body`): uses `sanitize_filename_component(req_id, fallback="req")`.
- `storage.py:244, 247` (`save_dom_snapshot`): uses `sanitize_filename_component()` for `page_id`/`frame_id` and regex `^[0-9]+$` for `snapshot_id`.
- `storage.py:611` (`save_websocket_frame`): uses `sanitize_filename_component(ws_id, fallback="ws")`.
- **Phase 3 addition:** Extract `predict_request_body_path(req_id)` using the exact same `sanitize_filename_component(req_id, fallback="req")` helper, and verify `save_resource`, `save_request_body`, `save_websocket_frame`, and `save_dom_snapshot` all share `_write_bytes_atomic_chunked()`. Also sanitize `ws_id` with `max_len=80` and verify `seq` is positive `int` in `save_resource` / `save_websocket_frame`.

### 4.5 Conditional Spike (`S2`): CDP Streaming — Decision: **DEFERRED**

- Verified directly in this session that Playwright `1.65.2`'s `Response` object exposes only:
  `['all_headers', 'body', 'finished', 'frame', 'from_service_worker', 'header_value', 'header_values', 'headers', 'headers_array', 'http_version', 'json', 'ok', 'on', 'once', 'remove_listener', 'request', 'security_details', 'server_addr', 'status', 'status_text', 'text', 'url']` — **no streaming byte iterator exists**.
- **Decision:** Do **NOT** implement CDP `Network.streamResourceContent` / `Fetch.takeResponseBodyAsStream` + `IO.read` in Phase 3 baseline. Enabling the `Fetch` domain adds IPC pause/resume overhead to every single HTTP request in Chromium and introduces request-interception failure modes. Preflight `Content-Length` + CDP `encodedDataLength` + post-read cap + chunked worker write/hash cover both known-large and compressed/chunked oversized bodies cleanly.
- **Explicit trigger to run spike `S2` later:** Only if a Phase 3 integration test or real workload shows unlabelled `Transfer-Encoding: chunked` streaming responses (no `Content-Length`, incomplete `encodedDataLength` at `response` time) bypassing preflight and causing unacceptable Python RAM spikes (`> max_resource_size * 2` peak RSS).

---

## 5. Exact Design Decisions for `SAF-03` (`O(1)` WebSocket Persistence)

### 5.1 `models.py` Changes (Non-Breaking, `SCHEMA_VERSION = 2`)

On `WebSocketFrame`:
- Add defaulted field: `truncated: bool = False` (indicates payload dropped due to `max_ws_frame_size` or queue overflow).

On `WebSocketState`:
- **Keep** `frames: List[WebSocketFrame] = field(default_factory=list)` for backward attribute compatibility (e.g., existing tests checking `ws_state.frames == []` `[VERIFIED: recorder_tests/test_capture_lifecycle.py:157, 345]`), **never** appending to it at runtime.
- Add `O(1)` summary counters:
  ```python
  frame_count: int = 0
  total_bytes: int = 0
  dropped_frames: int = 0
  ```
- In `WebSocketState.to_dict()`: keep `d.pop("frames", None)` (already done by `storage.py:669`!).

### 5.2 Incremental Persistence & Immutable Snapshots

In `network_recorder.py`:
- Add helper `_snapshot_ws_state(ws_state: WebSocketState) -> WebSocketState` returning a fresh shallow/dict-copied `WebSocketState` with `frames=[]` and copied `handshake_request_headers` / `handshake_response_headers`.
  - **Why:** Passing live mutable `ws_state` to `PersistenceWorker` would race worker JSON serialization against concurrent handshake/close/counter updates under `recorder.lock`!
- In `attach_cdp_websocket`, `attach_cdp_websocket_handshake`, `attach_cdp_websocket_close`, `handle_page_close`, and `seal_and_flush`:
  - Mutate `ws_state` under `self.lock`, take `_snapshot_ws_state(ws_state)`, and submit `kind="ws_state"` to `PersistenceWorker` (off-lock if possible, or non-blocking enqueue — **never** doing disk I/O inside `self.lock`!).
- In `attach_cdp_websocket_frame`:
  - **Remove** `ws_state.frames.append(frame)` (`network_recorder.py:1713`).
  - Under `self.lock`: verify `self._state == CaptureState.RECORDING` and `request_id in self.active_websockets`; increment `self.seq_counter`, `ws_state.frame_count += 1`, `ws_state.total_bytes += payload_size`, and (if truncated) `ws_state.dropped_frames += 1`; snapshot `ws_state`.
  - Release `self.lock` and submit **one** `kind="ws_frame"` task `(ws_state_snap, frame, raw_bytes_for_disk, is_text)` to `PersistenceWorker`.
  - Memory per open WebSocket connection is strictly **`O(1)`** regardless of whether 100 or 1,000,000 frames traverse the socket.
- Also in `storage.py:_write_websocket_to_log()`: optionally emit `FRAMES: {ws_state.frame_count} (bytes={ws_state.total_bytes}, dropped={ws_state.dropped_frames})` when closing.

### 5.3 On-Disk Format Guarantee (`websocket.jsonl`)

Unchanged from Phase 1/2:
- Connection rows: `{"id": ..., "page_id": ..., "url": ..., "created_time": ..., ..., "frame_count": N, "total_bytes": B, "dropped_frames": D, "type": "connection"}` (no `"frames"` array).
- Frame rows: `{"sequence": ..., "websocket_id": ..., "timestamp": ..., "direction": ..., "payload_type": ..., "payload_size": ..., "payload_file": ..., "payload": ..., "truncated": bool, "type": "frame"}`.
- Binary/large-text payloads (`not is_text or payload_size >= 1000`): written atomically via 64 KiB chunks to `websocket/<safe_ws_id>/<seq:06d>.<txt|bin>` by the worker **before** appending the frame row to `websocket.jsonl`.
- 100% compatible with `replay/loader.py:iter_websocket_events()` and `replay/session.py:178`.

---

## 6. Exact Design Decisions for `SAF-04` (3-Queue Topology & `O(1)` Treeview Eviction)

### 6.1 Exact 3-Queue Contract

| Queue | Class / Owner | `maxsize` | Contents | CLI Mode | Overflow / Full Policy |
|-------|---------------|-----------|----------|----------|------------------------|
| **`control_queue`** | `BrowserManager` (`gui_msg_queue` param alias) + GUI async workers | `256` | Low-volume `{"type": "STATE", "state": ...}` dicts (`STARTING`, `WAITING_FOR_CHROME_DEBUG`, `CONNECTING_CHROME`, `READY`, `ERROR`, `CLOSED`, `RECORDING_STOPPED`, `NEW_SESSION_READY`, `READY_TO_DESTROY`) | Active (`queue.Queue(maxsize=256)`) | Non-blocking `put_nowait()`; if full for terminal states (`ERROR`/`CLOSED`/`RECORDING_STOPPED`/`NEW_SESSION_READY`), log warning + latch fallback flag (`self._pending_terminal_state`) or evict oldest non-terminal message; **never** drop terminal state silently or block Playwright thread indefinitely. |
| **`ui_event_queue`** | `NetworkRecorder` (`gui_queue` param alias) | `4096` (GUI) / **`None`** (CLI) | `GUIEvent` (`STARTED`, `UPDATED`, `COMPLETED`, `FAILED`) and `{"type": "WS_UPDATED", "stats": ...}` | **`None` (null sink)** — skip constructing ephemeral `partial_txn` and `GUIEvent` objects completely! | Non-blocking evict-oldest: `try: put_nowait(ev)` → `except queue.Full:` pop oldest via `get_nowait()`, retry `put_nowait(ev)` (max 2 attempts), increment `self.counters["dropped_ui_events"]` and `self.dropped_ui_events` under `self.lock`. |
| **`command_queue`** | `BrowserManager` | `8192` | `attach_cdp`, `capture_dom`, `navigation`, `navigatedWithinDocument`, `navigation_failed`, `record_interaction`, `record_mutation`, `record_download`, `snapshot_cookies`, `evaluate`, `goto`, `go_back`, `go_forward`, `reload`, `iframe_eval`, `new_page`, `close_page` | Active (`queue.Queue(maxsize=8192)`) | See deadlock rule below! |

### 6.2 Deadlock Hazard on `command_queue` (Critical!)

`cdp.on("Page.frameNavigated", ...)`, `page.on("load", ...)`, `_on_download`, `_on_interaction`, and `_on_mutation` execute **on the Playwright thread itself** — the **exact same thread** that runs `BrowserManager._drain_commands()`!
- Calling blocking `self.command_queue.put(cmd)` from a Playwright/CDP callback when `command_queue` has hit `maxsize=8192` **permanently deadlocks the entire browser**.
- **Required helper `BrowserManager._enqueue_command(cmd: dict, *, critical: bool = False) -> bool`:**
  - Always use `self.command_queue.put_nowait(cmd)` from Playwright/CDP callbacks (i.e., when `threading.current_thread() is self` or default non-blocking).
  - On `queue.Full`:
    - For non-critical commands (`capture_dom`, `record_mutation`, `record_interaction`): drop immediately, increment `self.dropped_commands` (guarded by a tiny `self._cmd_stats_lock`), rate-limit warning logs (e.g., log 1st drop, then every 500th).
    - For critical commands (`attach_cdp`, `navigation`, `navigatedWithinDocument`, `navigation_failed`, `record_download`, `snapshot_cookies`): if caller is **another** thread (e.g., GUI/bg stop worker calling `snapshot_cookies`), wait up to `timeout` via `put(cmd, timeout=...)`; if caller **is** the Playwright thread itself, log error immediately and increment `self.dropped_critical_commands` (never block!) — or maintain a tiny unbounded-never-intended overflow deque? Better: keep a separate small `self._control_cmd_queue: queue.Queue(maxsize=64)` checked first inside `_drain_commands()` specifically for `snapshot_cookies` and `attach_cdp`? Actually, `self.dropped_critical_commands` + non-blocking `put_nowait` is simple, deterministic, and strictly bounded — plus routing `snapshot_cookies` via a dedicated 1-slot/small `self._priority_commands` (`queue.Queue(maxsize=16)`) drained first guarantees Stop's cookie snapshot succeeds instantaneously even if a page flooded 8,192 mutations!
- Remove `self.gui_queue.put({"type": "COMPLETED"})` from `network_recorder.py:476` (control signal doesn't belong on `ui_event_queue`; `gui.py:375` already ignored all dicts, and async Stop now sends `RECORDING_STOPPED` on `control_queue`).

### 6.3 `O(1)` Treeview Eviction in `gui.py`

Replace `gui.py:394-398`:
```python
self._tree_order: deque = deque()  # stores inserted txn.sequence in FIFO order
self.tree_item_map: dict = {}      # sequence -> Treeview item id
self._max_tree_rows: int = 2000
```
On `event.type == "STARTED"`:
```python
if txn.sequence not in self.tree_item_map:
    item = self.tree.insert("", "end", values=(...), tags=tags)
    self.tree_item_map[txn.sequence] = item
    self._tree_order.append(txn.sequence)
    while len(self._tree_order) > self._max_tree_rows:
        oldest_seq = self._tree_order.popleft()
        oldest_item = self.tree_item_map.pop(oldest_seq, None)
        if oldest_item and self.tree.exists(oldest_item):
            self.tree.delete(oldest_item)
```
In `_reset_ui_for_new_session()`: clear **both** `self._tree_order.clear()` and `self.tree_item_map.clear()`.
In `update_stats()`: surface `dropped_ui_events` when `> 0` (e.g., `UI Dropped: {dropped}`).

### 6.4 Backward Compatibility for Existing Callers & Tests

- Keep `NetworkRecorder.__init__(storage, gui_queue=None, ...)` with parameter name `gui_queue` (now typed `Optional[queue.Queue] = None`, aliased via `self.ui_event_queue` property or attribute) so all existing positional/keyword calls in `test_recorder_unit.py` and `recorder_tests/` continue working.
- Keep `BrowserManager.__init__(recorder, gui_msg_queue, ...)` with parameter name `gui_msg_queue` (aliased as `self.control_queue = gui_msg_queue`) so `test_record_cli_contract.py` and `test_recorder_unit.py` stay compatible.
- In `record_cli.py`: pass `state_queue = queue.Queue(maxsize=256)` and `recorder_event_queue = None`!

---

## 7. Exact Design Decisions for `SAF-08` (Non-Blocking Tkinter Stop, New Session & Close)

### 7.1 `BrowserManager.snapshot_cookies()` via `command_queue` (Playwright Thread Affinity)

Add to `BrowserManager`:
- `self._priority_commands: queue.Queue = queue.Queue(maxsize=32)` — drained **before** `self.command_queue` inside `_drain_commands()`, so `snapshot_cookies` cannot get starved by 8,192 queued mutations.
- Helper method:
  ```python
  def snapshot_cookies(self, timeout: float = 3.0) -> bool:
      if not self.is_alive():
          return False
      if threading.current_thread() is self:
          self._collect_cookies_now()
          return True
      done = threading.Event()
      result: dict = {}
      try:
          self._priority_commands.put(
              {"action": "snapshot_cookies", "event": done, "result": result},
              timeout=timeout,
          )
      except queue.Full:
          logger.warning("Could not enqueue snapshot_cookies: priority queue full")
          return False
      finished = done.wait(timeout=timeout)
      if not finished:
          logger.warning("Timed out waiting for snapshot_cookies on Playwright thread")
          return False
      if result.get("error"):
          logger.warning("snapshot_cookies failed: %s", result["error"])
          return False
      return True
  ```
- `_collect_cookies_now()` (runs **exclusively** on the Playwright thread, shared by `_drain_commands()` and `run()` `finally:` block!):
  - If `not self.context` or `not getattr(self.cfg, "save_cookies", True)`: return.
  - If `self._cdp_attached` (`main_chrome`): snapshot `recorded_hosts` under `self.recorder.lock`; if non-empty, call `self.context.cookies()`, filter via `_cookie_matches_hosts()`, store into `self.recorder.storage.final_cookies` under `storage.lock`.
  - Else (`isolated`): call `self.context.cookies()`, store into `self.recorder.storage.final_cookies` under `storage.lock`.
- Wire inside `finalize_capture_session()`:
  - When `stop_browser=False` and `browser_manager is not None` and `getattr(browser_manager, "snapshot_cookies", None)` and `getattr(browser_manager, "is_alive", lambda: False)()` and `not startup_failed`: call `browser_manager.snapshot_cookies(timeout=cookie_timeout)` **strictly AFTER `wait_for_inflight()` and BEFORE `seal_and_flush()`** (so `recorder.recorded_hosts` is still populated for `main_chrome` cookie scoping!).
  - When `stop_browser=True` (CLI, GUI New Session, GUI Close): `bm.stop()` + `bm.join()` executes `run()`'s `finally:` block which calls `_collect_cookies_now()` automatically before exiting.

### 7.2 Non-Blocking GUI State Machine

Add flags on `AppGUI.__init__`:
- `self._stopping: bool = False`
- `self._stop_thread: Optional[threading.Thread] = None`
- `self._resetting_session: bool = False`
- `self._closing: bool = False`
- `self._poll_after_id: Optional[str] = None`
- `self._pending_close_destroy: bool = False`

**All background workers post results to `self.gui_msg_queue` (`control_queue`) — NEVER calling `self.root.after()` or touching Tkinter widgets from background threads!**

1. **User clicks Stop Recording (`stop_recording()`):**
   - If `self._stopping or self._resetting_session`: return.
   - If `not self.recorder or self.recorder.state not in (CaptureState.RECORDING, CaptureState.DRAINING)`: update button states (`btn_start` enabled iff `bm.is_alive()`, `btn_stop` disabled) and return immediately.
   - Set `self._stopping = True`. Disable `btn_start`, `btn_stop`, `btn_new_session`, `btn_launch`, `cmb_mode`. Set `lbl_browser_status` to `"Browser: Stopping & Flushing..."` (`#ff9800`).
   - Capture locals (`recorder`, `browser_manager`, `storage`, `control_q = self.gui_msg_queue`).
   - Spawn daemon thread `_stop_worker`:
     ```python
     res = finalize_capture_session(
         recorder,
         browser_manager,
         storage,
         stop_browser=False,
     )
     _put_control(control_q, {"type": "STATE", "state": "RECORDING_STOPPED", "finalize_result": res})
     ```
   - `poll_queues()` receives `"RECORDING_STOPPED"`:
     - Clears `self._stopping = False`, `self._stop_thread = None`.
     - If `self._closing`: ignore UI re-enable.
     - If `res is not None and not res.ok`: surface `res.storage_errors` in `self._last_error`, `lbl_browser_status` (`"Browser: Storage ERROR"`, red), `lbl_stats`.
     - Else if not `self._last_error`: update `lbl_browser_status` (`"Browser: Running"` if alive else `"Browser: Stopped"`), show clean saved summary + capture dir in `lbl_stats` (including `dropped_ui_events` / `dropped_bodies` if `> 0`).
     - Enable `btn_start` iff `bm` alive; keep `btn_stop` disabled; enable `btn_new_session`.

2. **Browser emits `ERROR` or `CLOSED` in `poll_queues()`:**
   - **Never** call synchronous `self.recorder.stop_recording()`.
   - If `not self._resetting_session` and `not self._stopping`: trigger async stop (`self._begin_async_stop(from_browser_exit=True)`), which skips `snapshot_cookies` cleanly because `bm.is_alive()` is already false/exiting, drains `PersistenceWorker`, and calls `storage.finalize()`.
   - Wait to re-enable `btn_launch` / `cmb_mode` until `RECORDING_STOPPED` arrives if a recording was active (prevents launching a new browser before the old worker finishes flushing!).

3. **User clicks New Session (`new_session()`):**
   - If `self._resetting_session`: return.
   - Set `self._resetting_session = True`. Disable all controls (`btn_launch`, `btn_start`, `btn_stop`, `btn_new_session`, `cmb_mode`). Show `"Browser: Closing & Draining..."`.
   - Capture `stop_thread = self._stop_thread`, `recorder`, `browser_manager`, `storage`, `control_q`.
   - Spawn daemon thread `_new_session_worker`:
     - If `stop_thread is not None and stop_thread.is_alive()`: `stop_thread.join(timeout=35.0)` (waits for in-flight Stop drain & cookie snapshot first!).
     - Run `finalize_capture_session(recorder, browser_manager, storage, stop_browser=True, join_timeout=30.0)` (if `recorder is not None`), or `browser_manager.stop(); browser_manager.join(timeout=30.0)`.
     - **Verify full exit:** `prev_worker = getattr(recorder, "persistence_worker", None)`; wait for `prev_worker.is_alive()` to be False as well (already drained by `seal_and_flush()`).
     - Post `{"type": "STATE", "state": "NEW_SESSION_READY", "finalize_result": res, "prev_bm": browser_manager, "prev_worker": prev_worker, "stop_thread": stop_thread}` onto `control_q`.
   - `poll_queues()` receives `"NEW_SESSION_READY"`:
     - Clears `self._resetting_session = False`, enables `btn_new_session`.
     - If `res is not None and not res.ok`: show red `"Browser: Storage ERROR"`, do **NOT** auto-launch!
     - If `(prev_bm and prev_bm.is_alive())` or `(prev_worker and prev_worker.is_alive())` or `(stop_thread and stop_thread.is_alive())`: show red `"Browser: Still Closing"`, do **NOT** auto-launch!
     - Otherwise: clear `self._tree_order` + `self.tree_item_map` + Treeview items, enable `btn_launch` + `cmb_mode`, and call `self.launch_browser()`.

4. **User closes window (`on_closing()`):**
   - Guard re-entrancy (`if self._closing: return`). Set `self._closing = True`.
   - Disable all buttons; show `"Browser: Finalizing before exit..."`.
   - Spawn daemon thread `_close_worker` (joins `_stop_thread` if active, calls `finalize_capture_session(..., stop_browser=True, join_timeout=10.0)`, logs errors if `not res.ok`, posts `{"type": "STATE", "state": "READY_TO_DESTROY"}` to `control_q`).
   - Keep `poll_queues()` running solely to receive `READY_TO_DESTROY` (with a safety wall-clock deadline e.g. `15.0s` checked in `poll_queues()` so closing never hangs forever if Chromium is wedged).
   - On `READY_TO_DESTROY` (or close deadline): cancel `self._poll_after_id` via `self.root.after_cancel(self._poll_after_id)` and call `self.root.destroy()`.
   - In `poll_queues()`: wrap `self.root.after(50, self.poll_queues)` storing `self._poll_after_id` (and skip rescheduling if `self._destroyed` or `tk.TclError`).

---

## 8. Subtle Interactions, Race Conditions & Pitfalls

1. **Existing tests that read `manifest.jsonl` / `request_bodies/` immediately without flushing (`REC-06`):**
   - With `PersistenceWorker` enabled by default on `NetworkRecorder`, tests that inspect disk right after `handle_request_finished()` / `handle_request_failed()` without calling `stop_recording()` or `flush_persistence()` will race the worker thread!
   - Affected files & exact tests:
     - `test_recorder_unit.py`: `test_handle_request_failed_navigation_with_none_frame_does_not_crash` (`line 153-160`). (Note: `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw` already calls `stop_recording(drain_timeout=0.05)` which drains the worker automatically!)
     - `recorder_tests/test_correlation_integrity.py`: `test_unmatched_lookup_leaves_bucket_intact`, `test_ambiguous_collision_emits_candidates_without_cross_wiring`, `test_all_three_paths_save_response_bodies`, `test_body_status_semantics`, `test_failure_group_pairs_symmetrically_and_does_not_collapse_retries`, `test_failure_group_sets_ambiguity_when_multiple_unpaired_siblings_exist`, `test_post_data_sha256_uses_exact_raw_bytes_and_schema_version_2`, `test_playwright_ipc_reads_occur_off_lock`, `test_failed_and_incomplete_finalizations_never_leave_body_status_pending`, `test_handle_request_failed_path3_saves_binary_post_data_buffer`, `test_duplicate_handle_response_for_correlated_pw_id_is_ignored`, `test_handle_request_finished_path3_saves_binary_post_data_buffer`, `test_path2_fallback_preserves_body_without_orphans`, `test_attach_cdp_response_skips_unknown_and_deduplicates_request_id`, `test_late_duplicate_handle_response_after_finish_is_ignored`.
     - **Clean fix:** Add `recorder.flush_persistence()` right inside `_read_manifest(recorder, storage)` helper in `test_correlation_integrity.py` and call it once in `test_recorder_unit.py`. Zero hacky sync-mode toggles!
2. **`test_capture_lifecycle.py:296-346` (`test_handle_request_and_ws_frame_recheck_state_under_lock`):**
   - Monkeypatches `storage2.save_websocket_frame = _racing_save_ws_frame` expecting it to fire **synchronously** during `attach_cdp_websocket_frame()` before line 343 asserts `hook_called == [True]`!
   - Under `REC-06`, `save_websocket_frame` runs on the `PersistenceWorker` thread, so the test must either call `recorder2.flush_persistence()` before asserting `hook_called == [True]` or test the state recheck via a racing `base64` / `submit` / pre-lock hook (update explicitly in the same plan as `REC-06`!).
3. **`test_record_cli_contract.py:242-270` (`test_trailing_state_error_behind_gui_events_exits_1_failed_runtime`):**
   - Line 265 calls `self.recorder.gui_queue.put({"type": "WS_UPDATED", "stats": i})`. Once `record_cli.py` passes `ui_event_queue=None` (`SAF-04`), line 265 will raise `AttributeError`! Update that test to assert `self.recorder.gui_queue is None` and verify `state_queue` stays isolated.
4. **`test_storage_contract.py:293-348` (`monkeypatch.setattr(builtins, "open", ...)`):**
   - Both tests patch `builtins.open` **after** `StorageManager(isolated_capture_dir)` returns, checking `"a" in mode`. Lazy-opening append handles on first write (instead of inside `init_files()`) keeps these tests working smoothly!
5. **`StorageManager` lock ordering & `PersistenceWorker.drain_and_stop()`:**
   - **Never** hold `NetworkRecorder.lock` while calling `drain_and_stop()` or `flush()` (deadlock risk).
   - **Never** hold `StorageManager.lock` while acquiring `NetworkRecorder.lock`.
   - Enforce strict order: `NetworkRecorder.lock` → `PersistenceWorker._cond` (non-blocking or outside `recorder.lock` for blocking wait!), and `PersistenceWorker` worker thread → `StorageManager.lock`.
6. **Self-deadlock on `command_queue`:**
   - Never call blocking `command_queue.put()` from a Playwright/CDP callback thread (same thread as `_drain_commands()`).
7. **Playwright Sync API thread affinity (`greenlet.error`):**
   - Never pass `Request`, `Response`, `Frame`, `Page`, or `Download` objects inside `WriteTask` to `PersistenceWorker` or inside `GUIEvent` (note: keep `GUIEvent.transaction` as `TransactionState`, which contains only plain Python fields!).
8. **Mutable `ws_state` & `TransactionState` race across threads:**
   - Always pass an immutable snapshot (`_snapshot_ws_state()`, `copy.deepcopy(txn)` or dataclass field copy) into `PersistenceWorker` so the worker thread never serializes a dict/object being concurrently mutated by `NetworkRecorder`.
9. **`stats` thread safety for `gui.py:update_stats()`:**
   - `StorageManager._update_stats()` runs on `PersistenceWorker` under `self.storage.lock`; `gui.py:update_stats()` reads `dict(self.storage.stats)` under `self.storage.lock` (`gui.py:421`). Completely thread-safe!
10. **`handle_page_close()` / `seal_and_flush()` `record_write` ordering:**
    - When `seal_and_flush()` runs, enqueue all orphan `finalize_transaction` and `ws_state` snapshots **before** calling `persistence_worker.drain_and_stop()`. If a `stage_resource` for a Path-1 `handle_response` was submitted before `seal_and_flush()`, FIFO ordering guarantees it finishes first, leaving `self._staged_resources[seq]` ready when the orphan `finalize_transaction` runs!
11. **`record_cli.py` `StorageManager` double-cleanup:**
    - `record_cli.py` already calls `bm.stop()`, `bm.join(timeout=10.0)`, drains `state_queue`, then calls `finalize_capture_session(..., stop_browser=False, drain_timeout=0.0)`. With `PersistenceWorker`, `seal_and_flush()` inside `finalize_capture_session()` drains the worker before `storage.finalize()` runs — keeping the exact single-finalize contract and exit codes `0`/`1`/`2`/`3` intact!
12. **Playwright `response.body()` + `preflight` edge cases:**
    - Don't trust `Content-Length` on `Content-Encoding: gzip/br` responses for **allowing** a body (post-read cap still protects RAM!). Only use `Content-Length > max_resource_size` or `encodedDataLength > max_resource_size` for **rejecting** oversized responses before reading.
    - Guard `int(val)` parsing for malformed headers (`Content-Length: abc`, negative numbers, comma-separated `100, 100`).
    - Check `Content-Length: 0` is **not** skipped as `SKIPPED_TOO_LARGE` (`0 <= max_resource_size` proceeds to `response.body()` -> `BodyStatus.EMPTY.value`!).
13. **Line endings on Windows (`CRLF` vs `LF`):**
    - Preserve CRLF on `models.py`, `resource_classifier.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `record_cli.py`, `gui.py`; preserve LF on `config.py`, `test_recorder_unit.py`, and all new files (`persistence_worker.py`, `recorder_tests/*.py`).
14. **Off-limits repo boundary:**
    - Do **not** touch `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `captures/`, or `user_data/`.

---

## 9. Recommended Plan Breakdown

Structure Phase 3 into **3 clean, dependency-ordered plans** (one plan per wave, zero overlapping edits on the same file across parallel plans):

### Plan 03-01 (Wave 1): `persistence_worker.py`, `config.py`, `models.py`, `storage.py` (`REC-06` core + `SAF-02` storage/chunking + `SAF-03` model counters)
- **Files:** `config.py` (LF), `models.py` (CRLF), `storage.py` (CRLF), `persistence_worker.py` (NEW, LF), `recorder_tests/test_persistence_worker.py` (NEW, LF)
- **Scope:**
  - Add `max_request_body_size`, `max_ws_frame_size`, `max_persist_queue_items`, `max_persist_queue_bytes` to `AppConfig` (preserving uncommitted `config.py` WIP edits verbatim!).
  - Add `BodyStatus.SKIPPED_QUEUE_OVERFLOW`, defaulted `TransactionState.post_data_truncated: bool = False` (optional `request_body_status: Optional[str] = None`), `WebSocketFrame.truncated: bool = False`, and `WebSocketState.frame_count`/`total_bytes`/`dropped_frames`.
  - Add `_write_bytes_atomic_chunked()` (64 KiB `memoryview` write + incremental SHA-256), `predict_request_body_path()`, lazy buffered append handles + `flush_handles()`/`close_handles()`, `save_request_body()`/`save_websocket_frame()` size guards, and `runtime_metrics` support in `write_session_info()`/`finalize()` inside `storage.py`.
  - Create `persistence_worker.py` with `WriteTask`, `SubmitResult`, `PersistenceWorker` (item + byte budgets, causal `_staged_resources` + `_req_body_results`, atomic `ws_frame`, `flush()`, `drain_and_stop()`, crash latching, sticky error propagation).
  - Write unit tests for worker causal ordering, item/byte backpressure, overflow status, worker crash/disk-error propagation, chunked SHA-256, lazy handle flush/close.

### Plan 03-02 (Wave 2): `network_recorder.py`, `browser_manager.py`, `record_cli.py` (`REC-06` wiring + `SAF-02` preflight/caps + `SAF-03` `O(1)` WS + `SAF-04` queue separation + `snapshot_cookies()`)
- **Files:** `network_recorder.py` (CRLF), `browser_manager.py` (CRLF), `record_cli.py` (CRLF), `test_recorder_unit.py` (LF), `recorder_tests/test_correlation_integrity.py` (CRLF/preserve), `recorder_tests/test_capture_lifecycle.py` (CRLF/preserve), `recorder_tests/test_record_cli_contract.py` (CRLF/preserve), `recorder_tests/test_resource_bounds.py` (NEW, LF)
- **Scope:**
  - Wire `PersistenceWorker` as default on `NetworkRecorder` (all disk I/O off `self.lock` and off Playwright thread; immutable snapshots; `flush_persistence()`; drain before `storage.finalize()` in `seal_and_flush()`/`finalize_capture_session()`; fresh worker in `prepare_next_session()`).
  - Add `_parse_content_length()` + CDP `encodedDataLength` wiring (`browser_manager.py:655`), post-read response cap, `_read_bounded_request_body()` (zero truncated SHA-256!), and WS frame preflight size cap before `base64.b64decode()`.
  - Remove `ws_state.frames.append(frame)` (`O(1)` WS memory) and update counters (`frame_count`, `total_bytes`, `dropped_frames`).
  - Implement bounded `ui_event_queue` (evict-oldest + `dropped_ui_events`, `None` null sink in `record_cli.py`), bounded `control_queue` (`maxsize=256`), bounded `command_queue` (`maxsize=8192`) with deadlock-free non-blocking Playwright enqueue helper, and `_priority_commands` (`maxsize=32`) + `BrowserManager.snapshot_cookies()`.
  - Route `BrowserManager`'s direct storage writes (`navigation`, `dom_snapshot`, `download`, `mutation`, `interaction`) through `recorder`'s `PersistenceWorker`!
  - Update affected Phase 1 assertions (`flush_persistence()` in `test_correlation_integrity.py` & `test_recorder_unit.py`, `test_handle_request_and_ws_frame_recheck_state_under_lock` in `test_capture_lifecycle.py`, `gui_queue is None` in `test_record_cli_contract.py`).
  - Add `recorder_tests/test_resource_bounds.py` covering `SAF-02`, `SAF-03`, `SAF-04`, and `REC-06` exit code `3` on worker failure.

### Plan 03-03 (Wave 3): `gui.py` (`SAF-04` `deque` Treeview eviction + `SAF-08` non-blocking Stop / New Session / Close)
- **Files:** `gui.py` (CRLF), `recorder_tests/test_gui_async_ux.py` (NEW, LF)
- **Scope:**
  - Bounded `self.gui_queue = queue.Queue(maxsize=4096)` and `self.gui_msg_queue = queue.Queue(maxsize=256)`.
  - `collections.deque` `O(1)` Treeview eviction (`_tree_order` + `tree_item_map`), clear both on New Session, show `dropped_ui_events` in `update_stats()` when `> 0`.
  - Non-blocking `stop_recording()`, `ERROR`/`CLOSED` handling, `new_session()` (waiting for full `_stop_thread` + `PersistenceWorker` + `browser_manager` exit before auto-launch), and `on_closing()` (canceling `self._poll_after_id`, draining via daemon thread, safety deadline).
  - Deliver all worker completion states strictly via `gui_msg_queue` (`control_queue`), zero `root.after()` or widget calls from background threads.
  - Add `recorder_tests/test_gui_async_ux.py` testing non-blocking Stop, `new_session()` gating on slow exit, `deque` eviction beyond 2,000 rows, cookie snapshot routing via `command_queue`, and safe `on_closing()` (skipping gracefully if Tk display unavailable).

> **Note:** Check `recorder_tests/test_gui_async_ux.py` against `test_recorder_unit.py::TestGUIFixes::test_poll_queues_updates_stats_for_small_batches` — both must pass cleanly!

---

## 10. Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | `pytest 9.2.0` + `pytest-timeout 2.4.0` (`websockets 15.0.1` available) `[VERIFIED: pip/metadata]` |
| Config file | `pytest-recorder.ini` (`testpaths = recorder_tests`, `pythonpath = .`, `timeout = 60`, `timeout_method = thread`, `addopts = -ra --strict-markers`) `[VERIFIED: pytest-recorder.ini:1-12]` |
| Legacy unittest check | `python -m unittest test_recorder_unit.py -v` |
| Quick run command | `pytest -c pytest-recorder.ini -m unit -x` |
| Full suite command | `pytest -c pytest-recorder.ini -x` |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| **REC-06** | `PersistenceWorker` causal ordering (`stage_resource` → `finalize_transaction`, `request_body` → `manifest`, `ws_frame` payload → JSONL), item & byte budgets, zero disk I/O under `NetworkRecorder.lock`, worker crash & disk `OSError` propagate to `SessionFinalizeResult(ok=False)` and `record_cli.py` exit `3` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_persistence_worker.py -x` | ❌ Wave 1 (`03-01`) |
| **REC-06** | Integration: live Playwright capture under burst requests produces complete `manifest.jsonl` + verified resource SHA-256s with Playwright reads off-lock | integration | `pytest -c pytest-recorder.ini -m integration recorder_tests/test_resource_bounds.py -x` | ❌ Wave 2 (`03-02`) |
| **SAF-02** | Preflight `Content-Length` and CDP `encodedDataLength` skip `response.body()` (`SKIPPED_TOO_LARGE`); post-read cap drops decompressed oversized bodies; `max_request_body_size` caps `post_data`/`post_data_buffer` and sets `post_data_sha256=None`; `Content-Length: 0` still yields `EMPTY`; 64 KiB chunked atomic write + SHA-256 matches `hashlib.sha256` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_resource_bounds.py -x` | ❌ Wave 2 (`03-02`) |
| **SAF-03** | 10,000 WebSocket frames leave `ws_state.frames == []`, `ws_state.frame_count == 10000`, bounded `tracemalloc`, all frame rows persisted incrementally to `websocket.jsonl`, oversized frames dropped pre-`b64decode` with `truncated=True`; replay `RecordingLoader.iter_websocket_events()` parses output cleanly | unit | `pytest -c pytest-recorder.ini recorder_tests/test_resource_bounds.py -x` | ❌ Wave 2 (`03-02`) |
| **SAF-04** | `record_cli.py` passes `ui_event_queue=None` (null sink, zero `GUIEvent` allocations) and bounded `control_queue(maxsize=256)`; GUI `ui_event_queue(maxsize=4096)` evicts oldest and increments `dropped_ui_events` on overflow; `command_queue(maxsize=8192)` never deadlocks when full on Playwright thread; `gui.py` Treeview evicts in `O(1)` via `deque` past 2,000 rows | unit | `pytest -c pytest-recorder.ini recorder_tests/test_resource_bounds.py recorder_tests/test_gui_async_ux.py -x` | ❌ Wave 2 & 3 (`03-02`, `03-03`) |
| **SAF-08** | `gui.py` `stop_recording()` returns immediately (<100 ms) while background drain sleeps; `new_session()` refuses to relaunch until both `browser_manager.is_alive()` and `persistence_worker.is_alive()` are False; `snapshot_cookies()` executes strictly on Playwright thread via `_priority_commands` before `seal_and_flush()` clears `recorded_hosts`; `on_closing()` cancels `after()` timer cleanly | unit | `pytest -c pytest-recorder.ini recorder_tests/test_gui_async_ux.py -x` | ❌ Wave 3 (`03-03`) |

### Sampling Rate
- **Per task commit:** `pytest -c pytest-recorder.ini -m unit -x`
- **Per wave merge:** `pytest -c pytest-recorder.ini -x` + `python -m unittest test_recorder_unit.py -v`
- **Phase gate:** Full suite green (all existing Phase 1 + Phase 2 tests + new Phase 3 unit & integration tests) + CRLF/LF verification + `git status` repo-boundary check.

### Wave 0 / New Test Gaps
- [ ] `recorder_tests/test_persistence_worker.py` — covers `REC-06` & `SAF-02` chunking/lazy handles (created in Plan `03-01`)
- [ ] `recorder_tests/test_resource_bounds.py` — covers `SAF-02`, `SAF-03`, `SAF-04`, and `REC-06` integration/exit code `3` (created in Plan `03-02`)
- [ ] `recorder_tests/test_gui_async_ux.py` — covers `SAF-04` `deque` eviction & `SAF-08` non-blocking Stop/New Session/Close + `snapshot_cookies()` (created in Plan `03-03`)
- [ ] Framework install: **None needed** (`pytest 9.2.0`, `pytest-timeout 2.4.0`, `websockets 15.0.1`, `playwright 1.65.2` already installed).

---

## Security Domain

`security_enforcement` is enabled (`ASVS level 1`, `[VERIFIED: .planning/config.json:80-82]`).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | Desktop local capture tool; full unredacted capture of auth cookies/tokens is intentional product behavior. |
| V3 Session Management | no | Captures browser sessions; does not authenticate users. |
| V4 Access Control | no | Local operator tool; `replay/` containment enforced in Phase 2 (`SAF-06`). |
| V5 Input Validation | yes | Strict `Content-Length`/`encodedDataLength` int parsing, pre-decode WS frame size cap, `sanitize_filename_component()` + `_sanitize_extension()` allowlist (`SAF-09`), numeric `snapshot_id` regex check, `predict_request_body_path()` reuse. |
| V6 Cryptography | yes | Stdlib `hashlib.sha256()` incremental chunked hashing only (no custom crypto). |

### Known Threat Patterns for Local Bounded Recording

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Memory exhaustion / DoS via huge response, compressed bomb, large POST, or WS frame flood | Denial of Service | Preflight `Content-Length`/`encodedDataLength`, post-read cap, `max_request_body_size`, pre-`b64decode` `max_ws_frame_size`, byte-budgeted `PersistenceWorker`, `O(1)` WS frame state, bounded queues. |
| Path traversal / Windows reserved names via `req_id` / `ws_id` / `ext` | Tampering | Reuse `sanitize_filename_component()` and `_sanitize_extension()` (`SAF-09`) inside `storage.py` and `predict_request_body_path()`. |
| Cross-thread crash or silent data loss on disk-full / worker failure | Repudiation / Integrity | Sticky `StorageWriteResult` errors, worker crash latch, `drain_and_stop()` before `storage.finalize()`, CLI exit `3`, visible GUI red error banner. |

---

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `max_request_body_size = 25 MiB`, `max_ws_frame_size = 10 MiB`, `max_persist_queue_items = 10_000`, `max_persist_queue_bytes = 256 MiB` are appropriate default ceilings for desktop/CLI workloads. | 3.4, 4.2, 4.3 | Configurable via `AppConfig`; easy to tune without code changes if real captures exceed defaults. |
| A2 | Adding optional defaulted fields (`post_data_truncated`, `frame_count`, `total_bytes`, `dropped_frames`, `truncated`) does not break any external consumer expecting strict `SCHEMA_VERSION = 2` field lists. | 4.2, 5.1 | Verified `replay/loader.py` and `replay/session.py` ignore unknown extra keys; `SCHEMA_VERSION` stays `2`. |
| A3 | Unlabelled streaming responses (`Transfer-Encoding: chunked` without `Content-Length`) exceeding `max_resource_size` are rare enough that deferred CDP streaming spike `S2` is not required for Phase 3 completion. | 4.5 | Revisit via spike `S2` if integration testing demonstrates unacceptable peak RSS spikes. |

---

## Sources

### Primary (HIGH confidence — verified directly in this session)
- Source code read in full: `config.py`, `models.py`, `resource_classifier.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `record_cli.py`, `gui.py`, `main.py`, `replay/loader.py`, `pytest-recorder.ini`
- Test code read in full: `test_recorder_unit.py`, `recorder_tests/conftest.py`, `recorder_tests/test_capture_lifecycle.py`, `recorder_tests/test_correlation_integrity.py`, `recorder_tests/test_record_cli_contract.py`, `recorder_tests/test_storage_contract.py`, `test_reliability_websockets.py`
- Phase 1 summaries: `01-01-SUMMARY.md`, `01-02-SUMMARY.md`, `01-03-SUMMARY.md`, `01-04-SUMMARY.md`
- Prior planning research: `.planning/research/ARCHITECTURE.md`, `.planning/research/PITFALLS.md`, `.planning/research/SUMMARY.md`
- Local runtime probe: Python `3.12.10`, Playwright `1.65.2` (`Response` API attributes confirmed — no streaming iterator), `pytest 9.2.0`, `pytest-timeout 2.4.0`, `websockets 15.0.1`, raw CRLF/LF counts, `git status --short`.

---

## Metadata

**Confidence breakdown:**
- Standard stack & bounds: **HIGH** (stdlib-only, verified versions, zero new dependencies)
- Architecture & concurrency: **HIGH** (every blocking call site, lock, queue, and race verified with line numbers)
- Existing test impacts: **HIGH** (exact conflicting test lines identified across all 4 affected test files)
- CDP streaming (`S2`): **MEDIUM / DEFERRED** (intentionally deferred unless unlabelled streams prove problematic)

**Research date:** 2026-12-23
**Valid until:** 2027-01-22 (30 days; stable stdlib + pinned Playwright `1.65.2`)
