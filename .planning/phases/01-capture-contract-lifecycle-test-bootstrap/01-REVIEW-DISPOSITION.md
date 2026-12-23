---
phase: 01
source: 01-REVIEW.md
review_commit: 9f985e5
updated: 2026-12-23T06:53:30Z
open: 9
fixed: 4
skipped: 0
deferred: 0
total: 13
---

# Phase 01: Code Review Disposition

Tracks triage status for every finding reported in the current [01-REVIEW.md](01-REVIEW.md) (`9f985e5`).

*(Prior review cycle at `0a2850d` had 19 fixed and 1 deferred (`IN-06`: remaining global `config` reads in `browser_manager.py` -> Phase 4 / `REC-13`); off-UI-thread `stop_recording()` drain in `gui.py` also remains deferred. See git history at `98b4812`.)*

| ID | Severity | Disposition | Source |
|----|----------|-------------|--------|
| WR-01 | warning | fixed | 01-REVIEW-FIX.md (`55bb9ad`): Use `finalize_capture_session` teardown order in `gui.on_closing()` |
| WR-02 | warning | fixed | 01-REVIEW-FIX.md (`0d45078`): Separate state/event queues and drain trailing `STATE=ERROR` in `record_cli.py` |
| WR-03 | warning | fixed | 01-REVIEW-FIX.md (`3cf42c4`): Add `new_session` re-entrancy guard and safe teardown UI handling in `gui.py` |
| WR-04 | warning | fixed | 01-REVIEW-FIX.md (`4c445d6`): Persist fallback POST bodies only after admission on Path 2/3 |
| IN-01 | info | open | 01-REVIEW.md: `save_dom_snapshot()` `int(snapshot_id)` guard accepts negative, zero, and whitespace strings (`storage.py:222-232`) |
| IN-02 | info | open | 01-REVIEW.md: `attach_cdp_response()` does not deduplicate identical `request_id` or skip unknown `request_id` (`network_recorder.py:816-820`) |
| IN-03 | info | open | 01-REVIEW.md: `IN-08` duplicate-response guard does not cover `pw_id`s already popped by `handle_request_finished()` (`network_recorder.py:956`) |
| IN-04 | info | open | 01-REVIEW.md: `handle_request_failed()` re-reads `request.failure` during navigation-failure bookkeeping (`network_recorder.py:1488`) |
| IN-05 | info | open | 01-REVIEW.md: `gui.launch_browser()` drains `gui_msg_queue` but not `gui_queue` (`gui.py:186-190`) |
| IN-06 | info | open | 01-REVIEW.md: TOCTOU window between state/finalized checks and off-lock binary file writes (`network_recorder.py:735, 856-858, 1306-1311, 1625-1628`) |
| IN-07 | info | open | 01-REVIEW.md: Minor regression-test setup and coverage gaps (`test_capture_lifecycle.py`, `test_correlation_integrity.py`, `test_record_cli_contract.py`) |
| IN-08 | info | open | 01-REVIEW.md: Unsynchronized `storage.final_cookies` write and `interaction_counter` increment (`browser_manager.py:521, 532, 1003`) |
| IN-09 | info | open | 01-REVIEW.md: `_write_session_summary()` omits `Media:` line despite counting `media` in `total_saved` (`storage.py:814-825`) |
