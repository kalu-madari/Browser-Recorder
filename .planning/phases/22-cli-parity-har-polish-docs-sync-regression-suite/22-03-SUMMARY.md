---
phase: 22-cli-parity-har-polish-docs-sync-regression-suite
plan: 03
subsystem: docs-and-regression
tags: [documentation, readme, skill-md, repo-gates, lf-endings, websocket-dedup, regression, doc-06, doc-07]
requires:
  - phase: 18
    provides: Extended dedup (DED-04..06), response_provenance, extraInfo, and tls_security_details
  - phase: 19
    provides: Isolated non-flattened worker CDP capture (worker_cdp.py)
  - phase: 20
    provides: Cache Storage bodies, IDB binary/mutations, adoptedStyleSheets/CSSOM, Web Vitals
  - phase: 21
    provides: Hardened local Web UI default in main.py with --tk / BROWSER_RECORDER_UI=tk fallback
  - phase: 22-01
    provides: CLI parity flags in record_cli.py and refreshed AppConfig docstring
  - phase: 22-02
    provides: Additive HAR 1.2 response_provenance mapping in har_exporter.py
provides:
  - Tightened bare bodies/ repo-gate regex allowing request_bodies/ and cache_storage_bodies/
  - Extended STORAGE_ARTIFACTS tuple covering cache_storage_bodies/, screencast.jsonl, and screencast/
  - Synced README.md and SKILL.md covering shipped v3.0 and v4.0 behavior with strict LF endings and all locked policy/GPL-3.0/Exit codes tokens
  - Extended test_docs_synced_to_schema_v3() asserting v3.0/v4.0 documentation parity across README.md and SKILL.md
  - Aligned live WebSocket echo test with Phase 18 DED-05 default deduplication and verified Windows regression suite
affects: [phase-22-complete, v4.0-milestone]
tech-stack:
  added: []
  patterns:
    - Fixed-width negative lookbehinds r"(?<!request_)(?<!cache_storage_)bodies/" for bare-path rejection
    - Distinct inline "HAR exit codes:" and "Screencast export exit codes:" labels preserving text.split("Exit codes:")[1]/[2] for record and replay CLIs
    - Content-addressed WebSocket payload assertion checking single on-disk file plus session.json runtime_metrics dedup counters
key-files:
  created: []
  modified:
    - recorder_tests/test_phase5_repo_gates.py
    - README.md
    - SKILL.md
    - recorder_tests/test_stop_snapshots_and_cli.py
    - recorder_tests/test_websocket_lifecycle_live.py
key-decisions:
  - "Tightened bare bodies/ regex in test_phase5_repo_gates.py before adding cache_storage_bodies/ to README.md/SKILL.md and deferred extending STORAGE_ARTIFACTS until SKILL.md was updated so each commit kept gates green"
  - "Kept 'HAR exit codes:' and 'Screencast export exit codes:' inline and placed screencast export after replay in README.md so text.split('Exit codes:')[1] and [2] remain record (0,1,2,3) and replay (0,1,2 without `3`)"
  - "Aligned pre-existing stale test_websocket_lifecycle_live.py with Phase 18 DED-05 default enable_dedup=True (Option B approved by orchestrator): assert 1 deduplicated binary file plus runtime_metrics dedup_hits >= 1 and dedup_bytes_saved >= len(BINARY_PAYLOAD)"
patterns-established:
  - "Full-suite Windows regression runs cover live tests skipped by targeted phase subsets, catching cross-phase contract drift such as Phase 18 DED-05 vs Phase 5 WebSocket echo test"
requirements:
  - DOC-06
  - DOC-07
status: complete
metrics:
  duration: "~10 min"
  completed: "2026-12-25"
actuals:
  tokens: 8020
  tasks: 3
  commits: 3
commits: 3
plan_head_before: 269383c566d63f581f0359769f389392e7c8aeae
plan_head_after: e935f1699856b7144b4b4252c720e7e2fab1025c
---

# Phase 22 Plan 03: Docs Sync, Repo-Gate Hardening & Regression Suite Summary

**Tightened the `cache_storage_bodies/`-safe bare `bodies/` repo-gate regex, synchronized `README.md` and `SKILL.md` to shipped v3.0 + v4.0 behavior with strict LF endings and all locked policy/GPL-3.0/`Exit codes:` contracts intact, extended `STORAGE_ARTIFACTS` and `test_docs_synced_to_schema_v3()`, caught and aligned a pre-existing stale Phase 5 live WebSocket test assertion against Phase 18 `DED-05` deduplication, and verified all 678 Browser Recorder tests on Windows (`677` in the full run + `1` post-fix re-run).**

## Performance

- **Duration:** ~10 min
- **Completed:** 2026-12-25
- **Tasks:** 3 / 3 (+ 1 orchestrator-approved Option B test-alignment commit)
- **Files modified:** 5
- **Commits:** 3 (`43e6a73`, `52f69d5`, `e935f16`)
- **Diff size:** ~32,080 chars (~8,020 tokens over `git diff 269383c566d63f581f0359769f389392e7c8aeae..HEAD`)

