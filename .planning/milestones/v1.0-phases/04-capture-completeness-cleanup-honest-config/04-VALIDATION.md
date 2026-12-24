---
phase: "04"
slug: "capture-completeness-cleanup-honest-config"
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-12-23"
---

# Phase 04 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest` (`timeout = 60`, `timeout_method = thread`, `addopts = -ra --strict-markers`) |
| **Config file** | `pytest-recorder.ini` |
| **Quick run command** | `pytest -c pytest-recorder.ini -m unit` |
| **Full suite command** | `pytest -c pytest-recorder.ini` |
| **Estimated runtime** | ~25 seconds |

---

## Sampling Rate

- **After every task commit:** Run targeted `pytest -c pytest-recorder.ini <file> -x`
- **After every plan wave:** Run `pytest -c pytest-recorder.ini`
- **Before `/gsd-verify-work`:** Full suite must be green (`0` failures)
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 04-01-01 | 01 | 1 | REC-07 | T-04-01 | Escaped HTML text/attrs, raw-text exemption, void elements, open shadow roots (closed unavailable), unredacted form state | integration | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k shadow -x` | ❌ W1 | ⬜ pending |
| 04-01-02 | 01 | 1 | REC-09, REC-10 | T-04-02 | Bounded frame/nav maps (`_frame_to_page`, `remove_frame`, `recent_navs` removed, detach/close purging) | unit | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k "frame_registry or nav_cleanup" -x` | ❌ W1 | ⬜ pending |
| 04-01-03 | 01 | 1 | SC 3 (`DevToolsActivePort`) | T-04-03 | Strict port (`1..65535`) and `/devtools/` path validation rejecting traversal, query/fragment, whitespace, control chars | unit | `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k devtools_active_port -x` | ❌ W1 | ⬜ pending |
| 04-02-01 | 02 | 2 | REC-08 | T-04-04 | Synthetic `downloads/<dl_id><safe_ext>` paths (never `suggested_filename`), size/SHA-256 verification, real failure/cancel status, `main_chrome` honesty | unit + integration | `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k download -x` | ❌ W2 | ⬜ pending |
| 04-02-02 | 02 | 2 | REC-11 | T-04-05 | Bounded grace-window reconciliation (`CDP_ONLY_UNCORRELATED`) preserving clean metadata and failing incomplete orphans | unit | `pytest -c pytest-recorder.ini recorder_tests/test_downloads_and_cdp_reconcile.py -k cdp_only -x` | ❌ W2 | ⬜ pending |
| 04-03-01 | 03 | 3 | REC-13 (`I-06`) | T-04-06 | Dead/misleading flags removed, full unredacted capture documented, injected `self.cfg` used everywhere without mutating global `config` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_record_cli_contract.py -x` | ❌ W3 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

Existing test infrastructure (`pytest-recorder.ini`, `recorder_tests/conftest.py`) covers all phase requirements. New test files are created inline within their owning plans (`04-01`, `04-02`, `04-03`).

---

## Manual-Only Verifications

All Phase 04 behaviors have automated verification using unit tests and ephemeral `127.0.0.1:0` local HTTP servers / isolated headless Chromium (`--headless=new --disable-gpu`, long Windows `--user-data-dir` path).

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
