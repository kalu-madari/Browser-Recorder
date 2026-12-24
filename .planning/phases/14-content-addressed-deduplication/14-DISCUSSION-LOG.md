# Phase 14: Content-Addressed Deduplication - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-24
**Phase:** 14-Content-Addressed Deduplication
**Areas discussed:** Dedup key & extension/empty-body handling, Stream artifact scope & missing-file recovery, Metrics & stats semantics, Operator toggle surface

---

## Dedup key & extension/empty-body handling

### Q1: How should `resources/` response bodies be keyed for deduplication?

| Option | Description | Selected |
|--------|-------------|----------|
| Key by sha256 only | Max disk savings; reuse the first saved file path regardless of extension (`replay/network.py` uses Content-Type headers, not file extensions) | ✓ |
| Key by `(sha256, safe_ext)` | Keeps resource file extensions matching each response and stats buckets exact, slightly less dedup | |
| You decide | Agent discretion | |

**User's choice:** Key by sha256 only (recommended).

### Q2: When a response reuses an earlier file with a different extension, what should `ResourceRecord.extension` record?

| Option | Description | Selected |
|--------|-------------|----------|
| Keep caller's sanitized ext on `ResourceRecord` | File on disk stays the first saved path, while `ResourceRecord.extension` and stats buckets reflect the actual response type | ✓ |
| Derive `ResourceRecord.extension` from `res.path` | No change to `persistence_worker.py`; stats buckets count by the first-seen file's extension | |
| You decide | Agent discretion | |

**User's choice:** Keep caller's sanitized ext on `ResourceRecord` (recommended).

### Q3: How should 0-byte response bodies be handled by deduplication?

| Option | Description | Selected |
|--------|-------------|----------|
| Deduplicate 0-byte bodies too | Avoids creating dozens of empty files on disk; increments `dedup_hits` by 1 and `dedup_bytes_saved` by 0 | ✓ |
| Skip dedup for 0-byte bodies | Only deduplicate `len(body) > 0` so `dedup_hits` always corresponds to non-zero bytes saved | |
| You decide | Agent discretion | |

**User's choice:** Deduplicate 0-byte bodies too (recommended).

### Q4: Should Phase 14 keep dedup limited to `resources/`, `screenshots/`, and `screencast/`?

| Option | Description | Selected |
|--------|-------------|----------|
| Stick strictly to `resources/`, `screenshots/`, and `screencast/` | Per `DED-01` and `DED-02`; note `request_bodies/` and `websocket/` dedup as deferred ideas | ✓ |
| Also deduplicate `request_bodies/` and `websocket/` payloads | Expands scope beyond `DED-01..02` | |
| You decide | Agent discretion | |

**User's choice:** Stick strictly to `resources/`, `screenshots/`, and `screencast/` (recommended).

---

## Stream artifact scope & missing-file recovery

### Q1: Which stream artifact subdirectories should `save_stream_artifact()` deduplicate?

| Option | Description | Selected |
|--------|-------------|----------|
| Strictly `screenshots/` and `screencast/` per-subdir | Exact `DED-02` scope; leave `indexeddb/` untouched for now | ✓ |
| Enable per-subdir dedup for all `save_stream_artifact()` subdirs | Includes `indexeddb/` | |
| You decide | Agent discretion | |

**User's choice:** Strictly `screenshots/` and `screencast/` per-subdir (recommended).

### Q2: Before returning a cached dedup path, should `StorageManager` verify the file still exists on disk?

| Option | Description | Selected |
|--------|-------------|----------|
| Verify target file still exists on disk | If missing, write the new file atomically and update the dedup map so manifests never dangle | ✓ |
| Trust the in-memory dedup map without `stat()`ing disk | Marginally faster, risks dangling manifest refs if removed externally | |
| You decide | Agent discretion | |

**User's choice:** Verify target file still exists on disk (recommended).

### Q3: When a screenshot or screencast frame hits dedup, should manifest rows stay schema-compatible or gain a `deduplicated` flag?

| Option | Description | Selected |
|--------|-------------|----------|
| Reuse existing path seamlessly, no schema break | Keep `screenshots.jsonl` / `screencast.jsonl` fields compatible and track hits/bytes in `StorageManager` counters only | ✓ |
| Add a `deduplicated: true` boolean field | Extra field on manifest rows | |
| You decide | Agent discretion | |

