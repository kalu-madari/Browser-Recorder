# Browser Recorder — Technical Handoff Document

## 1. Project Overview & Mission

**Browser Recorder** is a high-fidelity, production-grade Python desktop application designed to capture, record, and persist complete web browser sessions. Built on **Playwright (Chromium)**, **Chrome DevTools Protocol (CDP)**, and a **Tkinter** desktop UI, it captures complete network traffic (HTTP/1.1, HTTP/2, HTTP/3, WebSockets), DOM state snapshots, SPA & browser navigation history, and user interactions without modifying page runtime behavior.

### Key Objectives Achieved
- **Authoritative CDP Traffic Capture**: Intercepts low-level CDP Network events combined with Playwright metadata to capture complete request/response headers, raw binary/text payloads, and timing breakdowns.
- **Deterministic Correlation Engine**: Completely eliminates speculative FIFO queues. Correlates concurrent, identical HTTP transactions using microsecond-resolution timing fingerprints (`PENDING_CDP` / `PENDING_PW` state machine).
- **Full-Duplex WebSocket Recording**: Captures handshake negotiations, text frames, and binary payloads across multiple concurrent WebSocket connections.
- **DOM & Navigation Provenance**: Records full DOM HTML tree snapshots with SHA256 checksums and links them directly to user navigation sequences and HTTP transaction sequences.
- **Privacy-Aware Interaction Tracking**: Tracks trusted browser interactions (clicks, keyboard input, scrolls, form submissions) with automatic masking for sensitive input fields (passwords, tokens, CVVs).
- **Thread-Safe Architecture**: Strict separation of the Playwright async greenlet thread, background disk I/O, and the Tkinter UI event loop.

---

## 2. System Architecture & Component Breakdown

```
 ┌────────────────────────────────────────────────────────────────────────┐
 │                              Tkinter GUI                               │
 │                       (gui.py / main.py)                              │
 └───────────────────▲────────────────────────────────┬───────────────────┘
                     │ GUIEvent Queue                 │ Command Queue
                     │                                ▼
 ┌───────────────────┴────────────────────────────────────────────────────┐
 │                            BrowserManager                              │
 │                        (browser_manager.py)                            │
 │  - Playwright Chromium Context (Persistent profile & Cookie Editor)   │
 │  - Page & Tab Lifecycle Management                                     │
 │  - CDP Session Management (Network, Page, Runtime domains)             │
 │  - Injected Interaction & DOM Observers                                │
 └───────────────────┬────────────────────────────────┬───────────────────┘
                     │ Network / CDP Events           │ DOM & Interaction Events
                     ▼                                ▼
 ┌──────────────────────────────────────┐ ┌───────────────────────────────┐
 │           NetworkRecorder            │ │        StorageManager         │
 │        (network_recorder.py)         │ │         (storage.py)          │
 │  - PENDING_CDP / PENDING_PW State    │ │  - manifest.jsonl (Streaming) │
 │  - Timing Fingerprint Engine         │ │  - resources/ (*.html, *.js)  │
 │  - WebSocket Frame Recorder          │ │  - request_bodies/ (*.bin)    │
 │  - Resource Sniffer & Classifier     │ │  - dom.jsonl & dom/ (HTML)    │
 │                                      │ │  - navigation.jsonl & logs    │
 │                                      │ │  - interaction.jsonl & logs   │
 │                                      │ │  - session.json Summary       │
 └───────────────────┬──────────────────┘ └───────────────▲───────────────┘
                     │ Finalized Records                   │
                     └─────────────────────────────────────┘
```

### Module Guide

| File | Purpose | Key Responsibilities |
|---|---|---|
| `main.py` | Application Entrypoint | Initializes logging, checks runtime dependencies, configures headless/GUI mode, boots `gui.py`. |
| `gui.py` | Desktop User Interface | Tkinter UI with real-time stats counter, capture session list, start/stop recording controls, and log monitor. Communicates via queues (`gui_queue`, `command_queue`). |
| `browser_manager.py` | Browser Lifecycle & Event Dispatcher | Spawns Chromium persistent context, manages multi-tab/popup pages, attaches CDP sessions, injects JS interaction handlers, and captures DOM snapshots. |
| `network_recorder.py` | Core Network Correlation Engine | Implements the non-speculative HTTP correlation state machine, timing fingerprint matcher, and WebSocket stream processor. |
| `models.py` | Data Models & Schemas | Strongly-typed dataclasses: `TransactionState`, `WebSocketState`, `WebSocketFrame`, `DOMSnapshotRecord`, `NavigationRecord`, `InteractionRecord`, `ResourceRecord`, and `GUIEvent`. |
| `storage.py` | Disk Persistence Manager | Thread-safe writer for structured JSONL streams, raw payload binary files, SHA256 hashing, human-readable logs, and session statistics. |
| `resource_classifier.py` | MIME Sniffer & Ext Classifier | Determines accurate file extensions (`.html`, `.js`, `.png`, `.json`, etc.) from URLs, MIME types, and CDP resource types. |
| `config.py` | Global Configuration | Centralized settings: capture directory, size thresholds, privacy toggles, stealth mode, and extension paths. |

