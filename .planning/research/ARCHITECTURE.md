# Architecture Patterns: Browser Recorder & Replay Remediation

**Domain:** Multi-threaded Playwright session recorder & offline Strict Mock Mode replay engine
**Researched:** 2026-12-22
**Target Scope:** 37 audited findings (`R1–R14`, `S1–S11`, `P1–P7`, `T1`, `D1–D4`) across `browser_manager.py`, `network_recorder.py`, `storage.py`, `record_cli.py`, `gui.py`, `config.py`, `models.py`, `resource_classifier.py`, and `replay/`
**Explicit Boundary:** `gemini_code/` (`gcode`), `tests/`, and `pyproject.toml` are unrelated and out of scope; untouched. Full unredacted capture of all tabs, cookies, tokens, passwords, and inputs is intentional product behavior and retained.

---

## 1. Recommended Target Architecture

The target architecture preserves the existing acyclic DAG layering (`config/models/classifier → storage → worker → recorder → browser_manager → cli/gui`, with `replay/` depending only on stdlib + lazy Playwright) while fixing four structural flaws present in the current codebase:

1. **Blocking I/O & unbounded retention inside callback paths** (`R6`, `S2`, `S3`, `S8`)
2. **Conflated control and UI event queues** (`S4`)
3. **Partial capture gating & dual `finalize()` ownership** (`R1`, `S7`, `R12`)
4. **Silent storage failures & unisolated / lossy replay** (`S5`, `S6`, `P1–P7`)

```mermaid
flowchart TB
    subgraph Entry["Entry Points (Explicit AppConfig — no global mutation)"]
        GUI["gui.py: AppGUI<br/>(Tkinter main thread)"]
        CLI["record_cli.py: main()<br/>(Headless CLI)"]
        RCLI["replay_cli.py: main()<br/>(Replay CLI)"]
    end

    subgraph Queues["Separated Bounded Channels (S4)"]
        CTRL_Q["control_queue<br/>(unbounded or small, low-volume:<br/>STARTING / READY / ERROR /<br/>STOPPING / CLOSED / FINALIZED)"]
        UI_Q["ui_event_queue<br/>(GUI: bounded maxsize=4096,<br/>drop-oldest + dropped_count;<br/>CLI: None null sink)"]
        CMD_Q["command_queue<br/>(Playwright thread inbound actions)"]
    end

    subgraph Capture["Recording Subsystem"]
        BM["browser_manager.py: BrowserManager<br/>(Owns sync_playwright greenlet;<br/>preflight size check + body reads<br/>outside recorder lock)"]
        NR["network_recorder.py: NetworkRecorder<br/>(CaptureState machine: IDLE→RECORDING<br/>→DRAINING→SEALED; short RLock only;<br/>AMBIGUOUS_COLLISION; failure_group_id)"]
        FR["FrameRegistry<br/>(Lifetime tied to browser pages,<br/>NOT reset on stop_recording)"]
        PW["persistence_worker.py (new)<br/>(Dedicated daemon writer thread;<br/>item + byte-budgeted queue;<br/>streaming SHA-256 & flush)"]
        ST["storage.py: StorageManager<br/>(Microsec+UUID dir, exist_ok=False;<br/>long-lived buffered handles;<br/>returns StorageWriteResult;<br/>schema_version=1)"]
        RC["resource_classifier.py<br/>(Strict [a-z0-9]{1,9} ext whitelist)"]
    end

    subgraph Disk["Capture Directory Contract (schema_version=1)"]
        DIR["captures/YYYY-MM-DD_HH-MM-SS_ffffff_uuid8/<br/>session.json · manifest.jsonl · navigation.jsonl<br/>interaction.jsonl · mutations.jsonl · downloads.jsonl<br/>websocket.jsonl · dom.jsonl · *_log.txt<br/>resources/ · request_bodies/ · downloads/ · dom/ · websocket/"]
    end

    subgraph Replay["Replay Engine (replay/ — single-threaded strict isolation)"]
        RS["session.py: ReplaySession<br/>(service_workers='block', WS block,<br/>strict PASS truth contract)"]
        LD["loader.py: RecordingLoader<br/>(Single-pass stream; realpath<br/>commonpath containment; EOF policy)"]
        MT["matcher.py: RequestMatcher<br/>(Two-phase peek→dispatch→commit;<br/>exact body SHA-256; failure_group_id;<br/>full response interchangeability)"]
        NI["network.py: NetworkInterceptor<br/>(No status→200 coercion; no swallowed<br/>fulfill/abort; route_web_socket block)"]
        CO["coordinator.py: SequenceCoordinator<br/>(notify() after confirmed dispatch)"]
        PM["pages.py: PageManager<br/>(Primary + popup policy enforcement)"]
    end

    GUI --> CMD_Q
    CLI --> CMD_Q
    BM --> CTRL_Q --> GUI
    CTRL_Q --> CLI
    NR --> UI_Q --> GUI
    BM --> NR
    NR --> FR
    BM -->|"response.body() off-lock<br/>+ preflight size check"| PW
    NR -->|"immutable records / bytes"| PW
    NR --> RC
    PW -->|"StorageWriteResult"| ST
    ST -->|"sticky errors / ok"| NR
    ST --> DIR
    DIR --> LD
    RCLI --> RS
    RS --> LD
    RS --> MT
    RS --> NI
    RS --> CO
    RS --> PM
    NI --> MT
    NI --> LD
    NI --> CO
    NI --> PM
```

### Component Boundaries

