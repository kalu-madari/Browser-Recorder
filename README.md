# Browser Network Recorder

A production-quality Python desktop application and headless CLI that acts as a browser network/session recorder, paired with an offline Strict Mock Mode replay engine. Built with Playwright Chromium, a hardened zero-dependency local Web UI (default), and a legacy Tkinter UI (`--tk`).

## Overview

This application launches a visible or headless Chromium browser (or attaches to your existing Chrome via CDP) and records the browser's session activity while you browse normally. It captures requests, responses, WebSockets, DOM snapshots, navigations, interactions, mutations, and downloads directly to the filesystem.

## Features

- **Hardened Local Web UI (default):** `python main.py` launches a zero-dependency loopback Web UI in a Chrome/Edge `--app=` window (with Playwright Chromium / default-browser fallbacks), featuring **Light Hybrid** and **VS Code Dark Modern** themes, a 51-field Settings view (including `enable_dedup`), live KPI chips, and a disk-backed **full unredacted Request Inspector**. Legacy Tkinter UI remains available via `--tk` or `BROWSER_RECORDER_UI=tk` (and as an auto-port `OSError` fallback).
- **Playwright + Chromium (CDP dual-source):** Uses Playwright events and Chrome DevTools Protocol (CDP) to capture traffic accurately, including hop-aware `extraInfo` wire headers, `response_provenance`, preserved `tls_security_details`, and isolated non-flattened Web/Service/Shared Worker CDP capture (`worker_cdp.py`).
- **Resource, Payload & Deduplicated Storage:** Saves response bodies (`resources/`), request payloads (`request_bodies/`), Cache Storage bodies (`cache_storage_bodies/`), IndexedDB artifacts (`indexeddb/`), WebSocket payloads (`websocket/`), screenshots (`screenshots/`), and screencast frames (`screencast/`) with SHA-256 content-addressed deduplication when `enable_dedup=True`.
- **Chronological Logging:** Maintains human-readable `network_log.txt`, `navigation_log.txt`, `interaction_log.txt`, and `websocket_log.txt` sequences.
- **JSONL Manifests (`schema_version: 3`):** Writes structured `manifest.jsonl`, `dom.jsonl` (including read-only `adoptedStyleSheets` and CSSOM rules), `navigation.jsonl`, `interaction.jsonl`, `mutations.jsonl`, `websocket.jsonl`, `downloads.jsonl`, plus lazy v2.0/v3.0/v4.0 streams (`console.jsonl`, `dialogs.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl` with binary artifacts and mutations, `cache_storage.jsonl` with bounded body records, `cookies.jsonl`, `sse.jsonl`, `workers.jsonl`, `messaging.jsonl`, `webrtc.jsonl`, `screenshots.jsonl`, `screencast.jsonl`, `timing.jsonl` with buffered Web Vitals) alongside `session.json` (`schema_version: 3`). Replay supports `v1`, `v2`, and `v3` captures.
- **Continuous Screencast & Video Export:** Opt-in CDP screencast capture (`--screencast*`) pairs with standalone `export_screencast_cli.py` to encode `.mp4` or `.webm` videos via optional `ffmpeg` on `PATH`.
- **HAR 1.2 Export with Provenance:** Standalone `export_har_cli.py` and `record_cli.py --export-har <path>` export any `v1`/`v2`/`v3` capture to valid HAR 1.2 JSON (including additive `serverIPAddress`, `connection`, `cache`, `_protocol`, `_fromServiceWorker`, and `_tlsSecurityDetails`) without mutating the source capture.
- **Thread Safety:** Safely manages the Playwright context in a background thread while keeping the Web UI (bounded SSE queues) and Tkinter UI responsive.
- **Multi-Tab Support:** Automatically tracks and attaches to new tabs/popups.

## Installation

1. **Install Python Requirements:**
   ```bash
   pip install -r requirements.txt
   ```
   For reproducible exact runtime pins (`playwright==1.65.2`, `greenlet==3.5.6`), install from the lockfile:
   ```bash
   pip install -r requirements.lock
   ```
   For development and running the test suite, install dev dependencies as well:
   ```bash
   pip install -r requirements-dev.txt
   ```

2. **Install Playwright Browsers:**
   ```bash
   playwright install chromium
   ```

## Usage

### Record a Session (GUI)

Run the desktop application (defaults to the hardened local Web UI):
```bash
python main.py
```

