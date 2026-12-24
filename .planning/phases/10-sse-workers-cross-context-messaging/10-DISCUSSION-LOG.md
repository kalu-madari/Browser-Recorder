# Phase 10: SSE, Workers & Cross-Context Messaging — Discussion Log

**Date:** 2026-12-24
**Mode:** Interactive discuss-phase

## Areas Selected
1. SSE payload bounds & correlation (`STR-01`)
2. Worker tracking & `Target.setAutoAttach` (`STR-02`)
3. Messaging scope & bounds (`STR-03`)
4. WebRTC signaling & DataChannel bounds (`STR-04`)

## Questions & Selections

### 1. SSE
- **Options:** 64 KB cap + HTTP sequence correlation (Recommended) / 256 KB cap / 16 KB preview
- **Selected:** 64 KB cap per SSE event + best-effort HTTP transaction `sequence` correlation in `sse.jsonl`.

### 2. Workers & `Target.setAutoAttach`
- **Options:** Keep worker traffic in `workers.jsonl` (Recommended) / Lifecycle only / Merge into `manifest.jsonl`
- **Selected:** Track Web/Service/Shared Worker lifecycle and `Target.setAutoAttach` network requests inside `workers.jsonl` with graceful `attach_error` fallback (never polluting `manifest.jsonl`).

### 3. Messaging
- **Options:** Incoming + outgoing with 64 KB cap (Recommended) / Incoming only / 256 KB cap
- **Selected:** Hook incoming + outgoing `window.postMessage` and `BroadcastChannel` with safe non-JSON serialization and 64 KB cap in `messaging.jsonl`.

### 4. WebRTC
- **Options:** Full signaling + bounded DataChannel (Recommended) / Signaling metadata only / Include small base64 binaries
- **Selected:** Hook `RTCPeerConnection` (SDP/ICE/state transitions) and `RTCDataChannel` (`open`/`close`/`send`/`message`), 64 KB text cap, binary summarized (`{__type, byteLength}`) in `webrtc.jsonl`.

## Deferred Ideas
None.