| Component | Single Responsibility | Owns / Locks | Communicates With | Key Findings |
|-----------|----------------------|--------------|-------------------|--------------|
| `config.py` (`AppConfig`) | Immutable/explicit per-session config passed by constructor (removes import-order global mutation) | Value object | Passed into `StorageManager`, `NetworkRecorder`, `BrowserManager` | R13 |
| `models.py` | Typed dataclasses with `schema_version`, `body_status`, `post_data_sha256`, `failure_group_id`, `StorageWriteResult`, `SessionFinalizeResult` | None | All recorder modules | R2–R5, R14, S5 |
| `resource_classifier.py` | Content-Type / URL extension mapping with strict `[a-z0-9]{1,9}` whitelist and MIME/`.bin` fallback | Pure function | `NetworkRecorder` | S9 |
| `storage.py` (`StorageManager`) | Unique session dir creation, long-lived buffered JSONL/log handles, chunked disk writes & SHA-256, atomic `session.json`, sticky failure tracking, single idempotent `finalize()` | `self._io_lock` (touched **only** by `PersistenceWorker` & final `finalize()` after worker drain) | `PersistenceWorker`, `SessionFinalizer` | S1, S2, S3, S5, R14 |
| `persistence_worker.py` *(new helper or class inside `storage.py`)* | Decouples `NetworkRecorder` fast-path from disk I/O and SHA-256 hashing; enforces bounded item + byte budgets; drains on seal; reports `StorageWriteResult` | Bounded `deque` + `Condition` (`max_items`, `max_bytes`) | `NetworkRecorder` (producers), `StorageManager` (single consumer) | R6, S2, S3, S5, S8 |
| `network_recorder.py` (`NetworkRecorder` + `FrameRegistry`) | `CaptureState` machine, CDP/PW timing fingerprint correlation (`AMBIGUOUS_COLLISION`), shared body finalization policy, failure grouping, delayed CDP-only reconciliation, WS metadata tracking (no frame list retention) | Short-held `self.lock` (`RLock`) — **zero disk I/O, zero `response.body()`, zero `sleep()` inside lock** | `BrowserManager`, `PersistenceWorker`, `ui_event_queue` (optional) | R1–R6, R9, R11, R12, S2–S4 |
| `browser_manager.py` (`BrowserManager`) | Owns `sync_playwright()` greenlet thread; CDP/isolated attach; standalone/fixed JS observer; preflight size check + off-lock `response.body()` / `download.save_as()`; emits `control_queue` lifecycle messages | `command_queue` (Playwright thread owner) | `NetworkRecorder`, `control_queue`, `PersistenceWorker` (for binary saves) | R1, R6–R8, R10, S2, S4, S7 |
| `record_cli.py` | Arg validation, explicit `AppConfig`, `ui_event_queue=None`, startup/active polling of `control_queue` + `bm.is_alive()`, single `try/finally` finalize owner, clean stdout (`capture_dir` only) | Process lifecycle | `StorageManager`, `NetworkRecorder`, `BrowserManager` | S4, S5, S7 |
| `gui.py` (`AppGUI`) | Non-blocking Start/Stop/New Session via background coordinator thread; `deque`-backed 2,000-row Treeview; polls `control_queue` and bounded `ui_event_queue` | Tkinter main thread only | `BrowserManager`, `NetworkRecorder`, `StorageManager` | S4, S8 |
| `replay/loader.py` | Safe `resolve_path` containment, single-pass streaming JSONL iterator, blank-line filtering, EOF truncation flag, `schema_version` validation, lazy hash-verified body reads | Read-only filesystem | `ReplaySession`, `RequestMatcher`, `NetworkInterceptor`, `PageManager` | S6, P6, P7, R14 |
| `replay/matcher.py` | Exact `(normalised_url, METHOD, page_id)` + `post_data_sha256` matching, two-phase `peek_match`/`commit_match`, `failure_group_id` dedup, full response interchangeability check | Pending pool / optional SQLite index | `ReplaySession`, `NetworkInterceptor` | R5, P4, P5, P7 |
| `replay/network.py` | `**/*` HTTP route handler + `route_web_socket` blocker; zero status coercion; never swallows `fulfill`/`abort`; calls `coordinator.notify(seq)` after confirmed dispatch | `_fulfilled`, `_aborted` | `RequestMatcher`, `RecordingLoader`, `SequenceCoordinator`, `PageManager` | P2, P3, P5 |
| `replay/coordinator.py` | Tracks completed/pending sequence numbers; duplicate guard; supports end-of-replay completeness check | `_completed`, `_expected` | `ReplaySession`, `NetworkInterceptor` | P2 |
| `replay/session.py` | Single-pass load orchestrator, `service_workers="block"`, WS blocking, HTTPS policy, strict `PASS` truth evaluation | `_fatal_mismatches`, `_warnings` | All `replay/` components | P1–P3, P6, P7 |

> **Design rule — Keep `persistence_worker` small:** Put `PersistenceWorker` either in a focused ~180-line `persistence_worker.py` module or as a dedicated class in `storage.py` so existing imports remain simple and the acyclic dependency graph is preserved. Do **not** over-fragment `network_recorder.py` during remediation beyond clear helper methods/classes — only extract where it directly isolates a concurrency or state-machine boundary.

---

## 2. Lock-Free / Bounded Persistence Worker Design (`R6`, `S2`, `S3`, `S8`)

### Critical Playwright Thread-Ownership Constraint

Playwright's Sync API (`sync_playwright()`) binds every `Page`, `Frame`, `Request`, `Response`, and `Download` object to the **greenlet running inside `BrowserManager.run()`**. Verified against installed Playwright `1.65.2`:
- `Response` exposes only `body()`, `json()`, `text()`, and `finished()` — **no streaming byte iterator exists**.
- Therefore, **`response.body()` cannot be moved to a background worker thread**. Calling it off-thread crashes Playwright.
- What *can* and *must* be separated from `NetworkRecorder.lock` (`RLock`) and the event callback hot path:
  1. **Zero `response.body()` or `download.save_as()` inside `NetworkRecorder.lock`.**
  2. **Zero SHA-256 hashing, JSON serialization, text log formatting, `os.makedirs()`, or disk I/O inside `NetworkRecorder.lock` or on the Playwright thread.**

### Byte-Budgeted Persistence Queue

Use a `collections.deque` guarded by a tiny `threading.Lock` + `threading.Condition` (preferable over `queue.Queue`, which only counts items and cannot enforce a byte budget):

```python
@dataclass(frozen=True)
class WriteTask:
    kind: str               # "resource" | "request_body" | "transaction" | "dom" | "nav" | "interaction" | "mutation" | "download" | "ws_state" | "ws_frame"
    payload: Any            # immutable dict/dataclass snapshot or bytes
    estimated_bytes: int    # len(raw_bytes) or rough JSON payload size
    required: bool          # True for manifest/session/bodies; False for *_log.txt
    meta: dict              # seq, ext, req_id, ws_id, etc.
```

**Configured bounds (in `AppConfig`):**
- `max_persist_queue_items: int = 10_000`
- `max_persist_queue_bytes: int = 256 * 1024 * 1024` (256 MB hard RAM ceiling for queued binary bodies)
- `max_resource_size: int = 100 * 1024 * 1024` (100 MB per response body)
- `max_request_body_size: int = 25 * 1024 * 1024` (25 MB per request body — **new, fixes `S2`**)

**Admission policy (`PersistenceWorker.submit(task)`):**
- **Required metadata/small records (`required=True`, small):** wait briefly on `not_full` condition (backpressure during burst writes) with a safety timeout; if queue is already sealed or worker crashed, immediately record a `StorageWriteResult(ok=False, required=True, error="PERSISTENCE_WORKER_CLOSED")` on `StorageManager` so failure propagates (`S5`).
- **Large binary payloads (`resource` / `request_body` / large WS frame):** if `task.estimated_bytes > max_persist_queue_bytes` or wait times out, do **not** OOM — drop the in-memory bytes, mark `body_status="SKIPPED_QUEUE_OVERFLOW"`, increment `storage.dropped_bodies`, and still enqueue the transaction metadata record with the explicit status.
- **Ordering guarantee (single consumer):** One writer thread drains FIFO, ensuring `resources/<seq>.<ext>` is written *before* or *with* its `manifest.jsonl` row when submitted before the finalize task (even cleaner: attach the `ResourceRecord` inside the worker when writing the resource **or** return a `Future`/write-ticket if `manifest.jsonl` needs the final `sha256` & `file_path` — **preferred pattern below**).

