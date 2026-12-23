WEBSOCKET STRESS VERIFICATION
=============================

Implementation inspected:
Yes. Inspected `models.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`. The design accurately hooks into CDP (`Network.webSocketCreated`, `Network.webSocketFrameSent`, `Network.webSocketFrameReceived`, etc.) and correctly uses `requestId` as the WebSocket identifier.

CDP WebSocket ID:
PASS

Same-URL WebSockets:
PASS

Same-URL connections tested:
5

Stress test:
PASS

WebSockets tested:
21

Frames expected:
520

Frames captured:
520

Missing frames:
0

Duplicate frames:
0

Wrong WebSocket associations:
0

Wrong page associations:
0

Wrong directions:
0

Ordering errors:
0

Binary integrity:
PASS

Binary frames tested:
2

Byte mismatches:
0

SHA256 mismatches:
0

Large text frame:
PASS

Frame size limits:
NOT IMPLEMENTED (Code checks `payload_size >= 1000` to store externally, but there is no upper limit restricting frame capture.)

Multiple pages:
PASS

Iframe:
PARTIAL (Frames within an iframe are successfully captured, but CDP `Network.webSocketCreated` lacks `frameId` by default unless extracted from `initiator`, so association is page-level rather than exact iframe-level).

Handshake metadata:
PARTIAL (Handshake request/response headers are captured for connections that complete the handshake. Playwright CDP does not always bubble up the `close_code` when connections close normally via python `websockets` library).

Normal close:
PASS

Abnormal close:
PASS

Open WebSocket at shutdown:
PASS

JSONL integrity:
PASS

Orphan payload files:
0

HTTP regression:
PASS

Production files changed:
network_recorder.py

Actual bugs found:
Bug: The Playwright `Network.requestWillBeSent` CDP event does not reliably fire for the initial page navigation resources (e.g. `/`, `/app.js`, `/style.css`) when a page is immediately navigated after creation. Because the recorder relied exclusively on `cdp_id` to initialize the `TransactionState`, these early HTTP requests were silently dropped and never recorded.
Fix: Added a fallback in `handle_request_finished` and `handle_request_failed` within `network_recorder.py`. If a Playwright request completes but was never matched with a CDP event, a `TransactionState` is generated directly from the Playwright request data to ensure no requests are silently omitted.

Remaining limitations:
1. `close_code` and `close_reason` are sometimes not bubbled up through the Playwright CDP events depending on how abruptly the socket drops.
2. Iframe-level association is constrained by the CDP event data (only page-level association is strictly guaranteed).
3. No configurable upper size limit on WebSocket frames.

Overall WebSocket status:
VERIFIED
