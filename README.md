# Browser Network Recorder

A production-quality Python desktop application and headless CLI that acts as a browser network/session recorder, paired with an offline Strict Mock Mode replay engine. Built with Tkinter and Playwright Chromium.

## Overview

This application launches a visible or headless Chromium browser (or attaches to your existing Chrome via CDP) and records the browser's session activity while you browse normally. It captures requests, responses, WebSockets, DOM snapshots, navigations, interactions, mutations, and downloads directly to the filesystem.

## Features

- **Tkinter GUI:** Desktop interface to start, stop, and monitor recordings.
- **Playwright + Chromium (CDP dual-source):** Uses Playwright events and Chrome DevTools Protocol (CDP) to capture traffic accurately.
- **Resource & Payload Saving:** Saves actual response bodies (`resources/`) and request payloads (`request_bodies/`) to disk.
- **Chronological Logging:** Maintains human-readable `network_log.txt`, `navigation_log.txt`, `interaction_log.txt`, and `websocket_log.txt` sequences.
- **JSONL Manifests (`schema_version: 3`):** Writes structured `manifest.jsonl`, `dom.jsonl`, `navigation.jsonl`, `interaction.jsonl`, `mutations.jsonl`, `websocket.jsonl`, `downloads.jsonl`, plus lazy v2.0/v3 streams (`console.jsonl`, `dialogs.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl`, `cache_storage.jsonl`, `cookies.jsonl`, `sse.jsonl`, `workers.jsonl`, `messaging.jsonl`, `webrtc.jsonl`, `screenshots.jsonl`, `timing.jsonl`) alongside `session.json` (`schema_version: 3`). Replay supports `v1`, `v2`, and `v3` captures.
- **HAR 1.2 Export:** Standalone `export_har_cli.py` and `record_cli.py --export-har <path>` export any `v1`/`v2`/`v3` capture to valid HAR 1.2 JSON without mutating the source capture.
- **Thread Safety:** Safely manages the Playwright context in a background thread while keeping the Tkinter UI responsive via a synchronized event queue.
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

Run the main desktop application:
```bash
python main.py
```

1. **Launch Browser:** Select **Main Chrome (Your Logins & Cookies)** (default) or **Isolated Chromium (Fresh Profile)** and click "Launch Browser".
   - **Main Chrome mode:** Attaches to your real Google Chrome browser (preserving all logins, auths, tokens, cookies, extensions, and history). Chrome 136+ blocks remote debugging flags on the default profile and encrypts cookies with App-Bound Encryption (`v20`), so if remote debugging isn't active yet, open `chrome://inspect/#remote-debugging` in Chrome, check **"Allow remote debugging for this browser instance"**, and click **Allow** when prompted.
   - **Isolated mode:** Opens a fresh isolated Playwright Chromium window using `user_data/`.
2. **Start Recording:** Click "Start Recording" to begin logging network activity.
3. **Browse Normally:** Use the Chromium browser to navigate to websites. The application will track the activity in real-time.
4. **Stop Recording:** Click "Stop Recording" to finalize the log.

### Headless CLI — Record (for AI Agents / CI)

Record any URL without the GUI:
```bash
python record_cli.py --url https://example.com --output-dir captures --duration 15
# Prints the capture directory path on success, e.g.: captures/2026-11-30_14-05-22_123456_a1b2c3d4
```

Options:
- Core: `--url <URL>` (required), `--output-dir <dir>` (default: `captures`), `--duration <seconds>` (default: `10`), `--headed`, `--main-chrome`, `--pure-cdp`, `--no-cdp`, `--no-dom`, `--no-interactions`.
- Stream toggles: `--no-console`, `--no-dialogs`, `--no-web-storage`, `--no-indexeddb`, `--no-cache-storage`, `--no-live-cookies`, `--no-sse`, `--no-workers`, `--no-messaging`, `--no-webrtc`, `--no-timing`, `--no-env-metadata`.
- Screenshots: `--screenshot-mode <off|navigation|interaction|interval>` (default: `off`), `--screenshot-format <jpeg|png>` (default: `jpeg`), `--screenshot-interval-ms <ms>` (default: `2000`, min `100`), `--max-screenshots <N>` (default: `100`), `--max-screenshot-bytes <bytes>` (default: `52428800`).
- Dialogs, IndexedDB & HAR: `--dialog-policy <auto|observe_cdp|auto_safe|accept|dismiss>` (default: `auto`), `--max-indexeddb-size <bytes>` (default: `26214400`), `--export-har <path>` (exports HAR 1.2 after finalize; logs summary to stderr while stdout prints only `capture_dir`).

