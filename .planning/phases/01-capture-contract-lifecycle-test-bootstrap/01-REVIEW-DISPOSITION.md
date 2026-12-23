---
phase: 01
source: 01-REVIEW.md
updated: 2026-12-23T05:56:30Z
open: 20
fixed: 0
skipped: 0
deferred: 0
total: 20
---

# Phase 01: Code Review Disposition

Tracks triage status for every finding reported in [01-REVIEW.md](01-REVIEW.md).

| ID | Severity | Disposition | Source |
|----|----------|-------------|--------|
| CR-01 | critical | open | 01-REVIEW.md: Mid-recording browser `ERROR` exits `0` with `session_status: "OK"` (`record_cli.py:155-194`) |
| WR-01 | warning | open | 01-REVIEW.md: TOCTOU race between `can_admit_new()` and `with self.lock:` in admission handlers (`network_recorder.py`) |
| WR-02 | warning | open | 01-REVIEW.md: Playwright IPC calls under `NetworkRecorder.lock` and split lock window in `handle_response` (`network_recorder.py`) |
| WR-03 | warning | open | 01-REVIEW.md: Finalized failed and incomplete transactions leave `body_status` as `"PENDING"` (`network_recorder.py`) |
| WR-04 | warning | open | 01-REVIEW.md: `gui.py` storage error message overwritten within 50ms by `poll_queues()` (`gui.py:212-218, 291-302`) |
| WR-05 | warning | open | 01-REVIEW.md: `gui.py` `new_session()` teardown order clears `recorded_hosts` before `bm.stop()/join()` (`gui.py:222-231`) |
| WR-06 | warning | open | 01-REVIEW.md: `BrowserManager._handle_navigation_event()` fallback to `primary_page` (`browser_manager.py:696-698`) |
| WR-07 | warning | open | 01-REVIEW.md: `save_dom_snapshot()` keys `dom_sequence` on raw IDs instead of sanitized IDs (`storage.py:203-233`) |
| WR-08 | warning | open | 01-REVIEW.md: `sanitize_filename_component()` strips trailing spaces/dots before `[:max_len]` (`resource_classifier.py:26-37`) |
| WR-09 | warning | open | 01-REVIEW.md: `gui.py` unhandled `OSError` from `StorageManager(...)` and error clobbering (`gui.py:197, 205, 273-277`) |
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
