---
phase: 02-replay-truthfulness-strict-isolation-path-safety
plan: 03
subsystem: replay-isolation-verdicts
tags: [replay, isolation, websocket, service-worker, https, verdict, cli]
requires:
  - phase: 02-replay-truthfulness-strict-isolation-path-safety
    plan: 01
    provides: "RecordingLoader with resolve_path() containment, truncated_files tracking, and schema_warning"
  - phase: 02-replay-truthfulness-strict-isolation-path-safety
    plan: 02
    provides: "RequestMatcher(loader=...) and two-phase NetworkInterceptor(..., coordinator=...)"
provides:
  - "Strictly isolated ReplaySession with service_workers='block', ignore_https_errors=False default, route_web_socket blocking, strict-mode proxy blackhole, and page websocket fallback listener (RPL-03)"
  - "Honest PASS/PARTIAL/FAIL ReplayResult.verdict and replay_cli exit codes (0 strictly for PASS, 1 for PARTIAL/FAIL, 2 bad dir) (RPL-01)"
  - "Unit + live Playwright 1.65.2 isolation suite in recorder_tests/test_replay_isolation.py"
affects:
  - phase-03 (all Phase 2 replay truthfulness, isolation, and path-safety requirements complete)
tech-stack:
  added: []
  patterns:
    - "Defense-in-depth WebSocket isolation: context.route_web_socket(ws/wss -> close 1008) + strict-mode Chromium proxy blackhole (--proxy-server=http://127.0.0.1:1, --proxy-bypass-list=<-loopback>) + context page.on('websocket') listener"
    - "Streaming optional-manifest existence counting via _count_optional() to flag unsupported manifests without loading records into RAM"
    - "Honest three-state ReplayResult.verdict: FAIL (fatals or strict gaps), PARTIAL (non-strict gaps), PASS (clean; legacy v1 schema_warning remains non-fatal)"
key-files:
  created:
    - recorder_tests/test_replay_isolation.py
  modified:
    - replay/session.py
    - replay_cli.py
decisions:
  - "Added strict-mode Chromium proxy blackhole (--proxy-server=http://127.0.0.1:1, --proxy-bypass-list=<-loopback>) and context page.on('websocket') listener after empirically proving Playwright 1.65.2 route_web_socket does NOT intercept blob Web Worker WebSockets"
  - "Keep ignore_https_errors=False default on ReplaySession while exposing ignore_https_errors keyword-only override"
  - "Deduplicate page websocket events by URL against _blocked_ws_urls so route_web_socket interceptions are not double-counted"
  - "Keep non-strict mode strictly non-stricter than strict mode: legacy v1 schema_warning only stays PASS in both modes"
metrics:
  completed: "2026-12-23"
  tasks: 3
  files: 3
actuals:
  tokens: 11121
  tasks: 3
  commits: 3
  plan_head_before: "f4ae5c394ef6b9ff7808929aa36db097f0a62e60"
  plan_head_after: "709108a5bae5889ac4f3c9f6946ecb45a48bd14c"
status: complete
---

# Phase 2 Plan 3: Strict Offline Replay Isolation & Honest Verdicts Summary

Hardened `replay/session.py` and `replay_cli.py` for strict offline replay isolation (`RPL-03`) and honest `PASS`/`PARTIAL`/`FAIL` verdicts (`RPL-01`). Empirically tested Playwright `1.65.2` across top-level page, `srcdoc` iframe, and `blob:` Web Worker WebSockets, mocked `https://` fulfillment with `ignore_https_errors=False`, and `navigator.serviceWorker.register('/sw.js')` under `service_workers="block"`. Discovered and fixed a real Playwright `1.65.2` isolation gap where `blob:` Web Worker WebSockets bypassed `route_web_socket` and sent live TCP packets.

## Task Commits

| Task | Description | Commit | Files |
| ---- | ----------- | ------ | ----- |
| 1 | Enforce strict offline isolation and honest `PASS`/`PARTIAL`/`FAIL` verdicts in `replay/session.py` and `replay_cli.py` | `b013fed` | `replay/session.py`, `replay_cli.py` |
| 2 (fix) | Block `blob:` Web Worker WebSocket leaks in strict replay mode via proxy blackhole and page `websocket` listener | `e2078e0` | `replay/session.py` |
| 2 (tests) | Add unit verdict/CLI tests and live Playwright `1.65.2` isolation tests in `recorder_tests/test_replay_isolation.py` | `709108a` | `recorder_tests/test_replay_isolation.py` |

## Empirical Playwright `1.65.2` Isolation Findings

All probes ran against ephemeral `127.0.0.1:0` listeners on Windows (`Python 3.12.10`, `Playwright 1.65.2`, headless Chromium) with zero external network traffic.

### (a) `context.route_web_socket(re.compile(r"^wss?://", re.IGNORECASE), ...)`

