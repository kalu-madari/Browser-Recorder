---
name: Browser Recorder & Offline Replay
description: >
  Record any website's full network session (HTML, JS, CSS, XHR, WebSocket,
  DOM snapshots, navigations, interactions, mutations, downloads) to disk
  using Playwright + CDP, then replay it deterministically offline in Strict
  Mock Mode — no live network needed. Useful for reproducible bug reports,
  offline regression testing, CI snapshot diffing, and QA without a live
  backend.
---

# Browser Recorder & Offline Replay

## What this skill does

1. **Record** — opens a URL in a Chromium browser (headed or headless, or
   attached to your main Chrome via `--main-chrome`), captures network
   request/response bodies via Chrome DevTools Protocol (CDP) and Playwright
   routing, plus optional DOM snapshots, interaction events, mutations,
   WebSockets, and downloads. All artifacts are written to a timestamped
   directory on disk (`YYYY-MM-DD_HH-MM-SS_ffffff_<hex8>`).

2. **Replay** — serves the captured artifacts through Playwright's route
   interception in **Strict Mock Mode**: every request is fulfilled from the
   recording; nothing hits the live network. Reports `PASS`, `PARTIAL`, or
   `FAIL` with counts of fulfilled, pending, and fatal responses.

## Installation & Testing

```bash
pip install -r requirements.txt
# Exact runtime pins (playwright==1.65.2, greenlet==3.5.6):
pip install -r requirements.lock
# Test/dev dependencies:
pip install -r requirements-dev.txt
playwright install chromium
```

Run the Browser Recorder test suite with:

```bash
pytest -c pytest-recorder.ini
```

Never run bare `pytest` from the repository root (`tests/` belongs to the unrelated `gcode` tool).

## Packaging / Scope

Browser Recorder is **script-run-only** (`python main.py`, `python record_cli.py`, `python replay_cli.py`). It is **not** packaged or installed by `pyproject.toml`, which packages only the unrelated `gemini_code` (`gcode`) CLI tool.

## Record a session

```bash
python record_cli.py --url https://example.com --output-dir captures --duration 15
```

Options:

| Flag | Default | Description |
|------|---------|-------------|
| `--url` | *(required)* | URL to open |
| `--output-dir` | `captures` | Base directory; a timestamped sub-dir (`YYYY-MM-DD_HH-MM-SS_ffffff_<hex8>`) is created automatically |
| `--duration` | `10` | Seconds to record before stopping |
| `--headed` | off | Show the browser window |
| `--main-chrome` | off | Attach to your main Google Chrome profile (requires `chrome://inspect/#remote-debugging`) |
| `--no-cdp` | off | Disable CDP network capture |
| `--no-dom` | off | Disable DOM snapshot capture |
| `--no-interactions` | off | Disable interaction event capture |
| `--no-console` | off | Disable `console.*`, `pageerror`, and renderer crash capture |
| `--no-dialogs` | off | Disable dialog capture |
| `--no-web-storage` | off | Disable `localStorage`/`sessionStorage` capture |
| `--no-indexeddb` | off | Disable IndexedDB snapshot capture |
| `--no-cache-storage` | off | Disable Cache Storage metadata capture |
| `--no-live-cookies` | off | Disable live cookie jar diff polling |
| `--no-sse` | off | Disable SSE capture |
| `--no-workers` | off | Disable Web/Service/Shared Worker tracking |
| `--no-messaging` | off | Disable `postMessage`/`BroadcastChannel` capture |
| `--no-webrtc` | off | Disable WebRTC signaling capture |
| `--no-timing` | off | Disable Navigation/Resource Timing capture |
| `--no-env-metadata` | off | Disable session environment metadata capture |
| `--screenshot-mode` | `off` | `off`, `navigation`, `interaction`, or `interval` |
| `--screenshot-format` | `jpeg` | `jpeg` or `png` |
| `--screenshot-interval-ms` | `2000` | Interval in ms for `--screenshot-mode=interval` (min `100`) |
| `--max-screenshots` | `100` | Max screenshots per session |
| `--max-screenshot-bytes` | `52428800` | Max total screenshot bytes per session |
| `--dialog-policy` | `auto` | `auto`, `observe_cdp`, `auto_safe`, `accept`, or `dismiss` |
| `--max-indexeddb-size` | `26214400` | Max cumulative IndexedDB snapshot bytes per session |
| `--export-har` | off | Export finalized capture to HAR 1.2 (logs to stderr; stdout stays capture dir only) |

Exit codes:

- `0` — Success (only the capture directory path is printed to stdout, e.g. `captures/2026-11-30_14-05-22_123456_a1b2c3d4`).
- `1` — Browser or startup failure (`FAILED_STARTUP` or `FAILED_RUNTIME`).
- `2` — Bad CLI arguments (including negative or non-finite `--duration`).
- `3` — Storage or finalization failure.

## Replay a capture