UI launch options:
- `--no-open` — Start the loopback Web UI server without automatically opening a browser/app window.
- `--port <N>` — Bind the Web UI server to a specific loopback port (default: `0`, auto).
- `--tk` (or environment variable `BROWSER_RECORDER_UI=tk`) — Launch the legacy Tkinter GUI (`gui.py`) instead of the local Web UI. If the default Web UI hits an `OSError` while binding auto port `0`, `main.py` automatically falls back to Tkinter (`gui.py`).

1. **Launch Browser:** Select **Main Chrome (Your Logins & Cookies)** (default) or **Isolated Chromium (Fresh Profile)** and click **Launch** / **Launch Browser**.
   - **Main Chrome mode:** Attaches to your real Google Chrome browser (preserving all logins, auths, tokens, cookies, extensions, and history). Chrome 136+ blocks remote debugging flags on the default profile and encrypts cookies with App-Bound Encryption (`v20`), so if remote debugging isn't active yet, open `chrome://inspect/#remote-debugging` in Chrome, check **"Allow remote debugging for this browser instance"**, and click **Allow** when prompted.
   - **Isolated mode:** Opens a fresh isolated Playwright Chromium window using `user_data/`.
2. **Start Recording:** Start recording to begin logging network and enabled stream activity.
3. **Browse Normally:** Use the browser to navigate to websites. The application tracks activity in real time (live Request Inspector in the Web UI, or live counters/table in Tkinter).
4. **Stop Recording:** Click **Stop** / **Stop Recording** to finalize the capture directory and manifests.

### Headless CLI — Record (for AI Agents / CI)

Record any URL without the GUI:
```bash
python record_cli.py --url https://example.com --output-dir captures --duration 15
# Prints the capture directory path on success, e.g.: captures/2026-11-30_14-05-22_123456_a1b2c3d4
```

Options:
- Core: `--url <URL>` (required), `--output-dir <dir>` (default: `captures`), `--duration <seconds>` (default: `10`), `--headed`, `--main-chrome`, `--pure-cdp`, `--no-cdp`, `--no-dom`, `--no-interactions`.
- Stream toggles: `--no-console`, `--no-dialogs`, `--no-web-storage`, `--no-indexeddb`, `--no-indexeddb-mutations`, `--no-cache-storage`, `--no-cache-storage-bodies`, `--no-live-cookies`, `--no-sse`, `--no-workers` (disables Web/Service/Shared Worker CDP capture), `--no-messaging`, `--no-webrtc`, `--no-timing` (disables Navigation/Resource Timing and Web Vitals capture), `--no-env-metadata`.
- Screenshots: `--screenshot-mode <off|navigation|interaction|interval>` (default: `off`), `--screenshot-format <jpeg|png>` (default: `jpeg`), `--screenshot-interval-ms <ms>` (default: `2000`, min `100`), `--max-screenshots <N>` (default: `100`), `--max-screenshot-bytes <bytes>` (default: `52428800`).
- Screencast: `--screencast` (enable continuous CDP screencast recording), `--screencast-format <jpeg|png>` (default: `jpeg`), `--screencast-quality <0-100>` (default: `70`), `--screencast-every-nth-frame <N>` (min `1`, default: `2`), `--max-screencast-frames <N>` (default: `500`), `--max-screencast-bytes <bytes>` (default: `104857600`).
- Dialogs, IndexedDB, Cache Storage & HAR: `--dialog-policy <auto|observe_cdp|auto_safe|accept|dismiss>` (default: `auto`), `--max-indexeddb-size <bytes>` (default: `26214400`), `--max-idb-binary-bytes <bytes>` (default: `2097152`), `--max-idb-mutations <N>` (default: `1000`), `--max-cache-storage-body-size <bytes>` (default: `2097152`), `--max-cache-storage-bytes <bytes>` (default: `26214400`), `--export-har <path>` (exports HAR 1.2 after finalize; logs summary to stderr while stdout prints only `capture_dir`).

### Export a Capture to HAR 1.2 (CLI)

```bash
python export_har_cli.py captures/<session_folder> -o session.har
```

Options: `-o`/`--output <path>` (required), `--no-bodies` (omit inline response bodies), `--max-body-bytes <bytes>` (default: `5242880`). Exports additive HAR 1.2 provenance fields when recorded: `serverIPAddress`, `connection`, `cache` (with `_fromDiskCache` / `_fromPrefetchCache`), `_protocol`, `_fromServiceWorker`, and `_tlsSecurityDetails`. HAR exit codes: `0` success, `1` write/export error, `2` invalid or missing capture directory.

