---
phase: "18"
slug: "data-layer-extended-dedup-extrainfo-provenance-tls-fix"
status: draft
nyquist_compliant: false
wave_0_complete: false
created: "2026-12-25"
---

# Phase 18 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | `pytest 9.2.0` with `pytest-timeout` (`timeout = 60`, `timeout_method = thread`) |
| **Config file** | `pytest-recorder.ini` (`testpaths = recorder_tests`) |
| **Quick run command** | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py recorder_tests/test_downloads_and_cdp_reconcile.py recorder_tests/test_visual_timing_and_metadata.py` |
| **Full suite command** | `python -m pytest -c pytest-recorder.ini -q` |
| **Estimated runtime** | ~28 seconds (9-file Phase 18 baseline subset: 106 passed in 27.75s) |

---

## Sampling Rate

- **After every task commit:** Run targeted `python -m pytest -c pytest-recorder.ini -q <touched test files>`
- **After every plan wave:** Run 9-file Phase 18 subset + `recorder_tests/test_correlation_integrity.py recorder_tests/test_resource_bounds.py recorder_tests/test_replay_loader.py recorder_tests/test_replay_matcher_network.py recorder_tests/test_har_exporter.py`
- **Before `/gsd-verify-work`:** Full suite (`python -m pytest -c pytest-recorder.ini -q`) must be green
- **Max feedback latency:** 60 seconds

---

## Per-Task Verification Map

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 18-01-01 | 01 | 1 | DED-06 | T-18-01 / T-18-02 / T-18-03 / T-18-04 | `_resolve_dedup_hit()` enforces path & `expected_prefix="request_bodies/"`; size cap checked before `sha256`; `_req_body_resolved_paths` rewrites `txn.post_data_file` outside `_cond` I/O and clears in `drain_and_stop()` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py recorder_tests/test_pure_cdp_mode.py` | ✅ | ⬜ pending |
| 18-01-02 | 01 | 1 | DED-04, DED-05 | T-18-01 / T-18-02 / T-18-03 / T-18-04 | `indexeddb/` & `cache_storage_bodies/` isolated via `expected_prefix`; `websocket/` keyed `f"{sha256}:{'txt' if is_text else 'bin'}"`; size cap checked before `sha256` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py` (inline smoke check during Task 2, full pytest in Task 3) | ✅ | ⬜ pending |
| 18-01-03 | 01 | 1 | DED-04, DED-05, DED-06 | T-18-01 / T-18-02 / T-18-03 / T-18-04 | Updated `test_deduplication.py` verifies dedup, cross-kind/cross-subdir isolation, prefix-poisoning & symlink rejection, oversize-cap-before-hash, 0-byte, and `RecordingLoader.load_request_body()` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_deduplication.py recorder_tests/test_persistence_worker.py recorder_tests/test_storage_contract.py recorder_tests/test_config_honesty.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_phase5_repo_gates.py` | ✅ (update assertions) | ⬜ pending |
| 18-02-01 | 02 | 1 | NET-01, NET-02 | T-18-08 | `_snapshot_txn()` deep-copies `tls_security_details`, `response_provenance` (incl. compact timing), and `extra_*` across all 7 CDP-bearing `TransactionState(...)` sites with `SCHEMA_VERSION == 3` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_network_provenance_extrainfo.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_visual_timing_and_metadata.py` | ❌ W0 (created in Task 1) | ⬜ pending |
| 18-02-02 | 02 | 1 | NET-03 | T-18-05 / T-18-06 / T-18-07 | Hop-aware `(requestId, hop_index)` correlation; unredacted wire headers & `Set-Cookie`; orphan buffers bounded at `4096` and cleared on drain/reset/page-close/`reconcile_cdp_only()` | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_network_provenance_extrainfo.py recorder_tests/test_correlation_integrity.py recorder_tests/test_downloads_and_cdp_reconcile.py recorder_tests/test_resource_bounds.py` | ❌ W0 (created in Task 1) | ⬜ pending |
| 18-02-03 | 02 | 1 | NET-03 | T-18-05 / T-18-06 / T-18-07 / T-18-08 | Full NET-03 edge-case suite (out-of-order, `302 -> 200`, `redirectHasExtraInfo=False`, late hop-0 guard, unredacted `Set-Cookie`/`Authorization`, 4096 FIFO eviction, lifecycle cleanup, redirect missing `initiator`) + regression suite | unit | `python -m pytest -c pytest-recorder.ini -q recorder_tests/test_network_provenance_extrainfo.py recorder_tests/test_schema_v3_foundation.py recorder_tests/test_visual_timing_and_metadata.py recorder_tests/test_correlation_integrity.py recorder_tests/test_downloads_and_cdp_reconcile.py recorder_tests/test_resource_bounds.py recorder_tests/test_replay_loader.py recorder_tests/test_replay_matcher_network.py recorder_tests/test_har_exporter.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_config_honesty.py recorder_tests/test_phase5_repo_gates.py` | ❌ W0 (created in Task 1) | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `recorder_tests/test_network_provenance_extrainfo.py` — created in `18-02-PLAN.md` Task 1 and expanded in Task 3; covers `NET-01`, `NET-02`, `NET-03` (`_snapshot_txn()` TLS preservation, `response_provenance` + compact timing, out-of-order `extraInfo`, `302 -> 200` redirect isolation, `redirectHasExtraInfo=False`, late hop-0 guard, multi-value `Set-Cookie`, `headersText`, `blockedCookies`/SameSite metadata, orphan buffer cap `4096`, cleanup on `seal_and_flush()` / `prepare_next_session()` / `handle_page_close()` / `reconcile_cdp_only()`).
- [ ] Update `recorder_tests/test_deduplication.py` — updated in `18-01-PLAN.md` Task 3; replaces old non-dedup assertions (lines 259–277) with Phase 18 dedup assertions for `DED-04`, `DED-05`, `DED-06` while keeping `test_enable_dedup_is_config_only_no_cli_or_gui_surface` green.

---

## Manual-Only Verifications

*All phase behaviors have automated verification.*

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
