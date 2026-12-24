---
phase: "01"
slug: "capture-contract-lifecycle-test-bootstrap"
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-12-22"
---

# Phase 01 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest` (`>=8.4.2,<10`) + `pytest-timeout==2.4.0` (`timeout_method = thread`) |
| **Config file** | `pytest-recorder.ini` (Wave 0 installs — do NOT create root `pytest.ini`) |
| **Quick run command** | `pytest -c pytest-recorder.ini -m unit` |
| **Full suite command** | `pytest -c pytest-recorder.ini && python -m unittest test_recorder_unit.py -v` |
| **Estimated runtime** | ~10 seconds |

---

## Sampling Rate

- **After every task commit:** Run `pytest -c pytest-recorder.ini -m unit`
- **After every plan wave:** Run `pytest -c pytest-recorder.ini && python -m unittest test_recorder_unit.py -v`
- **Before `/gsd-verify-work`:** Full suite must be green + `pytest -c pytest-recorder.ini --collect-only -q` lists zero files under `tests/`
- **Max feedback latency:** 15 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 01-01-01 | 01 | 1 | TST-01 (bootstrap) | — | Isolated `recorder_tests/` collection (zero `tests/` files) with `pytest-timeout==2.4.0` | smoke | `pytest -c pytest-recorder.ini --collect-only -q` | ❌ W0 | ⬜ pending |
| 01-02-01 | 02 | 1 | REC-14, SAF-09 | T-01-01 | Strict `^\.[a-z0-9]{1,9}$` ext allowlist, reserved-name sanitization, integer non-bool `schema_version=2` validation | unit | `pytest -c pytest-recorder.ini recorder_tests/test_resource_classifier.py -x` | ❌ W0 | ⬜ pending |
| 01-02-02 | 02 | 1 | REC-14, SAF-01, SAF-05, SAF-07 | T-01-02, T-01-03 | Microsecond+UUID dir (`exist_ok=False`), `"x"` manifest create, sticky `has_required_write_failure`, `duration.total_seconds()`, idempotent finalize | unit | `pytest -c pytest-recorder.ini recorder_tests/test_storage_contract.py -x` | ❌ W0 | ⬜ pending |
| 01-03-01 | 03 | 2 | REC-01, REC-12 | — | `IDLE->RECORDING->DRAINING->SEALED` gating, `WeakKeyDictionary` + `WeakSet` `FrameRegistry`, preserved across Stop/Start, `loader_to_seq`/`recorded_hosts` reset | unit | `pytest -c pytest-recorder.ini recorder_tests/test_capture_lifecycle.py -x` | ❌ W0 | ⬜ pending |
| 01-03-02 | 03 | 2 | REC-02, REC-03, REC-04, REC-05, REC-14 | T-01-04 | `(url,method,page_id)` matching / `AMBIGUOUS_COLLISION`, shared `_finalize_response_body`, `body_status` (`EMPTY`/`NOT_APPLICABLE`/`UNAVAILABLE`), 1:1 `failure_group_id`, `post_data_sha256` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py -x` | ❌ W0 | ⬜ pending |
| 01-04-01 | 04 | 3 | REC-01, SAF-05, SAF-07 | T-01-05 | `map_frame` before gate, `can_admit_new()` gates records, zero `print("DEBUG:` leaks, `record_cli.py` exits `0`/`1`/`2`/`3`, single `finalize_capture_session()` owner | unit | `pytest -c pytest-recorder.ini recorder_tests/test_record_cli_contract.py -x` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `requirements-dev.txt` — pins `pytest>=8.4.2,<10`, `pytest-timeout==2.4.0` (NOT `2.5.0`, absent on PyPI), `websockets==15.0.1`
- [ ] `pytest-recorder.ini` — `testpaths = recorder_tests`, `timeout_method = thread`, no root `pytest.ini`
- [ ] Install dev deps: `pip install -r requirements-dev.txt`
- [ ] `recorder_tests/conftest.py` — isolated `tmp_path` fixtures and weakref-capable Playwright fakes
- [ ] `recorder_tests/test_resource_classifier.py` — stubs for SAF-09
- [ ] `recorder_tests/test_storage_contract.py` — stubs for REC-14, SAF-01, SAF-05, SAF-07 (`duration.total_seconds()`, idempotent finalize)
- [ ] `recorder_tests/test_capture_lifecycle.py` — stubs for REC-01, REC-12, `finalize_capture_session()` cookie ordering
- [ ] `recorder_tests/test_correlation_integrity.py` — stubs for REC-02, REC-03, REC-04, REC-05, `post_data_sha256`
- [ ] `recorder_tests/test_record_cli_contract.py` — stubs for SAF-05 exit `3`, SAF-07 exit `2`/`1`/stdout purity/no DEBUG prints
- [ ] Update `test_recorder_unit.py` lines 93–95 (`pending_pw` WeakKey IDs) and line 124 (`FrameRegistry` preserved `"CDP-FRAME-42"` + fast `drain_timeout`)

---

## Manual-Only Verifications

*All phase behaviors have automated verification.*

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 15s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