Exit codes:
- `0` — Success (only the capture directory path is printed to stdout).
- `1` — Browser or startup failure (finalized with `FAILED_STARTUP` or `FAILED_RUNTIME`).
- `2` — Bad CLI arguments (including negative or non-finite `--duration`).
- `3` — Storage or finalization failure.

### Replay a Recorded Session (CLI)

Replay a capture directory deterministically in Strict Mock Mode:
```bash
python replay_cli.py captures/<session_folder>
# ReplayResult: PASS  Fulfilled: 42  Pending: 0  Fatals: 0
```

Options:
- `--headed` — Run with a visible browser window (default: headless).
- `--non-strict` — Allow unexpected requests through (debug only — weakens isolation guarantee). Fatal mismatches still produce `FAIL`, while gaps (pending transactions, unsupported features, truncated files) produce `PARTIAL` (exit `1`, not `0`).
- `--seed-storage` — Opt-in: seed earliest per-origin Web Storage snapshots from `web_storage.jsonl` and `context_cookies` from `session.json`.
- `--replay-sse` — Opt-in: synthesize correlated `sse.jsonl` responses keyed by `transaction_sequence`.
- `--replay-dialogs` — Opt-in: replay recorded `dialogs.jsonl` alert/confirm/prompt actions matched by `(type, message)` FIFO.
- `--log-level <DEBUG|INFO|WARNING|ERROR>` — Log verbosity (default: `INFO`).

Exit codes:
- `0` — Replay verdict is `PASS` (zero fatals, pending, unsupported, or truncated files).
- `1` — Replay verdict is `FAIL` or `PARTIAL`.
- `2` — Command-line argument or capture directory error.

### Export a Screencast to MP4 / WebM (CLI)

```bash
python export_screencast_cli.py <capture_dir> -o <output.webm|output.mp4> [--page-id ID] [--fps N]
```

Encodes recorded screencast frames (`screencast.jsonl` and `screencast/`) using optional `ffmpeg` on `PATH` (default fallback `--fps`: `10.0` when `cdp_timestamp` deltas are absent). Screencast export exit codes: `0` success, `1` ffmpeg/write/unexpected error, `2` invalid/missing capture directory, unsupported extension, or empty screencast.

### Agent usage pattern

```bash
CAPTURE=$(python record_cli.py --url "$TARGET_URL" --duration 20)
python replay_cli.py "$CAPTURE"
```

## Directory Structure

When a recording is stopped, data is saved in a session folder using the format `YYYY-MM-DD_HH-MM-SS_ffffff_<hex8>` (e.g., `captures/2026-11-30_14-05-22_123456_a1b2c3d4/`):
- `manifest.jsonl` — Streaming JSONL manifest of recorded network transactions (including `tls_security_details`, `response_provenance` with compact `timing` and `redirect_hops`, and hop-aware unredacted `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `extra_response_headers_text`, `extra_request_metadata`, and `extra_response_metadata`).
- `network_log.txt` — Chronological human-readable network log.
- `session.json` — Top-level session metadata, `capabilities`, `runtime_metrics` (including `dedup_hits` / `dedup_bytes_saved` across `resources/`, `request_bodies/`, kind-isolated `websocket/`, `indexeddb/`, `cache_storage_bodies/`, `screenshots/`, and `screencast/`), `pages` (with `opener_page_id`), `environment` (`viewport`, `devicePixelRatio`, `userAgent`, `locale`, `timezone`), and statistics (`schema_version: 3`; replay supports `v1`/`v2`/`v3`).
- `resources/` — Saved response bodies (e.g., `000001.html`, `000002.js`).
- `request_bodies/` — Captured POST/PUT/PATCH request payload bodies.
- `dom.jsonl` — Streaming JSONL manifest of DOM snapshots (including read-only `document.adoptedStyleSheets` and runtime CSSOM rules).
- `dom/` — Saved DOM snapshot HTML files.
- `navigation.jsonl` — Structured page/frame navigation events.
- `navigation_log.txt` — Chronological human-readable navigation log.
- `interaction.jsonl` — Structured user interaction events (clicks, inputs, scrolls).
- `interaction_log.txt` — Chronological human-readable interaction log.
- `mutations.jsonl` — Structured DOM mutation records.
- `websocket.jsonl` — Structured WebSocket lifecycle and frame records.
- `websocket_log.txt` — Chronological human-readable WebSocket log.
- `websocket/` — Saved WebSocket payload files.
- `downloads.jsonl` — Structured download records (created lazily on first download).
- `downloads/` — Saved downloaded files (`downloads/<dl_id><safe_ext>`).
- `console.jsonl` — Bounded `console.*`, `pageerror`/unhandled rejections, and renderer `crash` events (lazy).
- `dialogs.jsonl` — Browser dialogs (`alert`, `confirm`, `prompt`, `beforeunload`) (lazy).
- `web_storage.jsonl` — `localStorage`/`sessionStorage` snapshots and live mutations (lazy).
- `indexeddb.jsonl` & `indexeddb/` — Bounded IndexedDB snapshots, binary artifacts (`kind: "binary_artifact"`, `*_bin_*.bin`), and live mutations (`kind: "mutation"`, `event_id: "idbm-..."`) (lazy).
- `cache_storage.jsonl` & `cache_storage_bodies/` — Bounded Cache Storage metadata and non-opaque response body entries (`kind: "body"` / `body_path`; skips opaque `no-cors` responses) (lazy).
- `cookies.jsonl` — Live cookie jar `added`/`updated`/`deleted` diffs (lazy).
- `sse.jsonl` — Server-Sent Events via CDP `Network.eventSourceMessageReceived` (lazy).
- `workers.jsonl` — Web/Service/Shared Worker lifecycle and CDP capture records (`worker_id`, `target_type`, `session_id`, `source: "cdp_worker_router"`, `lifecycle_only` fallback; excluded in `main_chrome_cdp`) (lazy).
- `messaging.jsonl` — `window.postMessage` and `BroadcastChannel` messages (lazy).
- `webrtc.jsonl` — `RTCPeerConnection` SDP/ICE/state transitions and `RTCDataChannel` messages (lazy).
- `screenshots.jsonl` & `screenshots/` — Optional bounded viewport screenshots (lazy; off by default).
- `screencast.jsonl` & `screencast/` — Optional continuous CDP screencast frames (lazy; off by default).
- `timing.jsonl` — Deduplicated Navigation & Resource Timing waterfalls plus buffered `PerformanceObserver` Web Vitals (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`) (lazy).
- Per-transaction HTTPS TLS metadata is attached as `tls_security_details` on `manifest.jsonl` records.