## Accomplishments

- **Task 1 (`43e6a73`, tracer) — `recorder_tests/test_phase5_repo_gates.py` + `README.md`:**
  - Tightened `test_phase5_repo_gates.py:208` from `r"(?<!request_)bodies/"` to `r"(?<!request_)(?<!cache_storage_)bodies/"` before adding `cache_storage_bodies/` to `README.md`.
  - Updated `README.md` (strict LF) for default local Web UI launch (`python main.py`, `--no-open`, `--port <N>`, Light Hybrid / VS Code Dark Modern themes, 51-field Settings incl. `enable_dedup`, live unredacted Request Inspector), legacy Tkinter via `--tk` / `BROWSER_RECORDER_UI=tk` (plus auto-port `OSError` fallback), `--pure-cdp`, `--no-workers` (CDP capture) and `--no-timing` (Web Vitals) clarifications, 6 v3.0 `--screencast*` flags, 6 v4.0 IDB/Cache Storage flags, `replay_cli.py` opt-in flags (`--seed-storage`, `--replay-sse`, `--replay-dialogs`), `export_screencast_cli.py` (after replay, inline `Screencast export exit codes:`), HAR 1.2 additive provenance fields (`serverIPAddress`, `connection`, `cache._fromDiskCache`/`_fromPrefetchCache`, `_protocol`, `_fromServiceWorker`, `_tlsSecurityDetails`), updated `## Directory Structure` manifests/fields (incl. `response_provenance`, `redirect_hops`, `extra_*`, `runtime_metrics` dedup counters across all stores, `adoptedStyleSheets`/CSSOM, `binary_artifact`/`mutation`, `cache_storage_bodies/`, `cdp_worker_router`/`lifecycle_only`, Web Vitals), and Phase 17 CDP downloads update retaining `no_defaults=True`.
  - Preserved `Exit codes:` split `[1]` (record `0,1,2,3`) and `[2]` (replay `0,1,2` without `` `3` ``), zero forbidden strings, `script-run-only`, `open_and_new_closed`, `schema_version: 3`, `full unredacted capture`, and all 5 Cookie-Editor GPL-3.0 references.

- **Task 2 (`52f69d5`) — `SKILL.md` + `recorder_tests/test_phase5_repo_gates.py` + `recorder_tests/test_stop_snapshots_and_cli.py`:**
  - Synced `SKILL.md` (strict LF) to full parity with `README.md`, converting `## Export to HAR 1.2` to inline `"HAR exit codes:"`, adding `## Export Screencast to MP4 / WebM` with inline `"Screencast export exit codes:"`, keeping `Exit codes:` indices `[1]`/`[2]` exact, and updating Record/Replay tables, `## What gets captured`, `## Fidelity Limits & Capture Policy` (retaining `no_defaults=True`), and `## GUI (interactive use)`.
  - Extended `STORAGE_ARTIFACTS` in `recorder_tests/test_phase5_repo_gates.py` with `"cache_storage_bodies/"`, `"screencast.jsonl"`, and `"screencast/"`.
  - Extended `test_docs_synced_to_schema_v3()` in `recorder_tests/test_stop_snapshots_and_cli.py` with 14 v3.0/v4.0 tokens checked across both `README.md` and `SKILL.md`.

- **Task 3 & Option B Alignment (`e935f16`) — `recorder_tests/test_websocket_lifecycle_live.py`:**
  - Ran the full 678-test Windows regression suite (`python -m pytest -c pytest-recorder.ini -q`), which exposed 1 pre-existing failure in Phase 5's `test_websocket_lifecycle_live.py::test_websocket_lifecycle_live_cdp_capture`: Phase 18 (`b156959`, `DED-05`) deduplicated echoed identical `BINARY_PAYLOAD` across `SENT` and `RECEIVED` into 1 file (`websocket/13464.2/000003.bin`) under default `enable_dedup=True`, tripping stale `>= 2` assertions.
  - With orchestrator approval (Option B), updated `recorder_tests/test_websocket_lifecycle_live.py` (LF) to keep default `enable_dedup=True`, assert `len(disk_payload_files) == 1` and `len(verified_files) == 1`, and verify `session.json["runtime_metrics"]["dedup_hits"] >= 1` and `dedup_bytes_saved >= len(BINARY_PAYLOAD)` while preserving all existing checks for `bin_sent`, `bin_recv`, exact `BINARY_PAYLOAD` bytes, and `CLOSED` connection.

## Task Commits

