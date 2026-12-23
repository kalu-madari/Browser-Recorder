---
phase: 02-replay-truthfulness-strict-isolation-path-safety
plan: 01
subsystem: replay-loader
tags: [replay, security, path-containment, jsonl, streaming, schema-validation]
requires:
  - phase: 01-recorder-correctness-and-safety-foundations
    provides: "models.validate_schema_version(), SCHEMA_VERSION=2, pytest-recorder.ini harness"
provides:
  - "Capture-root path containment in RecordingLoader.resolve_path() (SAF-06)"
  - "session.json schema_version validation in RecordingLoader.session_info() (REC-14/RPL-01)"
  - "Blank-line-free JSONL streaming with deduplicated EOF truncation tracking in loader.truncated_files (RPL-06)"
  - "Case-insensitive SHA-256 verification for response and request bodies (post_data_sha256)"
  - "Single-pass streaming load in ReplaySession._load_recording() via PageManager.set_discovered_page_ids() (RPL-07)"
affects:
  - 02-02 (request matching and dispatch built on hardened loader)
  - 02-03 (strict PASS/PARTIAL verdict consuming loader.truncated_files and loader.schema_warning)
tech-stack:
  added: []
  patterns:
    - "Pre-join Windows syntactic rejection + post-join Path.resolve(strict=False).is_relative_to(base_real)"
    - "Single-pass generator tap (_ingest) feeding matcher, coordinator, and page discovery"
key-files:
  created:
    - recorder_tests/test_replay_loader.py
  modified:
    - replay/loader.py
    - replay/pages.py
    - replay/session.py
    - test_replay_foundation.py
decisions:
  - "Deduplicate truncated JSONL entries by (label, path, lineno) so re-iterating optional manifests never inflates loader.truncated_files"
  - "Compare SHA-256 digests case-insensitively (expected_sha256.lower()) in load_body()"
  - "Skip blank/whitespace-only lines before updating prev_line in _stream_jsonl() so trailing blank lines cannot mask a preceding truncated line"
  - "Reject boolean values in _validate_sequence() since bool subclasses int in Python"
metrics:
  completed: "2026-12-23"
  tasks: 3
  files: 5
actuals:
  tokens: 8763
  tasks: 3
  commits: 3
  plan_head_before: "3af3e1f780f9e1a660e743c98012085ce65c9ac9"
  plan_head_after: "624407fb064beb8f90af063dedc32eed3a7b6b66"
status: complete
---

# Phase 2 Plan 1: Hardened Replay Loader & Single-Pass Streaming Summary

Hardened `replay/loader.py` with strict Windows-safe capture-root containment (`SAF-06`), `schema_version` validation, blank-line-free JSONL streaming with deduplicated EOF truncation reporting (`RPL-06`), and request-body SHA-256 verification; refactored `replay/pages.py` and `replay/session.py` to scan `manifest.jsonl` and `navigation.jsonl` in a single streaming pass (`RPL-07`).

## Task Commits

| Task | Description | Commit | Files |
| ---- | ----------- | ------ | ----- |
| 1 | Harden `replay/loader.py` containment, schema validation, blank-line/EOF handling, and request-body SHA verification | `93c4465` | `replay/loader.py` |
| 2 | Add `PageManager.set_discovered_page_ids()` and refactor `ReplaySession._load_recording()` / `_replay_navigations()` to single-pass streaming | `6f09c45` | `replay/pages.py`, `replay/session.py` |
| 3 | Update `test_truncated_final_line_tolerated` and add `recorder_tests/test_replay_loader.py` | `624407f` | `test_replay_foundation.py`, `recorder_tests/test_replay_loader.py` |

## What Was Built

1. **`replay/loader.py`** (`93c4465`):
   - `RecordingLoader.__init__()` canonicalizes `self._base_real = Path(capture_dir).resolve(strict=True)` and initializes `truncated_files`, `_truncated_keys`, `schema_version`, and `schema_warning`.
   - `RecordingLoader.resolve_path()` enforces pre-join rejection (`""`, non-`str`, `\x00`, leading `/`/`\`, UNC `\\`/`//`, drive/drive-relative `C:...`, `os.path.isabs`, `PureWindowsPath.is_absolute`, `..` segments) and post-join `Path.resolve(strict=False).is_relative_to(self._base_real)` containment, raising `RecordingCorruption` on violations (including cross-drive `ValueError`).
   - `RecordingLoader.session_info()` verifies `session.json` is a `dict` and validates `schema_version` via `models.validate_schema_version()`. Unversioned v1 records emit a warning and populate `schema_version=1` / `schema_warning`; invalid or future versions raise `RecordingCorruption`.
   - `_stream_jsonl()` skips blank/whitespace-only lines before updating `prev_line`, never yields `None`, raises `RecordingCorruption` on non-final malformed lines and final non-dict JSON, and invokes `on_truncation` on malformed final non-blank lines (deduplicated into `loader.truncated_files`).
   - `load_body()` compares SHA-256 digests case-insensitively; `load_request_body()` passes `expected_sha256=txn.get("post_data_sha256")`.
   - `_validate_sequence()` rejects `bool` values.

2. **`replay/pages.py` & `replay/session.py`** (`6f09c45`):
   - Added `PageManager.set_discovered_page_ids(page_ids, nav_records=None)` with O(1) order-preserving deduplication; delegated `discover_page_ids(loader)` to it.
   - Refactored `ReplaySession._load_recording()` to call `self.loader.iter_transactions()` once (via `_ingest` generator feeding `RequestMatcher`, `SequenceCoordinator`, and `seen_pages`) and `self.loader.iter_navigations()` once (caching `self._nav_records`).
   - Updated `ReplaySession._replay_navigations()` to consume `self._nav_records` instead of re-reading `navigation.jsonl`.

3. **Tests** (`624407f`):
   - Updated `test_replay_foundation.py::TestRecordingLoader::test_truncated_final_line_tolerated` to assert `len(loader.truncated_files) == 1`, `label == "manifest.jsonl"`, and `lineno == 2`.
   - Created `recorder_tests/test_replay_loader.py` (30 unit tests covering `SAF-06`, symlink escape, `schema_version` v1/v2/invalid, blank lines, trailing-blank-after-truncation, deduplication, non-final malformed JSON, final non-dict JSON, boolean sequence rejection, `post_data_sha256` verification, single-pass spy assertions, and 100k-line `< 10 MB` `tracemalloc` streaming).

## Verification Results

- `pytest -c pytest-recorder.ini -m unit -x` → **199 passed in 5.31s** (0 failures).
- `python -m unittest test_replay_foundation.TestRecordingLoader test_replay_foundation.TestRecordingLoaderPerformance -v` → **Ran 12 tests in 2.373s — OK**.
- Line endings verified pure LF on all 5 touched files (`replay/loader.py`, `replay/pages.py`, `replay/session.py`, `test_replay_foundation.py`, `recorder_tests/test_replay_loader.py`).
- Confirmed no root `pytest.ini`, no `recorder_tests/__init__.py`, and no forbidden/unrelated WIP files staged or modified.

## Deviations from Plan

None - plan executed as written. (Minor test fix during Task 3: used `session.coordinator.pending_sequences() == [1, 2, 3]` instead of nonexistent `expected_count` attribute on `SequenceCoordinator`.)

## Known Stubs

None.

## Self-Check: PASSED

- All 5 created/modified files exist on disk with pure LF endings.
- All 3 task commits (`93c4465`, `6f09c45`, `624407f`) are ancestors of `HEAD` (`624407fb064beb8f90af063dedc32eed3a7b6b66`).
- All `<verify>` commands exited 0 with zero failures.
