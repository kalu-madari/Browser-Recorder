---
phase: 21-sessioncontroller-hardened-local-web-ui
plan: 02
subsystem: web-ui-backend
tags: [web-ui, security, sse, loopback, inspector, launcher, settings]

requires:
  - phase: 21-sessioncontroller-hardened-local-web-ui
    plan: 01
    provides: SessionController, InspectorRingBuffer, SSE event contract, SessionBusyError
provides:
  - Hardened loopback LocalWebUIServer (127.0.0.1, allow_reuse_address=False, daemon_threads=True, request_queue_size=64)
  - SecurityPolicy (fragment-to-cookie auth, Host 421, Origin/Sec-Fetch-Site/JSON 403, CSP, path containment)
  - Bounded SSEHub (Queue maxsize=512, drop-oldest + resync, 15s keepalive)
  - CaptureInspector (14-stream allowlist, 1 MiB preview cap, 202 pending fallback, active-MIME attachment headers)
  - 51-field validate_settings_patch with 409 busy guard
  - Cross-platform msedge discovery, winreg App Paths lookup, find_app_window_executable()
  - web_ui/launcher.py (dedicated br_ui_profile_* dir, shell=False, Chrome->Edge->PW Chromium->webbrowser fallbacks)
affects:
  - 21-03 (SPA static assets, main.py default Web UI entrypoint, Playwright E2E)

tech-stack:
  added: []
  patterns:
    - Stdlib ThreadingHTTPServer bound exclusively to 127.0.0.1 with strict Host/Origin/Fetch-Metadata/cookie enforcement
    - Explicit static Content-Type allowlist (bypassing Windows mimetypes.guess_type quirks)
    - Bounded per-client SSE queues with drop-oldest resync sentinel and lock-free publish
    - Immediate file-handle close on Windows for live body/artifact reads

key-files:
  created:
    - web_ui/__init__.py
    - web_ui/security.py
    - web_ui/sse.py
    - web_ui/inspector.py
    - web_ui/launcher.py
    - web_ui/server.py
    - recorder_tests/test_web_ui_security.py
    - recorder_tests/test_web_ui_api.py
    - recorder_tests/test_web_ui_launcher.py
  modified:
    - config.py

key-decisions:
  - Explicit pinned static Content-Type tuples ensure .js files always serve as text/javascript; charset=utf-8 under nosniff.
  - Active non-raster /api/artifact MIME types (HTML/SVG/XHTML) always emit Content-Disposition: attachment.
  - resolve_har_output_path() strips trailing .har case-insensitively before sanitizing stem to avoid .har.har.
  - run_web_ui() never terminates the server solely on Windows Chrome --app= handoff child exit code 0.

patterns-established:
  - ASVS L1 loopback controls enforced centrally in SecurityPolicy before any controller or disk call.
  - Full unredacted headers, cookies, tokens, and bodies served verbatim by CaptureInspector.

requirements-completed:
  - WUI-02
  - WUI-03
  - WUI-06
  - WUI-07

duration: ~5min
completed: 2026-12-25
---

# Phase 21 Plan 02: Hardened Local Web UI Backend & Launcher Summary

**Zero-dependency security-hardened `web_ui/` loopback HTTP/SSE server, lazy `CaptureInspector`, 51-field Settings validator, and cross-platform Chrome/Edge `--app=` launcher.**

## Performance

- **Duration:** ~5 min
- **Completed:** 2026-12-25
- **Tasks:** 3/3
- **Files:** 9 created, 1 modified (all LF)

## Accomplishments

- Implemented `web_ui/security.py`, `web_ui/sse.py`, `web_ui/__init__.py`, and core `web_ui/server.py` enforcing `Host` (`421`), `Origin`/`Sec-Fetch-Site`/JSON (`403`), fragment-to-cookie auth (`401`), CSP, `nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, and `RecordingLoader.resolve_path()` containment.
- Added `web_ui/inspector.py` with exact 14-stream allowlist, `1 MiB` preview cap, `202 pending` live race fallback for both response and request bodies, immediate handle close, unredacted header/body output, and active-MIME `Content-Disposition: attachment` headers.
- Wired all REST endpoints (`/api/auth`, `/api/state`, `/api/events`, `/api/shutdown`, `/api/transactions`, `/api/transactions/<seq>`, `/api/transactions/<seq>/body`, `/api/streams/<name>`, `/api/artifact`, `/api/settings`, `/api/session/*`) and strict 51-field `validate_settings_patch` returning `409` while recording.
- Updated `config.find_chrome_executable()` with `winreg` `App Paths\msedge.exe` on `win32` plus `msedge` branches on `darwin`/`linux` and added `config.find_app_window_executable()`.
- Added `web_ui/launcher.py` (`shell=False`, dedicated `br_ui_profile_*` temp dir, Chrome → Edge → Playwright Chromium → `webbrowser.open()` fallbacks) and wired `run_web_ui()`.

## Task Commits

1. **Task 1:** `4a18171` — `feat(21-02): add hardened web_ui loopback core (security, sse, server)`
2. **Task 2:** `2fe72d7` — `feat(21-02): add CaptureInspector, full REST routes, and 51-field settings validation`
3. **Task 3:** `67c2e87` — `feat(21-02): fix msedge discovery, add app window launcher, and wire run_web_ui`

## Verification

- `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_security.py recorder_tests/test_web_ui_api.py recorder_tests/test_web_ui_launcher.py recorder_tests/test_config_honesty.py -q` → `43 passed in 7.07s`
- LF EOL check passed on all 10 files (`LF OK: 10`).
- Forbidden files untouched (`gui.py`, `browser_manager.py`, `network_recorder.py`, `requirements.txt`, `requirements.lock`, `requirements-dev.txt`).

## Deviations from Plan

- Summary authored during orchestrator reconciliation after the Task 3 executor hit a transient quota error immediately after committing `67c2e87`. All 3 task commits and verification checks passed cleanly.

## Self-Check: PASSED

- All 10 created/modified files exist with LF endings.
- All 3 task commits (`4a18171`, `2fe72d7`, `67c2e87`) present on `main`.
- 43/43 targeted tests pass.