---

## 3. Core Subsystems & Technical Implementations

### 3.1 Deterministic HTTP Correlation Engine

#### The Problem Solved
In standard browser interception, Playwright events (`request`, `response`, `requestfinished`) and CDP events (`Network.requestWillBeSent`, `Network.responseReceived`) arrive on separate channels. Under high concurrency with identical URLs and HTTP methods, naive FIFO queue correlation cross-wires request bodies and metadata.

#### The State Machine Architecture
To guarantee mathematical correctness without speculative enrichment, `network_recorder.py` implements a 5-state lifecycle:

```
CDP requestWillBeSent
        │
        ▼
  [pending_cdp]          Playwright handle_request
   PENDING_CDP                    │
        │                         ▼
        │                    [pending_pw]
        │                     PENDING_PW
        │                         │
        └───────────┬─────────────┘
                    │  handle_response / handle_request_finished
                    │  (timing fingerprint match)
                    ▼
             CDP_CORRELATED
          [active_transactions]
                    │
                    │  handle_request_finished
                    ▼
                FINALIZED ──► manifest.jsonl

No fingerprint match in handle_request_finished:
  PENDING_PW ──► PLAYWRIGHT_ONLY ──► FINALIZED

Shutdown with unmatched records:
  PENDING_CDP ──► error="CDP-only, no PW event" ──► FINALIZED
```

#### State Definitions
1. **`PENDING_CDP`**: Created exclusively upon `Network.requestWillBeSent`. Stores CDP `requestId`, initiator stack trace, loader ID, and CDP headers. Never touches Playwright data.
2. **`PENDING_PW`**: Created exclusively upon Playwright `handle_request`. Stores Playwright `Request` reference, POST data/buffer, cookies, and frame URL. Never guesses a CDP `requestId`.
3. **`CDP_CORRELATED`**: Created only when the timing fingerprint matches:
   $$\text{Fingerprint} = \text{dnsStart}\_\text{dnsEnd}\_\text{connectStart}\_\text{connectEnd}\_\text{sendStart}\_\text{receiveHeadersEnd}$$
   Merges Playwright and CDP records atomically under `self.lock`.
4. **`PLAYWRIGHT_ONLY`**: Fallback path for requests suppressed by CDP (e.g. main-frame document navigations via `page.goto` or memory-cached assets). Assigns ID `pw-{id}` without guessing.
5. **`FINALIZED`**: Guarded by `txn.finalized = True`. Written to `manifest.jsonl` exactly once.

#### Navigation Redirect Edge Case Handling
During main-document navigation redirects (e.g., 302 → 200), Playwright fires `requestfinished` before the CDP WebSocket delivers `Network.responseReceived`. To prevent `status: null` errors:
- If `handle_response` runs before the fingerprint is available, it stashes response metadata (`status`, `headers`, `content_type`) onto `PendingPWRecord`.
- When `handle_request_finished` executes the fallback path, it extracts the stashed response metadata directly from `PendingPWRecord`, resolving the issue where Playwright's `request.response()` returns `None` during navigation context destructions.

---

### 3.2 WebSocket Full-Duplex Traffic Capture

- **CDP Hooks**: Subscribes to `Network.webSocketCreated`, `Network.webSocketWillSendHandshakeRequest`, `Network.webSocketHandshakeResponseReceived`, `Network.webSocketFrameSent`, `Network.webSocketFrameReceived`, and `Network.webSocketClosed`.
- **Payload Handling**:
  - Text frames are saved directly and dumped to `websocket_log.txt`.
  - Binary frames (ArrayBuffers, Blobs) are stored in `websocket/<ws_id>_frame_<seq>.bin` and referenced by path.
- **Manifest Streaming**: Emits connection summaries and frame arrays to `websocket.jsonl`.

---

### 3.3 DOM State Snapshot Engine

