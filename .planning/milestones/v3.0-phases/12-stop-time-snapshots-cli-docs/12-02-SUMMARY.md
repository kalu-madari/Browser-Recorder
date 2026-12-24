---
phase: 12-stop-time-snapshots-cli-docs
plan: 02
status: complete
requirements: [DOC-05]
completed: 2026-12-24
---

# Summary: Phase 12-02 — Documentation Sync (`README.md`, `SKILL.md`)

## Completed Work
- Updated `README.md` and `SKILL.md` to `schema_version: 3` (noting `v1`/`v2` replay compatibility).
- Documented all v2.0 lazy manifests and subdirs (`console.jsonl`, `dialogs.jsonl`, `web_storage.jsonl`, `indexeddb.jsonl`/`indexeddb/`, `cache_storage.jsonl`, `cookies.jsonl`, `sse.jsonl`, `workers.jsonl`, `messaging.jsonl`, `webrtc.jsonl`, `screenshots.jsonl`/`screenshots/`, `timing.jsonl`), `session.json["environment"]`, `session.json["pages"]`, and `tls_security_details`.
- Documented `export_har_cli.py` and all new `record_cli.py` flags while keeping `test_phase5_repo_gates.py` exit-code section checks intact (used `HAR exit codes:` in `README.md`).
- Preserved unredacted data policy, `main_chrome_cdp` notes, and Cookie-Editor GPL-3.0 provenance.

## Verification
- Verified in `task-831` (`test_phase5_repo_gates.py` green) and `test_docs_synced_to_schema_v3`: **490/490 passing**.
