---
phase: "21"
slug: "sessioncontroller-hardened-local-web-ui"
status: draft
nyquist_compliant: true
wave_0_complete: false
created: "2026-12-25"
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
| 21-01-01 | 01 | 1 | WUI-01 | T-21-01 | `InspectorRingBuffer` strips `post_data`/raw bodies on ingress; bounded `maxlen=2000`; `on_txn_finalized` never holds `NetworkRecorder.lock` during SSE publish | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_session_controller.py -q` | ❌ W0 | ⬜ pending |
| 21-02-01 | 02 | 2 | WUI-02 | T-21-02 | `127.0.0.1:0`, `allow_reuse_address=False`, `#token=` -> `POST /api/auth` -> `HttpOnly; SameSite=Strict` cookie, exact `Host` (`421`), `Origin`/`Sec-Fetch-Site` (`403`), CSP `script-src 'self'`, `RecordingLoader.resolve_path()` containment, zero client path on `open-folder` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_security.py -q` | ❌ W0 | ⬜ pending |
| 21-02-02 | 02 | 2 | WUI-06, WUI-07 | T-21-03 | `/api/streams/<name>` strict 14-stream allowlist; `PUT /api/settings` validates 51 `AppConfig` fields and returns `409` while recording; `SSEHub` `Queue(maxsize=512)` drop-oldest + `resync` sentinel | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_api.py -q` | ❌ W0 | ⬜ pending |
| 21-02-03 | 02 | 2 | WUI-03 | T-21-04 | `find_chrome_executable()` handles `msedge` on `darwin`/`linux` + `winreg` on `win32`; `launcher.py` uses `shell=False`, dedicated UI `--user-data-dir`, fallback chain, and never kills server on `--app=` handoff exit `0` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_launcher.py -q` | ❌ W0 | ⬜ pending |
| 21-03-01 | 03 | 3 | WUI-04, WUI-05 | T-21-05 | Dual-theme Light Hybrid + VS Code Dark Modern assets, persistent toggle, onboarding banner, 6 KPI chips, filterable 2,000-row table, Request Inspector (`Headers | Body | Timing | TLS`), full unredacted values (zero dot-masking), `<img src=x onerror=window.__xss=1>` safe, `<iframe sandbox="">` HTML preview | integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_web_ui_integration.py -q` | ❌ W0 | ⬜ pending |
| 21-03-02 | 03 | 3 | WUI-08 | T-21-06 | `main.py` defaults to Web UI, `--tk`/`BROWSER_RECORDER_UI=tk` selects legacy `gui.AppGUI`, startup `OSError` falls back to Tk; all Tk/config/dedup/pure-CDP/repo-gate tests stay green | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_main_entrypoint.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_gui_async_ux.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_phase5_repo_gates.py -q` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `recorder_tests/test_session_controller.py` — stubs/tests for WUI-01
- [ ] `recorder_tests/test_web_ui_security.py` — stubs/tests for WUI-02
- [ ] `recorder_tests/test_web_ui_api.py` — stubs/tests for WUI-02, WUI-06, WUI-07
- [ ] `recorder_tests/test_web_ui_launcher.py` — stubs/tests for WUI-03
- [ ] `recorder_tests/test_web_ui_integration.py` — stubs/tests for WUI-04, WUI-05 (Playwright Chromium XSS, dual theme, unredacted Inspector, waterfall timing bar)
- [ ] `recorder_tests/test_main_entrypoint.py` — stubs/tests for WUI-08

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Visual parity of Light Hybrid & VS Code Dark Modern themes vs approved mockups | WUI-04 | Automated DOM/CSS checks cannot judge pixel balance, contrast harmony, or spacing | Capture screenshots of both `data-theme="light"` and `data-theme="dark"` and compare side-by-side against `.planning/design/v4-light-hybrid.jpg` and `.planning/design/v4-vscode-dark.jpg` — confirm full unredacted `Authorization: Bearer ...` with zero dot-masking |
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