```bash
python replay_cli.py captures/2026-11-30_14-05-22_123456_a1b2c3d4
```

Options:

| Flag | Default | Description |
|------|---------|-------------|
| `--headed` | off | Show the browser during replay |
| `--non-strict` | off | Allow unexpected requests through (debug only — weakens isolation guarantee). Fatal mismatches still produce `FAIL`; gaps (pending transactions, unsupported features, truncated files) produce `PARTIAL` (exit `1`, not `0`). |
| `--log-level` | `INFO` | Log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

Exit codes:

- `0` — Replay verdict is `PASS` (zero fatals, pending, unsupported, or truncated files).
- `1` — Replay verdict is `FAIL` or `PARTIAL`.
- `2` — Command-line argument or capture directory error.

Output example:

```text
ReplayResult: PASS  Fulfilled: 42  Pending: 0  Fatals: 0
```

## Export to HAR 1.2

```bash
python export_har_cli.py captures/<session_folder> -o session.har [--no-bodies] [--max-body-bytes N]
```

Exit codes: `0` success, `1` write/export error, `2` invalid or missing capture directory. Source capture directories are never mutated.

## What gets captured

| Artifact | File(s) |
|----------|---------|
| Network transactions (with `tls_security_details`) | `manifest.jsonl`, `network_log.txt` |
| Session metadata (`schema_version: 3`; replay supports `v1`/`v2`/`v3`) | `session.json` (`capabilities`, `runtime_metrics`, `pages`, `environment`) |
| Response bodies | `resources/` |
| Request payload bodies | `request_bodies/` |
| DOM snapshots (open + new closed shadow roots) | `dom.jsonl`, `dom/` |
| Navigation history (with `opener_page_id`) | `navigation.jsonl`, `navigation_log.txt` |
| Interaction events (clicks, inputs, filechooser, clipboard) | `interaction.jsonl`, `interaction_log.txt` |
| DOM mutations (idle/unload/pre-SPA flushed) | `mutations.jsonl` |
| WebSocket lifecycle & frames | `websocket.jsonl`, `websocket_log.txt`, `websocket/` |
| Downloads (lazy manifest on first download) | `downloads.jsonl`, `downloads/` |
| Console, `pageerror`, renderer `crash` (lazy) | `console.jsonl` |
| Dialogs (`alert`/`confirm`/`prompt`/`beforeunload`, lazy) | `dialogs.jsonl` |
| Web Storage snapshots & mutations (lazy) | `web_storage.jsonl` |
| IndexedDB snapshots (lazy, bounded) | `indexeddb.jsonl`, `indexeddb/` |
| Cache Storage metadata (lazy, bounded) | `cache_storage.jsonl` |
| Live cookie diffs (lazy) | `cookies.jsonl` |
| Server-Sent Events (lazy) | `sse.jsonl` |
| Web/Service/Shared Workers (lazy) | `workers.jsonl` |
| `postMessage` & `BroadcastChannel` (lazy) | `messaging.jsonl` |
| WebRTC signaling & DataChannel (lazy) | `webrtc.jsonl` |
| Viewport screenshots (lazy, opt-in) | `screenshots.jsonl`, `screenshots/` |
| Navigation & Resource Timing waterfalls (lazy) | `timing.jsonl` |

## Fidelity Limits & Capture Policy

- **Shadow DOM:** Captures **open** shadow roots and newly attached **closed** shadow roots tracked via `WeakMap` inside the `attachShadow` hook (`capabilities.shadow_dom: "open_and_new_closed"`); pre-existing closed roots remain unavailable.
- **Downloads:** Saved in `isolated` mode (`downloads/<dl_id><safe_ext>`); unsupported in `main_chrome` mode with `no_defaults=True`.
- **Full Unredacted Capture:** Records every tab, password, token, cookie, header, request/response body, and input value unredacted by design. Treat capture directories as sensitive.

## Agent usage pattern

```bash
# 1. Record
CAPTURE=$(python record_cli.py --url "$TARGET_URL" --duration 20)
echo "Captured to: $CAPTURE"

# 2. Replay (offline verification)
python replay_cli.py "$CAPTURE"
```

The agent captures the stdout of `record_cli.py` to get the exact path, then
passes it to `replay_cli.py` for offline verification.

## GUI (interactive use)

```bash
python main.py
```

Opens the Tkinter desktop GUI with live stats and start/stop recording controls. (Replay is CLI-only via `replay_cli.py`.)

## License

Repository root is MIT — see [LICENSE](LICENSE). The vendored `extensions/cookie-editor/` directory (Cookie-Editor `1.13.0` by `Moustachauve`) is licensed separately under **GPL-3.0-only** — see [`extensions/cookie-editor/LICENSE`](extensions/cookie-editor/LICENSE), [`extensions/cookie-editor/NOTICE`](extensions/cookie-editor/NOTICE), and [`extensions/cookie-editor/PROVENANCE.md`](extensions/cookie-editor/PROVENANCE.md).
