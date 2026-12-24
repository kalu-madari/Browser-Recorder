---
phase: 14-content-addressed-deduplication
plan: "01"
subsystem: storage
tags: [deduplication, sha256, storage, persistence-worker, runtime-metrics, replay-compat]
requires: []
provides:
  - AppConfig.enable_dedup config-only toggle (default True)
  - SHA-256 content-addressed deduplication for resources/ response bodies
  - Independent per-subdir SHA-256 deduplication for screenshots/ and screencast/ stream artifacts
  - Sanitized caller extension preservation on ResourceRecord inside PersistenceWorker stage_resource
  - Un-clobberable flat integer dedup_hits and dedup_bytes_saved keys inside session.json runtime_metrics
affects:
  - storage.py
  - persistence_worker.py
  - config.py
  - recorder_tests/test_config_honesty.py
  - recorder_tests/test_deduplication.py
tech-stack:
  added: []
  patterns:
    - Content-addressed SHA-256 dedup maps guarded by StorageManager.lock (RLock)
    - Pre-hit canonical realpath/commonpath containment, symlink rejection, and os.path.isfile() recovery
    - Non-destructive runtime_metrics injection during write_session_info()
key-files:
  created:
    - recorder_tests/test_deduplication.py
  modified:
    - config.py
    - storage.py
    - persistence_worker.py
    - recorder_tests/test_config_honesty.py
decisions:
  - Keep enable_dedup config-only (no record_cli.py flag or gui.py checkbox) per D-01 and D-11.
  - Key resources/ dedup by SHA-256 only, skipping disk I/O including .tmp creation on cache hits, while preserving caller sanitized ext on ResourceRecord per D-02 and D-03.
  - Deduplicate 0-byte resources with dedup_hits += 1 and dedup_bytes_saved += 0 per D-04.
  - Scope stream artifact dedup strictly to screenshots and screencast with independent per-subdir maps per D-05 and D-06; never deduplicate request_bodies/, websocket/, or indexeddb/.
  - Evict stale, missing, symlinked, or non-contained cache entries in _resolve_dedup_hit() and rewrite atomically per D-07.
  - Keep stats["bytes_saved"] logical and inject flat integer dedup_hits and dedup_bytes_saved in write_session_info() after copying self.runtime_metrics per D-09 and D-10.
metrics:
  tasks: 3
  commits: 3
  plan_head_before: da002659e9e91cc997395911745debe4a5c5ee04
  plan_head_after: f232d4b98681403dec7b7176ce6239acb46c736c
  completed: "2026-12-24"
status: complete
---

# Phase 14 Plan 01: Content-Addressed Deduplication Summary

Transparent SHA-256 content-addressed deduplication for `resources/` response bodies and `screenshots/` / `screencast/` stream artifacts controlled by config-only `AppConfig.enable_dedup: bool = True`, with missing-file/symlink/containment recovery, sanitized `ResourceRecord.extension` preservation, un-clobberable `runtime_metrics` export, and verified read-only compatibility with `replay/loader.py` and `har_exporter.py`.

## Tasks & Commits

| Task | Name | Commit | Files |
| ---- | ---- | ------ | ----- |
| 1 | Wire `AppConfig.enable_dedup` end-to-end through `StorageManager.save_resource()` and `session.json` `runtime_metrics` | `b61f32c` | `config.py`, `storage.py`, `recorder_tests/test_config_honesty.py` |
| 2 | Add per-subdir stream artifact deduplication in `storage.py` and preserve caller extension in `persistence_worker.py` | `2b80ca2` | `storage.py`, `persistence_worker.py` |
| 3 | Add comprehensive tests in `recorder_tests/test_deduplication.py` and run full test suite | `f232d4b` | `recorder_tests/test_deduplication.py` |

## Changes Made

