# Phase 8: Console, Errors, Dialogs & Browser Events — Discussion Log

**Date:** 2026-12-24
**Mode:** Interactive discuss-phase

## Areas Selected
1. Console arg serialization & bounds (`EVT-01`, `EVT-02`)
2. Dialog handling policy (`EVT-03`)
3. Config flags & PersistenceWorker priority (`EVT-01`..`EVT-04`)
4. Filechooser & popup `opener_page_id` shape (`EVT-04`)

## Questions & Selections

### 1. Console & Error Serialization
- **Options:** Structured bounded args (Recommended) / Text-only preview / Deep arg serialization + JS `unhandledrejection` hook
- **Selected:** Structured bounded args — `arg.json_value()` with fallback to `str(arg)` / `msg.text`, max 20 args, 4 KB/arg, 16 KB/message, 16 KB/stack (+ `truncated` flag), plus `page.on("pageerror")` for uncaught errors and unhandled rejections.

### 2. Dialog Handling Policy
- **Options:** Auto mode (Recommended) / Always Playwright `auto_safe` / Always Playwright `dismiss`
- **Selected:** Auto mode — CDP `Page.javascriptDialogOpening` / `Page.javascriptDialogClosed` observation in headed/interactive mode (zero hijacking, records real user action/input); Playwright `page.on("dialog")` with `auto_safe` (accept `alert`/`beforeunload`, dismiss `confirm`/`prompt`) in headless mode.

### 3. Config Flags & PersistenceWorker Priority
- **Options:** Split defaults (Recommended) / All non-required / All required
- **Selected:** Split defaults — `enable_console_capture=True`, `enable_dialog_capture=True`; `console.jsonl` non-required (droppable under backpressure via `dropped_stream_events`), `dialogs.jsonl` and renderer `crash` events `required=True`.

### 4. Filechooser & Popup `opener_page_id`
- **Options:** Non-blocking filechooser tracking + dual `opener_page_id` (Recommended) / Playwright `page.on("filechooser")` + `session.json["pages"]` only
- **Selected:** Non-blocking filechooser tracking (never suppresses native OS file picker in headed Chrome) + dual `opener_page_id` in both `session.json["pages"]` and optional `NavigationRecord.opener_page_id`.

## Deferred Ideas
None.
