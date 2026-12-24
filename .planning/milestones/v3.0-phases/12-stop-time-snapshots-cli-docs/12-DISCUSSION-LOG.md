# Phase 12: Stop-Time Snapshots, CLI & Docs — Discussion Log

**Date:** 2026-12-24
**Mode:** Interactive discuss-phase

## Questions & Selections

### 1. Stop-Time Snapshots (`CLI-01`)
- **Options:** 3.0s bounded priority command (Recommended) / 5.0s with stderr warnings / Opt-in flag only
- **Selected:** `snapshot_final_state(timeout=3.0)` via `_priority_commands` before `begin_drain()` on the Playwright thread (Web Storage, IndexedDB, Cache Storage, Timing, Cookies diff), skipping silently when not `RECORDING` or unresponsive.

### 2. `record_cli.py` Flags & `--export-har` (`CLI-02`, `CLI-03`)
- **Options:** Mirror all AppConfig v2.0 fields + stdout-pure `--export-har` (Recommended) / Compact flag set
- **Selected:** Full v2.0 flags + `--no-*` toggles + `--export-har <path>` (stderr summary, exit `3` on HAR write failure, stdout remains capture dir only).

### 3. Documentation Sync (`DOC-05`)
- **Options:** Full v3 sync (Recommended) / Minimal changelog note
- **Selected:** Full v3 sync across `README.md` and `SKILL.md`.

## Deferred Ideas
None.