- **`config.py`** (LF preserved): Added config-only `enable_dedup: bool = True` to `AppConfig`.
- **`storage.py`** (CRLF preserved: `1474 CRLF / 0 LF`):
  - Added module constant `_DEDUP_STREAM_SUBDIRS = frozenset({"screenshots", "screencast"})`.
  - Added `self._dedup_resources`, `self._dedup_stream_artifacts`, `self.dedup_hits`, and `self.dedup_bytes_saved` in `StorageManager.__init__`.
  - Added `_resolve_dedup_hit(dedup_map, digest, logical_size)` validating path syntax, `not os.path.islink(cached_abs)`, canonical `os.path.realpath()` containment via `os.path.commonpath` (`try/except ValueError`), and `os.path.isfile(cached_abs)` under `self.lock`, evicting invalid/stale entries and returning `None` on failure.
  - Updated `save_resource()` to read `self.cfg.enable_dedup` (instance config), hash before acquiring `self.lock`, skip disk I/O (including `.tmp`) on hits, reuse the first saved relative path regardless of extension, handle 0-byte bodies (`dedup_hits += 1`, `dedup_bytes_saved += 0`), return full logical `bytes_written` and `sha256`, and insert into `_dedup_resources` only after atomic write succeeds.
  - Updated `save_stream_artifact()` to deduplicate strictly when `bool(self.cfg.enable_dedup) and (safe_subdir in _DEDUP_STREAM_SUBDIRS)` using independent per-subdir maps in `self._dedup_stream_artifacts`, skipping `os.makedirs()` and disk writes on hits while returning full logical `bytes_written` and `sha256`.
  - Updated `write_session_info()` to copy `self.runtime_metrics` and then assign flat integers `dedup_hits` and `dedup_bytes_saved` so `update_runtime_metrics()` cannot overwrite them, leaving `stats["bytes_saved"]` logical and unchanged.
- **`persistence_worker.py`** (LF preserved): Imported `_sanitize_extension` from `resource_classifier` and preserved `_sanitize_extension(ext) or fallback_ext` on `ResourceRecord.extension` inside `stage_resource` so `stats` buckets stay truthful across cross-extension dedup hits. Left `stream_artifact` manifest rows untouched (no `deduplicated` boolean key).
- **`recorder_tests/test_config_honesty.py`** (LF preserved): Added `"enable_dedup"` to `_EXPECTED_COMMITTED_FIELDS` and updated field-count assertion from `(36, 38)` to `(37, 39)`.
- **`recorder_tests/test_deduplication.py`** (LF preserved, 8 tests): Covered `DED-01`/`D-02` resource dedup with disk-I/O skip spy, `D-03`/`D-09` `PersistenceWorker` sanitized extension preservation and logical `stats`, `D-04` 0-byte dedup, `DED-02`/`D-05`/`D-06`/`D-08` scoped stream artifact dedup and non-dedup of `indexeddb/`/`request_bodies/`/`websocket/` plus no `deduplicated` manifest key, `D-07` missing-file/symlink/traversal recovery, `DED-03`/`D-10` `enable_dedup=False` and `runtime_metrics` overwrite protection, `D-01`/`D-11` config-only surface check, and read-only `RecordingLoader` + `har_exporter` compatibility verification.

## Untouched Boundaries

No edits made to `replay/loader.py`, `har_exporter.py`, `record_cli.py`, `gui.py`, `README.md`, `SKILL.md`, `gcode`, `gemini_code/`, `pyproject.toml`, `ROADMAP.md`, `REQUIREMENTS.md`, or `STATE.md`.

## Verification Results

- Task 1 inline tracer (`enable_dedup=True`, cross-extension reuse, logical `bytes_written`, `update_runtime_metrics` clobber protection): `TRACER_1_OK` (exit `0`).
- `pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py -q`: `6 passed in 0.35s`.
- Task 2 inline tracer (`screenshots` dedup, `screencast` subdir isolation, `indexeddb` non-dedup, counters): `TASK_2_OK` (exit `0`).
- `pytest -c pytest-recorder.ini recorder_tests/test_deduplication.py -q`: `8 passed in 0.59s`.
- Full test suite `pytest -c pytest-recorder.ini -q`: `504 passed in 121.23s (0:02:01)`.
- Line endings verified:
  - `config.py`: `CRLF=0 LF=177`
  - `storage.py`: `CRLF=1474 LF=0`
  - `persistence_worker.py`: `CRLF=0 LF=613`
  - `recorder_tests/test_config_honesty.py`: `CRLF=0 LF=296`
  - `recorder_tests/test_deduplication.py`: `CRLF=0 LF=456`
- Scope check (`git diff --name-only da00265..HEAD`):
  - `config.py`
  - `persistence_worker.py`
  - `recorder_tests/test_config_honesty.py`
  - `recorder_tests/test_deduplication.py`
  - `storage.py`
- Deletions check: none.

## Deviations from Plan

None - plan executed exactly as written. (Note: `git status --short` showed pre-existing orchestrator edits to `.planning/STATE.md` and `.planning/state.json`, left untouched.)

## Known Stubs

None.

## Self-Check: PASSED

- All 5 modified/created files exist and match planned scope.
- Commits `b61f32c`, `2b80ca2`, and `f232d4b` are ancestors of `HEAD` (`f232d4b98681403dec7b7176ce6239acb46c736c`).
- Full `pytest -c pytest-recorder.ini -q` passed (`504 passed in 121.23s`).
