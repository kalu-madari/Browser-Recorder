---
phase: "22"
slug: "cli-parity-har-polish-docs-sync-regression-suite"
status: draft
nyquist_compliant: false
wave_0_complete: true
created: "2026-12-25"
---

# Phase 22 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest 9.2.0` (`pytest-timeout 2.4.0`, `timeout = 60`, `timeout_method = thread`) |
| **Config file** | `pytest-recorder.ini` (`testpaths = recorder_tests`, `addopts = -ra --strict-markers`) |
| **Quick run command** | `python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_phase5_repo_gates.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_har_exporter.py recorder_tests/test_record_cli_contract.py recorder_tests/test_stop_snapshots_and_cli.py -q` |
| **Full suite command** | `python -m pytest -c pytest-recorder.ini -q` |
| **Estimated runtime** | ~7s quick / ~60-90s full (675 tests collected) |

---

## Sampling Rate

- **After every task commit:** Run targeted pytest module command for touched files (< 15s)
- **After every plan wave:** Run quick run command (all 7 contract test modules + `test_main_entrypoint.py` + `test_web_ui_api.py`)
- **Before `/gsd-verify-work`:** Full suite (`python -m pytest -c pytest-recorder.ini -q`) green on Windows, LF byte check on touched files, and `git diff --name-only` confirming `gcode` / `gemini_code/` / `pyproject.toml` / `tests/` / `requirements*` untouched
- **Max feedback latency:** 15 seconds (quick per-task check)

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 22-01-01 | 01 | 1 | CLI-04 | T-22-01 | Negative numeric CLI caps rejected with exit `2` before dir creation; no `enable_dedup` in `record_cli.py`; 51 `AppConfig` fields preserved | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_stop_snapshots_and_cli.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_record_cli_contract.py -q` | ✅ | ⬜ pending |
| 22-01-02 | 01 | 1 | CLI-04 | — | `config.AppConfig.__doc__` removes stale unimplemented claim while preserving all locked honesty tokens and `_DEAD_FLAGS` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py -q` | ✅ | ⬜ pending |
| 22-01-03 | 01 | 1 | DOC-07 | T-22-02 / T-22-03 | `har_exporter.py` maps optional `response_provenance` `snake_case` keys backward-compatibly with unredacted bodies/headers, `SAF-06` read-only loader, and atomic `.tmp` + `os.replace()` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_har_exporter.py recorder_tests/test_deduplication.py -q` | ✅ | ⬜ pending |
| 22-02-01 | 02 | 2 | DOC-06 | — | `README.md` and `SKILL.md` synced to v3.0 + v4.0 flags, `export_screencast_cli.py`, Web UI / `--tk`, new manifests/fields, LF endings, `Exit codes:` ordering, and `test_phase5_repo_gates.py:208` regex | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py recorder_tests/test_stop_snapshots_and_cli.py -q` | ✅ | ⬜ pending |
| 22-02-02 | 02 | 2 | DOC-07 | T-22-04 / T-22-05 | Full Windows regression suite green; LF check passes; repo boundary clean (`gcode` / `gemini_code/` / `pyproject.toml` / `tests/` / `requirements*` untouched) | unit + integration | `python -m pytest -c pytest-recorder.ini -q` | ✅ | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

Existing infrastructure covers all phase requirements. Only incremental assertions need to be added to existing test files (`test_har_exporter.py`, `test_stop_snapshots_and_cli.py`, `test_phase5_repo_gates.py:208`, and optionally `test_config_honesty.py`).

---

## Manual-Only Verifications

All phase behaviors have automated verification.

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 15s (quick) / < 120s (full)
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
