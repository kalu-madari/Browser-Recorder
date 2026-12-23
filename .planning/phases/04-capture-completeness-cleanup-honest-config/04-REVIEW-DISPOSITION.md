---
phase: 04-capture-completeness-cleanup-honest-config
reviewed: 2026-12-23T11:12:00Z
updated: 2026-12-23T11:18:00Z
source: 04-REVIEW.md
fixed_count: 10
open_count: 11
---

# Phase 04: Code Review Disposition

Tracks resolution of every finding from `04-REVIEW.md`.

## Fixed (10)

| ID | Severity | Resolution |
|----|----------|------------|
| H-01 | High | `browser_manager.py`: `_handle_download()` captures originating `storage` and `persistence_worker` before `download.save_as()`, routing completion/oversize/failure/fallback strictly to the originating worker (forwarding via `submit_storage_task()` only when `self.recorder.persistence_worker is origin_worker`). Regression test: `test_h01_download_save_as_outliving_session_does_not_leak_to_session_2`. |
| H-02 | High | `browser_manager.py`, `gui.py`: Added `BrowserManager.apply_capabilities(storage)` (also setting `shadow_dom` from `self.cfg.enable_dom_snapshots`) and called it both on `_connect_to_main_chrome()` and on `gui.py:start_recording()` after `prepare_next_session()`. Regression test: `test_h02_apply_capabilities_persists_across_sessions`. |
| H-03 | High | `network_recorder.py`: `reconcile_cdp_only(force=False)` defers completed CDP-only records while any `PendingPWRecord` in `self.pending_pw` matches `(page_id, method, url)`, preventing duplicate `CDP_ONLY_UNCORRELATED` + `PLAYWRIGHT_ONLY` shadowing in Replay's FIFO `_pool`. Regression test: `test_h03_reconcile_cdp_only_defers_when_matching_pw_pending`. |
| M-01 | Medium | `network_recorder.py`: `_build_cdp_only_txn()` checks `cdp_rec.response_status is None` explicitly and assigns `BodyStatus.UNAVAILABLE` instead of `NOT_APPLICABLE`. Regression test: `test_m01_cdp_only_unknown_status_is_unavailable_not_not_applicable`. |
| M-02 | Medium | `network_recorder.py`: `handle_page_close()` and `seal_and_flush()` register `recorded_hosts` for completed CDP-only transactions; `handle_page_close()` also emits `GUIEvent(type="COMPLETED")` off-lock. Regression test: `test_m02_handle_page_close_and_seal_register_recorded_hosts_and_ui_event`. |
| M-03 | Medium | `browser_manager.py`: `_handle_navigation_event()` returns early when `target_page is None or target_page.is_closed()`; `capture_frame_dom()` re-checks `running`, `can_admit_new()`, `page_id in pages_by_id`, and `not frame.is_detached()` after `frame.evaluate()` yields. Regression test: `test_m03_nav_and_capture_frame_dom_do_not_repopulate_closed_page`. |
| M-04 | Medium | `network_recorder.py`: `attach_cdp_response()` removes old `cdp_rec.fp` before overwriting with a new fingerprint; `attach_cdp_loading_finished()` error branch calls `_remove_cdp_fp_locked(cdp_rec)` after popping. Regression test: `test_m04_cdp_timing_fps_cleaned_on_overwrite_and_error`. |
| M-05 | Medium | `config.py`, `browser_manager.py`: Documented post-`save_as()` `max_resource_size` enforcement (Playwright Sync API exposes no streaming abort hook) and `command_queue` head-of-line pause in both `AppConfig` docstring and `_handle_download()`. |
| M-06 | Medium | `browser_manager.py`: `DOM_SERIALIZER_JS` installs `window.__recorder_serializeDOM` as non-writable/non-configurable via `Object.defineProperty` (best-effort `try/catch`) and returns `serializeDOM()` directly; `capture_frame_dom()` evaluates `DOM_SERIALIZER_JS` directly without trusting a page-mutable global property. Regression test: `test_m06_shadow_dom_ignores_tampered_global_serializer`. |
| M-07 | Medium | `recorder_tests/test_config_honesty.py`: Validates committed 17-field `AppConfig` contract plus optional unstaged `main_chrome` WIP fields (`browser_mode`, `chrome_channel`) and guards `chrome_user_data_dir`/`find_chrome_executable` check on WIP presence so tests pass on both clean `HEAD` and current working tree. |

## Open Non-Blocking (11 Low / Info)

| ID | Severity | Status | Summary |
|----|----------|--------|---------|
| L-01 | Low | open | Minor `DevToolsActivePort` validation gaps (4096-byte read cap, strict `\n` split, extra lines, bare `/devtools/`, encoded traversal). |
| L-02 | Low | open | `DOM_SERIALIZER_JS` minor edge cases (doctype quote escape, comment `-->`, SVG/MathML tag casing, `<plaintext>` closing tag). |
| L-03 | Low | open | `_on_frame_detached()` cannot purge unmapped ephemeral iframes (`about:blank`/`data:`/`srcdoc`) until page close. |
| L-04 | Low | open | `reconcile_cdp_only()` `loading_finished_monotonic is None` handling and duplicate `loading_finished` timer reset. |
| L-05 | Low | open | `StorageManager.capabilities["shadow_dom"]` initial default before `BrowserManager.apply_capabilities()` runs. |
| L-06 | Low | open | `StorageManager.finalize_download_file()` defensive `commonpath` check under `downloads_dir`. |
| I-01 | Info | open | Error message wording when `DevToolsActivePort` exists but fails validation. |
| I-02 | Info | open | Orphaned download file cleanup if `save_download_record()` fails after `os.replace()`. |
| I-03 | Info | open | Narrow `try/except` around `frame.page.title()` in `capture_frame_dom()`. |
| I-04 | Info | open | `BrowserManager.interaction_counter` monotonic across sessions (intentional collision avoidance). |
| I-05 | Info | open | Additional negative test vectors for `DevToolsActivePort`. |