### Resolving Resource SHA-256 / `file_path` Without Blocking the Playwright Thread

To avoid storing a `manifest.jsonl` line with missing `sha256`/`file_path` *and* without blocking Playwright to hash 100 MB inline:

- Each transaction gets a unique immutable `txn_snapshot` when finalized by `NetworkRecorder`.
- If a response body was captured, submit `(kind="resource_and_finalize", txn=txn_snapshot, body=body_bytes, ext=ext)` as a **single atomic worker task** (for Path 1 `handle_response` where `body` arrives before `requestfinished`, keep the `body` task keyed by `txn.sequence` with a `pending_resource_result` slot — the single FIFO worker processes `save_resource(seq)` first, stores the resulting `ResourceRecord` or `FAILED_WRITE` in its own worker-local map `self._resource_results[seq]`, and merges it when processing `finalize_transaction(seq)`!).
- Result:
  - **Zero blocking on Playwright thread** for SHA-256 or disk writes.
  - **Zero race condition** between `save_resource` and `manifest.jsonl` write (single writer thread guarantees causal order).
  - **Zero partial `ResourceRecord`** leaked into `manifest.jsonl` when a disk write fails (`S5`).
  - **Long-lived buffered file handles** inside `StorageManager` (opened once in `init_files()`, flushed periodically / on drain, closed once in `finalize()`), replacing the current per-event `open()`/`close()` churn.

### Response & Request Body Size Enforcement Before Unbounded RAM (`S2`)

Because Playwright `response.body()` returns the full buffer in Python memory:

1. **Tier 1 — Preflight cutoff (before calling `response.body()`):**
   - Check `response.headers.get("content-length")`. If parseable as `int > config.max_resource_size`, skip `response.body()` immediately and set `body_status = "SKIPPED_TOO_LARGE"`.
   - Also check CDP `Network.loadingFinished.encodedDataLength` (when available from Path 2/correlated CDP record): if wire length exceeds `config.max_resource_size`, skip `response.body()` and set `body_status = "SKIPPED_TOO_LARGE"`.
   - Skip body reads entirely for `HEAD`, `204`, `304`, and `3xx` redirects without entity bodies (`body_status = "NOT_APPLICABLE"`).
2. **Tier 2 — Post-read cap & request body cap:**
   - Note that chunked or compressed responses can decompress larger than `content-length`. Immediately after `response.body()`, check `len(body) > config.max_resource_size`; if exceeded, drop `body = None` before hashing/copying and set `body_status = "SKIPPED_TOO_LARGE"`.
   - For `request.post_data` / `request.post_data_buffer`: enforce `config.max_request_body_size` **before** persisting to `request_bodies/` or attaching inline `post_data` (record `post_data_truncated = True` / `request_body_status = "SKIPPED_TOO_LARGE"` and keep `post_data_sha256` only when exact full bytes are saved).
   - **Document explicitly:** Playwright Sync API does not offer a streaming response body API; preflight `content-length` + `encodedDataLength` prevents known-huge bodies from ever entering Python RAM, while post-read cap bounds disk & worker memory for unannounced/compressed oversized responses.
3. **Tier 3 — Disk streaming write & chunked SHA-256:**
   - In `StorageManager.save_resource()` / `save_download()`, write via chunked writes (or `shutil.copyfileobj` from `download.path()` / temp file) updating `hashlib.sha256()` incrementally, then atomic `os.replace(tmp, final)`.

### Incremental WebSocket Frame Persistence (`S3`)

- Remove `frames: List[WebSocketFrame]` accumulation from `WebSocketState` in `network_recorder.py` (keep `frame_count: int = 0` and optional `total_bytes: int = 0` for summary stats; keep `frames: List[WebSocketFrame] = field(default_factory=list)` empty in runtime or deprecate it on `models.WebSocketState.to_dict()` for schema compatibility).
- In `attach_cdp_websocket_frame()`:
  - Check `CaptureState` (`RECORDING` only, or `DRAINING` only for already-open WS if desired — cleaner: reject new WS creates in `DRAINING` and close/flush open WS records at end of drain).
  - Cap individual frame size against `config.max_ws_frame_size` (e.g., 10 MB) before base64 decoding / writing.
  - Submit immutable `WebSocketFrame` (+ raw bytes if `payload_file` needed) directly to `PersistenceWorker`. Drop references immediately.
  - Memory footprint per open WebSocket becomes **O(1)** regardless of session length.

### Non-Blocking Tkinter GUI Stop / Flush (`S8`)

Current `gui.py:stop_recording()` calls `self.recorder.stop_recording()` **synchronously on the Tkinter thread**, freezing the UI for up to 5+ seconds while draining. Target pattern:

1. User clicks **Stop Recording** → Tkinter thread disables `btn_stop`, shows `"Browser: Stopping & Flushing..."`, and spawns a single daemon thread `_stop_worker()` (guarded by `self._stopping: bool`).
2. `_stop_worker()` runs the single-owner stop sequence off the UI thread (see Section 4).
3. On completion, `_stop_worker()` pushes `{"type": "STATE", "state": "STOPPED", "finalize_result": result}` to `control_queue`.
4. Tkinter's `poll_queues()` handles `"STOPPED"`, re-enables controls, displays any `required_failures` alert banner (never silently swallowing `S5` errors!), and transitions cleanly.
5. **Fix `new_session()` overlap race (`gui.py:217-225`):** Current code joins the old `BrowserManager` for only `3s` while `stop_recording()` waits up to `5s`. Target: `_new_session_worker()` waits for the full drain + `bm.join()` (no premature launch while old thread still holds `user_data_dir` or CDP port), and only posts `READY_FOR_NEW_SESSION` to `control_queue` once the old thread has actually exited (`not old_bm.is_alive()`).

---

## 3. Dual Queue Separation (`S4`)

Eliminate the shared `gui_msg_queue` bug in `record_cli.py:72-73` where `GUIEvent` objects accumulate unboundedly and mix with lifecycle state messages.

| Queue | Owner / Producers | Consumer | Bounded? | Contents | Headless CLI Mode |
|-------|------------------|----------|----------|----------|-------------------|
| `control_queue` | `BrowserManager`, `NetworkRecorder` (final stop/error), stop worker | `AppGUI.poll_queues()` or `record_cli.py` main loop | Low-volume (~10 msgs/session); `maxsize=256` with non-blocking fallback log | `{"type": "STATE", "state": ...}` (`STARTING`, `WAITING_FOR_CHROME_DEBUG`, `CONNECTING_CHROME`, `READY`, `STOPPING`, `STOPPED`, `ERROR`, `CLOSED`) | **Active** — polled continuously during startup AND during recording wait loop (`bm.is_alive()` check) |
| `ui_event_queue` | `NetworkRecorder` (`STARTED`, `UPDATED`, `COMPLETED`, `FAILED`, `WS_UPDATED`) | `AppGUI.poll_queues()` | **Bounded `maxsize=4096`**; on `Full`, evict oldest (or drop event & increment `dropped_ui_events` counter) | `GUIEvent` / lightweight UI snapshot dict | **`None` (null sink)** — zero allocations, zero unbounded memory |
| `command_queue` | `AppGUI`, `BrowserManager` CDP/PW callbacks (`attach_cdp`, `navigation`, `record_interaction`, etc.) | `BrowserManager._drain_commands()` | **Bounded `maxsize=8192`**; drop/log low-priority `capture_dom` or `mutation` if saturated; never drop `attach_cdp`/`shutdown` | Command dicts executed on Playwright greenlet thread | **Active** |

