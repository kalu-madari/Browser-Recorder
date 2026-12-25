---
status: testing
phase: 22-cli-parity-har-polish-docs-sync-regression-suite
source: [22-VERIFICATION.md]
started: 2026-12-25T17:04:00Z
updated: 2026-12-25T17:04:00Z
---

## Current Test

number: 1
name: Repeated record_cli.main() Directory Uniqueness (22-01 backstop #1 partial)
expected: |
  Two sequential record_cli.main() invocations using the same --output-dir create two distinct YYYY-MM-DD_HH-MM-SS_ffffff_<hex8> capture subdirectories via os.makedirs(..., exist_ok=False) without overwriting prior captures.
awaiting: user response

## Tests

### 1. Repeated record_cli.main() Directory Uniqueness (22-01 backstop #1 partial)
expected: Two sequential record_cli.main() invocations using the same --output-dir create two distinct YYYY-MM-DD_HH-MM-SS_ffffff_<hex8> capture subdirectories via os.makedirs(..., exist_ok=False) without overwriting prior captures.
result: [pending]

### 2. Parallel record_cli.py Isolation & KeyboardInterrupt Teardown (22-01 backstop #2)
expected: Concurrent record_cli.py processes share zero mutable global config.config state and write to distinct session folders; pressing Ctrl-C (KeyboardInterrupt) after READY runs snapshot_final_state -> begin_drain -> wait_for_inflight -> bm.stop()/join() -> finalize_capture_session (skipping snapshot_final_state/wait_for_inflight if interrupted before READY).
result: [pending]

### 3. Parallel export_capture_to_har() Callers (22-02 backstop #1 partial)
expected: Concurrent calls to export_capture_to_har(capture_dir, out_a) and export_capture_to_har(capture_dir, out_b) complete cleanly with zero cross-talk, valid identical HAR JSON in both files, no leftover .tmp files, and unchanged source capture SHA-256.
result: [pending]

## Summary

total: 3
passed: 0
issues: 0
pending: 3
skipped: 0
blocked: 0

## Gaps
