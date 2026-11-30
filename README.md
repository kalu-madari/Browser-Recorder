# Browser Network Recorder

A production-quality Python desktop application that acts as a browser network/session recorder. Built with Tkinter and Playwright Chromium.

## Overview

This application launches a visible Chromium browser and records the browser's network activity while you browse normally. It captures requests, responses, and actively saves resources (HTML, JavaScript, CSS, JSON, Images, Fonts, Media) directly to the filesystem. 

## Features

- **Tkinter GUI:** Desktop interface to start, stop, and manage recordings.
- **Playwright + Chromium:** Uses Playwright's network interception and event handlers to capture traffic accurately.
- **Resource Saving:** Downloads the actual response bodies (e.g., HTML, JS, CSS, PNG) to disk.
- **Chronological Logging:** Maintains a detailed `network_log.txt` sequence.
- **Manifest Generation:** Creates a machine-readable `manifest.json`.
- **Thread Safety:** Safely manages the Playwright context in a background thread while keeping the Tkinter UI responsive via a synchronized event queue.
- **Multi-Tab Support:** Automatically tracks and attaches to new tabs/popups.

## Installation

1. **Install Python Requirements:**
   ```bash
   pip install -r requirements.txt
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

1. **Launch Browser:** Click "Launch Browser". This opens a visible Chromium window.
2. **Start Recording:** Click "Start Recording" to begin logging network activity.
3. **Browse Normally:** Use the Chromium browser to navigate to websites. The application will track the activity in real-time.
4. **Stop Recording:** Click "Stop Recording" to finalize the log.

### Headless CLI — Record (for AI Agents / CI)

Record any URL without the GUI:
```bash
python record_cli.py --url https://example.com --output-dir captures --duration 15
# Prints the capture directory path on success, e.g.: captures/2026-11-30_14-05-22
```

Options: `--headed`, `--no-cdp`, `--no-dom`, `--no-interactions`, `--duration <seconds>`.

### Replay a Recorded Session (CLI)

Replay a capture directory deterministically in Strict Mock Mode:
```bash
python replay_cli.py captures/<session_folder>
# ReplayResult: PASS  Fulfilled: 42  Pending: 0  Fatals: 0
```
Pass `--headed` to run with a visible browser window, `--no-strict` to allow live network pass-through.

### Agent usage pattern

```bash
CAPTURE=$(python record_cli.py --url "$TARGET_URL" --duration 20)
python replay_cli.py "$CAPTURE"
```

## Directory Structure

When a recording is stopped, the data is saved in a session folder (e.g., `captures/2026-08-25_18-52-31/`):
- `network_log.txt` - Chronological human-readable capture.
- `manifest.json` - JSON structured data for all events.
- `session.json` - Top-level session statistics.
- `resources/` - Actual downloaded responses like `000001.html`, `000002.js`.
- `request_bodies/` - POST/PUT payload bodies that were captured.

## Important Limitations

- **Not a Raw Packet Sniffer:** This is a browser-level recorder. Traffic outside the controlled browser context is not captured.
- **Service Workers & Caches:** Service worker requests or cached responses may limit body availability depending on what the browser exposes.
- **Huge Responses:** Media or massive files are bounded by a configurable size limit to protect memory.

## Security Warning

**Network captures may contain passwords, cookies, authentication tokens, personal data, and other highly sensitive information.** Be careful when sharing capture directories. Only record traffic from websites or accounts you are authorized to inspect.

## License

This project is licensed under the [MIT License](LICENSE).

The bundled `extensions/cookie-editor` directory contains third-party software ([Cookie-Editor](https://github.com/Moustachauve/cookie-editor) by Moustachauve) and remains subject to its own license terms.