**GUI Treeview O(1) eviction:** Replace `oldest_seq = min(self.tree_item_map.keys())` (`gui.py:322`, O(N) per row beyond 2,000) with a `collections.deque` storing inserted sequence numbers so eviction is O(1).

---

## 4. Capture Lifecycle State Machine & Single Finalize Owner (`R1`, `S7`, `R12`)

### State Machine (`CaptureState` enum)

```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> RECORDING : start_recording() [resets session maps (R12)]
    RECORDING --> DRAINING : begin_drain() [rejects new admissions]
    DRAINING --> SEALED : seal_and_flush() [flushes orphans + worker drain]
    SEALED --> IDLE : reset_for_new_session(new_storage) [GUI multi-session only]
    IDLE --> SEALED : abort() [startup failure cleanup]
    RECORDING --> DRAINING : fatal_error() [browser died / storage fatal]
```

**Invariants:**
- All transitions occur under `NetworkRecorder.lock` and validate the exact source state (no duplicate `begin_drain()`, no re-entering `RECORDING` from `DRAINING`).
- Keep `self.recording` as a read-only `@property` returning `self.state == CaptureState.RECORDING` for backward compatibility with existing callers/tests.
- `start_recording()` resets `loader_to_seq.clear()` and `recorded_hosts.clear()` (`R12`) and refuses to start if `self.state == CaptureState.SEALED` without an explicit `StorageManager` replacement (preventing writing into a finalized directory).
- **`FrameRegistry` lifetime decoupling:** `seal_and_flush()` **does NOT** replace `self.frame_registry = FrameRegistry()` while pages remain open. `FrameRegistry` is only cleared on `handle_page_close()` (`R9`) or when `BrowserManager` shuts down and closes its context. This fixes multi-recording sessions in the same GUI browser.

### Entry-Point Gating Matrix (`R1`)

Every single capture entry point checks `self.state` **before** incrementing counters, reading bodies, or enqueueing work:

| Entry Point | File | `IDLE` | `RECORDING` | `DRAINING` | `SEALED` |
|-------------|------|--------|-------------|------------|----------|
| `attach_cdp_request` | `network_recorder.py` | Drop | Admit | **Drop** | Drop |
| `handle_request` | `network_recorder.py` | Drop | Admit | **Drop** | Drop |
| `attach_cdp_response` | `network_recorder.py` | Drop | Process | Only if `request_id in pending_cdp` | Drop |
| `attach_cdp_loading_finished` | `network_recorder.py` | Drop | Process | Only if `request_id in pending_cdp` | Drop |
| `handle_response` | `network_recorder.py` | Drop | Process | Only if `pw_id in pending_pw or pw_id in pw_to_active` | Drop |
| `handle_request_finished` | `network_recorder.py` | Drop | Process | Only if `pw_id in pending_pw or pw_id in pw_to_active` | Drop |
| `handle_request_failed` | `network_recorder.py` | Drop | Process | Only if `pw_id in pending_pw or pw_id in pw_to_active` | Drop |
| `attach_cdp_websocket` | `network_recorder.py` | Drop | Admit | **Drop** | Drop |
| `attach_cdp_websocket_handshake/frame/close` | `network_recorder.py` | Drop | Process | Close/finalize only (drop new frames after drain cutoff) | Drop |
| `_handle_navigation_event` | `browser_manager.py` | Drop | Admit | **Drop** | Drop |
| `capture_frame_dom` / `capture_all_frames` | `browser_manager.py` | Drop | Admit | **Drop** (shutdown snapshot gated off once draining!) | Drop |
| `_handle_interaction` | `browser_manager.py` | Drop | Admit | **Drop** | Drop |
| `_handle_mutation` | `browser_manager.py` | Drop | Admit | **Drop** | Drop |
| `_handle_download` | `browser_manager.py` | Drop | Admit | **Drop** (unless already admitted before drain) | Drop |

> **Subtle check on `DRAINING` vs `BrowserManager.run()` shutdown DOM snapshot:** Currently `browser_manager.py:508` runs `self.capture_all_frames(page, page_id, "shutdown")` in `finally:`. Under `R1`, that creates records **after** `Stop` was requested. Either capture an explicit `"pre_stop"` snapshot *while still `RECORDING`* before `begin_drain()`, or remove the post-stop shutdown snapshot entirely so Start/Stop is a strict boundary.

### Single Finalize Owner & Strict Teardown Sequence (`S7`)

There must be **one** owner calling `storage.finalize()` per session — never both `recorder.stop_recording()` and `record_cli.py` (current double-finalize bug at `record_cli.py:119-121`), and never before `BrowserManager` exports `final_cookies` (current GUI race where `session.json` gets `context_cookies: []`).

Define one shared orchestration helper (e.g., `finalize_capture_session(recorder, bm, storage, *, stop_browser: bool, drain_timeout: float = 5.0) -> SessionFinalizeResult`):

1. **Transition to `DRAINING`:** `recorder.begin_drain()` — stops admitting any new network, WS, DOM, nav, interaction, mutation, or download records.
2. **Wait for in-flight + R11 reconciliation window:** Poll up to `drain_timeout` seconds (default `5.0s`, short grace window `0.5s` for `R11` successful CDP-only pending records waiting for late PW correlation). Wait without holding `recorder.lock`.
3. **Stop & join browser (when `stop_browser=True` — always in CLI, on exit/new-session in GUI):**
   - `bm.stop()` → `bm.join(timeout=10.0)`
   - Inside `bm.run()` `finally:`, collect `context.cookies()` (scoped to `recorder.recorded_hosts` in `main_chrome` mode) into `storage.set_final_cookies(cookies)` **before** emitting `CLOSED`.
   - When `stop_browser=False` (GUI "Stop Recording" while keeping browser open): explicitly document that `context_cookies` reflects cookies only when browser stops OR fetch cookies on-demand via `command_queue` (`action="snapshot_cookies"`) with a short `Event` wait *before* step 5! (Fetching via `command_queue` fixes the GUI `final_cookies: []` race cleanly even when the browser stays open!)
4. **Seal recorder & drain persistence worker:** `recorder.seal_and_flush()`:
   - Transitions `DRAINING → SEALED` under lock.
   - Moves remaining `active_transactions`, `pending_cdp` (after R11 reconciliation), `pending_pw`, and open `active_websockets` into finalized orphan records.
   - Clears `loader_to_seq` and `recorded_hosts` (`R12`); leaves `frame_registry` intact if browser is still alive.
   - Calls `persistence_worker.drain_and_stop(timeout=30.0)` — **every** queued write finishes before `storage.finalize()` runs.
