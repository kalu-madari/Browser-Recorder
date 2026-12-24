# Phase 6: Schema v3 Foundation & Replay Compatibility - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Establish the `SCHEMA_VERSION = 3` contract (`models.py`, `storage.py`, `replay/loader.py`), explicit `session.json` capability reporting and truthful replay verdict classification for v2.0 streams (`replay/session.py`), and generic bounded `PersistenceWorker` helpers (`persistence_worker.py`) so Phases 7–11 plug in new capture streams consistently without breaking v1/v2 replay compatibility.

</domain>

<decisions>
## Implementation Decisions

### Schema Version & Replay Compatibility (`SCH-01`)
- **D-01:** Bump `SCHEMA_VERSION = 3` in `models.py` so all new captures emit `schema_version: 3` in `session.json` and manifests. — **Reversibility:** costly — downstream Phases 7–11 and tests depend on `SCHEMA_VERSION = 3` as the canonical capture format.
- **D-02:** Keep `validate_schema_version()` accepting integers `1..SCHEMA_VERSION` (`1`, `2`, `3`): missing `schema_version` remains legacy `v1` with warning, `v2` and `v3` load cleanly without warning, and bool/non-int/out-of-range values raise `ValueError`.

### Replay Verdict Policy for New v2.0 Streams (`SCH-02`)
- **D-03:** Use a split replay classification policy for non-empty v2.0 streams in `ReplaySession._load_recording()`:
  - **Observational streams** (`console.jsonl`, `timing.jsonl`, `screenshots.jsonl`) emit informational `ReplayWarning` entries (listed in `ReplayResult.warnings`) and do **not** fail strict HTTP replay.
  - **Behavioral / network / state streams** (`sse.jsonl`, `webrtc.jsonl`, `messaging.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl`, `cache_storage.jsonl`, `cookies.jsonl`, `dialogs.jsonl`, plus recorded `workers` capability/entries when present) emit `UnsupportedReplayFeature` under the same strict/non-strict honesty policy as v1.0 `websocket`/`interactions`/`mutations`/`downloads`.
- **D-04:** Emit explicit capability entries in `session.json["capabilities"]` for every v2.0 stream category (initially marked `"not_implemented"` or `"disabled"` until Phases 7–11 implement and enable them) so `session.json` stays truthful at every commit.

### Storage Layout & Lazy Creation (`SCH-03`)
- **D-05:** Create every new v2.0 JSONL manifest (`console.jsonl`, `dialogs.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl`, `cache_storage.jsonl`, `cookies.jsonl`, `sse.jsonl`, `messaging.jsonl`, `webrtc.jsonl`, `screenshots.jsonl`, `timing.jsonl`) and asset subdirectory (`indexeddb/`, `screenshots/`) **lazily on first write** — matching v1.0's `downloads.jsonl` pattern.

### PersistenceWorker Extension & Backpressure (`SCH-03`)
- **D-06:** Add two generic `WriteTask` kinds to `persistence_worker.py` rather than one kind per stream:
  - `"stream_jsonl"`: `(stream_name: str, filename: str, record_dict: dict)`
  - `"stream_artifact"`: `(stream_name: str, subdir: str, artifact_name: str, raw_bytes: bytes, manifest_filename: str, record_dict: dict, path_field: str)`
  with per-task `required: bool` passed by the caller so core HTTP `manifest.jsonl` / `resources/` writes remain protected.
- **D-07:** Track per-stream drop counters (`dropped_stream_events: Dict[str, int]`) in `PersistenceWorker` and export them into `session.json` `runtime_metrics`, dropping non-required v2.0 events cleanly under queue pressure (item/byte budgets) without flipping `has_required_write_failure`.
- **D-08:** Preserve the existing `PersistenceWorker` lock-ordering invariant (never hold `_cond` while calling any `StorageManager` method) and reuse `StorageManager._record_write_result()` so required stream write failures propagate to `SessionFinalizeResult` and CLI exit code `3`.

