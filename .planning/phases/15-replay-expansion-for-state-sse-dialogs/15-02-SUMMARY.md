---
phase: 15-replay-expansion-for-state-sse-dialogs
plan: "02"
subsystem: replay-tests
tags: [replay, tests, integration, chromium, storage-seeding, sse, dialogs, honesty, cli]
requires:
  - "15-01"
provides:
  - recorder_tests/test_replay_expansion.py (15 unit tests + 4 real-Chromium offline integration tests)
  - Rule 1 fix in replay/state.py (DialogReplayer ReplayWarning/ReplayFatal message kwarg collision)
affects:
  - recorder_tests/test_replay_expansion.py
  - replay/state.py
tech-stack:
  added: []
  patterns:
    - Real storage_probes.py web_storage.jsonl fixture schema (localStorage/sessionStorage, None skipped, mismatched schema rejected)
    - Subclassed _WaitingReplaySession waiting deterministically on async EventSource/dialog JS sentinels before _shutdown()
    - Ephemeral 127.0.0.1:0 _RawTcpListener asserting tcp_connections == 0 across all live Chromium tests
key-files:
  created:
    - recorder_tests/test_replay_expansion.py
  modified:
    - replay/state.py
key-decisions:
  - "Keep D-12 exact in DialogReplayer: unexpected extra live dialog in non-strict mode emits ReplayWarning (verdict PASS, zero fatal_mismatches), while unresolved error/unknown_open_at_close dialogs emit UnsupportedReplayFeature (verdict PARTIAL in non-strict, FAIL in strict) per D-16."
  - "Use synchronous XMLHttpRequest to /events inside the combined replay_cli exit-code test fixture so SSE consumption completes deterministically before domcontentloaded without altering ReplaySession."
status: complete
actuals:
  tasks: 2
  commits: 3
  plan_head_before: e7bb47da61acef3fe6f638258222d9a044638c79
  plan_head_after: f355dd9342cc5309cf079dbade632664f5bb46d8
completed: 2026-12-24
---

# Phase 15 Plan 02: Replay Expansion Tests & Verification Summary

**Comprehensive unit and real-Chromium offline integration suite (`19 passed in 13.73s`, `tcp_connections == 0`) covering `RPL-08`..`RPL-11` and `D-01`..`D-17`, plus a Rule 1 fix for a `message=` kwarg collision in `DialogReplayer`.**

## Tasks Completed

| Task | Name | Commit | Files |
| ---- | ---- | ------ | ----- |
| Fix (Rule 1) | Rename `message=` kwarg to `dialog_message=` in `DialogReplayer.handle_dialog()` | `ed80a4e` | `replay/state.py` |
| 1 | Add unit tests for `replay/state.py`, honesty matrix, and `replay_cli` flags | `c9e43d3` | `recorder_tests/test_replay_expansion.py` |
| 2 | Add real-Chromium offline integration tests (`tcp_connections == 0`) and run full suite | `f355dd9` | `recorder_tests/test_replay_expansion.py` |

## What Was Built

- **`recorder_tests/test_replay_expansion.py`** (new, LF, 19 tests total):
  - **Unit tests (15, `@pytest.mark.unit`):**
    - `test_replay_session_and_cli_default_off_and_flag_forwarding` (`D-01`)
    - `test_select_earliest_storage_snapshots_schema_and_edge_cases` (`D-02`, `D-05`, `D-14`): real `{"localStorage": {...}, "sessionStorage": {...}}` schema, skipping `None` values, rejecting `{"local": ...}` mismatched keys, ignoring earlier mutations and later snapshots, preserving unredacted values, tracking `truncated_origins`
    - `test_storage_mutations_only_or_mismatched_keys_stay_unsupported` (`D-02`, `D-14`)
    - `test_build_storage_init_script_escaping_and_proto_safety` (`T-15-01`): `</script>` / `<` / `>` / `&` Unicode escaping, `Object.prototype.hasOwnProperty.call`, non-polluting `window.name` marker
    - `test_normalize_cookie_for_playwright_rules` (`D-04`, `D-05`)
    - `test_cookies_jsonl_remains_unsupported_even_with_seed_storage` (`D-04`, `D-14`)
    - `test_partition_sse_events_strict_integer_sequence` (`D-06`, `D-09`)
    - `test_synthesize_sse_body_framing_and_crlf_stripping` (`D-07`, `T-15-02`)
    - `test_network_interceptor_sse_synthesis_precedence_and_post_fulfill` (`D-07`, `D-08`, `D-15`): failed `route.fulfill()` leaves sequence unconsumed; successful fulfill overrides saved `resource` body and `status=None` -> `200`, replaces case-variant headers, warns on `truncated: true`
    - `test_network_interceptor_sse_status_fallback` (parametrized: `200->200`, `201->201`, `204->200`, `500->200`)
    - `test_dialog_replayer_fifo_unredacted_errors_unexpected_and_closed` (`D-10`..`D-13`, `D-16`, `T-15-04`)
    - `test_honesty_matrix_all_unreplayed_streams_stay_unsupported` (`D-14`..`D-17`, `RPL-11`)
  - **Real-Chromium offline integration tests (4, `@pytest.mark.integration`, `tcp_connections == 0`):**
    - `test_seed_storage_and_cookies_once_per_origin_offline` (`RPL-08`)
    - `test_replay_sse_live_eventsource_offline_zero_tcp` (`RPL-09`)
    - `test_replay_dialogs_deterministic_offline` (`RPL-10`): includes exact assertions for matched `alert`/`confirm`/`prompt`, unexpected extra live dialog (strict `FAIL`, non-strict `PASS` with `ReplayWarning` per `D-12`), unconsumed dialog (`count == 1`), and `error`/`unknown_open_at_close` (strict `FAIL`, non-strict `PARTIAL`)
    - `test_replay_cli_expansion_exit_codes` (`D-01`, `RPL-11`): exit `1` default-off, exit `0` with `--seed-storage --replay-sse --replay-dialogs`