5. **Single idempotent `storage.finalize()`:**
   - Guarded by `if self._finalized: return self._finalize_result`.
   - Computes duration using `duration.total_seconds()` (fixes 24h wrap bug at `storage.py:446`).
   - Atomically writes `session.json` (with `schema_version`, `session_status: "OK" | "FAILED_STORAGE" | "INCOMPLETE"`, `storage_errors`, `dropped_ui_events`, `dropped_bodies`, `stats`, `context_cookies`) via `.tmp` + `os.replace()`.
   - Appends `SESSION SUMMARY` once to `network_log.txt`.
   - Closes all long-lived buffered file handles.
   - Returns `SessionFinalizeResult`.

**CLI (`record_cli.py`) startup & teardown rules (`S7`):**
- Validate `--duration`: reject `math.isnan(d)`, `math.isinf(d)`, or `d < 0` with exit code `2` **before** creating any directory or thread.
- Remove `print("DEBUG: ...")` from `browser_manager.py:169, 468, 470` (use `logger.debug`). `stdout` emits **only** `capture_dir` on exit `0`.
- Wrap entire execution after `StorageManager` creation in `try ... finally` calling `finalize_capture_session(..., stop_browser=True)`.
- During the `--duration` wait loop, replace blocking `time.sleep(args.duration)` with a `0.2s` polling loop checking `control_queue` for `ERROR`/`CLOSED` and checking `not bm.is_alive()` — fail fast with nonzero exit code (`1`) if `page.goto()` or the browser dies during capture!
- On startup failure (timeout or `ERROR`): finalize/mark `session.json` as failed, stop & join `bm`, and exit `1`.

---

## 5. Failure Propagation Contract (`S5`, `S1`, `R14`)

### Session Directory Safety (`S1`)

```python
ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
short_id = uuid.uuid4().hex[:8]
self.session_id = f"{ts}_{short_id}"
self.capture_dir = os.path.join(base_dir, self.session_id)
os.makedirs(self.capture_dir, exist_ok=False)  # Never truncate/overwrite an existing dir
```

Also sanitize `req_id` in `save_request_body()` and `ws_id` in `save_websocket_frame()` to `[A-Za-z0-9._-]` so no path separator can escape `request_bodies/` or `websocket/`.

### Schema Versioning (`R14`)

- Define `SCHEMA_VERSION = 1` in `models.py` / `storage.py`.
- Emit `"schema_version": 1` in `session.json` and optionally in a metadata header / per-record version field in `session.json` manifest index.
- `RecordingLoader.session_info()` checks `schema_version`:
  - `1`: supported current schema.
  - Missing (`None`): legacy pre-remediation capture → emit explicit `ReplayWarning("Legacy unversioned recording; compatibility defaults applied")` (allowed in non-strict mode, configurable in strict mode).
  - Higher/unknown (`> 1` or non-int): raise `RecordingLoadError` (fatal).

### Structured Failure Propagation Chain

```mermaid
flowchart LR
    ST["StorageManager<br/>_write_*() returns<br/>StorageWriteResult"]
    PW["PersistenceWorker<br/>calls storage.record_write_result()"]
    NR["NetworkRecorder<br/>exposes has_storage_errors<br/>& failed_writes"]
    FIN["finalize_capture_session()<br/>returns SessionFinalizeResult"]
    CLI["record_cli.py<br/>exit 0 (ok)<br/>exit 1 (browser/startup)<br/>exit 2 (bad args)<br/>exit 3 (storage/finalize fail)"]
    GUI["gui.py<br/>shows persistent red<br/>storage-failure status/dialog"]

    ST --> PW --> NR --> FIN
    FIN --> CLI
    FIN --> GUI
```

| Artifact / Stream | Required? | Effect of Write Failure |
|------------------|-----------|------------------------|
| `manifest.jsonl` | **Yes** | `has_required_write_failure = True`; `finalize()` fails; CLI exits `3` |
| `session.json` | **Yes** | `has_required_write_failure = True`; `finalize()` fails; CLI exits `3` |
| `resources/*` | **Yes** (when `save_response_bodies=True` and body read succeeded) | `body_status="FAILED_WRITE"`; `has_required_write_failure = True`; CLI exits `3` |
| `request_bodies/*` | **Yes** (when `save_request_bodies=True` and body read succeeded) | `has_required_write_failure = True`; CLI exits `3` |
| `navigation.jsonl`, `dom.jsonl`, `interaction.jsonl`, `mutations.jsonl`, `downloads.jsonl`, `websocket.jsonl` | **Yes** (when feature enabled) | `has_required_write_failure = True`; CLI exits `3` |
| `network_log.txt`, `navigation_log.txt`, `interaction_log.txt`, `websocket_log.txt` | **No** (human-readable mirrors) | Logged & recorded in `storage_errors` as non-fatal warning |

---

## 6. Correlation, Body Integrity & Bookkeeping Design (`R2–R5`, `R7–R12`, `S9`)

- **`R2` (Refuse collision FIFO):** In `handle_response`, `handle_request_finished`, and `handle_request_failed`, replace `self.cdp_timing_fps[fp].pop(0)` with an explicit check:
  - First filter `candidates = self.cdp_timing_fps[fp]` by matching `(url, method, page_id)` against `PendingCDPRecord`.
  - If `len(matching) == 1`: correlate deterministically and remove only that `cdp_id`.
  - If `len(matching) > 1`: **do NOT guess** — increment `fingerprint_collisions`, mark the Playwright transaction `correlation_state = "AMBIGUOUS_COLLISION"` (preserving its `body` and recording `collision_candidates: [seq, ...]`), and leave CDP records marked ambiguous/uncorrelated rather than cross-wiring.
  - If `len(matching) == 0`: do not pop unrelated CDP entries; stash response metadata for later path resolution.
