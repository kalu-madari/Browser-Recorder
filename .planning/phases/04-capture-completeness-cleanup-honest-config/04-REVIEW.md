---
phase: 04-capture-completeness-cleanup-honest-config
reviewed: 2026-12-23T11:12:00Z
depth: deep
diff_range: 6cda1bc..HEAD
head_commit: 678689f
files_reviewed: 13
files_reviewed_list:
  - browser_manager.py
  - network_recorder.py
  - models.py
  - storage.py
  - persistence_worker.py
  - config.py
  - gui.py
  - record_cli.py
  - recorder_tests/test_dom_and_cleanup.py
  - recorder_tests/test_downloads_and_cdp_reconcile.py
  - recorder_tests/test_config_honesty.py
  - recorder_tests/test_record_cli_contract.py
  - recorder_tests/test_resource_bounds.py
findings:
  critical: 0
  high: 3
  medium: 7
  low: 6
  info: 5
  total: 21
status: issues_found
---

# Phase 04: Code Review Report

**Reviewed:** 2026-12-23T11:12:00Z
**Depth:** deep (cross-file concurrency, thread safety, lifecycle races, replay compatibility, config honesty, and edge-case tracing)
**Commit Range:** `6cda1bc..HEAD` (`678689f`) — committed `config.py` diff inspected separately from unstaged `main_chrome` WIP (`config.py` working-tree WIP excluded from Phase 4 regression findings)
**Files Reviewed:** 13 source/test files (3 `*-SUMMARY.md` artifacts excluded from source review)
**Status:** issues_found

## Summary

Phase 04 makes strong progress on capture completeness, frame cleanup, download persistence, CDP-only reconciliation, and `AppConfig` honesty:
- `BrowserManager.stop()` stays strictly off Playwright greenlets while `_on_page_close()` cancels active downloads on the Playwright thread.
- `PersistenceWorker` executes `download_finalize` strictly outside `PersistenceWorker._cond` and cleans up `.tmp` files on exceptions.
- `reconcile_cdp_only()` holds `NetworkRecorder.lock` only during inspection/removal and invokes `_finalize_txn()` outside the lock with `_inflight_submissions` accounting.
- `config.py` removes all 8 dead flags and documents full unredacted capture and `L-02` `post_data_sha256` behavior; `gui.py` and `record_cli.py` no longer mutate the global `config` singleton, and `AppGUI` / `BrowserManager` read injected `self.cfg`.
- Repo boundaries and full unredacted capture policy are intact.

However, deep adversarial review uncovered **0 critical**, **3 high**, **7 medium**, **6 low**, and **5 info** findings (21 total):
- **H-01**: Cross-session download corruption/leakage when `download.save_as()` outlives a Stop → Start Recording cycle (`self.recorder.submit_storage_task()` routes Session A's `temp_abs` to Session B's `PersistenceWorker` and `StorageManager`).
- **H-02**: Session 2+ in GUI `main_chrome` mode falsely writes `"capabilities": {"downloads": "supported"}` in `session.json` because `_connect_to_main_chrome()` only sets `unsupported_main_chrome_no_defaults` on Session 1's `StorageManager`.
- **H-03**: Premature `reconcile_cdp_only()` splits a single delayed HTTP transaction into duplicate `CDP_ONLY_UNCORRELATED` + `PLAYWRIGHT_ONLY` records that both enter Replay's `RequestMatcher._pool`.
- Plus medium issues around `_should_expect_body(method, None)` misclassifying unknown-status CDP-only responses as `NOT_APPLICABLE`, `handle_page_close()` / `seal_and_flush()` bypassing `_finalize_txn()`, queued navigation / in-flight DOM snapshots re-populating purged frame maps, `attach_cdp_response()` fingerprint leaks, `download.save_as()` head-of-line blocking and post-write size enforcement, main-world `window.__recorder_serializeDOM` trust, and `test_config_honesty.py` depending on unstaged `config.py` WIP.

## Verified Invariants

