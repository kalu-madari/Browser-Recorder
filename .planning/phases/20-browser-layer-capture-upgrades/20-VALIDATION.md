---
phase: "20"
slug: "browser-layer-capture-upgrades"
status: validated
nyquist_compliant: true
wave_0_complete: true
created: "2026-12-25"
---

# Phase 20 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest` with `pytest-timeout` (`timeout = 60`, `timeout_method = thread`) |
| **Config file** | `pytest-recorder.ini` |
| **Quick run command** | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_config_honesty.py -v` |
| **Full suite command** | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py recorder_tests/test_shadow_dom_and_spa_snapshots.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_dom_and_cleanup.py recorder_tests/test_web_storage_and_cookies.py recorder_tests/test_gui_v3_controls.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py -q` |
| **Estimated runtime** | ~30–60 seconds |

---

## Sampling Rate

- **After every task commit:** Run targeted test module(s) for the touched area (`-v`)
- **After every plan wave:** Run the full Phase 20 regression command
- **Before `/gsd-verify-work`:** Full suite must be green
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 20-01-01 | 01 | 1 | CAP-01 | T-20-01 | Synthetic artifact names + per-entry/total byte caps; opaque responses skipped | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k cache_storage -v` | ✅ extend | ⬜ pending |
| 20-01-02 | 01 | 1 | CAP-02 | T-20-02 | Post-cursor bounded Blob/ArrayBuffer/TypedArray read + chunked Base64; strict validate=True decode | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k indexeddb -v` | ✅ extend | ⬜ pending |
| 20-01-03 | 01 | 1 | CAP-03 | T-20-03 | Bounded `max_idb_mutations` with single marker; safe `onversionchange`/transaction handling | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_indexeddb_and_cache_storage.py -k mutation -v` | ✅ extend | ⬜ pending |
| 20-02-01 | 02 | 2 | CAP-04 | T-20-04 | `</style` escaped case-insensitively; cross-origin `SecurityError` caught; zero live DOM mutation | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_shadow_dom_and_spa_snapshots.py -k cssom -v` | ✅ extend | ⬜ pending |
| 20-02-02 | 02 | 2 | CAP-05 | T-20-05 | `main_chrome_cdp` excludes JS probes/bindings; buffered PO flushed before Stop/unload without duplicates | unit + integration | `python -m pytest -c pytest-recorder.ini recorder_tests/test_visual_timing_and_metadata.py -v` | ✅ extend | ⬜ pending |
| 20-02-03 | 02 | 2 | Safety | T-20-06 | `AppConfig` field set matches `test_config_honesty.py`; `SCHEMA_VERSION == 3`; pure-CDP excluded | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_pure_cdp_mode.py recorder_tests/test_config_honesty.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py -q` | ✅ existing | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

Existing infrastructure covers all phase requirements. `pytest-recorder.ini`, fixtures, and test modules (`test_indexeddb_and_cache_storage.py`, `test_shadow_dom_and_spa_snapshots.py`, `test_visual_timing_and_metadata.py`) already exist and will be extended directly in-place.

---

## Manual-Only Verifications

All phase behaviors have automated verification.

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify or Wave 0 dependencies
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references
- [x] No watch-mode flags
- [x] Feedback latency < 60s
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** approved 2026-12-25