## Testing

Run the Browser Recorder test suite with the explicit recorder pytest configuration:
```bash
pytest -c pytest-recorder.ini
```
Never run bare `pytest` from the repository root, because the unrelated `tests/` directory contains `gcode`'s `unittest` suite.

## Packaging / Scope

Browser Recorder is **script-run-only** (`python main.py`, `python record_cli.py`, `python replay_cli.py`). It is **not** packaged or installed by `pyproject.toml`, which packages only the unrelated `gemini_code` (`gcode`) CLI tool.

## Important Limitations

- **Not a Raw Packet Sniffer:** This is a browser-level recorder. Traffic outside the controlled browser context is not captured.
- **Service Workers & Caches:** Service worker requests or cached responses may limit body availability depending on what the browser exposes.
- **Shadow DOM:** Captures **open** shadow roots and newly attached **closed** shadow roots tracked via `WeakMap` inside the `attachShadow` hook (`capabilities.shadow_dom: "open_and_new_closed"`); pre-existing closed roots created before init script injection remain unavailable.
- **Downloads:** Downloads are saved in `isolated` mode (`downloads/<dl_id><safe_ext>`), and in `main_chrome` mode via Phase 17 CDP download capture (`capabilities.downloads: "supported_cdp_behavior"` when active). `main_chrome_cdp` reports `unsupported_pure_cdp`, and when `no_defaults=True` and browser-level CDP download capture is unavailable, it falls back to `unsupported_main_chrome_no_defaults`.
- **Huge Responses:** Media or massive files are bounded by configurable size limits in `config.py` to protect memory and disk.

## Security Warning

**Browser Recorder performs full unredacted capture of every tab, password, token, cookie, header, request/response body, and input value by design.** No filtering or redaction flags exist. Be careful when storing or sharing capture directories. Only record traffic from websites or accounts you are authorized to inspect.

## License

This project is licensed under the [MIT License](LICENSE).

The vendored `extensions/cookie-editor/` directory contains third-party software ([Cookie-Editor](https://github.com/Moustachauve/cookie-editor) `1.13.0` by `Moustachauve`), which is licensed separately under **GPL-3.0-only** — the repository root MIT `LICENSE` does not cover it. See:
- [`extensions/cookie-editor/LICENSE`](extensions/cookie-editor/LICENSE)
- [`extensions/cookie-editor/NOTICE`](extensions/cookie-editor/NOTICE)
- [`extensions/cookie-editor/PROVENANCE.md`](extensions/cookie-editor/PROVENANCE.md)
