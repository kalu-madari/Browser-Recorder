---
phase: "19"
slug: "worker-service-worker-cdp-capture"
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-12-25"
---

# Phase 19 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest 9.2.0` with `pytest-timeout 2.4.0` (`timeout = 60`, `timeout_method = thread`) |
| **Config file** | `pytest-recorder.ini` (`testpaths = recorder_tests`, markers: `unit`, `integration`) |
| **Quick run command** | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py -q` |
| **Full suite command** | `python -m pytest -c pytest-recorder.ini -q` |
| **Estimated runtime** | ~25 seconds (quick), ~120 seconds (full) |

---

## Sampling Rate

- **After every task commit:** Run `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -q`
- **After every plan wave:** Run `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_main_chrome_cdp_downloads.py recorder_tests/test_config_honesty.py recorder_tests/test_phase5_repo_gates.py recorder_tests/test_schema_v3_foundation.py -q`
- **Before `/gsd-verify-work`:** Full suite (`python -m pytest -c pytest-recorder.ini -q`) must be green
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 19-01-01 | 01 | 1 | WRK-01 | T-19-01 | Bounded JSON-RPC parsing, `max_worker_sessions=64`, in-flight `targetId` sentinel, zero writes to `BrowserManager._browser_cdp_session` or `NetworkRecorder.pending_cdp` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -q` | ❌ W0 | ⬜ pending |
| 19-01-02 | 01 | 1 | WRK-02 | T-19-02 | Pure-CDP exclusion (`Runtime.enable` strictly disabled in `main_chrome_cdp`), fixed literal `workers.jsonl`, unredacted bounded payloads, `lifecycle_only` fallback on non-flat rejection (no downgrade on `"No session with given id"`) | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m unit -q` | ❌ W0 | ⬜ pending |
| 19-02-01 | 02 | 2 | WRK-01, WRK-02 | T-19-03 | `BrowserManager` wires `WorkerCDPRouter` safely across `isolated` (`launch` + `launch_persistent_context` via `ctx.browser`), `main_chrome`, Stop/Start, and close while preserving `test_sse_and_workers.py` & `test_pure_cdp_mode.py` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py recorder_tests/test_pure_cdp_mode.py -q` | ❌ W0 | ⬜ pending |
| 19-02-02 | 02 | 2 | WRK-03 | T-19-04 | Real isolated headless Chromium integration test (ephemeral `127.0.0.1:0`, temp dirs) verifies dedicated Worker + Service Worker capture, Stop/teardown `detached` emission, and zero `pending_cdp` leakage | integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -m integration -q` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `recorder_tests/test_worker_cdp.py` — unit tests for WRK-01/WRK-02 (fakes, greenlet duplicate-attach sentinel, `ctx.browser` fallback, bounds, `lifecycle_only` downgrade vs closed-session race, `main_chrome_cdp` exclusion) and integration tests for WRK-03 (isolated headless Chromium dedicated Worker + Service Worker capture, clean Stop/teardown, zero `pending_cdp` leakage).
- Framework install: None (`pytest 9.2.0` and Playwright `1.65.2` Chromium already installed).

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Real `main_chrome` (`connect_over_cdp`) against Chrome 136+ | WRK-01, WRK-02 | Tests must never attach to real user Chrome profiles | Attach manually to a throwaway Chrome 136+ profile with `--remote-debugging-port` and confirm `workers.jsonl` records worker events or degrades cleanly to `lifecycle_only`. |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