- **`R3` (Shared body finalization):** Extract one helper `_finalize_response_body(txn, response_obj, *, preflight_encoded_len=None)` invoked by Path 1 (`handle_response`), Path 2 (late `handle_request_finished` correlation), **and** Path 3 (`PLAYWRIGHT_ONLY`), so Path-2 correlations never lose their response bodies.
- **`R4` (Empty body vs unavailable):** Add `body_status: str = "PENDING"` to `TransactionState` with explicit values: `SAVED`, `EMPTY` (`body == b""` with successful read!), `NOT_APPLICABLE` (`HEAD`, `204`, `304`, redirects), `SKIPPED_DISABLED`, `SKIPPED_TOO_LARGE`, `SKIPPED_QUEUE_OVERFLOW`, `UNAVAILABLE` (Playwright exception), `FAILED_WRITE`. Never set `txn.error = "Body unavailable"` when `body_status == "EMPTY"`.
- **`R5` (Duplicate failure linking):** Track recent failed transactions in a short bounded window (e.g., `deque` of last 256 failures keyed by `(normalised_url, method, page_id)` within ±2s). When a `CDP_ONLY_FAILED` and `PLAYWRIGHT_ONLY_FAILED` share the key without timing proof, assign the same `failure_group_id` (e.g., `fg-<seq>`) and `failure_ambiguity: True` to both records. During replay, `RequestMatcher.match_failure()` consumes **one physical failure** per `failure_group_id`.
- **`R7` (Shadow DOM serializer):** Fix `__recorder_serializeDOM` escaping (`&`, `<`, `>`, `"`, `'`) and void-element closing tags (`<br>`, `<img>`, `<input>`, etc.), move injected JS to a standalone `recorder_observer.js` asset (syntax-checkable & unit-testable), and wire `capture_frame_dom()` to invoke it — or document closed Shadow DOM as unsupported.
- **`R8` (Real downloads):** Inside `BrowserManager._handle_download()` (Playwright thread), check `download.failure()` first; attempt `download.save_as(dest_path)` into `capture_dir/downloads/<dl_id>_<safe_name>` (falls back cleanly with `success=False, error=str(e)` on failure/cancel or remote CDP limitation — never fake `success=True`). Compute streaming SHA-256 + byte size in `PersistenceWorker` and emit real `DownloadRecord` path/hash/status. Note: guard against stalling shutdown by respecting `CaptureState.DRAINING`.
- **`R9` (`FrameRegistry` leak fix):** Store reverse map `_guid_to_page: Dict[str, str]` alongside `_mapping` and `_page_frames`. In `remove_frame(pw_frame)`, pop `key` from `_mapping`, pop its `page_id` from `_guid_to_page`, call `_page_frames[page_id].discard(key)`, and delete `_page_frames[page_id]` when empty.
- **`R10` (Bookkeeping cleanup):** Delete write-only `BrowserManager.recent_navs`. Purge `frame_urls`, `latest_nav_id`, and `latest_dom_id` entries belonging to closed/detached frames and pages in `_on_page_close()` and `framedetached`.
- **`R11` (CDP-only pending reconciliation):** Track `last_seen_ts` on `PendingCDPRecord` entries that received `Network.loadingFinished` without error (success flag). During `DRAINING` (and periodic sweep), wait a short grace period (e.g., `0.5s`) for late PW correlation; if still unmatched, finalize as `CDP_ONLY_UNCORRELATED` with explicit status rather than generic `no Playwright event observed` error.
- **`R12` (Session state reset):** Clear `loader_to_seq` and `recorded_hosts` in both `start_recording()` and `seal_and_flush()`.
- **`S9` (Safe extension whitelist):** In `resource_classifier.py`, replace `clean_ext = ext.split('?')[0].split('#')[0]` with strict `re.fullmatch(r"\.[a-z0-9]{1,9}", ext)` check; reject reserved Windows names/dots/spaces/special chars and fall back to MIME mapping or `.bin`.

---

## 7. Replay Engine Refactoring (`P1–P7`, `S6`)

### Safe Path Containment (`S6`)

In `replay/loader.py:resolve_path(relative_path)`:

```python
def resolve_path(self, relative_path: str) -> str:
    if not relative_path or "\x00" in relative_path:
        raise RecordingCorruption("Invalid empty or NUL path in recording", relative_path=relative_path)
    # Reject absolute paths, drive-letter paths (e.g. C:foo), and UNC paths
    if os.path.isabs(relative_path) or os.path.splitdrive(relative_path)[0]:
        raise RecordingCorruption("Absolute path rejected in recording", relative_path=relative_path)
    base_real = os.path.realpath(self.capture_dir)
    candidate_real = os.path.realpath(os.path.join(base_real, relative_path))
    try:
        common = os.path.commonpath([base_real, candidate_real])
    except ValueError as exc:
        raise RecordingCorruption("Path escapes capture root", relative_path=relative_path) from exc
    if common != base_real or candidate_real == base_real:
        raise RecordingCorruption("Path traversal rejected in recording", relative_path=relative_path)
    return candidate_real
```

Using `os.path.realpath` + `os.path.commonpath` blocks `..`, Windows backslash tricks (`..\..\Windows`), drive-relative paths (`C:secret`), and symlinks/junctions escaping `capture_dir`.

### Single-Pass / Bounded Indexing (`P7`) + Malformed EOF Policy (`P6`)

Replace the current **3-pass** scan in `replay/session.py:_load_recording()` (`sequences` pass + `matcher.load_transactions` pass + `page_manager.discover_page_ids` pass):

1. Add a single loop in `_load_recording()` over `self.loader.iter_transactions()` that simultaneously:
   - Registers each `sequence` with `SequenceCoordinator` (excluding grouped duplicate failure shadows per `R5`).
   - Records unique `page_id`s in `PageManager` (preserving first-appearance order).
   - Inserts a **compact index entry** into `RequestMatcher` (keeping metadata + `byte_offset` into `manifest.jsonl`, or full dict when file size < configurable threshold, e.g., `64 MB`, and spilling to an in-memory/temp `sqlite3` table keyed by `(norm_url, method, page_id)` when manifest exceeds threshold!).
2. Perform a single pass over `navigation.jsonl` to collect nav records + any popup `page_id`s not seen in `manifest.jsonl`.
3. Fix blank-line `None` crashes in `iter_navigations`, `iter_dom_snapshots`, `iter_downloads`, and `iter_websocket_events` (filter `if record is not None` inside `_iter_jsonl`, which is already done!). Note: verify `iter_navigations` etc. consistently return dicts only.
4. **`P6` (Truncated final JSONL line):** `_stream_jsonl` returns/records a truncation event (`self.truncation_warnings.append(...)`) instead of only logging. `ReplaySession`:
   - In **`strict=True`** mode: escalate final-line truncation to `RecordingCorruption` (**fatal**, exit `1`).
   - In **`strict=False`** mode: emit `ReplayWarning` and proceed.

### Strict Offline Isolation (`P3`)

Verified against installed Playwright `1.65.2`:
- `Browser.new_context(..., service_workers="block")` disables Service Worker interception/network escapes directly inside Chromium.
- `BrowserContext.route_web_socket(re.compile(r"^wss?://", re.IGNORECASE), handler)` registered **before** creating any page intercepts every `ws://` / `wss://` connection:
  - In `strict=True` mode: handler **never** calls `ws.connect_to_server()`; it records `UnsupportedReplayFeature` (fatal/warning per `P1` policy) and immediately calls `ws.close(code=1008, reason="Blocked in Strict Mock Mode")`.
  - In `strict=False` mode: still logs the WebSocket escape warning loudly (and blocks unless explicit `--allow-live-ws` debug opt-in is passed).
- **HTTPS certificate policy (`ignore_https_errors`):** Default `ignore_https_errors=False` so invalid TLS certificates are never silently trusted. In pure offline strict mode (`strict=True`), Playwright fulfills `https://` routes before TLS negotiation to remote hosts occurs, so `ignore_https_errors=False` works for mocked traffic; expose an explicit `ignore_https_errors: bool = False` option only for self-signed local test fixtures if needed.
- **Verification:** Add automated isolation tests spinning up an ephemeral local HTTP + WebSocket server on `127.0.0.1:<port>` asserting **zero** requests and **zero** WS upgrades ever reach the live socket during strict replay.

