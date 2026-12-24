---
phase: "5"
slug: "full-quality-gate-dependency-pinning-ci-docs"
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-12-23"
---

# Phase 5 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest 9.2.0` + `pytest-timeout 2.4.0` (`timeout_method = thread`, `timeout = 60`) |
| **Config file** | `pytest-recorder.ini` (never root `pytest.ini`) |
| **Quick run command** | `pytest -c pytest-recorder.ini -m unit -q` |
| **Full suite command** | `pytest -c pytest-recorder.ini` |
| **Read-only gcode regression** | `python -m unittest discover -s tests -q` |
| **Estimated runtime** | ~55 seconds (full suite) |

---

## Sampling Rate

- **After every task commit:** Run `pytest -c pytest-recorder.ini -m unit -q` (plus touched integration module)
- **After every plan wave:** Run `pytest -c pytest-recorder.ini`
- **Before `/gsd-verify-work`:** Full suite must be green + `python -m unittest discover -s tests -q` green
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 5-01-01 | 01 | 1 | TST-01 | T-05-01 | Ported unit tests close handles (`ResourceWarning`-free) and run inside `tmp_path` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_recorder_unit_ported.py -q` | ❌ W0 | ⬜ pending |
| 5-01-02 | 01 | 1 | TST-01 | T-05-01, T-05-02 | Ported replay foundation tests bind `127.0.0.1:0` (no hardcoded port `9500`) inside `tmp_path` | unit + integration | `pytest -c pytest-recorder.ini recorder_tests/test_replay_foundation_ported.py -q` | ❌ W0 | ⬜ pending |
| 5-01-03 | 01 | 1 | TST-01 | T-05-02, T-05-03 | Live WS echo test exercises `websockets==15.0.1` on `127.0.0.1:0`; deceptive `run_all.bat` and 4 broken `test_reliability_*.py` retired | integration | `pytest -c pytest-recorder.ini recorder_tests/test_websocket_lifecycle_live.py -q` | ❌ W0 | ⬜ pending |
| 5-02-01 | 02 | 2 | SAF-10 | T-05-05 | `requirements.txt` pins `playwright>=1.60.0,<1.66`; `requirements.lock` pins `playwright==1.65.2` + `greenlet==3.5.6`; `requirements-dev.txt` keeps `pytest-timeout==2.4.0` and declares `PyYAML>=6.0.2,<7` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -k manifests -q` | ❌ W0 | ⬜ pending |
| 5-02-02 | 02 | 2 | SAF-11 | T-05-04, T-05-06 | `.github/workflows/ci.yml` valid via `yaml.safe_load`, `permissions: contents: read`, `windows-latest`, Python `3.10` & `3.12`, `timeout-minutes: 20`, no `--with-deps` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -k ci_workflow -q` | ❌ W0 | ⬜ pending |
| 5-03-01 | 03 | 3 | DOC-01, DOC-02, DOC-04 | T-05-08, T-05-09 | `README.md` & `SKILL.md` use `--non-strict`, match `storage.py` filenames, state script-run-only boundary, preserve unstaged `main_chrome` WIP | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -k docs -q` | ❌ W0 | ⬜ pending |
| 5-03-02 | 03 | 3 | DOC-03 | T-05-07, T-05-09 | `extensions/cookie-editor/{LICENSE,NOTICE,PROVENANCE.md}` exist with verbatim GPL-3.0, `Moustachauve`, `1.13.0`, zero edits to vendored JS/HTML | unit | `pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -k cookie_editor -q` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `recorder_tests/test_recorder_unit_ported.py` — port 6 tests from `test_recorder_unit.py` with clean handle teardown
- [ ] `recorder_tests/test_replay_foundation_ported.py` — port 40 tests from `test_replay_foundation.py` with ephemeral `127.0.0.1:0` and `tmp_path`
- [ ] `recorder_tests/test_websocket_lifecycle_live.py` — live ephemeral `127.0.0.1:0` WebSocket echo lifecycle test using `websockets==15.0.1`
- [ ] `recorder_tests/test_phase5_repo_gates.py` — structural gate tests covering `TST-01` retirement, `SAF-10` pins, `SAF-11` CI YAML, `DOC-01..04`

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| First live GitHub Actions workflow run on `windows-latest` Python `3.10` & `3.12` | SAF-11 | Remote GitHub Actions runner executes only after user pushes to GitHub | After pushing, inspect the `CI` workflow run on GitHub Actions and confirm both `3.10` and `3.12` jobs pass green |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
