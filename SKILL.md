---
name: Browser Recorder & Offline Replay
description: >
  Record any website's full network session (HTML, JS, CSS, XHR, WebSocket,
  DOM snapshots) to disk using Playwright + CDP, then replay it
  deterministically offline in Strict Mock Mode — no live network needed.
  Useful for reproducible bug reports, offline regression testing, CI snapshot
  diffing, and QA without a live backend.
---

# Browser Recorder & Offline Replay

## What this skill does

1. **Record** — opens a URL in a Chromium browser (headed or headless), captures
   every network request/response body via Chrome DevTools Protocol (CDP) and
   Playwright routing, plus optional DOM snapshots and interaction events.
   All artefacts are written to a timestamped directory on disk.

2. **Replay** — serves the captured artefacts through Playwright's route
   interception in **Strict Mock Mode**: every request is fulfilled from the
   recording; nothing hits the live network.  Exits with PASS / FAIL and
   counts of fulfilled, pending and fatal responses.

## Installation

```bash
pip install -r requirements.txt
playwright install chromium
```

## Record a session

```bash
python record_cli.py --url https://example.com --output-dir captures --duration 15
```

Options:

| Flag | Default | Description |
|------|---------|-------------|
| `--url` | *(required)* | URL to open |
| `--output-dir` | `captures` | Base directory; a timestamped sub-dir is created automatically |
| `--duration` | `10` | Seconds to record before stopping |
| `--headed` | off | Show the browser window |
| `--no-cdp` | off | Disable CDP network capture |
| `--no-dom` | off | Disable DOM snapshot capture |
| `--no-interactions` | off | Disable interaction event capture |

On success the **capture directory path** is printed to stdout (e.g.
`captures/2026-11-30_14-05-22`) and the process exits with code `0`.

## Replay a capture

```bash
python replay_cli.py captures/2026-11-30_14-05-22
```

Options:

| Flag | Description |
|------|-------------|
| `--headed` | Show the browser during replay |
| `--no-strict` | Allow unmatched requests to pass through to the live network |

Output example:

```
ReplayResult: PASS  Fulfilled: 42  Pending: 0  Fatals: 0
```

## What gets captured

| Artefact | File(s) |
|----------|---------|
| Network transactions (headers + body) | `manifest.jsonl` + `bodies/` |
| Navigation history | `navigation.jsonl` |
| DOM snapshots | `dom_snapshots/` |
| Interaction events (clicks, inputs) | `interactions.jsonl` |
| WebSocket frames | inside `manifest.jsonl` |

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

Opens the full Tkinter GUI with live stats, start/stop controls and a replay
launcher.

## License

MIT — see [LICENSE](LICENSE).