### Two-Phase Matching, No Coercion & `SequenceCoordinator` Wiring (`P2`, `P4`, `P5`)

```mermaid
sequenceDiagram
    participant PW as Playwright Route
    participant NI as NetworkInterceptor
    participant MT as RequestMatcher
    participant LD as RecordingLoader
    participant CO as SequenceCoordinator

    PW->>NI: handle_route(route, request)
    NI->>NI: bypass internal schemes / read post_data_buffer
    NI->>MT: peek_failure(url, method, page_id)
    alt matched recorded failure (deduped by failure_group_id)
        NI->>PW: route.abort("failed")
        Note over NI,MT: Only on confirmed dispatch!
        NI->>MT: commit(txn)
        NI->>CO: notify(seq)
    else normal request
        NI->>MT: peek_match(url, method, body, page_id)
        NI->>LD: load_response_body(txn) [verify SHA-256 & size]
        NI->>NI: validate status is int in 100..599 (NO coercion to 200!)
        NI->>PW: route.fulfill(status, headers, body)
        Note over NI,MT: Only on confirmed dispatch!
        NI->>MT: commit(txn)
        NI->>CO: notify(seq)
    end
    Note over NI: Any fulfill/abort/body/status failure -> on_mismatch(ReplayFatal), NOT swallowed!
```

- **`P4` (Strict request matching):**
  - During recording, persist `post_data_sha256` on `TransactionState` for both inline `post_data` (UTF-8 bytes) and binary `post_data_file`.
  - In `replay/matcher.py`, `_recorded_body_sha256(txn, loader)` prefers `txn["post_data_sha256"]`, falls back to hashing `txn["post_data"]`, or lazily calls `loader.load_request_body(txn)` for legacy captures with `post_data_file`.
  - Treat body-present vs body-absent mismatches as `RequestMismatch` (not silent pass).
  - In `_candidates_interchangeable()`, compare **full response identity**: `status`, `status_text`, normalized `response_headers` (excluding volatile Date/trace headers? No — exact match in strict mode, documented explicitly!), `resource.sha256`, `body_status`, and `error`.
- **`P5` (Dispatch safety):**
  - Replace `status = txn.get("status") or 200` with explicit validation: if `not isinstance(status, int) or not (100 <= status <= 599)`, raise `ResponseMismatch` via `on_mismatch()` and abort.
  - Never swallow exceptions from `route.fulfill()` or `route.abort()` — forward to `on_mismatch(ReplayFatal(...))`.
  - Use two-phase `peek_match` → `route.fulfill`/`route.abort` → `commit(txn)` so a failed dispatch never silently drops a pending transaction.
- **`P2` (`SequenceCoordinator`):**
  - Call `self.coordinator.notify(seq)` right after `commit(txn)` (only once per fulfilled/aborted physical dispatch).
  - At end of `ReplaySession.run()`, inspect `self.coordinator.pending_sequences()` and cross-check against `matcher.all_pending()`; report divergence as fatal in strict mode.

### Strict `PASS` Truth Contract (`P1`)

In `replay/session.py`, `ReplayResult.success` becomes strict by default:

```python
@property
def success(self) -> bool:
    if self.fatal_mismatches:
        return False
    if self.strict:
        if self.pending_required_transactions:
            return False
        if self.required_unsupported_features:
            return False
        if self.truncation_warnings:
            return False
    return True
```

Required unsupported features that **fail strict replay** (exit `1`) instead of hiding as warnings:
- Secondary/popup pages present in `navigation.jsonl` or `manifest.jsonl`
- Navigation errors during `_replay_navigations()`
- Sessions with zero navigation records (no-op cannot report `PASS`)
- Recorded WebSocket connections (`websocket.jsonl`), interactions (`interaction.jsonl`), mutations (`mutations.jsonl`), or downloads (`downloads.jsonl`) when `strict=True` (since Phase 1 does not replay them)
- Unmatched pending transactions (excluding intentionally grouped duplicate failure shadows)

In `--non-strict` mode, these are reported explicitly as `status="PARTIAL"` with clear counts in `ReplayResult.__str__()` so partial replays are never confused with full strict `PASS`.

---

## 8. Recommended Phase Decomposition & Dependency Order

The audit proposed: `R1/R2/R3 + S1/S5` → `P1–P5` → `S2–S4/S6` → `T1` → remaining/docs.

**Architectural refinement:** That order is *nearly* right, but has four concrete coupling issues that cause rework if followed literally:

1. **`S7` (single finalize owner + CLI validation) and `R12` (session reset) belong with `R1`**, because the `CaptureState` machine defines `finalize_capture_session()` directly.
2. **`R4` (`body_status`), `R5` (`failure_group_id`), `R14` (`schema_version`), and `post_data_sha256` (needed by `P4`) are on-disk schema additions.** Defining them in Phase 1 prevents breaking `manifest.jsonl` / `session.json` twice before building replay.
3. **`S6` (`resolve_path` traversal containment) lives inside `replay/loader.py`, the exact file changed by `P6`/`P7`.** Grouping `S6` into the Replay Phase avoids touching `loader.py` twice and keeps all replay security/isolation fixes cohesive.
4. **`T1` (real `pytest` test harness) should be bootstrapped early (Phase 1 or Phase 2 start) and expanded in every phase**, rather than leaving zero automated test gate until Phase 4.

### Recommended 5-Phase Order

```mermaid
flowchart LR
    P1["Phase 1: Capture Contract & Integrity<br/>(R1, R2, R3, R4, R5, R12, R14,<br/>S1, S5, S7, S9 + post_data_sha256)"]
    P2["Phase 2: Replay Truthfulness & Isolation<br/>(P1, P2, P3, P4, P5, P6, P7, S6)"]
    P3["Phase 3: Concurrency, Bounds & UX<br/>(R6, S2, S3, S4, S8 + GUI deque)"]
    P4["Phase 4: Completeness & Bookkeeping<br/>(R7, R8, R9, R10, R11, R13)"]
    P5["Phase 5: Test Gate, CI, Packaging & Docs<br/>(T1 completion, S10, S11, D1–D4)"]

    P1 --> P2 --> P3 --> P4 --> P5
```

