---
phase: 01
reviewed: 2026-12-23T05:56:00Z
depth: standard
files_reviewed: 17
files_reviewed_list:
  - models.py
  - resource_classifier.py
  - storage.py
  - network_recorder.py
  - browser_manager.py
  - record_cli.py
  - gui.py
  - requirements-dev.txt
  - pytest-recorder.ini
  - recorder_tests/conftest.py
  - recorder_tests/test_capture_lifecycle.py
  - recorder_tests/test_correlation_integrity.py
  - recorder_tests/test_harness_smoke.py
  - recorder_tests/test_record_cli_contract.py
  - recorder_tests/test_resource_classifier.py
  - recorder_tests/test_storage_contract.py
  - test_recorder_unit.py
findings:
  critical: 1
  warning: 9
  info: 10
  total: 20
status: issues_found
---

# Phase 01: Code Review Report

**Reviewed:** 2026-12-23T05:56:00Z
**Depth:** standard
**Git Range:** `49609b6..ed21365`
**Files Reviewed:** 17
**Status:** issues_found

## Summary

Standard-depth adversarial review of Phase 01 (`49609b6..ed21365`) covering schema v2 contracts, Windows path/extension sanitization, exclusive session storage and sticky errors, `CaptureState` lifecycle gating, timing-fingerprint correlation / `AMBIGUOUS_COLLISION` / `failure_group_id` / `BodyStatus` / `post_data_sha256`, `record_cli.py`, `gui.py`, and the isolated pytest harness.

Note: `~/.gemini/antigravity/gsd-core/references/necessity-review.md` was unreadable (`file does not exist`), so `necessity:` classification is omitted from frontmatter.

**What held up well:**
- Lock ordering is acyclic (`NetworkRecorder.lock` -> `StorageManager.lock` and `NetworkRecorder.lock` -> `FrameRegistry.lock`); no reverse edges exist.
- `response.body()` reads in `_finalize_response_body()` execute strictly off-lock.
- `CaptureState` transitions, `prepare_next_session()` preserving `FrameRegistry`, `WeakKeyDictionary` identity tracking, and `finalize_capture_session()` teardown ordering (`begin_drain` -> `wait_for_inflight` -> `stop`/`join` -> `seal_and_flush` -> `storage.finalize`) are sound.
- `StorageManager` uses exclusive session directory (`exist_ok=False` with `%f` + 8-hex UUID) and exclusive manifest creation (`open(..., "x")`). Sticky required write errors are properly preserved across later healthy writes and policy skips (`exceeded max_resource_size`).
- `_sanitize_extension()` strictly allowlists `^\.[a-z0-9]{1,9}$` without `.strip()`, rejecting CRLF, whitespace, ADS colons, traversal, and overlong extensions.
- `record_cli.py` validates `--duration` (`-1`, `nan`, `inf`, `-inf` -> exit `2`, empty stdout, no directories created), surfaces required storage failures as exit `3` with empty stdout, and `browser_manager.py` has zero `print()` calls.
- `AMBIGUOUS_COLLISION` preserves candidate CDP records without cross-wiring, `post_data_sha256` hashes exact raw `post_data_buffer` bytes, and `_assign_failure_group()` pairs opposite-source failures 1:1 symmetrically with ambiguity detection.

**Key concerns:** 1 critical false-success exit path in `record_cli.py` on mid-recording browser crashes, and 9 warnings spanning state-gate TOCTOU races, Playwright IPC under `NetworkRecorder.lock`, finalized `PENDING` `body_status` values, GUI error-message clobbering / teardown ordering, cross-page `FrameRegistry` corruption, and sanitized path collisions / trailing-dot truncation.

## Narrative Findings (AI reviewer)

## Critical Issues

### CR-01: Mid-recording browser `ERROR` exits `0` with `session_status: "OK"`

**File:** `record_cli.py:155-194`
**Issue:** If the browser reaches `READY` and subsequently emits `STATE == "ERROR"` during the `--duration` loop (lines 161-163), `record_cli.py` prints the error to stderr and breaks out of the loop while leaving `browser_failed = False`. `finalize_capture_session()` is then called with `startup_failed=False` (writing `session_status: "OK"`), `storage.capture_dir` is printed to stdout, and `main()` returns `0`. Automated agents trusting exit code `0` and `session_status: "OK"` silently accept a crashed/truncated capture, contradicting the core truthfulness contract and the module docstring (`1 Browser or startup failure`).
**Fix:**
```python
    runtime_browser_error = False
    ...
                    if state == "ERROR":
                        runtime_browser_error = True
                        print(f"ERROR: {msg.get('error') or 'Browser error during recording'}", file=sys.stderr)
                        break
    ...
    if browser_failed or runtime_browser_error:
        return 1
```
Also pass a distinct status override (e.g., `FAILED_RUNTIME` or `FAILED_BROWSER` if not already `FAILED_STARTUP` / `FAILED_STORAGE`) into storage finalization so `session.json` records the crash truthfully.