- **Before defense-in-depth fix (default Chromium launch args):**
  - Top-level page `ws://` and `wss://`: **intercepted & closed** with code `1008`, reason `"Blocked by strict offline replay"`, `0` TCP packets.
  - `srcdoc` iframe `ws://` and `wss://`: **intercepted & closed** with code `1008`, reason `"Blocked by strict offline replay"`, `0` TCP packets.
  - `blob:` Web Worker `ws://` and `wss://`: **NOT intercepted by `route_web_socket`** — closed with code `1006` (empty reason) after sending **3 real TCP connections** (HTTP Upgrade + TLS ClientHello bytes) directly to `127.0.0.1:<port>`!
  - `fetch()` inside a `blob:` Web Worker **was** intercepted by `context.route("**/*", ...)` (`502` blocked, `0` TCP packets).
  - `page.on("websocket", ...)` **did** fire for the `blob:` Web Worker WebSocket even though `route_web_socket` and CDP `Network.webSocketCreated` did not.
- **After defense-in-depth fix (`--proxy-server=http://127.0.0.1:1`, `--proxy-bypass-list=<-loopback>` in strict mode + `context.on("page", lambda p: p.on("websocket", self._on_page_websocket))`):**
  - Top-level page `ws://` & `wss://`: closed `1008`, reason `"Blocked by strict offline replay"`.
  - `srcdoc` iframe `ws://` & `wss://`: closed `1008`, reason `"Blocked by strict offline replay"`.
  - `blob:` Web Worker `ws://` & `wss://`: closed `1006`, empty reason — **0 TCP connections** reached `127.0.0.1:<port>`.
  - All 6 URLs (`/ws-page`, `/wss-page`, `/ws-iframe`, `/wss-iframe`, `/ws-worker`, `/wss-worker`) recorded in `result.unsupported_features` (`feature="websocket_live"`) and `result.fatal_mismatches`.
  - `result.verdict == "FAIL"`, `tcp_connections == 0`.

### (b) Mocked `https://` with `ignore_https_errors=False`

- Capture serving `https://replay-mock.invalid/` (`200 OK` HTML) fulfilled cleanly with `ignore_https_errors=False` (default).
- Observed: `verdict=PASS`, `fulfilled=1`, `fatals=[]`. No TLS certificate errors occur when `route.fulfill()` handles the request.

### (c) `navigator.serviceWorker.register('/sw.js')` under `service_workers="block"`

- On secure origin `https://replay-sw.invalid/`:
  - `"serviceWorker" in navigator` is `True`.
  - `navigator.serviceWorker.register('/sw.js')` **resolves to `undefined`** (it does not reject the promise); accessing `reg.scope` threw `TypeError: Cannot read properties of undefined (reading 'scope')`.
  - Browser console emitted: `warning: Service Worker registration blocked by Playwright`.
  - Observed: `tcp_connections=0`, `fatals=[]`, `verdict=PASS`.

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug / Security] Playwright `1.65.2` `route_web_socket` bypassed by `blob:` Web Workers**
- **Found during:** Task 2 (`test_strict_replay_blocks_websocket_zero_packets`)
- **Issue:** While top-level page and `srcdoc` iframe WebSockets were cleanly blocked (`1008`, 0 packets), `blob:` Web Worker `ws://` and `wss://` bypassed `route_web_socket` completely and sent 3 live TCP connections directly to the ephemeral `127.0.0.1:0` listener.
- **Fix:** Added strict-mode Chromium proxy blackhole launch args (`--proxy-server=http://127.0.0.1:1`, `--proxy-bypass-list=<-loopback>`) in `ReplaySession._launch_browser()` and attached `context.on("page", lambda p: p.on("websocket", self._on_page_websocket))` in `ReplaySession._install_network_interceptor()` to detect and record any worker WebSocket attempt bypassed by `route_web_socket` (deduplicated against `_blocked_ws_urls`). Non-strict mode omits the proxy blackhole so debug `route.continue_()` remains functional.
- **Files modified:** `replay/session.py`
- **Commit:** `e2078e0`

## Verification Results

- `python -c "...SESSION_VERDICT_OK"` -> exit `0` (`SESSION_VERDICT_OK`)
- `pytest -c pytest-recorder.ini -v` -> exit `0` (**239 passed in 9.48s**)
- `python -m unittest test_replay_foundation.TestRecordingLoader test_replay_foundation.TestRecordingLoaderPerformance test_replay_foundation.TestRequestMatcher test_replay_foundation.TestRequestMatcherAdversarial test_replay_foundation.TestPageManager test_replay_foundation.TestSequenceCoordinator test_replay_foundation.TestNetworkInterceptor -v` -> exit `0` (**Ran 39 tests in 2.368s — OK**)
- Line endings verified LF on `replay/session.py`, `replay_cli.py`, `recorder_tests/test_replay_isolation.py`.
- `git status --short` verified zero edits to off-limits `gcode` files, `captures/`, or `user_data/`.

## Self-Check: PASSED

- `replay/session.py`: FOUND (LF, committed in `b013fed`, `e2078e0`)
- `replay_cli.py`: FOUND (LF, committed in `b013fed`)
- `recorder_tests/test_replay_isolation.py`: FOUND (LF, committed in `709108a`)
- All commits `b013fed`, `e2078e0`, `709108a` are ancestors of `HEAD`.