### Export a Capture to HAR 1.2 (CLI)

```bash
python export_har_cli.py captures/<session_folder> -o session.har
```

Options: `-o`/`--output <path>` (required), `--no-bodies` (omit inline response bodies), `--max-body-bytes <bytes>` (default: `5242880`). HAR exit codes: `0` success, `1` write/export error, `2` invalid or missing capture directory.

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
- `--log-level <DEBUG|INFO|WARNING|ERROR>` — Log verbosity (default: `INFO`).

Exit codes:
- `0` — Replay verdict is `PASS` (zero fatals, pending, unsupported, or truncated files).
- `1` — Replay verdict is `FAIL` or `PARTIAL`.
- `2` — Command-line argument or capture directory error.

### Agent usage pattern

```bash
CAPTURE=$(python record_cli.py --url "$TARGET_URL" --duration 20)
python replay_cli.py "$CAPTURE"
```

## Directory Structure

When a recording is stopped, data is saved in a session folder using the format `YYYY-MM-DD_HH-MM-SS_ffffff_<hex8>` (e.g., `captures/2026-11-30_14-05-22_123456_a1b2c3d4/`):
- `manifest.jsonl` — Streaming JSONL manifest of recorded network transactions.
- `network_log.txt` — Chronological human-readable network log.
- `session.json` — Top-level session metadata, `capabilities`, `runtime_metrics`, `pages` (with `opener_page_id`), `environment` (`viewport`, `devicePixelRatio`, `userAgent`, `locale`, `timezone`), and statistics (`schema_version: 3`; replay supports `v1`/`v2`/`v3`).
- `resources/` — Saved response bodies (e.g., `000001.html`, `000002.js`).
- `request_bodies/` — Captured POST/PUT/PATCH request payload bodies.
- `dom.jsonl` — Streaming JSONL manifest of DOM snapshots.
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
- `indexeddb.jsonl` & `indexeddb/` — Bounded IndexedDB snapshots with safe binary summaries (lazy).
- `cache_storage.jsonl` — Bounded Cache Storage metadata entries (lazy).
- `cookies.jsonl` — Live cookie jar `added`/`updated`/`deleted` diffs (lazy).
- `sse.jsonl` — Server-Sent Events via CDP `Network.eventSourceMessageReceived` (lazy).
- `workers.jsonl` — Web/Service/Shared Worker lifecycle and attach metadata (lazy).
- `messaging.jsonl` — `window.postMessage` and `BroadcastChannel` messages (lazy).
- `webrtc.jsonl` — `RTCPeerConnection` SDP/ICE/state transitions and `RTCDataChannel` messages (lazy).
- `screenshots.jsonl` & `screenshots/` — Optional bounded viewport screenshots (lazy; off by default).
- `timing.jsonl` — Deduplicated Navigation & Resource Timing waterfalls (lazy).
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
- **Downloads:** Downloads are saved in `isolated` mode (`downloads/<dl_id><safe_ext>`) and are unsupported in `main_chrome` mode with `no_defaults=True`.
- **Huge Responses:** Media or massive files are bounded by configurable size limits in `config.py` to protect memory and disk.

## Security Warning

**Browser Recorder performs full unredacted capture of every tab, password, token, cookie, header, request/response body, and input value by design.** No filtering or redaction flags exist. Be careful when storing or sharing capture directories. Only record traffic from websites or accounts you are authorized to inspect.

## License

This project is licensed under the [MIT License](LICENSE).

The vendored `extensions/cookie-editor/` directory contains third-party software ([Cookie-Editor](https://github.com/Moustachauve/cookie-editor) `1.13.0` by `Moustachauve`), which is licensed separately under **GPL-3.0-only** — the repository root MIT `LICENSE` does not cover it. See:
- [`extensions/cookie-editor/LICENSE`](extensions/cookie-editor/LICENSE)
- [`extensions/cookie-editor/NOTICE`](extensions/cookie-editor/NOTICE)
- [`extensions/cookie-editor/PROVENANCE.md`](extensions/cookie-editor/PROVENANCE.md)