## Warnings

### WR-01: TOCTOU race between `can_admit_new()` and `with self.lock:` in admission handlers

**File:** `network_recorder.py:552-575, 824-885, 1448-1455, 1467-1479, 1507-1565`
**Issue:** `attach_cdp_request()`, `handle_request()`, `attach_cdp_websocket()`, `attach_cdp_websocket_handshake()`, and `attach_cdp_websocket_frame()` check `if not self.can_admit_new(): return` outside `self.lock`, then acquire `self.lock` later without re-checking `self._state == CaptureState.RECORDING`. In `handle_request()`, disk I/O (`save_request_body`) happens in between. If `begin_drain()` or `seal_and_flush()` runs on the GUI/CLI thread during that gap, `handle_request()` can write a body file into a draining/sealed session and insert a new entry into `self.pending_pw` *after* `seal_and_flush()` already cleared it. In `attach_cdp_websocket_frame()`, a late frame slips in during `DRAINING` because `ws_state` is still present in `active_websockets`.
**Fix:** Re-check `if self._state != CaptureState.RECORDING: return` inside `with self.lock:` in each handler before mutating `pending_cdp`, `pending_pw`, `active_websockets`, or emitting `GUIEvent`/`ws_state` writes (and in `handle_request`, consider checking state under lock before invoking `save_request_body`, then re-checking under lock before assigning `self.pending_pw[pw_id]`).

### WR-02: Playwright IPC calls executed while holding `NetworkRecorder.lock` (and split lock window in `handle_response`)

**File:** `network_recorder.py:926-991, 1031-1189, 1222-1350`
**Issue:** Inside `with self.lock:`, `handle_request_finished()` calls `request.response()` (lines 1100, 1181), `resp.headers`, and `request.timing`; `handle_request_failed()` calls `request.timing`, `request.post_data`, `request.post_data_buffer`, and `request.headers`. In Playwright's Sync API, these calls can perform IPC with the browser driver, risking stalls of the GUI/CLI thread calling `state`, `begin_drain()`, `wait_for_inflight()`, or `seal_and_flush()`. Additionally, `handle_response()` releases `self.lock` after detecting `AMBIGUOUS` (line 926) and re-acquires it at line 973 to stash `pw_rec.ambiguous_collision = True` and response metadata; a concurrent `seal_and_flush()` or `handle_page_close()` can discard `pw_rec` in between.
**Fix:** Extract `response.request.timing`, `request.timing`, `request.headers`, and `request.post_data` / `post_data_buffer` before acquiring `self.lock` (or release the lock around `request.response()`), and stash unmatched response metadata / `ambiguous_collision` inside the same `with self.lock:` block in `handle_response()`.

### WR-03: Finalized failed and incomplete transactions leave `body_status` as `"PENDING"`

**File:** `network_recorder.py:378-445, 502-509, 756-782, 1310-1370`
**Issue:** `seal_and_flush()` (active, CDP-only, and PW-only orphans), `handle_page_close()`, `attach_cdp_loading_finished()`, and `handle_request_failed()` finalize transactions with `completed=True, finalized=True` without updating `txn.body_status` from its default `BodyStatus.PENDING.value`. Downstream v2 consumers see finalized records claiming their body read is still pending.
**Fix:** Before calling `finalize_transaction()` / `_finalize_txn()` in those paths, set `body_status = BodyStatus.NOT_APPLICABLE.value` (for failures where no response body is expected) or `BodyStatus.UNAVAILABLE.value` (for incomplete orphans where a response may have been in flight) whenever `txn.body_status == BodyStatus.PENDING.value`.

### WR-04: `gui.py` storage error message is overwritten within 50ms by `poll_queues()`

**File:** `gui.py:212-218, 291-302` (interaction with `network_recorder.py:456`)
**Issue:** `stop_recording()` writes `Storage error: ...` to `self.lbl_stats` when `res.ok` is `False` (line 217). However, `seal_and_flush()` always puts `{"type": "COMPLETED"}` onto `self.gui_queue` (`network_recorder.py:456`). On the very next 50ms `poll_queues()` tick, `self.gui_queue.get_nowait()` pops that dict, `handle_gui_event()` returns early, `updates` is incremented to `1`, and `finally: if updates > 0 and self.storage: self.update_stats()` immediately overwrites `self.lbl_stats` with normal counters — completely hiding the storage error from the operator.
**Fix:** Only call `self.update_stats()` when at least one non-dict transaction event was processed *and* no storage error is active (or append/preserve `self._last_error` in `update_stats()` and update `self.lbl_browser_status` to reflect storage failure).

