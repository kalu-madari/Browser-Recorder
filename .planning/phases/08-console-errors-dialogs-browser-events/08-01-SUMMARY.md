---
phase: 08-console-errors-dialogs-browser-events
plan: 01
status: complete
requirements: [EVT-01, EVT-02, EVT-03]
completed: 2026-12-24
---

# Summary: Phase 08-01 — Console, `pageerror`, Renderer Crash & Dialog Capture

## Completed Work
- Added `enable_console_capture: bool = True`, `enable_dialog_capture: bool = True`, and `dialog_policy: str = "auto"` to `AppConfig` (`config.py`).
- Added `_truncate_str()` and `_serialize_console_arg()` in `browser_manager.py` (max 20 args, `4 KB`/arg, `16 KB`/message, `16 KB`/stack, `truncated` flag, safe fallback when `arg.json_value()` raises).
- Wired `page.on("console")` (`required=False`), `page.on("pageerror")` (`required=False`), and `page.on("crash")` (`required=True`) into `console.jsonl` via `PersistenceWorker` `"stream_jsonl"` tasks, strictly gated by `self.running and self.recorder.can_admit_new()`.
- Implemented `BrowserManager._resolve_dialog_policy()` (`auto` -> `observe_cdp` in headed mode, `auto_safe` in headless mode, explicit overrides, fallback when CDP disabled):
  - Headed `observe_cdp`: correlates CDP `Page.javascriptDialogOpening` and `Page.javascriptDialogClosed` per `page_id` (zero hijacking, records real user action/input, flushes pending dialogs as `unknown_open_at_close` on page close/stop).
  - Headless `auto_safe` / `accept` / `dismiss`: resolves via Playwright `page.on("dialog")` so pages never deadlock; records to `dialogs.jsonl` (`required=True`).
- Updated `apply_capabilities()` to emit truthful `"console"` and `"dialogs"` capability flags (`supported` / `disabled`, leaving `main_chrome_cdp` untouched) and called `self.apply_capabilities(storage)` inside `isolated` mode in `BrowserManager.run()`.
- Updated `recorder_tests/test_config_honesty.py` for the 3 new `AppConfig` fields and fixed `recorder_tests/test_downloads_and_cdp_reconcile.py:256` where `enable_dom_snapshots=False` now honestly emits `shadow_dom="disabled"` in `isolated` mode.
- Added `recorder_tests/test_console_and_dialogs.py` (5 unit and live Playwright tests).

## Verification
- `pytest -c pytest-recorder.ini recorder_tests/test_console_and_dialogs.py recorder_tests/test_schema_v3_foundation.py -v`: **18 passed in 3.96s**.
- Full suite verified in Wave 2 (`471/471` passing).