- **Triggers**: Captured automatically on `DOMContentLoaded`, `load`, `Page.frameNavigated`, history mutations, and user interactions.
- **Storage Hierarchy**: Stored under `dom/<page_id>/<frame_id>/<snapshot_seq:06d>.html`.
- **Metadata**: Each snapshot records `snapshot_id`, `url`, `title`, `reason`, `html_sha256`, `html_size`, and `truncated` boolean in `dom.jsonl`.
- **Safety Limit**: Enforces `config.max_dom_snapshot_size` (default 50 MB) to prevent browser memory exhaustion.

---

### 3.4 SPA & Browser Navigation History

- **Scope**: Tracks page loads, hash navigations (`#anchor`), History API calls (`pushState`, `replaceState`), server redirects (`301`, `302`, `307`), browser back/forward buttons, and iframe navigations.
- **Correlation**: Links navigation records directly to the document request sequence (`document_request_sequence`) and the post-navigation DOM snapshot (`dom_snapshot_id`).
- **Persistence**: Emitted to `navigation.jsonl` and formatted in `navigation_log.txt`.

---

### 3.5 Privacy-Aware User Interaction Capture

- **Event Scope**: Listens for trusted browser events: `click`, `dblclick`, `mousedown`, `mouseup`, `keydown`, `keyup`, `input`, `submit`, `scroll`, `focus`, `blur`, `copy`, `cut`, `paste`.
- **Privacy Masking**:
  - Automatically identifies sensitive fields: `<input type="password">`, CVV/CVC, credit card numbers, auth tokens, SSNs, and fields with `data-sensitive="true"`.
  - `record_text_input_values` defaults to `False`. Input field values are replaced with `[REDACTED]` or omitted unless explicitly enabled in `config.py`.
- **DOM Provenance**: Associates each interaction with the current `dom_snapshot_id` and active `navigation_id`.

---

## 4. Capture Output Directory & Data Schemas

Each recording session is isolated in its own timestamped directory under `captures/YYYY-MM-DD_HH-MM-SS/`:

```
captures/2026-08-28_15-00-00/
├── session.json                  # Session metadata and traffic summary
├── manifest.jsonl                # HTTP transaction stream (1 line per request)
├── network_log.txt               # Human-readable HTTP traffic log
├── websocket.jsonl               # WebSocket connection & frame records
├── websocket_log.txt             # Human-readable WebSocket transcript
├── dom.jsonl                     # DOM snapshot metadata stream
├── navigation.jsonl              # Navigation event stream
├── navigation_log.txt            # Human-readable navigation timeline
├── interaction.jsonl             # User interaction event stream
├── interaction_log.txt           # Human-readable interaction audit log
├── resources/                    # HTTP response bodies (e.g., 000001.html, 000002.js)
├── request_bodies/               # POST/PUT request payloads (e.g., 000001_request.bin)
├── websocket/                    # WebSocket binary frames
└── dom/                          # Full DOM HTML dumps
    └── page-001/
        └── main/
            ├── 000001.html
            └── 000002.html
```

### JSON Schemas

#### `manifest.jsonl` (HTTP Transaction)
```json
{
  "id": "12345.67",
  "sequence": 1,
  "url": "https://example.com/api/data",
  "method": "POST",
  "request_headers": {"content-type": "application/json", "accept": "*/*"},
  "request_time": "2026-08-28T15:00:01.123456",
  "resource_type": "fetch",
  "page_id": "page-001",
  "frame_url": "https://example.com/",
  "post_data": "{\"query\":\"test\"}",
  "post_data_file": null,
  "request_cookies": [{"name": "session", "value": "abc"}],
  "initiator": {"type": "script", "stack": {...}},
  "response_time": "2026-08-28T15:00:01.234567",
  "status": 200,
  "status_text": "OK",
  "response_headers": {"content-type": "application/json"},
  "content_type": "application/json",
  "resource": {
    "file_path": "resources/000001.json",
    "size": 1024,
    "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "mime_type": "application/json",
    "extension": ".json"
  },
  "error": null,
  "completed": true,
  "completion_time": "2026-08-28T15:00:01.235000",
  "finalized": true,
  "correlation_state": "FINALIZED"
}
```

#### `session.json`
```json
{
  "session_id": "2026-08-28_15-00-00",
  "start_time": "2026-08-28T15:00:00.000000",
  "end_time": "2026-08-28T15:05:00.000000",
  "duration_seconds": 300.0,
  "stats": {
    "requests": 142,
    "responses": 140,
    "failed": 2,
    "html": 4,
    "js": 32,
    "css": 12,
    "json": 45,
    "images": 40,
    "fonts": 7,
    "media": 0,
    "other": 0,
    "bytes_saved": 8452100
  },
  "cookies": [...]
}
```

---

## 5. Test Suite & Verification Matrix

