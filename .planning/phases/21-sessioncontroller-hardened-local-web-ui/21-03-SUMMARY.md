---
phase: 21-sessioncontroller-hardened-local-web-ui
plan: 03
subsystem: web-ui-spa-entrypoint
tags: [web-ui, spa, dual-theme, xss-safety, csp, playwright-e2e, main-entrypoint]

requires:
  - phase: 21-sessioncontroller-hardened-local-web-ui
    plan: 02
    provides: Hardened LocalWebUIServer, SecurityPolicy, SSEHub, CaptureInspector, run_web_ui
provides:
  - Zero-dependency dual-theme vanilla SPA (Light Hybrid & VS Code Dark Modern)
  - Full unredacted Request Inspector (Headers | Body | Timing waterfall | TLS)
  - Left-rail views for Network, Streams, Storage, Console, Media, and 51-field Settings
  - Default Web UI main.py entrypoint with --tk, --no-open, --port, BROWSER_RECORDER_UI=tk, and port=0 OSError fallback
  - Playwright Chromium E2E security/theme/Inspector test and main.py dispatch unit tests
affects:
  - 22 (CLI Parity, HAR Polish, Docs Sync & Regression Suite)

tech-stack:
  added: []
  patterns:
    - CSP-safe external theme-init.js + CSS custom properties + CSSOM waterfall bars (style-src 'self')
    - Strict document.createElement + textContent DOM rendering (zero HTML injection sinks)
    - Empty sandbox="" attribute on HTML preview iframe
    - Fragment #token= stripped via history.replaceState before POST /api/auth

key-files:
  created:
    - web_ui/static/index.html
    - web_ui/static/theme-init.js
    - web_ui/static/theme.css
    - web_ui/static/app.css
    - web_ui/static/app.js
    - web_ui/static/views.js
    - web_ui/static/inspector.js
    - recorder_tests/test_web_ui_integration.py
    - recorder_tests/test_main_entrypoint.py
  modified:
    - main.py

key-decisions:
  - Full unredacted capture and display enforced in both themes (zero dot-masking of Authorization, cookies, tokens, or bodies).
  - Exact 51/51 AppConfig field parity verified programmatically between config.AppConfig and views.js SETTINGS_GROUPS.
  - Unexpected OSError on auto port (0) falls back to legacy Tkinter gui.AppGUI; explicit --port collisions exit 1 without fallback.
  - Sandboxed HTML preview console block message asserted explicitly in test_web_ui_integration.py as active proof of script blocking.

requirements-completed:
  - WUI-04
  - WUI-05
  - WUI-06
  - WUI-08

duration: ~8min
completed: 2026-12-25
---

# Phase 21 Plan 03: Dual-Theme SPA, `main.py` Entrypoint & Playwright E2E Summary

**Zero-dependency Light Hybrid / VS Code Dark Modern vanilla SPA with full unredacted Request Inspector, strict XSS/CSP safety, default Web UI `main.py` with `--tk` fallback, and Playwright Chromium E2E verification.**

## Performance

- **Duration:** ~8 min
- **Completed:** 2026-12-25
- **Tasks:** 3/3
- **Files:** 9 created, 1 modified (all LF)

## Accomplishments

- Created all 7 static SPA assets under `web_ui/static/` with zero build tooling, zero external CDNs, zero inline scripts, zero unsafe DOM HTML sinks, and zero bullet dot-masking.
- Implemented persistent Light Hybrid (`data-theme="light"`) and VS Code Dark Modern (`data-theme="dark"`) themes with header controls, Chrome remote-debugging onboarding banner, 6-chip KPI strip, 2,000-row filterable Network table, and 4-tab Request Inspector (`Headers | Body | Timing | TLS`) plus CSSOM-positioned waterfall bar and sandboxed `<iframe sandbox="">` HTML preview.
- Implemented Streams, Storage, Console, Media, and 51-field Settings views (verified 51/51 exact match against `config.AppConfig`, including `enable_dedup`, locked while recording, `headless` read-only `false`).
- Updated `main.py` with `--tk`, `--no-open`, `--port`, `BROWSER_RECORDER_UI=tk`, lazy `web_ui.run_web_ui()` dispatch, and `port=0` `OSError` fallback to legacy Tkinter `gui.AppGUI`.
- Added `recorder_tests/test_main_entrypoint.py` (6 unit tests) and `recorder_tests/test_web_ui_integration.py` (real headless Playwright Chromium E2E security, theme, waterfall, unredacted display, and Settings lock test).

## Task Commits

1. **Task 1 & 2:** SPA shell, dual-theme CSS, EventSource sync, full Request Inspector, and secondary views (`web_ui/static/*`)
2. **Task 3:** `main.py` default Web UI dispatch with `--tk` fallback, `recorder_tests/test_main_entrypoint.py`, and `recorder_tests/test_web_ui_integration.py`

*(Exact commit SHAs recorded in git log.)*

## Verification

- Static asset & 51-field parity check: `cfg: 51 ui: 51`, `missing_in_ui: []`, `extra_in_ui: []`, `STATIC_ALL_OK`.
- Full 12-module Phase 21 regression gate: `110 passed` on initial run (1 expected Chromium sandbox block console message in `test_web_ui_end_to_end_chromium`); updated test to explicitly assert the sandbox block message and re-ran → `1 passed in 4.08s` (`111/111` passing overall).
- LF EOL check across all 23 Phase 21 files: `ALL_23_PHASE_21_FILES_LF_OK`.
- Repo-boundary check: zero edits to `gui.py`, `browser_manager.py`, `network_recorder.py`, `requirements*.txt`, `gcode`, `gemini_code/`, `pyproject.toml`, or `tests/`.

## Deviations from Plan

- **Test assertion tightening (Rule 1):** Chromium logs `"Blocked script execution in 'about:srcdoc' because the document's frame is sandboxed and the 'allow-scripts' permission is not set."` when `<iframe sandbox="">` blocks our injected `<script>window.__html_xss=1;</script>`. Updated `test_web_ui_integration.py` to explicitly assert that this block message fired and zero unexpected console errors occurred.

## Self-Check: PASSED

- All 7 static files, `main.py`, and both test files exist with LF endings.
- 111/111 Phase 21 gate tests green (including live Playwright Chromium E2E).
- Zero forbidden files touched.
