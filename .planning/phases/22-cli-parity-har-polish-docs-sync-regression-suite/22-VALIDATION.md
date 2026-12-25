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
| 22-01-01 | 01 | 1 | CLI-04 | T-22-01 / T-22-SC | 6 missing Phase 20 flags wired; `< 0` ints rejected with exit `2` before dir creation; `--pure-cdp` forces booleans `False` & waits `startup_timeout=120`; zero `enable_dedup`/`--no-dedup` in `record_cli.py`; LF normalized | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_stop_snapshots_and_cli.py -k test_record_cli_flags_validation_and_pure_cdp -q` | ✅ | ⬜ pending |
| 22-01-02 | 01 | 1 | CLI-04 | T-22-02 / T-22-SC | `config.AppConfig.__doc__` removes stale unimplemented claim while preserving 51 fields, locked honesty tokens, and `_DEAD_FLAGS`; `enable_dedup` config-only verified | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_stop_snapshots_and_cli.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_record_cli_contract.py recorder_tests/test_web_ui_api.py -q` (plus `test_deduplication.py -k test_enable_dedup_is_config_only_no_cli_or_gui_surface`) | ✅ | ⬜ pending |
| 22-02-01 | 02 | 1 | DOC-07 | T-22-03 / T-22-SC | `har_exporter._build_entry()` maps `snake_case` `response_provenance` keys (`serverIPAddress`, non-empty `str` `connection`, `cache._fromDiskCache`/`_fromPrefetchCache` only when `True`, `_protocol`, `_fromServiceWorker`) read-only with `SAF-06` and atomic `.tmp` + `os.replace()` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_har_exporter.py -k test_har_exporter_maps_response_provenance_backward_compatibly -q` | ✅ | ⬜ pending |
| 22-02-02 | 02 | 1 | DOC-07 | T-22-04 / T-22-SC | Provenance edge cases (bool/empty `connection_id`, `False` cache flags, unredacted headers/cookies, CLI round-trip, `.tmp` cleanup, dedup compatibility) verified | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_har_exporter.py recorder_tests/test_deduplication.py -q` | ✅ | ⬜ pending |
| 22-03-01 | 03 | 2 | DOC-06 | T-22-05 / T-22-SC | `test_phase5_repo_gates.py:208` regex tightened to `(?<!request_)(?<!cache_storage_)bodies/` and `README.md` synced (LF, `Exit codes:` split `[1]`/`[2]`, locked tokens) | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` | ✅ | ⬜ pending |
| 22-03-02 | 03 | 2 | DOC-06 | T-22-05 / T-22-SC | `SKILL.md` synced, `STORAGE_ARTIFACTS` extended (`cache_storage_bodies/`, `screencast.jsonl`, `screencast/`), and `test_docs_synced_to_schema_v3` extended | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py recorder_tests/test_stop_snapshots_and_cli.py -q` | ✅ | ⬜ pending |
| 22-03-03 | 03 | 2 | DOC-07 | T-22-06 / T-22-SC | Full Windows regression suite green; LF audit across all 9 touched files; negative bare `bodies/` check; repo-boundary check (`git diff HEAD --name-only` + untracked) confirms `gcode` / `gemini_code/` / `pyproject.toml` / `tests/` / `requirements*` untouched | unit + integration | `python -m pytest -c pytest-recorder.ini -q` | ✅ | ⬜ pending |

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