| Task | Name | Commit | Files |
|------|------|--------|-------|
| 1 | Tighten bare `bodies/` regex and sync `README.md` to v3.0 + v4.0 | `43e6a73` | `recorder_tests/test_phase5_repo_gates.py`, `README.md` |
| 2 | Sync `SKILL.md`, extend `STORAGE_ARTIFACTS`, extend `test_docs_synced_to_schema_v3` | `52f69d5` | `SKILL.md`, `recorder_tests/test_phase5_repo_gates.py`, `recorder_tests/test_stop_snapshots_and_cli.py` |
| 3 (fix) | Align live WebSocket test with Phase 18 `DED-05` dedup (Option B) | `e935f16` | `recorder_tests/test_websocket_lifecycle_live.py` |

## Verification Results

- **Task 1 targeted verify:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py -q` → `7 passed in 0.63s` (exit `0`).
- **Task 2 targeted verify:** `python -m pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py recorder_tests/test_stop_snapshots_and_cli.py -q` → `12 passed in 10.39s` (exit `0`).
- **Task 3 full Windows regression suite (pre-fix):** `python -m pytest -c pytest-recorder.ini -q` → **`1 failed, 677 passed in 231.88s (0:03:51)`** (0 skipped; `test_gui_async_ux.py:340` did **not** skip on this run). Single failure was `recorder_tests/test_websocket_lifecycle_live.py::test_websocket_lifecycle_live_cdp_capture` line 303 (`assert 1 >= 2`).
- **Post-fix targeted re-run (`e935f16`):** `python -m pytest -c pytest-recorder.ini recorder_tests/test_websocket_lifecycle_live.py -q` → **`1 passed in 3.14s`** (exit `0`).
  - *Truthful combined coverage:* `677 passed` in the full suite run + `1 passed` in the post-fix targeted re-run of the sole failing test = **`678/678` effective** (full suite was not re-run a second time after the single-test Option B edit).
- **Strict LF byte audit (all 9 Phase 22 files + `recorder_tests/test_websocket_lifecycle_live.py`):** `LF_AUDIT_OK: 10 files` (exit `0`, zero `0x0D` CR bytes).
- **Negative regex check (`r'(?<!request_)(?<!cache_storage_)bodies/'`):** `REGEX_GUARD_OK` (exit `0`; matches `"bodies/"`, rejects `"request_bodies/"` and `"cache_storage_bodies/"`).
- **Repo-boundary check (`git diff HEAD --name-only` ∪ `git ls-files --others --exclude-standard` ∪ `git diff 269383c..HEAD --name-only`):** `BOUNDARY_OK: ['README.md', 'SKILL.md', 'recorder_tests/test_phase5_repo_gates.py', 'recorder_tests/test_stop_snapshots_and_cli.py', 'recorder_tests/test_websocket_lifecycle_live.py']` (exit `0`; zero files touched under `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `captures/`, or `user_data/`).

## Deviations from Plan

### Auto-fixed Issues

None caused by Plan 22-03 edits.

### Orchestrator-Approved Out-of-Scope Test Alignment

**1. [Pre-existing Phase 18 -> Phase 5 contract drift] Updated `recorder_tests/test_websocket_lifecycle_live.py` for `DED-05` deduplication**
- **Found during:** Task 3 full Windows regression suite
- **Issue:** `test_websocket_lifecycle_live_cdp_capture` (added in Phase 5) used default `enable_dedup=True` and echoed identical `BINARY_PAYLOAD` bytes, expecting `>= 2` files under `websocket/`. Phase 18 (`b156959`, `DED-05`) enabled global kind-isolated SHA-256 deduplication in `save_websocket_frame()`, collapsing both frames onto 1 file (`websocket/13464.2/000003.bin`). Phase 18's targeted 82-test run did not execute this test.
- **Fix (Option B, approved by parent orchestrator):** Kept default `enable_dedup=True`, asserted `len(disk_payload_files) == 1` and `len(verified_files) == 1`, and added assertions that `session.json["runtime_metrics"]["dedup_hits"] >= 1` and `dedup_bytes_saved >= len(BINARY_PAYLOAD)`. Removed temporary `deferred-items.md` after verification.
- **Files modified:** `recorder_tests/test_websocket_lifecycle_live.py`
- **Commit:** `e935f16`

## Known Stubs

None.

## Self-Check: PASSED
- Modified files exist: `recorder_tests/test_phase5_repo_gates.py`, `README.md`, `SKILL.md`, `recorder_tests/test_stop_snapshots_and_cli.py`, `recorder_tests/test_websocket_lifecycle_live.py`, and `.planning/phases/22-cli-parity-har-polish-docs-sync-regression-suite/22-03-SUMMARY.md`
- Commits exist as ancestors of `HEAD`: `43e6a73`, `52f69d5`, `e935f16`
- LF audit passed across all 10 audited files (`LF_AUDIT_OK: 10 files`)
- Negative regex check passed (`REGEX_GUARD_OK`)
- Repo boundary check passed (zero unrelated `gcode` / `gemini_code/` / manifest / profile files touched)
- Effective regression result: `677 passed` (full Windows run) + `1 passed` (post-fix `test_websocket_lifecycle_live.py` re-run) = `678/678`
