---
phase: 01
source: 01-REVIEW.md
updated: 2026-12-23T06:17:30Z
open: 10
fixed: 10
skipped: 0
deferred: 0
total: 20
---

# Phase 01: Code Review Disposition

Tracks triage status for every finding reported in [01-REVIEW.md](01-REVIEW.md).

| ID | Severity | Disposition | Source |
|----|----------|-------------|--------|
| CR-01 | critical | fixed | 01-REVIEW-FIX.md (`f59f9f9`): Mid-recording browser `ERROR` exits `1` with `FAILED_RUNTIME` |
| WR-01 | warning | fixed | 01-REVIEW-FIX.md (`d488a7e`): Re-check `CaptureState.RECORDING` under lock in admission handlers |
| WR-02 | warning | fixed | 01-REVIEW-FIX.md (`6a751c1`): Move Playwright IPC off-lock and unify `handle_response` lock window |
| WR-03 | warning | fixed | 01-REVIEW-FIX.md (`0a4481e`): Set terminal `body_status` on failed and incomplete transactions |
| WR-04 | warning | fixed | 01-REVIEW-FIX.md (`fa9977e`): Prevent `poll_queues()` from overwriting GUI storage errors |
| WR-05 | warning | fixed | 01-REVIEW-FIX.md (`b62a038`): Use `finalize_capture_session` teardown order in `gui.new_session` |
| WR-06 | warning | fixed | 01-REVIEW-FIX.md (`122ac05`): Avoid corrupting `primary_page` frame mapping on stale `page_id` |
| WR-07 | warning | fixed | 01-REVIEW-FIX.md (`efa54ec`): Key `dom_sequence` by sanitized page and frame IDs |
| WR-08 | warning | fixed | 01-REVIEW-FIX.md (`f84a9af`): Strip trailing dots and spaces after truncation |
| WR-09 | warning | fixed | 01-REVIEW-FIX.md (`dd077b9`): Catch `OSError` from `StorageManager` and preserve browser errors |
| IN-01 | info | open | 01-REVIEW.md: `record_cli.py` sets `extension_path=None` against `str` annotation (`record_cli.py:75, 84`) |
| IN-02 | info | open | 01-REVIEW.md: `record_cli.py` omits `storage_errors` on stderr when `browser_failed` is `True` (`record_cli.py:182-190`) |
| IN-03 | info | open | 01-REVIEW.md: Double-counting of `fingerprint_collisions` (`network_recorder.py:625, 807`) |
| IN-04 | info | open | 01-REVIEW.md: `handle_request_failed()` Path 3 skips saving binary `post_data_buffer` (`network_recorder.py:1324-1330`) |
| IN-05 | info | open | 01-REVIEW.md: Unsynchronized snapshot of `self.recorder.recorded_hosts` (`browser_manager.py:517`) |
| IN-06 | info | open | 01-REVIEW.md: Remaining global `config` singleton reads in `browser_manager.py` (deferred to Phase 4 / REC-13) |
| IN-07 | info | open | 01-REVIEW.md: Summary write error omitted from `session.json` (`storage.py:754-760`) |
| IN-08 | info | open | 01-REVIEW.md: Duplicate `handle_response()` calls for already-correlated `pw_id` (`network_recorder.py:887-995`) |
| IN-09 | info | open | 01-REVIEW.md: Unguarded `int(record.snapshot_id)` in `save_dom_snapshot()` (`storage.py:213`) |
| IN-10 | info | open | 01-REVIEW.md: `gui.py` reads `storage.stats` unlocked and runs `stop_recording()` drain on UI thread (`gui.py:212-218, 349-355`) |