### Agent's Discretion
- Exact helper method names on `StorageManager` (e.g., `append_stream_jsonl()`, `save_stream_artifact()`) and `RecordingLoader` (`iter_optional_stream()`).
- Exact `AppConfig` default names for any generic stream caps added in Phase 6 (keeping per-feature caps in the phase that introduces each feature).
- Whether existing v1.0 tests asserting literal `schema_version == 2` are updated to compare against `SCHEMA_VERSION` alongside dedicated `v1`, `v2`, and `v3` compatibility tests.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Project & Milestone Specs
- `.planning/PROJECT.md` — v2.0 goals, constraints, repo boundaries (`gcode` isolation, full unredacted capture)
- `.planning/REQUIREMENTS.md` — `SCH-01`, `SCH-02`, `SCH-03` requirement definitions
- `.planning/ROADMAP.md` — Phase 6 scope, success criteria, and downstream Phase 7–11 dependencies

### Core Implementation Files
- `models.py` — `SCHEMA_VERSION`, `validate_schema_version()`, `StorageWriteResult`, `SessionFinalizeResult`
- `storage.py` — `StorageManager.init_files()`, `self.capabilities`, `_get_append_handle()`, `_record_write_result()`, `write_session_info()`
- `persistence_worker.py` — `WriteTask`, `SubmitResult`, `PersistenceWorker.submit()`, `_execute_task()`, drop metrics
- `replay/loader.py` — `_stream_jsonl()`, `RecordingLoader.session_info()`, `resolve_path()`, `iter_*()` optional manifest readers
- `replay/session.py` — `ReplaySession._load_recording()`, `_warn()`, `_unsupported()`, `ReplayResult`

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `models.validate_schema_version(session_data)` — already parameterized by `1..SCHEMA_VERSION`; bumping `SCHEMA_VERSION` to `3` automatically accepts `v1`/`v2`/`v3` while rejecting `> 3`.
- `StorageManager._get_append_handle(path)` & `_discard_handle(path)` — lazy file-handle management ready for generic `append_stream_jsonl()`.
- `StorageManager._record_write_result()` — centralized sticky error tracking (`storage_errors`, `has_required_write_failure`, `required_failure_count`).
- `replay/loader.py` `_stream_jsonl(path, label=..., on_truncation=...)` — handles blank lines and truncated EOF tails cleanly; ready for a shared `iter_optional_jsonl(filename, label=...)` helper.
- `replay/session.py` `_count_optional(iterator)` — streaming constant-memory counter for optional manifests.

### Established Patterns
- Lazy manifest creation (`downloads.jsonl` in v1.0) avoids empty clutter files in capture dirs.
- Path sanitization (`storage.sanitize_filename_component()` + `replay/loader.py` `resolve_path()`) enforces Windows path safety for all artifact subdirs/filenames.
- All Playwright/recording tests run strictly via `pytest -c pytest-recorder.ini` (never bare `pytest`).

### Integration Points
- `PersistenceWorker._execute_task()` handles new `"stream_jsonl"` and `"stream_artifact"` kinds (causal artifact-before-manifest write order, mirroring `"ws_frame"` and `"stage_resource"`).
- `ReplaySession._load_recording()` streams each optional v2.0 manifest once and routes non-empty counts to `_warn()` (observational) or `_unsupported()` (behavioral/network/state).
- `StorageManager.write_session_info()` persists `capabilities` and `runtime_metrics` (including `dropped_stream_events`).

</code_context>

<specifics>
## Specific Ideas

- Keep the generic `stream_artifact` write strictly causal (artifact written and validated before its manifest JSONL row is appended; if the artifact fails, clear the path field rather than writing a dangling pointer — matching Phase 3's `ws_frame` / `request_body` atomicity contract).

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within Phase 6 scope. Actual stream producers belong to Phases 7–11.

</deferred>

---

*Phase: 06-Schema v3 Foundation & Replay Compatibility*
*Context gathered: 2026-12-24*
