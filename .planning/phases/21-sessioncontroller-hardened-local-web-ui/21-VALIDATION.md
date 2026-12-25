---
phase: "21"
slug: "sessioncontroller-hardened-local-web-ui"
status: verified
nyquist_compliant: true
wave_0_complete: true
created: "2026-12-25"
updated: "2026-12-25"
---

# Phase 21 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest 9.2.0` with `pytest-timeout==2.4.0` (`timeout = 60`, `timeout_method = thread`) |
| **Config file** | `pytest-recorder.ini` (`testpaths = recorder_tests`) |
| **Quick run command** | `python -m pytest -c pytest-recorder.ini recorder_tests/test_session_controller.py recorder_tests/test_web_ui_security.py recorder_tests/test_web_ui_api.py -q` |
| **Full suite command** | `python -m pytest -c pytest-recorder.ini -q` |
| **Estimated runtime** | ~30–60 seconds (unit batch < 10s, PW Chromium integration ~20s) |

---

## Sampling Rate

- **After every task commit:** Run the targeted test module(s) for the touched area (`-q` or `-v`)
- **After every plan wave:** Run the Phase 21 test batch plus existing Tk/config/repo-gate tests
- **Before `/gsd-verify-work`:** Full suite `python -m pytest -c pytest-recorder.ini -q` must be green
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 21-01-01 | 01 | 1 | WUI-01 | T-21-01 | `InspectorRingBuffer` strips `post_data`/raw bodies on ingress; bounded `maxlen=2000`; `on_txn_finalized` never holds `NetworkRecorder.lock` during SSE publish | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_session_controller.py -q` | ✅ | ✅ green (16/16) |
| 21-02-01 | 02 | 2 | WUI-02 | T-21-04..07 | `127.0.0.1:0`, `allow_reuse_address=False`, `#token=` -> `POST /api/auth` -> `HttpOnly; SameSite=Strict` cookie, exact `Host` (`421`), `Origin`/`Sec-Fetch-Site` (`403`), CSP `script-src 'self'`, `RecordingLoader.resolve_path()` containment, zero client path on `open-folder` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_security.py -q` | ✅ | ✅ green |
| 21-02-02 | 02 | 2 | WUI-06, WUI-07 | T-21-07, T-21-08 | `/api/streams/<name>` strict 14-stream allowlist; `PUT /api/settings` validates 51 `AppConfig` fields and returns `409` while recording; `SSEHub` `Queue(maxsize=512)` drop-oldest + `resync` sentinel | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_api.py -q` | ✅ | ✅ green |
| 21-02-03 | 02 | 2 | WUI-03 | T-21-09 | `find_chrome_executable()` handles `msedge` on `darwin`/`linux` + `winreg` on `win32`; `launcher.py` uses `shell=False`, dedicated UI `--user-data-dir`, fallback chain, and never kills server on `--app=` handoff exit `0` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_launcher.py -q` | ✅ | ✅ green (43/43 w/ config_honesty) |
| 21-03-01 | 03 | 3 | WUI-04, WUI-05 | T-21-10, T-21-11 | Dual-theme Light Hybrid + VS Code Dark Modern assets, persistent toggle, onboarding banner, 6 KPI chips, filterable 2,000-row table, Request Inspector (`Headers \| Body \| Timing \| TLS`), full unredacted values (zero dot-masking), `<img src=x onerror=window.__xss=1>` safe, `<iframe sandbox="">` HTML preview | integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_integration.py -q` | ✅ | ✅ green (1/1 PW E2E + screenshots reviewed) |
| 21-03-02 | 03 | 3 | WUI-08 | T-21-12 | `main.py` defaults to Web UI, `--tk`/`BROWSER_RECORDER_UI=tk` selects legacy `gui.AppGUI`, startup `OSError` falls back to Tk; all Tk/config/dedup/pure-CDP/repo-gate tests stay green | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_main_entrypoint.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_gui_async_ux.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_phase5_repo_gates.py -q` | ✅ | ✅ green (114 passed, 1 pre-existing Tcl skip) |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [x] `recorder_tests/test_session_controller.py` — WUI-01 (16 tests passing)
- [x] `recorder_tests/test_web_ui_security.py` — WUI-02
- [x] `recorder_tests/test_web_ui_api.py` — WUI-02, WUI-06, WUI-07
- [x] `recorder_tests/test_web_ui_launcher.py` — WUI-03
- [x] `recorder_tests/test_web_ui_integration.py` — WUI-04, WUI-05 (Playwright Chromium E2E)
- [x] `recorder_tests/test_main_entrypoint.py` — WUI-08 (6 tests passing)

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Visual parity of Light Hybrid & VS Code Dark Modern themes vs approved mockups | WUI-04 | Final human sign-off on spacing/balance | Screenshots inspected directly by agent (`phase21_light.png`, `phase21_dark.png`); Inspector flexbox clipping fixed in `3c87601`. Operator can confirm interactively via `python main.py` |
| Windows `--app=` handoff lifecycle while Chrome is already running | WUI-03 | Host-specific Chrome singleton handoff behavior | Start `python main.py` while an existing Chrome window is open; confirm `--app=` window opens, server survives launcher handoff exit `0`, and Quit terminates cleanly with zero lingering `python.exe` |

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify or Wave 0 dependencies
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references
- [x] No watch-mode flags
- [x] Feedback latency < 60s
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** approved 2026-12-25