**User's choice:** Reuse existing path seamlessly, no schema break (recommended).

### Q4: Should `screenshots/` and `screencast/` have isolated per-subdir dedup maps?

| Option | Description | Selected |
|--------|-------------|----------|
| Separate per-subdir maps + full `bytes_written` and `sha256` on hit | `screenshots != screencast`; callers see truthful logical artifact size and hash | ✓ |
| Share one dedup map across `screenshots/` and `screencast/` | Cross-references allowed | |
| You decide | Agent discretion | |

**User's choice:** Separate per-subdir maps + full `bytes_written` and `sha256` on hit (recommended).

---

## Metrics & stats semantics

### Q1: What should `stats["bytes_saved"]` count when deduplication is enabled?

| Option | Description | Selected |
|--------|-------------|----------|
| Keep `stats["bytes_saved"]` as logical response bytes | Existing stats dashboards stay consistent while `runtime_metrics["dedup_bytes_saved"]` reports disk bytes avoided | ✓ |
| Change `stats["bytes_saved"]` to physical bytes written | Breaks existing logical-size expectations | |
| You decide | Agent discretion | |

**User's choice:** Keep `stats["bytes_saved"]` as logical response bytes (recommended).

### Q2: Should `session.json["runtime_metrics"]` always include `dedup_hits` and `dedup_bytes_saved`?

| Option | Description | Selected |
|--------|-------------|----------|
| Always export `dedup_hits` and `dedup_bytes_saved` (defaulting to `0`) | Deterministic schema for tools/tests even when `enable_dedup=False` or zero hits occur | ✓ |
| Only include when `dedup_hits > 0` or `enable_dedup=True` | Conditional keys | |
| You decide | Agent discretion | |

**User's choice:** Always export `dedup_hits` and `dedup_bytes_saved` (recommended).

### Q3: Where should `dedup_hits` and `dedup_bytes_saved` be owned and merged into `session.json`?

| Option | Description | Selected |
|--------|-------------|----------|
| Track directly on `StorageManager` under `self.lock` and inject in `write_session_info()` | Truthful for both direct and worker-driven captures | ✓ |
| Track in `PersistenceWorker` only and merge via `get_metrics()` | Misses direct `StorageManager` callers | |
| You decide | Agent discretion | |

**User's choice:** Track directly on `StorageManager` under `self.lock` and inject in `write_session_info()` (recommended).

### Q4: Should `runtime_metrics` keep flat `dedup_hits` / `dedup_bytes_saved` totals or add a per-directory breakdown?

| Option | Description | Selected |
|--------|-------------|----------|
| Flat `dedup_hits` and `dedup_bytes_saved` ints only | Matches `DED-03` verbatim with minimal surface area | ✓ |
| Also include a `dedup_by_dir` dict | Per-subdir breakdown alongside totals | |
| You decide | Agent discretion | |

**User's choice:** Flat `dedup_hits` and `dedup_bytes_saved` ints only (recommended).

---

## Operator toggle surface

### Q1: Should `enable_dedup` stay config-only in Phase 14, or also be exposed in CLI/GUI?

| Option | Description | Selected |
|--------|-------------|----------|
| Keep `enable_dedup: bool = True` in `AppConfig` only | Minimal scope matching `DED-01..03`; defer CLI/GUI checkboxes as polish | ✓ |
| Also add `--no-dedup` to `record_cli.py` and GUI `Options…` checkbox | Expands Phase 14 into CLI and GUI | |
| Add `--no-dedup` to `record_cli.py` only | Leaves `gui.py` untouched | |

**User's choice:** Keep `enable_dedup: bool = True` in `AppConfig` only (recommended).

---

## the agent's Discretion

- Private helper structure inside `StorageManager` for shared dedup resolution and disk-existence verification.
- Exact test suite layout in `recorder_tests/test_deduplication.py`.

## Deferred Ideas

- Deduplicating `request_bodies/` and `websocket/` payloads by SHA-256.
- Deduplicating `indexeddb/` stream artifacts by SHA-256.
- Exposing `--no-dedup` on `record_cli.py` and an `enable_dedup` checkbox in `gui.py`'s `Options…` modal.
