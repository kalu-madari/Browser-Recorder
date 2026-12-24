# Phase 6: Schema v3 Foundation & Replay Compatibility - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-24
**Phase:** 06-schema-v3-foundation-replay-compatibility
**Areas discussed:** Replay verdict policy for v2.0 streams, Manifest & directory creation strategy, PersistenceWorker task & backpressure design

---

## Replay Verdict Policy for New v2.0 Streams

| Option | Description | Selected |
|--------|-------------|----------|
| Split policy | Treat observational streams (console, timing, screenshots) as informational warnings; flag un-replayed behavioral/network streams (sse, webrtc, messaging, workers, storage, dialogs) as UnsupportedReplayFeature | ✓ |
| Strict on all | Treat every non-empty v2.0 stream as UnsupportedReplayFeature (same as mutations/interactions/downloads) | |
| Informational only | Report all new v2.0 streams as warnings in ReplayResult without failing strict HTTP replay | |

**User's choice:** Split policy (recommended)
**Notes:** Allows strict HTTP replay to keep passing when only observability streams were captured, while remaining honest about un-replayed behavioral/network/state streams.

---

## Manifest & Directory Creation Strategy

| Option | Description | Selected |
|--------|-------------|----------|
| Lazy creation | Create each v2.0 JSONL file and subdir (screenshots/, indexeddb/) only when the first record is written | ✓ |
| Eager creation | Pre-create all empty v2.0 JSONL files and subdirs at session start | |

**User's choice:** Lazy creation (recommended)
**Notes:** Matches existing `downloads.jsonl` convention and keeps capture directories free of empty unused files.

---

## PersistenceWorker Task & Backpressure Design

| Option | Description | Selected |
|--------|-------------|----------|
| Generic kinds + drop counters | Generic `stream_jsonl` / `stream_artifact` WriteTask kinds with per-stream `required` flags + drop counters on queue pressure (protecting core HTTP writes) | ✓ |
| Separate kind per stream | Separate WriteTask kind per v2.0 stream, all marked `required=True` | |

**User's choice:** Generic kinds + drop counters (recommended)
**Notes:** Keeps `PersistenceWorker` compact across Phases 7–11 and prevents high-volume observability streams from starving core HTTP capture.

---

## Agent's Discretion

- Exact helper method names on `StorageManager` and `RecordingLoader`.
- Updating literal `schema_version == 2` assertions in existing v1.0 tests to reference `SCHEMA_VERSION` alongside dedicated `v1`/`v2`/`v3` compatibility tests.

## Deferred Ideas

None — discussion stayed within Phase 6 scope.
