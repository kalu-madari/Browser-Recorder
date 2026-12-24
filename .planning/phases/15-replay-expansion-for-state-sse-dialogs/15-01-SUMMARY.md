---
phase: 15-replay-expansion-for-state-sse-dialogs
plan: "01"
subsystem: replay
tags: [replay, storage-seeding, cookies, sse, dialogs, strict-mock-mode, cli]
requires: []
provides:
  - replay/state.py (select_earliest_storage_snapshots, build_storage_init_script, normalize_cookie_for_playwright, partition_sse_events, synthesize_sse_body, DialogReplayer)
  - NetworkInterceptor optional sse_events/on_warning kwargs and consumed_sse_sequences property
  - ReplaySession opt-in seed_storage/replay_sse/replay_dialogs kwargs, _seed_initial_state(), _on_dialog(), _finalize_expansion_honesty()
  - replay_cli.py --seed-storage, --replay-sse, --replay-dialogs flags (default False)
affects:
  - replay/state.py
  - replay/network.py
  - replay/session.py
  - replay_cli.py
tech-stack:
  added: []
  patterns:
    - Opt-in keyword-only replay expansion flags defaulting to False
    - Non-polluting window.name marker guard for once-per-origin storage seeding
    - Post-dispatch SSE sequence consumption strictly after confirmed route.fulfill()
    - Post-shutdown honesty accounting via _finalize_expansion_honesty()
key-files:
  created:
    - replay/state.py
  modified:
    - replay/network.py
    - replay/session.py
    - replay_cli.py
key-decisions:
  - "Consume real web_storage.jsonl schema storages={'localStorage': {...}, 'sessionStorage': {...}}, skipping None values and ignoring empty/mismatched snapshots."
  - "Attach page.on('dialog', self._on_dialog) only inside context.on('page', ...) so every page gets exactly one listener."
  - "Evaluate sse_rows strictly by integer transaction_sequence before _validate_status(status) so valid-2xx-else-200 fallback works even when recorded status is None or non-100..599."
  - "Use window.name marker __BR_SEEDED_ORIGINS__:[...]:END_BR__ to preserve localStorage.length/Object.keys(localStorage) exactness while keeping unrelated window.name text intact."
status: complete
actuals:
  tasks: 3
  commits: 3
  plan_head_before: a5489ce13b479b36ecbfa0538d287eba6e75e82f
  plan_head_after: e7bb47da61acef3fe6f638258222d9a044638c79
completed: 2026-12-24
---

# Phase 15 Plan 01: Replay Expansion for State, SSE & Dialogs Summary

**Opt-in Strict Mock Mode replay expansion (`--seed-storage`, `--replay-sse`, `--replay-dialogs`) implemented across `replay/state.py`, `replay/network.py`, `replay/session.py`, and `replay_cli.py` with stdlib-only helpers and post-shutdown honesty accounting.**

## Tasks Completed

| Task | Name | Commit | Files |
| ---- | ---- | ------ | ----- |
| 1 | Create `replay/state.py` helpers and wire `--seed-storage` tracer path through `ReplaySession` | `ed489fe` | `replay/state.py`, `replay/session.py` |
| 2 | Wire opt-in SSE synthesis into `NetworkInterceptor` and `ReplaySession` (`--replay-sse`) | `8625102` | `replay/network.py`, `replay/session.py` |
| 3 | Wire `--replay-dialogs`, post-run honesty checks, and `replay_cli.py` flags | `e7bb47d` | `replay/session.py`, `replay_cli.py` |

## What Was Built

- **`replay/state.py`** (new, stdlib-only, LF):
  - `select_earliest_storage_snapshots(records)`: selects earliest seedable `kind == "snapshot"` per origin using `storages: {"localStorage": {...}, "sessionStorage": {...}}`, skips `None` values, keeps full unredacted values, tracks `truncated_origins` and `total_rows`.
  - `build_storage_init_script(snapshots)`: JSON-escapes `<`, `>`, `&` as `\u003c`, `\u003e`, `\u0026`, checks origin via `Object.prototype.hasOwnProperty.call`, guards same-origin iframes, and tracks seeded origins via a non-polluting `__BR_SEEDED_ORIGINS__:[...]:END_BR__` segment in `window.name`.
  - `normalize_cookie_for_playwright(cookie)`: preserves full unredacted `name`/`value`, allowlists Playwright fields, prefers `domain` + `path` over `url`, normalizes `sameSite` (`no_restriction`/`none` -> `None`), strips Chromium-only extras.
  - `partition_sse_events(records)`: groups rows strictly by integer (non-bool) `transaction_sequence` and counts uncorrelated rows separately.
  - `synthesize_sse_body(events)`: emits W3C `text/event-stream` wire bytes with CR/LF stripped from `id:` and `event:`, omits `event:` when empty or `"message"`, normalizes and splits multi-line `data:` lines, terminates frames with `\n\n`, and returns `(payload_bytes, any_truncated)`.
  - `DialogReplayer`: FIFO queues keyed by `(type.lower(), message)`, accepts prompts with unredacted `user_input`, dismisses `dismissed`/`error`/`unknown_open_at_close`/unrecognized/unexpected dialogs safely inside `try/except Exception`, emits warnings/fatals per `strict`, and exposes `unconsumed_count`/`unresolved_count`/`total_loaded`.