## Deviations from Plan

### Auto-fixed Issues

**1. [Rule 1 - Bug] Fixed `message=` keyword collision in `DialogReplayer.handle_dialog()`**
- **Found during:** Task 1 (`test_dialog_replayer_fifo_unredacted_errors_unexpected_and_closed`)
- **Issue:** `replay/state.py` called `ReplayWarning(msg, dialog_type=dtype, message=message, ...)` and `ReplayFatal(msg, dialog_type=dtype, message=message, ...)`, but `ReplayWarning.__init__(self, message: str, **ctx)` and `ReplayFatal.__init__(self, message: str, **ctx)` accept `message` as their first positional parameter. Passing `message=` as a keyword raised `TypeError: got multiple values for keyword argument 'message'`, which was swallowed by `except Exception` and downgraded into a generic `"Failed to handle live dialog"` fatal (losing the intended `ReplayWarning` and unresolved/unexpected error diagnostics).
- **Fix:** Renamed the context kwarg to `dialog_message=message` in all four calls inside `DialogReplayer.handle_dialog()`, and added regression assertions confirming `"Failed to handle live dialog"` is absent and `ctx["dialog_message"]` is preserved.
- **Files modified:** `replay/state.py`, `recorder_tests/test_replay_expansion.py`
- **Commit:** `ed80a4e`

### Plan-Text Clarification

- In `test_replay_dialogs_deterministic_offline` subtest (a), `15-02-PLAN.md` loosely described non-strict unexpected extra live dialog as `PARTIAL with ReplayWarning`. Locked decision `D-12` in `15-CONTEXT.md` explicitly specifies emitting `ReplayFatal` in strict mode or `ReplayWarning` in non-strict mode (without `UnsupportedReplayFeature`), so `ReplayResult.verdict` is `PASS` with `fatal_mismatches == []` and the `ReplayWarning` recorded. `replay/state.py` was left unchanged per `D-12`, and the test asserts that exact contract (while subtest (c) explicitly verifies non-strict `PARTIAL` for `error` / `unknown_open_at_close` dialogs per `D-16`).

## Verification Output

- **Task 1 (`pytest -c pytest-recorder.ini recorder_tests/test_replay_expansion.py -m unit -q`):** `15 passed in 0.90s`
- **Task 2 (`pytest -c pytest-recorder.ini recorder_tests/test_replay_expansion.py -q`):** `19 passed in 13.73s`
- **Full suite (`pytest -c pytest-recorder.ini -q`):** `1 failed, 521 passed, 1 skipped in 171.23s (0:02:51)`
  - Skipped: `recorder_tests/test_gui_async_ux.py:340` (`Tk display unavailable` / `init.tcl`)
  - Transient flake observed in unrelated file: `recorder_tests/test_stop_snapshots_and_cli.py::test_stop_time_final_snapshot_captures_late_storage_and_cookie` (no stop snapshot within `0.25s` under heavy suite load). Re-run in isolation passed immediately: `1 passed in 3.71s`. Not modified (out of scope).
- **Line endings:** `replay/state.py` = LF, `recorder_tests/test_replay_expansion.py` = LF.

## Known Stubs

None.

## Self-Check: PASSED

- Files verified on disk: `recorder_tests/test_replay_expansion.py` (LF), `replay/state.py` (LF).
- Commits verified in history: `ed80a4e`, `c9e43d3`, `f355dd9` (3 commits over `e7bb47da61acef3fe6f638258222d9a044638c79..f355dd9342cc5309cf079dbade632664f5bb46d8`).
- Protected/unrelated files untouched (`replay/network.py`, `replay/session.py`, `replay_cli.py`, `gcode`, `gemini_code/`, `pyproject.toml`, `README.md`, `SKILL.md`, `ROADMAP.md`, `REQUIREMENTS.md`, `STATE.md`, `state.json`).
