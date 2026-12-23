FUNCTIONAL COMPLETENESS AUDIT

# Executive Summary
The Browser Recorder architecture is highly robust for network, navigation, and core identity tracking. However, it is not yet "replay-ready" due to gaps in DOM serialization (Shadow DOM), interaction tracking (missing change and mousemove events), and the fragility of CSS-selector-based element identity. 

# Capability Coverage Matrix

| Capability | Supported | Tested | Deterministic | Replay-ready | Issues |
|---|---|---|---|---|---|
| **Navigation** | | | | | |
| Normal Navigation | ? | ? | ? | ? | |
| Redirects | ? | ? | ? | ? | |
| Reloads | ? | ? | ? | ? | |
| Back/Forward | ? | ? | ? | ? | |
| New Tabs/Windows | ? | ? | ? | ? | |
| SPA Route Changes | ? | ? | ? | ? | |
| Downloads | ? | ? | N/A | N/A | Not implemented. Can abort navigations silently. |
| **Network** | | | | | |
| GET/POST/PUT/PATCH/DELETE | ? | ? | ? | ? | |
| Query Parameters | ? | ? | ? | ? | |
| Headers & Cookies | ? | ? | ? | ? | |
| Request/Response Bodies | ? | ? | ? | ? | |
| Binary Bodies | ? | ? | ? | ? | |
| Redirects | ? | ? | ? | ? | |
| Failed Requests | ? | ? | ? | ? | Forced into CDP_ONLY_FAILED / PLAYWRIGHT_ONLY_FAILED. |
| WebSockets | ? | ? | ? | ? | |
| Concurrent Identical | ? | ? | ? | ? | |
| **DOM** | | | | | |
| Initial Snapshot | ? | ? | ? | ? | |
| Dynamic DOM Changes | ? | ? | ? | ? | Mutated nodes between interactions/navs are lost. No MutationObserver. |
| iframes (Standard) | ? | ? | ? | ? | |
| Cross-Origin Frames | ? | ? | ? | ? | Playwright frame bypasses CORS, but untested. |
| Shadow DOM | ? | ? | N/A | ? | outerHTML fails to serialize open/closed shadow roots. |
| Element Identity | ? | ? | ? | ? | Uses fragile CSS selectors (
th-of-type) instead of unique stable IDs (e.g. 
rweb style __sn). |
| **Interactions** | | | | | |
| Click / DblClick | ? | ? | ? | ? | Fragile selector targeting. |
| Typing (keydown, input) | ? | ? | ? | ? | Captures text, but misses change event. |
| Select/Dropdown | ? | ? | ? | ? | change event is not bound in injected script. |
| Checkbox/Radio | ? | ? | ? | ? | |
| Scrolling | ? | ? | ? | ? | Captures scroll event but fails to record scrollTop/scrollLeft positions, making it useless for replay. |
| Mouse Movement | ? | ? | N/A | ? | Not implemented. |
| iframe Interactions | ? | ? | ? | ? | |
| **Ordering** | | | | | |
| Event Sequence Order | ? | ? | ? | ? | Backed by global sequence counter and Python RLock. |
| Concurrent Events | ? | ? | ? | ? | |
| Reconstructable Relations | ? | ? | ? | ? | dom_snapshot_id and 
avigation_id foreign keys exist. |
| **Persistence** | | | | | |
| Manifest Integrity | ? | ? | ? | ? | JSONL append-only. |
| Binary Files | ? | ? | ? | ? | |
| Restart/Resume | ? | ? | N/A | N/A | Always starts fresh session. |
| Large Recordings | ? | ? | ? | ? | File descriptors bounded. |

# Replay Readiness Assessment
**Verdict: NOT REPLAY-READY**
While the network layer is mathematically sound and highly replay-ready, the DOM and Interaction layers are naive.
1. **Fragile Element Identity:** Generating CSS selectors like ody > div > div:nth-of-type(3) > button is highly susceptible to dynamic DOM shifts (e.g. React virtual DOM updates, loading spinners) between the snapshot and the interaction.
2. **Shadow DOM Blindspot:** Modern applications heavily use Web Components. The current document.documentElement.outerHTML completely ignores Shadow DOM, meaning interactions inside shadow roots will target the host element and fail to replay.
3. **Missing Events:** The lack of change listeners breaks <select> dropdown recording. The lack of MutationObserver means we only capture full snapshots sparsely, missing critical intermediate DOM states required to replay targeted actions.

# Architecture Audit Findings
- **Heuristic correlation:** Successfully purged.
- **Hidden global state:** Purged (FrameRegistry now GC'd).
- **Race conditions:** Guarded via RLock.
- **Unbounded collections:** Purged.
- **Exception paths that silently discard data:** Downloads discard silently. Context-destroyed evaluate calls silently abort DOM snapshots (expected, as the frame is gone).

# Recommendation
**FIX FUNCTIONAL GAPS BEFORE REPLAY**
Do not build a replay engine yet. The replay engine will immediately fail due to the lack of stable DOM identity (MutationObserver + stable ID injection) and Shadow DOM support. The next phase must overhaul DOM Serialization and Interaction Event Tracking.
