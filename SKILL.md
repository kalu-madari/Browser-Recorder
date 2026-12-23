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

## What gets captured

| Artifact | File(s) |
|----------|---------|
| Network transactions | `manifest.jsonl`, `network_log.txt` |
| Session metadata (`schema_version: 2`) | `session.json` |
| Response bodies | `resources/` |
| Request payload bodies | `request_bodies/` |
| DOM snapshots | `dom.jsonl`, `dom/` |
| Navigation history | `navigation.jsonl`, `navigation_log.txt` |
| Interaction events (clicks, inputs) | `interaction.jsonl`, `interaction_log.txt` |
| DOM mutations | `mutations.jsonl` |
| WebSocket lifecycle & frames | `websocket.jsonl`, `websocket_log.txt`, `websocket/` |
| Downloads (lazy manifest on first download) | `downloads.jsonl`, `downloads/` |

## Fidelity Limits & Capture Policy

- **Shadow DOM:** Captures **open** shadow roots only; `closed` shadow roots are unavailable via browser DOM APIs.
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
