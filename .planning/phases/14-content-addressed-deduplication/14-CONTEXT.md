# Phase 14: Content-Addressed Deduplication - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Shrink capture directories transparently by deduplicating identical `resources/` response bodies (`DED-01`) and `screenshots/` / `screencast/` artifacts (`DED-02`) by SHA-256 when `AppConfig.enable_dedup` is enabled, and exporting `dedup_hits` and `dedup_bytes_saved` in `session.json["runtime_metrics"]` (`DED-03`), keeping `replay/loader.py` and `har_exporter.py` 100% compatible with deduplicated captures.

</domain>

<decisions>
## Implementation Decisions

### Dedup Key & Extension / Empty-Body Handling (`DED-01`)
- **D-01:** Add `AppConfig.enable_dedup: bool = True` in `config.py` (and update `recorder_tests/test_config_honesty.py` `_EXPECTED_COMMITTED_FIELDS` and length check accordingly).
- **D-02:** Key `resources/` response body deduplication by `sha256` only — reuse the first saved relative path on disk regardless of extension (`replay/network.py` uses `Content-Type` headers, not file extensions).
- **D-03:** Keep the caller's sanitized `ext` on `ResourceRecord` inside `persistence_worker.py` (falling back to the saved path's extension only if empty) so `stats` buckets (`html`, `js`, `css`, `json`, `images`, `fonts`, `media`, `other`) reflect each response's actual type.
- **D-04:** Deduplicate 0-byte response bodies too — avoid creating duplicate empty files on disk; increment `dedup_hits` by `1` and `dedup_bytes_saved` by `0`.
- **D-05:** Scope deduplication strictly to `resources/`, `screenshots/`, and `screencast/` per `DED-01` and `DED-02` (do not deduplicate `request_bodies/`, `websocket/`, or `indexeddb/` in this phase).

### Stream Artifact Scope & Missing-File Recovery (`DED-02`)
- **D-06:** In `StorageManager.save_stream_artifact()`, deduplicate only `screenshots` and `screencast` subdirectories when `self.cfg.enable_dedup` is `True`, using independent per-subdir SHA-256 maps so `screenshots/` and `screencast/` never cross-reference each other.
- **D-07:** Before returning a cached dedup target path (for either `resources/` or `screenshots/` / `screencast/`), verify the referenced file still exists on disk (`os.path.isfile(...)`); if missing, write the new file atomically and update the dedup map so manifests never dangle.
- **D-08:** Keep `screenshots.jsonl` and `screencast.jsonl` manifest rows schema-compatible — do not add a `deduplicated` boolean field to manifest rows; return full logical `bytes_written=len(raw_bytes)` and `sha256=digest` on `StorageWriteResult` for every dedup hit.

### Metrics & Stats Semantics (`DED-03`)
- **D-09:** Keep `stats["bytes_saved"]` counting logical response bytes (unchanged); report physical disk bytes avoided solely in `runtime_metrics["dedup_bytes_saved"]`.
- **D-10:** Track `dedup_hits` and `dedup_bytes_saved` directly on `StorageManager` (guarded by `self.lock`) and always inject both flat integer keys (defaulting to `0`, even when `enable_dedup=False` or zero hits occur) into `session.json["runtime_metrics"]` inside `write_session_info()`. Do not add a per-subdir breakdown dict.

### Operator Toggle Surface
- **D-11:** Keep `enable_dedup: bool = True` config-only in Phase 14 — do not expand scope to add `--no-dedup` to `record_cli.py` or a checkbox in `gui.py`'s `Options…` modal.

### Agent's Discretion
- Helper decomposition inside `StorageManager` (e.g., private `_dedup_resources: Dict[str, str]` and `_dedup_stream_artifacts: Dict[str, Dict[str, str]]` plus a small `_resolve_dedup_hit(...)` helper) so `save_resource()` and `save_stream_artifact()` share clean, Windows-safe, lock-protected logic.
- Exact test cases in `recorder_tests/test_deduplication.py` covering `DED-01`, `DED-02`, `DED-03`, `enable_dedup=False`, missing-file recovery, 0-byte dedup, cross-extension `ResourceRecord.extension` preservation, `replay/loader.py`, and `har_exporter.py`.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & Roadmap
- `.planning/REQUIREMENTS.md` — `DED-01`, `DED-02`, `DED-03`
- `.planning/ROADMAP.md` — Phase 14 goal and success criteria