- **Playwright thread ownership (`browser_manager.py:1160-1167, 1291-1294`):** `download.cancel()` is invoked only inside `_on_page_close()` (Playwright thread), never inside `BrowserManager.stop()`.
- **Off-lock persistence & reconciliation (`persistence_worker.py:486-497`, `network_recorder.py:1364-1407`):** `download_finalize` runs outside `PersistenceWorker._cond`; `reconcile_cdp_only()` invokes `_finalize_txn()` outside `NetworkRecorder.lock` and decrements `_inflight_submissions` in `finally:`.
- **Monotonic clock consistency (`network_recorder.py:1430`, `browser_manager.py:803-807`):** Both `attach_cdp_loading_finished()` and the periodic `reconcile_cdp_only(now=now_mono)` call use `time.monotonic()`.
- **Download path sanitization (`storage.py:318-326`, `resource_classifier.py:15-39`):** `predict_download_path()` discards `suggested_filename`'s stem, validates extensions against `^\.[a-z0-9]{1,9}$` without `.strip()` (rejecting CRLF/whitespace/traversal), and sanitizes `dl_id` including Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9`).
- **Lazy `downloads.jsonl` (`storage.py:86-88, 104, 635-653`):** `downloads/` directory is created eagerly; `downloads.jsonl` is created lazily via `_get_append_handle()` on the first `save_download_record()`.
- **ASCII digit check in `DevToolsActivePort` (`browser_manager.py:40-44`):** `re.fullmatch(r"[0-9]+", port_str)` uses `[0-9]` (not `\d`), correctly rejecting non-ASCII digits such as `'١'`, `'９'`, and `'²'`, as well as `+`/`-` signs and ports outside `1..65535`.
- **Global `config` isolation (`browser_manager.py`, `network_recorder.py`, `storage.py`, `persistence_worker.py`, `gui.py`, `record_cli.py`):** Verified via repo-wide search that `config` is referenced only as an import and `__init__` fallback (`cfg if cfg is not None else config`); `record_cli.main()` and `AppGUI.__init__()` never mutate global `config`.
- **Repo boundary & unredacted capture (`git diff --name-only 6cda1bc..HEAD`, `config.py:22-25`, `browser_manager.py:173-179`):** Zero files touched in `gemini_code/`, `tests/`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `pyproject.toml`, or `requirements-gcode.txt`. `DOM_SERIALIZER_JS` preserves unredacted live form values including `input[type="password"]`.

## Narrative Findings (AI reviewer)

## High Severity Issues

### H-01: Cross-session download corruption/leakage when `download.save_as()` outlives a session

