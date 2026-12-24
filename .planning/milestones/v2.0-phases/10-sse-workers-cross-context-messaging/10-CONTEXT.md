# Phase 10: SSE, Workers & Cross-Context Messaging - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Capture streaming events, background workers, cross-context messaging, and WebRTC signaling in default Playwright + CDP modes (`isolated` and `main_chrome`): Server-Sent Events (`STR-01`), Web/Service/Shared Worker lifecycle & network traffic (`STR-02`), `window.postMessage` & `BroadcastChannel` (`STR-03`), and `RTCPeerConnection` / `RTCDataChannel` signaling metadata (`STR-04`).

</domain>

<decisions>
## Implementation Decisions

### Server-Sent Events (`STR-01`)
- **D-01:** Capture SSE messages via CDP `Network.eventSourceMessageReceived` into `sse.jsonl`:
  - Record `event_id`, `request_id` (CDP `requestId`), `transaction_sequence` (best-effort lookup from `self.recorder.cdp_requests` / `cdp_to_txn`), `event_name`, `sse_event_id` (CDP `eventId`), `data` (capped at **64 KB** with `truncated: bool`), `cdp_timestamp`, `page_id`, and `timestamp`.
  - Route via `PersistenceWorker` `"stream_jsonl"` (`stream_name="sse"`, `required=False`).

### Workers & `Target.setAutoAttach` (`STR-02`)
- **D-02:** Track dedicated Web Workers via Playwright `page.on("worker")` (`kind: "lifecycle"`, `event: "created" | "closed"`, `url`, `page_id`, `timestamp`) into `workers.jsonl`.
- **D-03:** Enable CDP `Target.setAutoAttach` (`autoAttach: true`, `waitForDebuggerOnStart: false`, `flatten: true`) on page CDP sessions (guarded by `try/except`) to observe `worker`, `service_worker`, and `shared_worker` targets:
  - Log `Target.attachedToTarget` / `Target.detachedFromTarget` lifecycle events in `workers.jsonl`.
  - For attached worker targets, enable `Network.enable` inside a `try/except` (graceful fallback logging `event: "attach_error"` when a target rejects attachment) and capture worker network requests/responses (`requestWillBeSent`, `responseReceived`, `loadingFailed`) inside **`workers.jsonl`** (never polluting `manifest.jsonl`).
  - Route via `PersistenceWorker` `"stream_jsonl"` (`stream_name="workers"`, `required=False`).

### Cross-Context Messaging (`STR-03`)
- **D-04:** Hook both incoming and outgoing `window.postMessage` (`Window.prototype.postMessage` wrapper + `window` `message` listener) and `BroadcastChannel` (`BroadcastChannel.prototype.postMessage` wrapper + instance `message` listener via constructor wrap) in an idempotent init script (`stream_probes.py`), emitting to `messaging.jsonl` (`channel: "postMessage" | "BroadcastChannel"`, `direction: "sent" | "received"`, `channel_name`, `origin`, `target_origin`, `data`, `truncated`, `page_id`, `timestamp`).
- **D-05:** Enforce **64 KB serialized payload cap** (`truncated: true` when clipped) with safe serialization for circular refs, `Date`, `RegExp`, `ArrayBuffer`/`TypedArray`/`Blob`/`File`/`MessagePort`. Never alter original return values, exceptions, or event delivery.

### WebRTC Signaling & DataChannel (`STR-04`)
- **D-06:** Wrap `RTCPeerConnection` (when defined) in an idempotent init script (`stream_probes.py`) to capture:
  - SDP offers/answers (`setLocalDescription`, `setRemoteDescription`, `createOffer`, `createAnswer` results) with `sdp` capped at **64 KB** (`+ truncated`).
  - ICE candidates (`icecandidate` event + `addIceCandidate`).
  - State transitions (`connectionstatechange`, `iceconnectionstatechange`, `signalingstatechange`).
  - `RTCDataChannel` lifecycle (`createDataChannel` + `datachannel` event -> `open`, `close`) and messages (`send` + `message` event), capping text at **64 KB** and summarizing binary frames (`ArrayBuffer`/`TypedArray`/`Blob`) as `{"__type": ..., "byteLength": ...}`.
  - Emit all records into `webrtc.jsonl` (`required=False`) without altering peer connection behavior or promises.

### Config Flags, Capabilities & Replay Policy
- **D-07:** Add explicit `AppConfig` flags defaulting to `True`:
  - `enable_sse_capture: bool = True`
  - `enable_worker_capture: bool = True`
  - `enable_messaging_capture: bool = True`
  - `enable_webrtc_capture: bool = True`