- **`replay/network.py`** (LF):
  - Added optional `sse_events` and `on_warning` constructor kwargs (default `None`) and `consumed_sse_sequences` property.
  - Evaluates `sse_rows` strictly by integer `transaction_sequence` before `_validate_status(status)`.
  - Overrides saved `resource` body when correlated SSE rows exist, enforces `Content-Type: text/event-stream; charset=utf-8` and `Cache-Control: no-cache`, uses recorded 2xx (excluding 204) else `200`, marks sequence consumed strictly after confirmed `route.fulfill()`, and emits `ReplayWarning` for truncated SSE streams.
- **`replay/session.py`** (LF):
  - Added keyword-only `seed_storage=False`, `replay_sse=False`, `replay_dialogs=False` kwargs.
  - Added `_seed_initial_state()` before navigation (warns on truncated storage snapshots and skipped/failed cookies; clears `"web storage"` only when >=1 snapshot was seeded; keeps `"live cookie changes"` and all non-opted-in streams unsupported).
  - Attaches `page.on("dialog", self._on_dialog)` strictly inside `context.on("page", ...)` when `replay_dialogs=True`.
  - Added `_finalize_expansion_honesty()` called after `finally: self._shutdown()` to report exact uncorrelated SSE, unconsumed SSE sequence, unconsumed dialog, and unresolved dialog counts.
- **`replay_cli.py`** (LF):
  - Added `--seed-storage`, `--replay-sse`, and `--replay-dialogs` flags (`default=False`), documented them in module docstring, and forwarded them to `ReplaySession`.

## Verification Output

- **Task 1 smoke check + compat suite:**
  - Inline helper assertions (`select_earliest_storage_snapshots`, `build_storage_init_script`, `normalize_cookie_for_playwright`, `synthesize_sse_body`): `OK`
  - `pytest -c pytest-recorder.ini recorder_tests/test_replay_v3_compat.py -q`: `16 passed in 0.50s`
  - End-to-end tracer run (`ReplaySession(d, seed_storage=True, strict=True)`): `TRACER OK` (`fulfilled: 1`, `web storage` cleared, `live cookie changes` kept, truncated snapshot warning and invalid cookie warning emitted)
- **Task 2 suite:**
  - `pytest -c pytest-recorder.ini recorder_tests/test_replay_matcher_network.py recorder_tests/test_replay_isolation.py -q`: `40 passed in 6.10s`
- **Task 3 CLI check + gate suites:**
  - `replay_cli.py --help` flag assertion + LF line-ending check across all 4 files: `OK`
  - `pytest -c pytest-recorder.ini recorder_tests/test_replay_v3_compat.py recorder_tests/test_replay_foundation_ported.py recorder_tests/test_phase5_repo_gates.py -q`: `63 passed in 7.23s`

## Deviations from Plan

None - plan executed as written.

## Known Stubs

None.

## Self-Check: PASSED

- Files verified on disk: `replay/state.py`, `replay/network.py`, `replay/session.py`, `replay_cli.py` (all LF line endings, no CRLF).
- Commits verified in history: `ed489fe`, `8625102`, `e7bb47d` (3 commits over `a5489ce13b479b36ecbfa0538d287eba6e75e82f..e7bb47da61acef3fe6f638258222d9a044638c79`).
- Unrelated/protected files untouched (`gcode`, `gemini_code/`, `pyproject.toml`, `config.py`, `storage.py`, `browser_manager.py`, `gui.py`, `record_cli.py`, `README.md`, `SKILL.md`, `ROADMAP.md`, `REQUIREMENTS.md`, `STATE.md`).