### Core Implementation & Tests
- `config.py` — `AppConfig` dataclass (add `enable_dedup: bool = True`)
- `storage.py` — `StorageManager.save_resource()`, `save_stream_artifact()`, `_update_stats()`, `write_session_info()`
- `persistence_worker.py` — `stage_resource` task handling (`ResourceRecord.extension`) and `stream_artifact` task handling
- `replay/loader.py` — `RecordingLoader.load_body()`, `load_response_body()` (read-only compatibility check)
- `har_exporter.py` — `build_har_dict()`, `export_capture_to_har()` (read-only compatibility check)
- `recorder_tests/test_config_honesty.py` — `_EXPECTED_COMMITTED_FIELDS` and `len(field_names)` assertion

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `_write_bytes_atomic_chunked(filepath, data)` in `storage.py` already computes streaming SHA-256 and writes via `.tmp` + `os.replace()`.
- `sanitize_filename_component()` and `_sanitize_extension()` in `resource_classifier.py` preserve Windows path safety.
- `RecordingLoader.load_body()` in `replay/loader.py` is completely stateless and verifies `sha256` and `size` on each call — shared `resources/` paths already work cleanly without changing `replay/loader.py` or `har_exporter.py`.

### Established Patterns
- `StorageManager` guards mutable state and file writes with `threading.RLock()` (`self.lock`).
- `PersistenceWorker._execute_task()` for `stage_resource` builds `ResourceRecord` from `StorageWriteResult` (`res.path`, `res.bytes_written`, `res.sha256`). Currently line 429 derives `saved_ext = os.path.splitext(res.path)[1] or ".bin"`, which must be updated per **D-03** to preserve `_sanitize_extension(ext) or saved_ext`.
- `write_session_info()` writes `session.json` atomically via `.tmp` + `os.replace()` under `self.lock`.
- `test_config_honesty.py` enforces exact `AppConfig` field inventory (`len(field_names) in (36, 38)`). Adding `enable_dedup` shifts this to `(37, 39)` and requires adding `"enable_dedup"` to `_EXPECTED_COMMITTED_FIELDS`.

### Integration Points
- `storage.py`: `StorageManager.__init__`, `save_resource()`, `save_stream_artifact()`, `write_session_info()`.
- `persistence_worker.py`: `_execute_task()` `stage_resource` branch (line ~429).
- `config.py`: `AppConfig`.
- `recorder_tests/test_config_honesty.py`: `_EXPECTED_COMMITTED_FIELDS` and `test_dead_flags_removed_and_all_fields_accounted()`.
- Note for `save_resource()` hashing order: compute SHA-256 before writing when `self.cfg.enable_dedup` is `True` (so cache hits skip all disk I/O including `.tmp` creation); if miss or stale entry, call `_write_bytes_atomic_chunked()`.

</code_context>

<specifics>
## Specific Ideas

- Never modify `gcode` / `gemini_code/` / `pyproject.toml`.
- Keep full unredacted capture untouched.
- Compute `enable_dedup` from `self.cfg.enable_dedup` (instance config, never global `config` singleton).
- Ensure `dedup_hits` and `dedup_bytes_saved` cannot be overwritten by `PersistenceWorker`'s `update_runtime_metrics()` call (injecting them in `write_session_info()` right after copying `self.runtime_metrics` guarantees this).

</specifics>

<deferred>
## Deferred Ideas

- Deduplicating `request_bodies/` and `websocket/` payloads by SHA-256.
- Deduplicating `indexeddb/` stream artifacts by SHA-256.
- Exposing `--no-dedup` on `record_cli.py` and an `enable_dedup` checkbox in `gui.py`'s `Options…` modal.

</deferred>

---

*Phase: 14-Content-Addressed Deduplication*
*Context gathered: 2026-12-24*