### WR-05: `gui.py` `new_session()` uses wrong teardown order and drops `SessionFinalizeResult`

**File:** `gui.py:222-231`
**Issue:** `wait_and_restart()` calls `self.recorder.stop_recording()` *before* `self.browser_manager.stop()` and `join(timeout=3)`. That calls `seal_and_flush()` and clears `recorded_hosts` (and calls `storage.finalize()`) before `BrowserManager.run()`'s `finally` block can run `main_chrome` cookie scoping and set `final_cookies`. It also discards the returned `SessionFinalizeResult` (silently ignoring storage errors) and accesses `self.recorder` / `self.browser_manager` from a background thread without synchronization.
**Fix:** Capture local references to `(recorder, browser_manager, storage)` on the GUI thread, pass them to `finalize_capture_session(recorder, browser_manager, storage, stop_browser=True, join_timeout=3.0)` in the worker thread, and marshal any `not result.ok` error back to the GUI thread via `self.root.after(0, ...)`.

### WR-06: `BrowserManager._handle_navigation_event()` can corrupt `primary_page.main_frame` mapping

**File:** `browser_manager.py:696-698`
**Issue:** `target_page = self.pages_by_id.get(page_id) or self.primary_page` falls back to `self.primary_page` if `page_id` has already been popped from `self.pages_by_id` (e.g., a queued `Page.frameNavigated` command for a closed secondary tab). The subsequent `self.recorder.frame_registry.map_frame(target_page.main_frame, frame_id)` overwrites the live primary page's CDP `frame_id` with the dead page's `frame_id`.
**Fix:**
```python
        target_page = self.pages_by_id.get(page_id)
        if is_main and target_page and not target_page.is_closed():
            self.recorder.frame_registry.map_frame(target_page.main_frame, frame_id)
```

### WR-07: `StorageManager.save_dom_snapshot()` can overwrite files when sanitized IDs collide

**File:** `storage.py:203-233`
**Issue:** `self.dom_sequence` is keyed on the raw `(page_id, frame_id)` tuple (lines 203-207), whereas the output directory uses `(safe_page_id, safe_frame_id)` from `sanitize_filename_component()` (lines 222-226). Two distinct raw IDs that sanitize identically (e.g., `"a:b"` and `"a/b"`, `"CON"` and `"_CON"`, or two strings >80 characters sharing a prefix) both receive `snapshot_id = "000001"` and silently overwrite `000001.html` (and share `000001.html.tmp`).
**Fix:** Key `self.dom_sequence` by `(safe_page_id, safe_frame_id)` (or incorporate a short SHA-256 hash suffix when `sanitize_filename_component()` alters or truncates the input).

### WR-08: `sanitize_filename_component()` can return a trailing dot after `[:max_len]` truncation

**File:** `resource_classifier.py:26-37`
**Issue:** `cleaned = cleaned.strip(" .")` runs *before* `return cleaned[:max_len]`. An input such as `"a" * 79 + ".txt"` with `max_len=80` truncates to `"a" * 79 + "."`. Windows Win32 APIs silently strip trailing dots/spaces from path components, which can cause manifest path mismatches (`FileNotFoundError`) or directory collisions.
**Fix:**
```python
    cleaned = cleaned[:max_len].strip(" .")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned
```

### WR-09: `gui.py` does not catch `OSError` from `StorageManager(...)` and can overwrite browser errors during `STATE == "ERROR"`

**File:** `gui.py:197, 205, 273-277`
**Issue:** Unlike `record_cli.py`, `gui.py` calls `StorageManager(base_dir)` in `launch_browser()` (line 197) and `StorageManager(self.dir_var.get())` in `start_recording()` (line 205) without catching `OSError`. An unwritable or invalid directory raises an unhandled Tkinter callback exception, leaving `btn_launch`/`cmb_mode` disabled (line 197) or recording buttons inconsistent. In addition, on `STATE == "ERROR"` (lines 273-277), `self.stop_recording()` is called immediately after setting `self._last_error`; if finalization also fails, it overwrites the original browser error message.
**Fix:** Wrap both `StorageManager(...)` calls in `try ... except OSError as exc:` and show an error message while resetting UI button states. In `STATE == "ERROR"`, append storage errors to `self._last_error` rather than overwriting it.