The project includes an automated test suite verifying correctness, concurrency resilience, and data integrity.

### Test Inventory

| Test Script | Focus Area | Verification Criteria |
|---|---|---|
| `test_integration.py` | Full Stack Integration | Verifies standard page loads, delayed fetch calls, body saving, and manifest schema validity. |
| `test_duplicate_concurrent.py` | FIFO Concurrency Immunity | Dispatches identical concurrent requests; verifies zero cross-wired bodies. |
| `test_advanced_features.py` | Redirects & Multi-Tab | Tests 302 redirect chains, popup window tracking, cookie persistence, and request body buffers. |
| `test_websocket.py` | WebSocket Engine | Tests binary & text echo, multi-connection routing, frame sequencing, and WS manifest. |
| `test_dom_snapshots.py` | DOM Snapshots | Tests load/mutation snapshot triggers, iframe captures, SHA256 hashes, and size limits. |
| `test_navigation_history.py` | Navigation Provenance | Tests SPA `pushState`/`replaceState`, hash routing, 3xx redirects, and back/forward navigation. |
| `test_interactions.py` | User Interaction | Tests click/type/scroll event capture, selector accuracy, and sensitive field masking. |
| `test_correlation_state_machine.py` | State Machine (Scenarios A–M) | Tests 13 adversarial concurrency conditions (100+ parallel requests, random delays, drops). |
| `test_adversarial_correlation.py` | Stress Load Testing | Stress tests 20, 50, 100, and 500 concurrent identical requests with unique verification headers. |

### Running Tests
Execute the entire regression suite via the included batch script:
```powershell
.\run_all.bat
```
Or run individual verification suites:
```powershell
python test_correlation_state_machine.py
python test_integration.py
python test_navigation_history.py
python test_interactions.py
```

---

## 6. Critical Technical Notes & Operational Gotchas

1. **Playwright Navigation Suppression**:
   - `page.goto()` suppresses `Network.requestWillBeSent` for the root document request in the CDP session. The recorder automatically handles this via the `PLAYWRIGHT_ONLY` path.
2. **Locking & Non-Blocking I/O**:
   - `StorageManager.lock` and `NetworkRecorder.lock` are reentrant (`threading.RLock`).
   - Blocking network/disk calls (e.g. `response.body()`, writing large files) **must never be executed inside the lock** to prevent greenlet deadlocks.
3. **Chromium Process Singleton Locks**:
   - Chromium locks the `user_data` directory using a Windows named pipe / lock file. If a test or run crashes, kill lingering instances before restarting:
     ```powershell
     taskkill /F /IM chrome.exe /T
     ```
4. **Browser Extensions**:
   - The application bundles `extensions/cookie-editor` to assist manual cookie export. Loaded automatically via `--load-extension` when present.

---

## 7. Configuration Reference (`config.py`)

| Setting | Type | Default | Description |
|---|---|---|---|
| `output_dir` | `str` | `"captures"` | Root folder where session capture directories are created. |
| `max_resource_size` | `int` | `104857600` (100MB) | Maximum response body size saved to disk. |
| `max_dom_snapshot_size` | `int` | `52428800` (50MB) | Maximum DOM HTML size saved per snapshot. |
| `save_response_bodies` | `bool` | `True` | Whether to download and save response bodies. |
| `save_request_bodies` | `bool` | `True` | Whether to persist POST/PUT request payloads. |
| `save_cookies` | `bool` | `True` | Whether to extract cookies per request and session end. |
| `enable_cdp` | `bool` | `True` | Enables Chrome DevTools Protocol session attachment. |
| `enable_dom_snapshots` | `bool` | `True` | Enables automated DOM capture on page state changes. |
| `enable_interactions` | `bool` | `True` | Enables DOM interaction event tracking. |
| `record_text_input_values` | `bool` | `False` | When `False`, masks/omits text input values for security. |
| `enable_stealth_mode` | `bool` | `True` | Removes `navigator.webdriver` and automation indicators. |
| `user_data_dir` | `str` | `"user_data"` | Persistent browser profile directory. |

---

## 8. Suggested Future Roadmap

1. **HAR / WARC Exporters**:
   - Add a post-processing utility to convert `manifest.jsonl` + `resources/` into standard `.har` or `.warc` archives for consumption by third-party web forensics tools.
2. **Headless CLI / Scriptable Runner**:
   - Provide a headless CLI mode (`python main.py --headless --url <URL> --record-time 30`) for automated CI/CD pipeline captures.
3. **Session Diffing Tool**:
   - Build a CLI/GUI diffing utility to compare DOM snapshots, response bodies, and network timing across two recording sessions.