**File:** `browser_manager.py:1364-1464`, `network_recorder.py:851-897`
**Severity:** High
**Impact:** In GUI mode (or any caller reusing `BrowserManager` across Stop → Start Recording), `_handle_download()` captures Session A's `storage` and writes `temp_abs` inside Session A's `downloads/` directory. Because `download.save_as(temp_abs)` yields while downloading, the user can stop Session A (`finalize_capture_session()` seals Session A and drains Session A's worker) and start Session B (`prepare_next_session(new_storage)` replaces `self.recorder.storage` and `self.recorder.persistence_worker`). When `save_as()` later returns, lines `1429` (and `1418`, `1455`, `1478`) call `self.recorder.submit_storage_task(...)`, which dispatches `(record, temp_abs_in_Session_A, rel_path)` to **Session B's `PersistenceWorker`**. Session B then `os.replace()`s Session A's file into Session B's `downloads/` folder and appends Session A's record to Session B's `downloads.jsonl` (cross-session data corruption and false capture truthfulness; if `output_dir` changed across filesystems, `os.replace()` fails with `EXDEV`). Separately, on `stop_browser=True` when `join(timeout=10.0)` expires during a slow download, `seal_and_flush()` seals Session A before `save_as()` completes, so the in-flight download is later rejected with `CLOSED` and its temp file deleted.
**Fix:**
Capture the originating `storage` AND `worker` (or a monotonic `session_gen` token) before calling `download.save_as(temp_abs)`, and submit the finalization task strictly to the originating worker rather than `self.recorder.submit_storage_task()`:
```python
storage = getattr(self.recorder, "storage", None)
worker = getattr(self.recorder, "persistence_worker", None)
if storage is None or worker is None:
    return
# ... after download.save_as(temp_abs) ...
res = worker.submit(
    WriteTask(
        kind="download_finalize",
        payload=(record, temp_abs, rel_path),
        estimated_bytes=512,
        required=True,
        seq=seq,
    )
)
```
If `worker` is already closed, delete `temp_abs` cleanly and never fall through to a newer session's worker. Also consider tracking an active-download count on `NetworkRecorder` / `BrowserManager` or documenting the `join_timeout` behavior during stalled downloads.

### H-02: Session 2+ in GUI `main_chrome` mode falsely reports `capabilities.downloads == "supported"`

**File:** `browser_manager.py:503-508`, `storage.py:109-112`, `gui.py:369-378`
**Severity:** High
**Impact:** `StorageManager.__init__()` initializes `self.capabilities = {"downloads": "supported", "shadow_dom": "open_only"}`. `_connect_to_main_chrome()` overrides `"downloads"` to `"unsupported_main_chrome_no_defaults"` only once when the browser first attaches (Session 1). On Stop → Start Recording in GUI `main_chrome` mode, `gui.py:369` constructs a fresh `StorageManager`, and `_connect_to_main_chrome()` does not run again. Every subsequent session's `session.json` falsely claims `"downloads": "supported"` even though every download in that session is actually rejected with `UNSUPPORTED_CDP_MODE`.
**Fix:**
Store capability overrides on `BrowserManager` (or derive them from `self._cdp_attached`) and re-apply them whenever a new session starts or is prepared. For example, in `gui.py:376-378` right after `self.recorder.prepare_next_session(new_storage)`:
```python
if self.browser_manager is not None and getattr(self.browser_manager, "_cdp_attached", False):
    new_storage.set_capabilities({
        "downloads": "unsupported_main_chrome_no_defaults",
    })
```
Even better, expose a small helper `BrowserManager.apply_capabilities(storage)` invoked both in `_connect_to_main_chrome()` and on `start_recording()` / `prepare_next_session()` so CLI and GUI stay consistent.

### H-03: Premature `reconcile_cdp_only()` splits a single delayed request into duplicate `CDP_ONLY_UNCORRELATED` + `PLAYWRIGHT_ONLY` records in Replay's `_pool`

**File:** `network_recorder.py:1364-1407`, `browser_manager.py:804-809`, `replay/matcher.py:188-193`
**Severity:** High
**Impact:** If Playwright's `handle_response()` / `handle_request_finished()` is delayed past `cdp_only_grace_sec` (default `5.0s` — realistic under background tab throttling, heavy `DOM_SERIALIZER_JS` evaluation, or long `download.save_as()` stalls), `reconcile_cdp_only()` pops the `PendingCDPRecord` from `self.pending_cdp`, removes its timing fingerprint from `self.cdp_timing_fps`, and emits a `CDP_ONLY_UNCORRELATED` record with `error=None` and `body_status="UNAVAILABLE"`. When Playwright's callbacks later fire for that same request, `_match_cdp_by_fingerprint()` finds no CDP record and emits a second `PLAYWRIGHT_ONLY` transaction with the real body. Because `CDP_ONLY_UNCORRELATED` is not in `replay.matcher._FAILURE_STATES`, `RequestMatcher.load_transactions()` inserts **both** records into `self._pool`. Sorted by `sequence`, the bodyless `CDP_ONLY_UNCORRELATED` record (carrying the earlier CDP sequence) is matched first on replay FIFO instead of the real `PLAYWRIGHT_ONLY` response, causing false replay failures or wrong stats (`requests`/`responses` double-counted).
**Fix:**
Either:
1. Track reconciled CDP-only timing fingerprints / IDs in a bounded ring (or avoid reconciling a `PendingCDPRecord` while a matching `PendingPWRecord` with the same `(page_id, method, url)` is still alive in `self.pending_pw`!), so in-flight requests known to Playwright are never prematurely split into `CDP_ONLY_UNCORRELATED` + `PLAYWRIGHT_ONLY`.
2. Re-evaluate whether `CDP_ONLY_UNCORRELATED` with `body_status="UNAVAILABLE"` should be distinguished explicitly in `replay/matcher.py` (warning/skip or mismatch diagnostic instead of silent FIFO shadowing).

## Medium Severity Issues

### M-01: `_build_cdp_only_txn()` misclassifies unknown-status requests as `body_status="NOT_APPLICABLE"`

**File:** `network_recorder.py:118-125`, `network_recorder.py:1333-1337`
**Severity:** Medium
**Impact:** `_should_expect_body(method, status)` returns `False` when `status is None` (line `121`). If CDP emits `loadingFinished` for a `GET`/`POST` request whose `responseReceived` event was never observed (`cdp_rec.response_status is None`), `_build_cdp_only_txn()` assigns `body_status = "NOT_APPLICABLE"`, falsely asserting that no response body was expected rather than `"UNAVAILABLE"`.
**Fix:**
Check `cdp_rec.response_status is None` explicitly in `_build_cdp_only_txn()`:
```python
if (cdp_rec.method or "").upper() == "HEAD":
    body_status = BodyStatus.NOT_APPLICABLE.value
elif cdp_rec.response_status is None:
    body_status = BodyStatus.UNAVAILABLE.value
elif not _should_expect_body(cdp_rec.method, cdp_rec.response_status):
    body_status = BodyStatus.NOT_APPLICABLE.value
else:
    body_status = BodyStatus.UNAVAILABLE.value
```

### M-02: `handle_page_close()` and `seal_and_flush()` bypass `_finalize_txn()` for completed CDP-only transactions

**File:** `network_recorder.py:720-721`, `network_recorder.py:916-926`
**Severity:** Medium
**Impact:** Unlike `reconcile_cdp_only()` (which calls `self._finalize_txn(txn)`), both `seal_and_flush()` and `handle_page_close()` construct `_build_cdp_only_txn(cdp_rec, finalized=True)` and enqueue `WriteTask(kind="finalize_transaction", ...)` directly. As a result:
1. `self.recorded_hosts` is never updated with the host of completed CDP-only requests finalized on page close or seal — in `main_chrome` mode, cookies for those hosts are silently omitted from `session.json`'s `context_cookies`.
2. `handle_page_close()` emits no `GUIEvent(type="COMPLETED", ...)` for those transactions, so the GUI treeview omits them.
**Fix:**
Add the hostname of `txn.url` to `self.recorded_hosts` inside `handle_page_close()` and `seal_and_flush()` (under `self.lock`) for completed CDP-only records — and in `handle_page_close()`, emit the `COMPLETED` UI event off-lock (or route through a shared helper that updates `recorded_hosts` and queues both storage and UI events).

### M-03: Queued navigation events and in-flight `capture_frame_dom()` re-populate purged frame maps after page close / frame detach

**File:** `browser_manager.py:1084-1156`, `browser_manager.py:1184-1263`
**Severity:** Medium
**Impact:**
1. In `_handle_navigation_event()`, `target_page = self.pages_by_id.get(page_id)` (line `1092`) only guards `frame_registry.map_frame()`. If a navigation command was already in `command_queue` before `_on_page_close(page_id)` ran, draining it afterward still writes `self.frame_urls[frame_id]`, `self.latest_nav_id[frame_id]`, and `self._page_frame_ids[page_id]`. Because `_on_page_close()` will not fire again for that `page_id`, those entries leak for the lifetime of `BrowserManager`.
2. In `capture_frame_dom()`, `frame.evaluate(eval_js)` (line `1213`) yields the Playwright greenlet. If the page closes, the iframe detaches, or recording stops while JS evaluates, lines `1251-1260` still submit the snapshot and re-populate `self.latest_dom_id[f_id]` and `self._page_frame_ids[page_id]`.
**Fix:**
1. In `_handle_navigation_event()`, return early when `target_page is None or target_page.is_closed()` (before updating `frame_urls`, `latest_nav_id`, `_page_frame_ids`, or submitting a `navigation` task).
2. In `capture_frame_dom()`, immediately after `frame.evaluate(eval_js)` returns, re-check `self.running`, `self.recorder.can_admit_new()`, `page_id in self.pages_by_id`, and `not frame.is_detached()` before submitting the snapshot or mutating `latest_dom_id` / `_page_frame_ids`.

### M-04: `attach_cdp_response()` leaks stale `request_id` entries in `cdp_timing_fps` on duplicate response events with a new fingerprint

**File:** `network_recorder.py:1532-1538`, `network_recorder.py:1455`
**Severity:** Medium
**Impact:** When a second `Network.responseReceived` fires for the same `request_id` with a different timing fingerprint `fp2`, line `1538` overwrites `cdp_rec.fp = fp2` without removing `request_id` from `self.cdp_timing_fps[fp1]`. That leaves a dangling entry in `cdp_timing_fps` (and can trigger spurious `AMBIGUOUS` / `fp_duplicate_registrations` accounting). Similarly, `attach_cdp_loading_finished()` with `error` (line `1455`) pops `cdp_rec` from `self.pending_cdp` without calling `self._remove_cdp_fp_locked(cdp_rec)`.
**Fix:**
Call `self._remove_cdp_fp_locked(cdp_rec)` before reassigning `cdp_rec.fp = fp` in `attach_cdp_response()`, and immediately after popping `cdp_rec` in the error branch of `attach_cdp_loading_finished()`:
```python
if cdp_rec.fp and cdp_rec.fp != fp:
    self._remove_cdp_fp_locked(cdp_rec)
```

### M-05: `download.save_as(temp_abs)` head-of-line blocks `command_queue` and enforces `max_resource_size` only after full disk write

**File:** `browser_manager.py:1372-1416`, `storage.py:333-347`
**Severity:** Medium
**Impact:**
1. While Playwright Sync API greenlet-switches network callbacks during `download.save_as()`, `_drain_commands()` cannot execute any subsequent queued command — including a second simultaneous download, `attach_cdp`, `navigation`, `capture_dom`, or `snapshot_cookies` on **any** tab — until the active download finishes or its page closes. (This is partially noted in the comment at `browser_manager.py:1372-1374`.)
2. `max_resource_size` is checked via `os.path.getsize(temp_abs)` only *after* `download.save_as(temp_abs)` finishes writing the entire download to disk. An oversized or unbounded download can exhaust disk space before being rejected as `SKIPPED_TOO_LARGE` and deleted.
**Fix:**
Because Playwright Sync API `Download.save_as()` does not expose a streaming abort hook, document the post-write size check limitation explicitly in `AppConfig` docstring and consider logging/warning when a download starts without a bounded stream cap. To prevent head-of-line blocking on `snapshot_cookies()` / `attach_cdp` / multi-tab downloads in a future phase, evaluate checking `Content-Length` from CDP response headers where available (to pre-reject obviously oversized downloads via `download.cancel()` before `save_as()`) or using Playwright async API / CDP `Browser.setDownloadBehavior` stream controls.

### M-06: `DOM_SERIALIZER_JS` trusts page-mutable `window.__recorder_serializeDOM`

**File:** `browser_manager.py:213-216`, `browser_manager.py:1204-1211`
**Severity:** Medium
**Impact:** `capture_frame_dom()` invokes `window.__recorder_serializeDOM()` from the page's main world whenever `typeof window.__recorder_serializeDOM === 'function'`. A page script can overwrite, stub, or redefine `window.__recorder_serializeDOM` to return spoofed HTML or throw an exception, breaking DOM snapshot integrity without any warning.
**Fix:**
Either define `window.__recorder_serializeDOM` as non-writable/non-configurable via `Object.defineProperty` in `DOM_SERIALIZER_JS` (matching `__recorder_getNodeId` at `browser_manager.py:591-595`), or execute the serializer closure directly inside `capture_frame_dom()` without relying on a global property on `window`.

### M-07: Committed `test_config_honesty.py` fails on a clean checkout of `HEAD` due to unstaged `config.py` WIP dependency

**File:** `recorder_tests/test_config_honesty.py:51-53`, `recorder_tests/test_config_honesty.py:108`, `recorder_tests/test_config_honesty.py:126-131`
**Severity:** Medium
**Impact:** Committed `HEAD` (`678689f`) has 17 fields in `config.AppConfig` (excluding `browser_mode` and `chrome_channel`, which exist only in unstaged `config.py` WIP) and does not yet define `chrome_user_data_dir` or `find_chrome_executable`. Running `recorder_tests/test_config_honesty.py` against a clean checkout of `HEAD` fails both `test_dead_flags_removed_and_all_fields_accounted` (expects 19 fields) and `test_main_chrome_helpers_preserved` (`AttributeError`). (Note: pre-existing `browser_manager.py:14` also imports those two helpers from the same unstaged WIP.)
**Fix:**
Commit the `main_chrome` `config.py` WIP separately before running clean-checkout CI, or make `test_config_honesty.py` assert against the committed contract until the `main_chrome` WIP lands.

## Low Severity Issues

### L-01: Minor `DevToolsActivePort` validation gaps (extra lines, Unicode line separators, bare `/devtools/`, encoded traversal, unbounded read)

**File:** `browser_manager.py:32-58`
**Severity:** Low
**Impact:** Although ASCII port validation (`re.fullmatch(r"[0-9]+", port_str)`) properly rejects non-ASCII digits (e.g. `'١'`), `_read_devtools_active_port()` still:
- Reads the entire file unboundedly via `fh.read()` instead of a small cap (e.g. `4096` bytes).
- Uses `raw.splitlines()`, which splits on Unicode line separators `\u2028`, `\u2029`, and `\x85` (not caught by the `ord(ch) < 0x20` filter).
- Ignores trailing garbage lines (`len(lines) > 2`).
- Accepts bare `"/devtools/"` (empty suffix), double slashes (`"/devtools//browser"`), and percent-encoded path traversal (`"/devtools/%2e%2e/json"`).
**Fix:**
Cap reads to `fh.read(4096)`, split strictly on `\n` (after replacing `\r\n` with `\n`), require `1 <= len(lines) <= 2`, reject non-ASCII or C1 control characters in `ws_path`, require a non-empty path after `/devtools/` (`len(ws_path) > len("/devtools/")`), and reject `"%2e"` / `"%2f"` / `"%5c"` (case-insensitive) or `"//"` in `ws_path`.

### L-02: `DOM_SERIALIZER_JS` escaping and HTML edge cases

**File:** `browser_manager.py:134-211`
**Severity:** Low
**Impact:**
- `serializeDoctype()` (`134-145`) concatenates `dt.publicId` and `dt.systemId` without escaping `"`.
- `COMMENT_NODE` (`153-155`) emits `node.nodeValue` verbatim, so a comment created via DOM API containing `-->` breaks out of the comment.
- `tag = node.tagName.toLowerCase()` (`157`) lowercases camelCase SVG/MathML tag names (e.g., `linearGradient`, `clipPath`, `foreignObject`).
- `<plaintext>` is in `RAW_TEXT_ELEMENTS` (`116`) and emits a closing `</plaintext>` tag (`209`).
- `input[type="file"]` (`176-178`) emits a synthetic `value="C:\fakepath\..."` attribute (harmless under unredacted policy, though diverges from standard HTML serialization).
**Fix:**
Escape `"` in `serializeDoctype()` (if present), sanitize `-->` in comments (or note HTML5 limitation), preserve `tagName` for non-HTML namespaces (`node.namespaceURI && node.namespaceURI !== 'http://www.w3.org/1999/xhtml'`), and omit `</plaintext>` if strict fragment fidelity is required.

### L-03: `_on_frame_detached()` cannot purge state for unmapped iframes (e.g. `about:blank`, `data:`, `srcdoc`)

**File:** `browser_manager.py:1054-1058`, `browser_manager.py:1103-1104`
**Severity:** Low
**Impact:** `FrameRegistry` only maps `pw_frame -> cdp_frame_id` for main frames on navigation or frames with a correlated HTTP request. For iframes that only load `about:blank`, `data:`, or `srcdoc`, `get_cdp_frame_id(frame)` returns `None`, so `_purge_frame_state()` is a no-op on detach; their `frame_urls`, `latest_nav_id`, `latest_dom_id`, and `_page_frame_ids` entries linger until `_on_page_close(page_id)`.
**Fix:**
Where possible, map child frames proactively (e.g., via CDP `frame.id` ↔ Playwright frame tree) or accept and document that unmapped ephemeral iframe entries are bounded to the parent page's lifetime and cleared on `_on_page_close()`.

### L-04: `reconcile_cdp_only()` treats `loading_finished_monotonic is None` as `0.0`, and duplicate `loading_finished` resets the grace timer

**File:** `network_recorder.py:1387`, `network_recorder.py:1435-1437`
**Severity:** Low
**Impact:** If `loading_finished` is `True` while `loading_finished_monotonic` is `None`, `(now_ts - (None or 0.0))` compares against `0.0` (immediately reconciling regardless of grace window). Conversely, if `attach_cdp_loading_finished()` is invoked twice for the same `request_id`, lines `1435-1437` overwrite `loading_finished_monotonic` and `completion_time`, resetting the grace timer indefinitely under repeated events.
**Fix:**
Guard with `if not cdp_rec.loading_finished:` before setting `loading_finished`, `loading_finished_monotonic`, and `completion_time` in `attach_cdp_loading_finished()`. In `reconcile_cdp_only()`, treat `loading_finished_monotonic is None` explicitly (either skip until set or reconcile with a comment explaining why).

### L-05: `StorageManager.capabilities["shadow_dom"]` reports `"open_only"` even when `enable_dom_snapshots=False`

**File:** `storage.py:109-112`
**Severity:** Low
**Impact:** `session.json` reports `"shadow_dom": "open_only"` even when the caller explicitly passed `enable_dom_snapshots=False` (e.g., `record_cli.py --no-dom`), where no DOM snapshots are captured at all.
**Fix:**
Initialize `"shadow_dom": "open_only" if self.cfg.enable_dom_snapshots else "disabled"` in `StorageManager.__init__()`.

### L-06: `StorageManager.finalize_download_file()` does not assert `rel_path` stays under `downloads_dir`

**File:** `storage.py:328-331`
**Severity:** Low
**Impact:** All current callers supply `predict_download_path()` output (already sanitized), so this is not currently exploitable. However, as a public method, `finalize_download_file()` joins `self.capture_dir` with `*rel_path.split("/")` without verifying the resolved path stays inside `self.downloads_dir`.
**Fix:**
Validate `os.path.commonpath([os.path.realpath(self.downloads_dir), os.path.realpath(final_abs)]) == os.path.realpath(self.downloads_dir)` and reject traversal or absolute paths with a required write failure.

## Info

### I-01: Misleading error message when `DevToolsActivePort` exists but fails validation

**File:** `browser_manager.py:486-489`
**Issue:** When `_read_devtools_active_port(chrome_ud)` returns `None` for a malformed/rejected `DevToolsActivePort`, the raised `RuntimeError` says `"DevToolsActivePort missing in {chrome_ud}"`.
**Fix:** Change message to `"DevToolsActivePort missing or invalid in {chrome_ud}"`.

### I-02: Orphaned download file on disk if `save_download_record()` fails after `os.replace()`

**File:** `storage.py:349-357`
**Issue:** If `os.replace(temp_path, final_abs)` succeeds and the subsequent `save_download_record(record)` fails (e.g., disk full on `downloads.jsonl`), the finalized file remains in `downloads/` without a manifest entry (sticky `has_required_write_failure` IS correctly latched).
**Fix:** Document or best-effort remove `final_abs` when `save_download_record(record)` returns `ok=False` (note: match existing `save_dom_snapshot()` convention if intentional).

### I-03: `frame.page.title()` failure discards an already-captured DOM snapshot

**File:** `browser_manager.py:1246`
**Issue:** `capture_frame_dom()` calls `frame.page.title()` inside the main `try` block after `frame.evaluate(eval_js)` already succeeded; if the page closes between those two IPC calls, the captured HTML is discarded.
**Fix:** Wrap `frame.page.title()` in a narrow `try/except Exception` defaulting to `""`.

### I-04: `BrowserManager.interaction_counter` is monotonic across sessions

**File:** `browser_manager.py:1319`, `network_recorder.py:876`
**Issue:** `prepare_next_session()` resets `seq_counter` but not `BrowserManager.interaction_counter`, so `dl-XXXXXX` / `mut-XXXXXX` / `int-XXXXXX` IDs continue incrementing across Stop → Start Recording. This is harmless (and actually reduces filename collisions in the H-01 scenario), though worth noting if tests assume Session 2 starts at `dl-000001`.
**Fix:** Keep monotonic or document in `BrowserManager` docstring.

### I-05: `test_devtools_active_port_invalid_rejected` misses several adversarial vectors

**File:** `recorder_tests/test_dom_and_cleanup.py:570-595`
**Issue:** The parametrized negative suite does not test non-ASCII digits (`"١\n"`, `"٩\n"`), extra trailing lines (`"9222\n/devtools/browser\nextra\n"`), bare `"/devtools/"`, percent-encoded traversal (`"9222\n/devtools/%2e%2e/json\n"`), or Unicode line separator `"\u2028"`.
**Fix:** Add those vectors alongside the L-01 hardening.

---

_Reviewed: 2026-12-23T11:12:00Z_
_Reviewer: the agent (gsd-code-reviewer)_
_Depth: deep_