| Phase | Findings | Why This Order | Exit Verification |
|-------|----------|----------------|-------------------|
| **Phase 1: Capture Contract, Lifecycle & Schema Integrity** | `R1, R2, R3, R4, R5, R12, R14, S1, S5, S7, S9` (+ `post_data_sha256` field, remove `print("DEBUG:")`, explicit `AppConfig` optional arg, minimal `pytest` bootstrap) | Establishes the truthful on-disk contract (`schema_version=1`, `body_status`, `failure_group_id`, `post_data_sha256`), eliminates overwrites (`S1`), partial gating (`R1`), double finalize (`S7`), collision FIFO (`R2`), and silent storage failures (`S5`) before replay or async workers depend on them. | Unit tests prove `IDLE→RECORDING→DRAINING→SEALED`, zero collision `pop(0)`, Path-2 body preserved, empty 200 != error, unique dirs, nonzero CLI exit on storage/startup failure. |
| **Phase 2: Replay Truthfulness, Isolation & Path Safety** | `P1, P2, P3, P4, P5, P6, P7, S6` | Consumes Phase 1's finalized schema (`schema_version`, `post_data_sha256`, `failure_group_id`, `body_status`). Groups every `replay/` change together so `loader.py`, `matcher.py`, `network.py`, and `session.py` are refactored once cleanly. | Ephemeral local HTTP+WS server tests prove 0 outbound requests/WS upgrades in strict mode, `service_workers="block"`, path traversal blocked, binary POST matched exactly, `coordinator.notify()` verified, single-pass load verified. |
| **Phase 3: Persistence Worker, Bounds & Queue Separation** | `R6, S2, S3, S4, S8` | Now that state transitions and failure propagation (`S5`) are exact, introduce the byte-budgeted `PersistenceWorker`, buffered handles, preflight/request body caps, incremental WS frames, dual queues (`ui_event_queue=None` in CLI), and non-blocking GUI Stop/New Session. | Stress tests verify bounded RAM under WS flood & large responses, `record_cli.py` zero queue growth, `StorageWriteResult` failure propagates from worker to CLI exit `3`, GUI Stop returns immediately without blocking Tkinter loop. |
| **Phase 4: Feature Completeness, Cleanup & Hygiene** | `R7, R8, R9, R10, R11, R13` | Independent recorder refinements once hot path, bounds, and lifecycle are rock-solid: standalone fixed Shadow DOM serializer, real `download.save_as()` persistence, `FrameRegistry.remove_frame` leak fix, `recent_navs`/`frame_urls` purge, R11 CDP-only reconciliation grace window, R13 config flag audit. | Targeted Playwright tests for shadow DOM escaping/void tags, real downloaded file + SHA-256, `FrameRegistry` zero-leak stress, R11 delayed reconciliation, dead config flags wired/removed. |
| **Phase 5: Full Quality Gate, Dependency Pinning & Docs** | `T1` (full suite + retire `run_all.bat`), `S10, S11, D1–D4` | Consolidates all regression tests into CI with pinned Playwright + dev deps (`pytest`, `websockets`) and aligns user/agent docs and Cookie-Editor GPL-3.0 licensing notices with shipped behavior. | Fresh CI run executes full `pytest` suite with timeouts & ephemeral ports; `README.md`/`SKILL.md` match CLI flags & capture layout; `extensions/cookie-editor/` license bundled. |

> **Incremental `T1` note:** Do *not* wait until Phase 5 to run `pytest`. Create `pytest.ini` / `requirements-dev.txt` (declaring `pytest`, `websockets`, `pytest-timeout`) right at the start of Phase 1 (or Phase 0 commit), leaving `gcode`'s `tests/` untouched by placing Browser Recorder tests in a dedicated directory (e.g., `recorder_tests/`) configured in `pytest.ini` (`testpaths = recorder_tests`). That avoids colliding with the untracked `gcode` `tests/` folder!

---

## 9. Scalability Considerations & Anti-Patterns to Avoid

### Scalability Envelope

| Concern | Small Capture (<1k txns) | Medium Capture (10k–50k txns) | Large Capture (100k+ txns / multi-hour) |
|---------|-------------------------|-------------------------------|-----------------------------------------|
| Recording disk I/O | Buffered handles (trivial) | Buffered handles + single `PersistenceWorker` | Periodic flush + gzip rotation / retention policy (future) |
| WebSocket memory (`S3`) | O(1) per WS | O(1) per WS (frames streamed to disk) | O(1) per WS |
| Persistence queue (`R6`, `S2`) | In-RAM bounded deque | Backpressure + `SKIPPED_QUEUE_OVERFLOW` | Preflight `content-length` / `encodedDataLength` skips >100 MB bodies |
| Replay index (`P7`) | Single-pass in-RAM dict | Single-pass compact dict (drop unused headers/bodies) | Spilled `sqlite3` index by `(norm_url, method, page_id)` with manifest byte offsets |
| GUI Treeview (`S4`, `S8`) | 2,000-row cap, O(1) `deque` | Bounded `ui_event_queue` (4,096) with drop-oldest counter | Same constant memory & UI responsiveness |

### Anti-Patterns to Avoid

1. **Calling Playwright Sync API off the `BrowserManager` thread:** Never run `response.body()` or `download.save_as()` inside `PersistenceWorker` or a Tkinter worker thread. Always execute Playwright calls on `BrowserManager.run()` outside `NetworkRecorder.lock`.
2. **Holding `NetworkRecorder.lock` across `time.sleep()`, `body()`, or disk I/O:** Causes deadlocks and stalls CDP callbacks under load. Snapshot data under lock, release immediately, then do slow work.
3. **Mutating global `config.config` before late imports:** Breaks multi-session GUI restarts and parallel `pytest` runs. Accept optional `cfg: Optional[AppConfig] = None` (defaulting to `config`) in constructors so migration is non-breaking.
4. **Silently swallowing exceptions in `except Exception: pass`:** Especially fatal in `replay/network.py` (`route.fulfill`/`route.abort`), `storage.py`, and `record_cli.py`. Narrow catches and propagate required failures explicitly.
5. **Reusing `id(obj)` or unverified `pop(0)`:** Triggers silent cross-wiring collisions on reused memory addresses or coalesced HTTP/2 timings (`R2`).
6. **Touching `tests/` or `pyproject.toml`:** Those belong to the unrelated `gcode` tool (`D4`). Put Browser Recorder tests in `recorder_tests/` with explicit `pytest` config (`-c recorder_pytest.ini` or `pytest.ini` scoped to `recorder_tests` — careful: avoid adding a root `pytest.ini` if it breaks `gcode`'s `pytest` discovery; use `pytest -c pytest-recorder.ini recorder_tests`!).

---

## 10. Sources

- Local source inspection (ground truth): `browser_manager.py`, `network_recorder.py`, `storage.py`, `models.py`, `resource_classifier.py`, `config.py`, `gui.py`, `record_cli.py`, `replay_cli.py`, `main.py`, `replay/session.py`, `replay/network.py`, `replay/matcher.py`, `replay/loader.py`, `replay/coordinator.py`, `replay/pages.py`, `replay/errors.py` (HIGH confidence)
- Installed Playwright Python runtime inspection (`playwright==1.65.2`): verified `Browser.new_context(..., service_workers='block')`, `BrowserContext.route_web_socket(url, handler)`, `WebSocketRoute.close(code, reason)`, `Response` methods (confirmed no streaming iterator), and `Download.path()` / `Download.save_as()` / `Download.failure()` docstrings (HIGH confidence)
- Project requirements & codebase audit: `.planning/PROJECT.md`, `.planning/codebase/ARCHITECTURE.md`, `.planning/codebase/CONCERNS.md` (HIGH confidence)
