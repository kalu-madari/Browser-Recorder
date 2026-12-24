---
phase: 14-content-addressed-deduplication
verified: 2026-12-24T17:48:00Z
status: passed
score: 9/9 must-haves verified
covered_files:
  - .planning/phases/14-content-addressed-deduplication/14-01-PLAN.md
  - .planning/phases/14-content-addressed-deduplication/14-01-SUMMARY.md
  - config.py
  - persistence_worker.py
  - recorder_tests/test_config_honesty.py
  - recorder_tests/test_deduplication.py
  - storage.py
covered_digest: "v4:sha256:5847be3bc9817bbd2f6cd41294823e9910877f747a0857f90f352bfa41bfc705"
behavior_unverified: 0
overrides_applied: 0
---

# Phase 14: Content-Addressed Deduplication Verification Report

**Phase Goal:** Shrink capture directories transparently by deduplicating identical response bodies, screenshots, and screencast frames by SHA-256.
**Verified:** 2026-12-24T17:48:00Z
**Status:** passed
**Re-verification:** No — initial verification

## Goal Achievement

### Observable Truths (ROADMAP Success Criteria + Plan `must_haves`)

| # | Truth | Status | Evidence |
|---|-------|--------|----------|
| 1 | `AppConfig` exposes `enable_dedup: bool = True` as a config-only field (no `record_cli.py` flag, no `gui.py` checkbox), and `test_config_honesty.py` tracks the updated 37/39 field inventory (`D-01`, `D-11`) | ✓ VERIFIED | `config.py:147` defines `enable_dedup: bool = True`. `recorder_tests/test_config_honesty.py:46,129` includes `"enable_dedup"` and asserts `len(field_names) in (37, 39)`. `Select-String -Path record_cli.py,gui.py -Pattern 'dedup'` returned 0 matches. `test_config_honesty.py` and `test_enable_dedup_is_config_only_no_cli_or_gui_surface` passed. |
| 2 | `StorageManager.save_resource()` deduplicates identical response bodies in `resources/` solely by SHA-256 when `self.cfg.enable_dedup` is `True`, reusing the first saved relative path regardless of extension, skipping disk I/O including `.tmp` creation on hits, and returning full logical `bytes_written` and `sha256` (`DED-01`, `D-02`) | ✓ VERIFIED | `storage.py:468-503` checks `self.cfg.enable_dedup`, computes `digest = hashlib.sha256(body).hexdigest()` before locking/writing, returns hit `StorageWriteResult(ok=True, path=hit_rel, required=True, bytes_written=len(body), sha256=digest)` with zero disk writes, and records `_dedup_resources[digest] = rel_path` only after `_write_bytes_atomic_chunked()` succeeds. Verified by `test_resources_dedup_by_sha256_skips_disk_io_on_hit` (spy `call_count == 0`). |
| 3 | Zero-byte response bodies are deduplicated without creating extra empty files on disk, incrementing `dedup_hits` by `1` and `dedup_bytes_saved` by `0` (`D-04`) | ✓ VERIFIED | `storage.py:440-442,468-482` performs no non-empty guard before dedup; `logical_size = len(body) = 0` increments `dedup_hits += 1` and `dedup_bytes_saved += 0`. Verified by `test_zero_byte_resources_deduplicate_without_bytes_saved`. |
| 4 | `PersistenceWorker` `stage_resource` preserves the caller's sanitized `ext` on `ResourceRecord` (falling back to the saved path's extension only if empty) so `StorageManager._update_stats()` buckets reflect each response's actual type (`D-03`) | ✓ VERIFIED | `persistence_worker.py:21,430-437` imports `_sanitize_extension` and sets `record_ext = _sanitize_extension(ext) or fallback_ext` (`fallback_ext = os.path.splitext(res.path)[1] or ".bin"`). `storage.py:1003-1020` buckets by `txn.resource.extension`. Verified by `test_persistence_worker_preserves_sanitized_ext_and_logical_stats` (`.js`, `.css`, unsafe `../bad` fallback → `.js`). |
| 5 | Deduplication is strictly scoped to `resources/`, `screenshots/`, and `screencast/`; `request_bodies/`, `websocket/`, and `indexeddb/` are never deduplicated (`D-05`, `D-06`) | ✓ VERIFIED | `storage.py:23` defines `_DEDUP_STREAM_SUBDIRS = frozenset({"screenshots", "screencast"})`; `save_request_body()` (`storage.py:528-560`) and `save_websocket_frame()` (`storage.py:1224-1260`) have no dedup logic; `save_stream_artifact()` (`storage.py:884`) gates on `safe_subdir in _DEDUP_STREAM_SUBDIRS`. Verified by `test_stream_artifact_dedup_scoped_and_manifest_schema_preserved`. |
| 6 | `StorageManager.save_stream_artifact()` deduplicates only `screenshots` and `screencast` subdirectories using independent per-subdir SHA-256 maps when `self.cfg.enable_dedup` is `True`, returning full logical `bytes_written` and `sha256` without adding a `deduplicated` boolean field to `screenshots.jsonl` or `screencast.jsonl` (`DED-02`, `D-06`, `D-08`) | ✓ VERIFIED | `storage.py:884-922` uses `self._dedup_stream_artifacts.setdefault(safe_subdir, {})` so subdirs never cross-reference, skips `os.makedirs()`/writes on hits, and returns full logical `bytes_written` and `sha256`. `persistence_worker.py:560-606` leaves manifest records unchanged. Verified by `test_stream_artifact_dedup_scoped_and_manifest_schema_preserved`. |
| 7 | Before returning any cached dedup target path (for `resources/`, `screenshots/`, or `screencast/`), `StorageManager` verifies the path stays contained within `capture_dir`, is not a symlink, and still exists on disk via `os.path.isfile()`; stale/missing entries are evicted, rewritten atomically, and replaced in the map (`D-07`) | ✓ VERIFIED | `storage.py:404-442` (`_resolve_dedup_hit`) validates type/syntax (no NUL, `\`, leading `/`, or `..`), checks `not os.path.islink(cached_abs)`, checks canonical containment via `os.path.realpath()` + `os.path.commonpath()` in `try/except (OSError, ValueError)`, checks `os.path.isfile(cached_abs)`, and pops stale entries returning `None`. Verified by `test_missing_file_recovery_for_resources_and_screenshots` (including traversal poisoning and symlink check). |
| 8 | `stats["bytes_saved"]` continues counting logical response bytes unchanged, while `StorageManager` always exports flat integer keys `dedup_hits` and `dedup_bytes_saved` (defaulting to `0`, without any per-subdir breakdown dict) inside `session.json["runtime_metrics"]` in a way that `update_runtime_metrics()` cannot overwrite (`DED-03`, `D-09`, `D-10`) | ✓ VERIFIED | `storage.py:1009` keeps `self.stats["bytes_saved"] += txn.resource.size`. `storage.py:1162-1164,1177` copies `self.runtime_metrics` then assigns `metrics["dedup_hits"] = int(self.dedup_hits)` and `metrics["dedup_bytes_saved"] = int(self.dedup_bytes_saved)` before atomic write. Verified by `test_persistence_worker_preserves_sanitized_ext_and_logical_stats` and `test_enable_dedup_false_and_metrics_cannot_be_clobbered`. |
| 9 | `replay/loader.py` and `har_exporter.py` read deduplicated captures identically with zero modifications to either module, and Browser Recorder tests pass (`DED-03`) | ✓ VERIFIED | `git diff --name-only da00265..HEAD` confirms zero edits to `replay/loader.py` and `har_exporter.py`. `RecordingLoader.load_response_body()` (`replay/loader.py:441-452`) and `build_har_dict()` / `export_capture_to_har()` (`har_exporter.py:224-297`) are stateless/read-only and verify `sha256` and `size`. Verified by `test_replay_loader_and_har_exporter_read_deduplicated_capture_without_mutation` (snapshot before/after identical). Targeted pytest passed (`14 passed in 0.54s`); full suite passed (`504 passed in 121.23s`). |

**Score:** 9/9 truths verified (0 present, behavior-unverified)

### Locked Decisions Verification (`D-01` – `D-11`)

| Decision | Summary | Status | Evidence |
|----------|---------|--------|----------|
| `D-01` | `AppConfig.enable_dedup: bool = True`; update `test_config_honesty.py` | ✓ VERIFIED | `config.py:147`; `recorder_tests/test_config_honesty.py:46,129` |
| `D-02` | `resources/` keyed by `sha256` only; reuse first path regardless of ext; skip disk I/O on hit | ✓ VERIFIED | `storage.py:468-482`; `test_resources_dedup_by_sha256_skips_disk_io_on_hit` |
| `D-03` | Preserve sanitized caller `ext` on `ResourceRecord` (fallback to saved path ext) | ✓ VERIFIED | `persistence_worker.py:21,430-437`; `test_persistence_worker_preserves_sanitized_ext_and_logical_stats` |
| `D-04` | Deduplicate 0-byte response bodies (`dedup_hits += 1`, `dedup_bytes_saved += 0`) | ✓ VERIFIED | `storage.py:440-442,468-482`; `test_zero_byte_resources_deduplicate_without_bytes_saved` |
| `D-05` | Scope strictly to `resources/`, `screenshots/`, `screencast/` | ✓ VERIFIED | `storage.py:23,528-560,884,1224-1260`; `test_stream_artifact_dedup_scoped_and_manifest_schema_preserved` |
| `D-06` | Independent per-subdir SHA-256 maps in `save_stream_artifact()` | ✓ VERIFIED | `storage.py:112,888`; `test_stream_artifact_dedup_scoped_and_manifest_schema_preserved` |
| `D-07` | Verify `os.path.isfile()` (+ containment & symlink rejection); evict & rewrite atomically on stale entry | ✓ VERIFIED | `storage.py:404-442`; `test_missing_file_recovery_for_resources_and_screenshots` |
| `D-08` | No `deduplicated` boolean in manifests; return full logical `bytes_written` and `sha256` | ✓ VERIFIED | `storage.py:478-479,895-896`; `persistence_worker.py:560-606` |
| `D-09` | Keep `stats["bytes_saved"]` logical; report physical avoided bytes only in `runtime_metrics["dedup_bytes_saved"]` | ✓ VERIFIED | `storage.py:1009,1164`; `test_persistence_worker_preserves_sanitized_ext_and_logical_stats` |
| `D-10` | Track `dedup_hits` & `dedup_bytes_saved` on `StorageManager` (under `self.lock`), always emit flat ints, un-clobberable, no per-subdir dict | ✓ VERIFIED | `storage.py:113-114,440-441,1162-1164`; `test_enable_dedup_false_and_metrics_cannot_be_clobbered` |
| `D-11` | Config-only toggle; no `record_cli.py` flag or `gui.py` checkbox | ✓ VERIFIED | `Select-String` returned 0 hits; `test_enable_dedup_is_config_only_no_cli_or_gui_surface` |

### Required Artifacts

`gsd-tools query verify.artifacts 14-01-PLAN.md` returned `all_passed: true` (`5/5`).

| Artifact | Expected | Status | Details |
|----------|----------|--------|---------|
| `config.py` | `AppConfig.enable_dedup: bool = True` | ✓ VERIFIED | Line 147; LF (`CRLF=0 LF=177`) |
| `storage.py` | `_DEDUP_STREAM_SUBDIRS`, dedup maps/counters, `_resolve_dedup_hit()`, `save_resource()`, `save_stream_artifact()`, `write_session_info()` | ✓ VERIFIED | Lines 23, 111-114, 404-442, 468-503, 884-922, 1162-1177; CRLF preserved (`CRLF=1474 LF=0`) |
| `persistence_worker.py` | `_sanitize_extension(ext)` preservation in `stage_resource` | ✓ VERIFIED | Lines 21, 430-437; LF (`CRLF=0 LF=613`) |
| `recorder_tests/test_config_honesty.py` | `"enable_dedup"` in `_EXPECTED_COMMITTED_FIELDS` and `(37, 39)` length assertion | ✓ VERIFIED | Lines 46, 129; LF (`CRLF=0 LF=296`) |
| `recorder_tests/test_deduplication.py` | Unit + compatibility tests covering `DED-01`..`DED-03` and `D-01`..`D-11` | ✓ VERIFIED | 456 lines, 8 passing `@pytest.mark.unit` tests; LF (`CRLF=0 LF=456`) |

### Key Link Verification

Note: `gsd-tools query verify.key-links` reported false negatives (`0/5`) because `14-01-PLAN.md` did not specify regex `pattern:` fields and Python imports omit `.py` extensions. All 5 links were manually verified directly in source:

| From | To | Via | Status | Details |
|------|----|-----|--------|---------|
| `storage.py` | `config.py` | `self.cfg.enable_dedup` controls dedup in `save_resource()` and `save_stream_artifact()` | ✓ WIRED | `from config import AppConfig, config` (`storage.py:18`); `self.cfg.enable_dedup` checked at lines `468` and `884` (never global `config`) |
| `persistence_worker.py` | `resource_classifier.py` | `_sanitize_extension(ext)` preserves logical `ResourceRecord.extension` | ✓ WIRED | `from resource_classifier import _sanitize_extension` (`persistence_worker.py:21`); used at line `431` |
| `persistence_worker.py` | `storage.py` | `stage_resource` → `save_resource()`, `stream_artifact` → `save_stream_artifact()` | ✓ WIRED | `persistence_worker.py:425,573`; preserves `res.bytes_written` and `res.sha256` |
| `replay/loader.py` | `storage.py` | `RecordingLoader.load_response_body()` verifies `sha256` and `size` against shared `resources/` files | ✓ WIRED | `replay/loader.py:385-452` statelessly validates `expected_sha256` & `expected_size`; verified by `test_replay_loader_and_har_exporter_read_deduplicated_capture_without_mutation` |
| `har_exporter.py` | `replay/loader.py` | `build_har_dict()` reads deduplicated captures cleanly without mutating `capture_dir` | ✓ WIRED | `from replay.loader import RecordingLoader` (`har_exporter.py:16`); `build_har_dict()` (`har_exporter.py:224-258`) and `export_capture_to_har()` (`har_exporter.py:261-297`) verified read-only |

### Data-Flow Trace (Level 4)

| Artifact | Data Variable | Source | Produces Real Data | Status |
|----------|---------------|--------|--------------------|--------|
| `storage.py` | `hit_rel`, `self.dedup_hits`, `self.dedup_bytes_saved` | SHA-256 of real `body` / `raw_bytes` + verified on-disk file in `capture_dir` | Yes | ✓ FLOWING |
| `persistence_worker.py` | `ResourceRecord.extension`, `size`, `sha256`, `file_path` | `StorageWriteResult` + `_sanitize_extension(ext)` | Yes | ✓ FLOWING |
| `storage.py` (`write_session_info`) | `session.json["runtime_metrics"]["dedup_hits" / "dedup_bytes_saved"]` | `int(self.dedup_hits)` / `int(self.dedup_bytes_saved)` under `self.lock` | Yes | ✓ FLOWING |

### Behavioral Spot-Checks

| Behavior | Command | Result | Status |
|----------|---------|--------|--------|
| Targeted Phase 14 + config honesty tests | `pytest -c pytest-recorder.ini recorder_tests/test_deduplication.py recorder_tests/test_config_honesty.py -q` | `14 passed in 0.54s` | ✓ PASS |
| Full Browser Recorder suite (orchestrator pre-run) | `pytest -c pytest-recorder.ini -q` | `504 passed in 121.23s` (reported by caller; not re-run per instructions) | ✓ PASS |
| Commits valid in git history | `node gsd-tools.cjs query verify.commits b61f32c 2b80ca2 f232d4b` | `all_valid: true` (`3/3`) | ✓ PASS |
| Diff scope & untouched boundaries | `git diff --name-status da00265..HEAD` + untouched-path check | Only `config.py`, `persistence_worker.py`, `storage.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_deduplication.py` modified; `replay/loader.py`, `har_exporter.py`, `record_cli.py`, `gui.py`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `pyproject.toml`, `requirements-gcode.txt`, `tests/`, `README.md`, `SKILL.md` untouched | ✓ PASS |
| Line-ending preservation | Python byte scan on all 5 files | `storage.py`: `CRLF=1474 LF=0`; all other 4 files: `CRLF=0` | ✓ PASS |

### Requirements Coverage

| Requirement | Source Plan | Description | Status | Evidence |
|-------------|-------------|-------------|--------|----------|
| `DED-01` | `14-01-PLAN.md` | `StorageManager` deduplicates identical `resources/` bodies by SHA-256 (`AppConfig.enable_dedup: bool = True`), keeping `sha256`, `size`, and Windows path safety | ✓ SATISFIED | `config.py:147`, `storage.py:404-503`, `persistence_worker.py:430-437`, `test_deduplication.py` |
| `DED-02` | `14-01-PLAN.md` | `StorageManager.save_stream_artifact()` deduplicates identical `screenshots/` and `screencast/` artifacts by SHA-256 within each subdir | ✓ SATISFIED | `storage.py:23,112,884-922`, `test_stream_artifact_dedup_scoped_and_manifest_schema_preserved` |
| `DED-03` | `14-01-PLAN.md` | Export `dedup_hits` and `dedup_bytes_saved` in `session.json["runtime_metrics"]`, keeping `replay/loader.py` and `har_exporter.py` compatible | ✓ SATISFIED | `storage.py:1162-1177`, `test_enable_dedup_false_and_metrics_cannot_be_clobbered`, `test_replay_loader_and_har_exporter_read_deduplicated_capture_without_mutation` |

Orphaned requirements: None.

### Anti-Patterns Found

| File | Line | Pattern | Severity | Impact |
|------|------|---------|----------|--------|
| `config.py`, `storage.py`, `persistence_worker.py`, `recorder_tests/test_config_honesty.py`, `recorder_tests/test_deduplication.py` | — | Debt-marker scan (`TBD`, `FIXME`, `XXX`, `TODO`, `HACK`, `PLACEHOLDER`) | — | None found (0 matches) |
| `recorder_tests/test_deduplication.py` | 339-342 | Symlink creation wrapped in `try/except (OSError, NotImplementedError): pass` | ℹ️ Info | Intentional graceful skip when Windows lacks symlink privileges; `_resolve_dedup_hit()` (`storage.py:425`) explicitly checks `os.path.islink(cached_abs)` in production code |

### Human Verification Required

None — all Phase 14 behaviors are headless storage, config, persistence, metrics, and loader/HAR compatibility invariants directly exercised by automated tests.

### Gaps Summary

No gaps found. All 9 must-have truths, `DED-01`..`DED-03`, locked decisions `D-01`..`D-11`, artifacts, key links, line endings, and repo boundaries are verified.

---

_Verified: 2026-12-24T17:48:00Z_
_Verifier: the agent (gsd-verifier)_