- **D-08:** Update `BrowserManager.apply_capabilities()` honestly (leaving `main_chrome_cdp` untouched):
  - `"sse"`, `"workers"`, `"messaging"`, `"webrtc"` set to `"supported"` / `"disabled"`.
- **D-09:** Preserve Phase 6 replay classification: `sse.jsonl`, `workers.jsonl`, `messaging.jsonl`, and `webrtc.jsonl` remain behavioral/network streams (`UnsupportedReplayFeature`; empty `workers.jsonl` with `capabilities["workers"] == "supported"` does not falsely fail).

### Agent's Discretion
- Exact `expose_binding` names (`record_messaging`, `record_webrtc`).
- Placing `MESSAGING_HOOK_JS` and `WEBRTC_HOOK_JS` in a clean dedicated `stream_probes.py` module (mirroring Phase 9's `storage_probes.py`).
- Exact Playwright CDP flattened session handling (`cdp.on("Target.attachedToTarget")` + sessionId correlation or per-target `client.send("Network.enable")`).

</decisions>

<canonical_refs>
## Canonical References

- `.planning/PROJECT.md` — v2.0 goals, unredacted data policy, repo boundaries
- `.planning/REQUIREMENTS.md` — `STR-01`..`STR-04`
- `.planning/ROADMAP.md` — Phase 10 scope and success criteria
- `.planning/phases/06-schema-v3-foundation-replay-compatibility/06-CONTEXT.md` — `SCHEMA_VERSION = 3`, lazy `"stream_jsonl"` contract, replay policy
- `browser_manager.py` — `_attach_cdp_session()`, `on_page()`, `apply_capabilities()`, `_submit_stream_event()`
- `network_recorder.py` — `cdp_requests` / requestId -> `sequence` lookup for SSE correlation
- `config.py` — `AppConfig`
- `recorder_tests/test_config_honesty.py` — `_EXPECTED_COMMITTED_FIELDS`

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `BrowserManager._submit_stream_event(stream_name, filename, record, required=False)` already computes truthful UTF-8 `estimated_bytes` and submits `"stream_jsonl"` tasks to `PersistenceWorker`.
- `BrowserManager._attach_cdp_session()` already runs `Network.enable` and `Page.enable`, so `Network.eventSourceMessageReceived` requires zero extra domain enables!
- `storage_probes.py` establishes the clean dedicated JS probe module pattern — Phase 10 adds `stream_probes.py` with `MESSAGING_HOOK_JS` and `WEBRTC_HOOK_JS`.

### Integration Points
- `config.py`: add `enable_sse_capture`, `enable_worker_capture`, `enable_messaging_capture`, `enable_webrtc_capture`.
- `stream_probes.py`: `MESSAGING_HOOK_JS` and `WEBRTC_HOOK_JS`.
- `browser_manager.py`:
  - `Network.eventSourceMessageReceived` listener in `_attach_cdp_session()`.
  - `page.on("worker")` listener in `on_page()` + `Target.setAutoAttach` / `Target.attachedToTarget` / `Target.detachedFromTarget` in `_attach_cdp_session()`.
  - `record_messaging` and `record_webrtc` bindings + init scripts in `run()`.
  - `apply_capabilities()` updated for `sse`, `workers`, `messaging`, `webrtc`.
- `recorder_tests/test_config_honesty.py`: update `_EXPECTED_COMMITTED_FIELDS` and field count for the 4 new `AppConfig` fields (`in (29, 31)`).

</code_context>

<specifics>
## Specific Ideas

- Never mutate `RTCPeerConnection` SDP/ICE objects or swallow rejections from `createOffer`/`createAnswer`/`setLocalDescription`/`setRemoteDescription`/`addIceCandidate` — always observe via `.then()` / event listeners and return the original promise unchanged!
- For `BroadcastChannel`, wrapping `BroadcastChannel` constructor (or `prototype.postMessage` + `addEventListener('message')` inside constructor) must preserve `instanceof BroadcastChannel` and `.name`/`.close()` behavior.
- In `Target.setAutoAttach`, filter out `page`/`iframe` targets (already tracked by Playwright) and focus on `worker`, `service_worker`, and `shared_worker`.

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within Phase 10 scope.

</deferred>

---

*Phase: 10-SSE, Workers & Cross-Context Messaging*
*Context gathered: 2026-12-24*