## Info

### IN-01: `record_cli.py` sets `extension_path=None` against `str` annotation
**File:** `record_cli.py:75, 84`
**Issue:** `AppConfig.extension_path` is typed as `str` (`config.py:131`) and defaults to `""`, but `record_cli.py` assigns `None`.
**Fix:** Use `extension_path=""`.

### IN-02: `record_cli.py` omits `storage_errors` on stderr when `browser_failed` is `True`
**File:** `record_cli.py:182-190`
**Issue:** When `browser_failed` is `True`, `main()` returns `1` immediately without printing `finalize_result.storage_errors` if finalization also failed.
**Fix:** Print any `finalize_result.storage_errors` to stderr before returning `1`.

### IN-03: Double-counting of `fingerprint_collisions`
**File:** `network_recorder.py:625, 807`
**Issue:** `self.counters["fingerprint_collisions"]` is incremented once in `attach_cdp_response()` when a duplicate fingerprint is registered, and again in `_match_cdp_by_fingerprint()` when ambiguous matches are encountered.
**Fix:** Increment at only one site (or split into `fp_duplicate_registrations` and `ambiguous_matches`).

### IN-04: `handle_request_failed()` Path 3 skips saving binary `post_data_buffer`
**File:** `network_recorder.py:1324-1330`
**Issue:** When `pw_rec is None` and `self.cfg.save_request_bodies` is `True`, `handle_request_failed()` computes `post_data_sha256` from `_extract_post_data_bytes()` without calling `self.storage.save_request_body()`, unlike `handle_request()`.
**Fix:** Save raw binary request bodies via `self.storage.save_request_body()` when `post_data` is absent and `raw_post` is non-empty.

### IN-05: Unsynchronized snapshot of `self.recorder.recorded_hosts` in `BrowserManager.run()`
**File:** `browser_manager.py:517`
**Issue:** `recorded_hosts = set(getattr(self.recorder, "recorded_hosts", set()))` copies the set without holding `self.recorder.lock`.
**Fix:** Wrap the snapshot in `with self.recorder.lock:`.

### IN-06: Remaining global `config` singleton reads in `browser_manager.py`
**File:** `browser_manager.py:124, 193, 199-215, 219, 223, 621, 641, 687`
**Issue:** Several launch and CDP-attach checks still read global `config` instead of `self.cfg` (explicitly deferred to Phase 4 / REC-13 and mitigated by mirroring in `record_cli.py`).
**Fix:** Track under Phase 4 (REC-13) to replace remaining `config.*` reads with `self.cfg.*`.

### IN-07: Summary write error omitted from `session.json`
**File:** `storage.py:754-760`
**Issue:** `StorageManager.finalize()` calls `write_session_info()` before `_write_session_summary()`, so a non-required summary write failure appears in `SessionFinalizeResult.storage_errors` but not in `session.json["storage_errors"]`.
**Fix:** Acceptable while `_write_session_summary()` is non-required; document or invoke summary write before `write_session_info()` if parity is desired.

### IN-08: Duplicate `handle_response()` calls for an already-correlated `pw_id`
**File:** `network_recorder.py:887-995`
**Issue:** If `handle_response()` were ever invoked twice for the same `pw_id`, `pw_peek` would be `None` and a second fingerprint match could overwrite `self.pw_to_active[pw_id]` and orphan the first entry in `self.active_transactions`.
**Fix:** Short-circuit in `handle_response()` when `pw_id in self.pw_to_active`.

### IN-09: Unguarded `int(record.snapshot_id)` in `save_dom_snapshot()`
**File:** `storage.py:213`
**Issue:** `seq = int(record.snapshot_id)` runs outside the `try/except` block; a malformed non-numeric `snapshot_id` raises `ValueError` instead of returning `StorageWriteResult(ok=False, ...)`.
**Fix:** Validate/convert `snapshot_id` inside `try/except ValueError` and record a required write failure result.

### IN-10: `gui.py` reads `storage.stats` unlocked and runs `stop_recording()` drain on UI thread
**File:** `gui.py:212-218, 349-355`
**Issue:** `update_stats()` reads `self.storage.stats` without `self.storage.lock`, and `stop_recording()` runs `wait_for_inflight()` (up to 5s) synchronously on the Tkinter event loop.
**Fix:** Snapshot `stats` under `self.storage.lock`, and consider running drain off the UI thread if responsiveness during stop becomes important.

---

_Reviewed: 2026-12-23T05:56:00Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: standard_
