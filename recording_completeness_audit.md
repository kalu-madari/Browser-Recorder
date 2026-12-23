# Recording Completeness & Cross-Event Correlation Audit

This document outlines the findings from a comprehensive audit of the browser recorder's event architecture, evaluating its ability to deterministically correlate user interactions, DOM snapshots, navigations, HTTP transactions, and WebSockets across the session, page, and frame lifecycles.

## 1. Current Event Coverage

The recorder intercepts a robust set of events across two parallel event streams: Playwright and CDP.
- **Navigations:** Captured via CDP `Page.frameNavigated` and `Page.navigatedWithinDocument`.
- **Interactions:** Captured via injected JavaScript listening to UI events (`click`, `dblclick`, `keydown`, `input`, etc.).
- **DOM Snapshots:** Captured manually or automatically upon navigations using Playwright's `frame.evaluate()`.
- **HTTP Transactions:** Captured via a dual-stream hybrid architecture (`Network.requestWillBeSent` + Playwright `request`/`response`), mathematically correlated by exact TCP/DNS timing fingerprints.
- **WebSockets:** Captured natively via CDP `Network.webSocket*` events.

## 2. Identified Cross-Event Identity Gaps

The primary goal of the audit was to verify if the architecture can accurately answer: *Which interaction caused this request? Which iframe generated this event? Which page does this belong to?*

### Critical: Frame ID Schizophrenia
Currently, the recorder generates two entirely different and incompatible frame IDs for the exact same iframe:
- **Navigations & CDP Network Events:** Use the native Chromium `frameId` (e.g., `E69D55CF0E2D6925FCAFBA6CB0D92247`).
- **Interactions & DOM Snapshots:** Use a Playwright synthetic identifier bound to the Python object memory address (e.g., `main` or `frame-24819213192`).
- **HTTP Transactions:** HTTP `TransactionState` records the `frame_url` but **completely drops any `frame_id` attribute**, breaking the link between the network transaction and the DOM/Interaction timeline.

*Impact:* It is currently impossible to deterministically map an interaction inside an iframe to the network request that it generated.

### Critical: PLAYWRIGHT_ONLY Fallback Loses Page Identity
Because Playwright intentionally suppresses CDP `Network.requestWillBeSent` events for root document navigations, the initial `page.goto` request correctly and deterministically falls back to the `PLAYWRIGHT_ONLY` state machine path. 
However, `PendingPWRecord` does not store the `page_id` passed to it during `handle_request`, resulting in the document HTTP request being recorded with an empty `page_id=""`.

*Impact:* The root document navigation HTTP request cannot be linked to the page it opened in.

### High: Interaction → Network Causality
Interactions are recorded asynchronously via `record_interaction` bindings. There is currently no causal ID passed from an interaction to the network request it triggers. While timing (`observed_time`) can be used to heuristically group them, a fast user clicking two different buttons concurrently can cause race conditions where requests are misattributed.

## 3. Page/Frame Lifecycle & Cache Behavior

- **Popups and Multiple Tabs:** Handled safely via the `BrowserManager`'s `self.page_counter`. Each tab gets a stable `page-001`, `page-002`.
- **Service Workers:** If a service worker intercepts a request and serves it without hitting the network, Playwright sees the fetch, but the CDP timing fingerprint will not match traditional TCP milestones. This correctly triggers the `PLAYWRIGHT_ONLY` fallback, preserving the data accurately.
- **Disk/Memory Cache:** Handled correctly. Chrome serves `CACHE-1` with the same `X-Echo-ID` as the original. The state machine allows this and correctly ignores speculative URL match loops.

## 4. Proposed Fixes

To achieve full recording completeness and cross-event identity without reintroducing speculative logic, the following architectural fixes are required:

1. **Unify Frame Identifiers:**
   - Add `cdp_frame_id` and `pw_frame_id` mapping. During the HTTP timing correlation (when `PendingPWRecord` mathematically proves it matches `PendingCDPRecord`), we can securely map `Playwright Frame -> Chromium frameId`. 
   - Alternatively, standardize on Playwright's `frame.name || frame.url || pw_frame_id` and map `NavigationRecord` to it, or vice versa.

2. **Patch Transaction Identity:**
   - Add `frame_id: str` to `TransactionState`.
   - Update `PendingPWRecord` to securely hold and propagate `page_id` and `frame_id` so that `PLAYWRIGHT_ONLY` fallback paths retain complete session geometry.

3. **Interaction & Snapshot Frame IDs:**
   - Pass the Chromium `frameId` down into the injected JavaScript if possible, or use the dynamic mapping table to convert Playwright synthetic IDs to native Chromium IDs before saving `InteractionRecord`s and `DOMSnapshotRecord`s.

4. **Event Ordering Synchronization:**
   - Rely strictly on the injected Sequence ID (`self.seq_counter`) and timestamp. No changes needed; the current thread-safe lock guarantees linear sequence issuance.

## 5. Conclusion
The current correlation engine is functionally sound and computationally secure for HTTP headers/bodies, but structurally disconnected across the DOM-to-Network boundary due to inconsistent `frame_id` generation and dropped `page_id` attributes on fallback paths. 

These gaps must be fixed to allow downstream analytics to rebuild a perfect causal timeline of user sessions.
