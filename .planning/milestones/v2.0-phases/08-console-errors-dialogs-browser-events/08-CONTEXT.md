# Phase 8: Console, Errors, Dialogs & Browser Events - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Capture runtime diagnostics and browser-level lifecycle events in default Playwright + CDP modes (`isolated` and `main_chrome`): `console.*` messages (`EVT-01`), uncaught `pageerror` exceptions and unhandled promise rejections (`EVT-02`), browser dialogs (`alert`, `confirm`, `prompt`, `beforeunload`) without deadlocking or hijacking interactive sessions (`EVT-03`), and renderer `crash`, `filechooser`, and popup/new-tab `opener_page_id` links (`EVT-04`).

</domain>

<decisions>
## Implementation Decisions

### Console & Error Serialization (`EVT-01`, `EVT-02`)
- **D-01:** Capture `console.*` via Playwright `page.on("console")` into `console.jsonl` with structured bounded args:
  - Attempt `arg.json_value()` for each handle in `msg.args` (gracefully falling back to `str(arg)` / `msg.text` on DOM nodes, circular references, or closed execution contexts).
  - Bounds: **max 20 args**, **4 KB per serialized arg**, **16 KB per message/text**, **16 KB per stack trace**, with `truncated: true` when any limit clips output.
  - Record `type` (`log`, `warn`, `error`, `info`, `debug`, etc.), `text`, `args`, `location` (`url`, `lineNumber`, `columnNumber`), `timestamp`, `page_id`, and `kind: "console"`.
- **D-02:** Capture uncaught exceptions and unhandled promise rejections via Playwright `page.on("pageerror")` into `console.jsonl` (`kind: "pageerror"`), recording `name`, `message`, `stack` (capped at **16 KB** with `truncated` flag), `timestamp`, and `page_id`. Keep unredacted per project data policy.

### Dialog Handling Policy (`EVT-03`)
- **D-03:** Default `AppConfig.dialog_policy = "auto"` (with explicit overrides `"accept"`, `"dismiss"`, `"auto_safe"`, `"observe_cdp"`):
  - **Headed / interactive sessions** (`headless=False`, including `main_chrome`): use CDP `Page.javascriptDialogOpening` and `Page.javascriptDialogClosed` observation (`observe_cdp`) so real users see the native dialog and the recorder captures `type`, `message`, `default_prompt`, **and** the user's actual `accepted` boolean / `user_input` string with zero hijacking or blocking.
  - **Headless / automated sessions** (`headless=True`): attach Playwright `page.on("dialog")` using `auto_safe` (accept `alert` and `beforeunload`, dismiss `confirm` and `prompt`) so pages never deadlock and the recorded row includes `action: "accepted" | "dismissed"` and `default_prompt`.
  - Write all dialog events to `dialogs.jsonl` (lazily created on first write).

### Config Flags & Persistence Priority (`EVT-01`..`EVT-04`)
- **D-04:** Add explicit `AppConfig` flags defaulting to `True`:
  - `enable_console_capture: bool = True`
  - `enable_dialog_capture: bool = True`
  - `dialog_policy: str = "auto"`
- **D-05:** Route all writes through Phase 6's generic `PersistenceWorker` `"stream_jsonl"` task:
  - `console.jsonl` (`console` / `pageerror` entries): `required=False` (droppable under queue pressure via `dropped_stream_events["console"]`, protecting core HTTP `manifest.jsonl`).
  - `dialogs.jsonl` and renderer `crash` events (logged to `console.jsonl` with `kind: "crash"`): `required=True` (low-volume, high diagnostic value).
- **D-06:** Update `session.json["capabilities"]` honestly in `BrowserManager.apply_capabilities()`:
  - `"console": "supported" if self.cfg.enable_console_capture else "disabled"`
  - `"dialogs": "supported" if self.cfg.enable_dialog_capture else "disabled"`
  - Keep `main_chrome_cdp` values untouched (`"not_implemented"` / disabled minimal-privilege).
- **D-07:** Preserve Phase 6 split replay classification: `console.jsonl` stays observational (`ReplayWarning`, strict HTTP replay still `PASS`); `dialogs.jsonl` stays behavioral (`UnsupportedReplayFeature`, strict `FAIL` / non-strict `PARTIAL`).

### Filechooser & Popup `opener_page_id` Links (`EVT-04`)
- **D-08:** Capture `filechooser` events **without suppressing the native OS picker** in headed Chrome:
  - Do NOT unconditionally attach Playwright `page.on("filechooser")` or CDP `Page.setInterceptFileChooserDialog(true)` (both suppress the native dialog in Chromium).
  - Instead, track `<input type="file">` picker activation/cancel/change metadata (`event_type: "filechooser"` / `"filechooser_cancel"`, target selector, `multiple`, `accept`, selected file `name`/`size`/`type`/`last_modified`) via lightweight non-blocking DOM/interaction tracking (extending Phase 7's `interaction.jsonl` / `filechooser` records cleanly without blocking native uploads).
  - Also hook `window.showOpenFilePicker` carefully (only when present, non-blocking passthrough) if straightforward.
- **D-09:** Capture popup / new-tab `opener_page_id` relationships via `page.opener()` (falling back safely to `None` when closed/unavailable or cross-origin detached) and store it in **both**:
  - `session.json["pages"]`: dict keyed by `page_id` (`{"opener_page_id": ..., "created_time": ..., "initial_url": ...}`)
  - Optional backward-compatible `NavigationRecord.opener_page_id: Optional[str] = None` (`models.py`) on the page's navigation record(s).
- **D-10:** Capture renderer `crash` events via Playwright `page.on("crash")` into `console.jsonl` (`kind: "crash"`, `page_id`, `url`, `timestamp`, `required=True`) and emit a non-fatal warning log.

### Agent's Discretion
- Exact helper function names for safe JSHandle arg serialization (`_serialize_console_arg()`) and truncation.
- Whether `filechooser` events are recorded in `interaction.jsonl` (matching Phase 7 `files` metadata) or an optional field on `InteractionRecord`.
- Exact error handling if `page.on("console")` fires during teardown/page close or `arg.json_value()` raises Playwright `Error`.
- Whether `session.json["pages"]` also records `closed_time` on page close.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

- `.planning/PROJECT.md` — v2.0 goals, unredacted data policy, repo boundaries
- `.planning/REQUIREMENTS.md` — `EVT-01`..`EVT-04`
- `.planning/ROADMAP.md` — Phase 8 scope and success criteria
- `.planning/phases/06-schema-v3-foundation-replay-compatibility/06-CONTEXT.md` — `SCHEMA_VERSION = 3`, lazy `"stream_jsonl"` contract, split replay verdict policy
- `browser_manager.py` — `on_page()`, `_attach_cdp_session()`, `apply_capabilities()`, `_handle_navigation_event()`, `_on_page_close()`
- `models.py` — `NavigationRecord`, `InteractionRecord`
- `storage.py` — `self.capabilities`, `append_stream_jsonl()`, `write_session_info()`
- `persistence_worker.py` — `"stream_jsonl"` `WriteTask`, `dropped_stream_events`
- `config.py` — `AppConfig`

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `PersistenceWorker` `"stream_jsonl"` task (`(stream_name, filename, record_dict)`) + `StorageManager.append_stream_jsonl()` already handle lazy creation, Windows-safe paths, and `dropped_stream_events`.
- `replay/session.py` already classifies `console.jsonl` as observational (`ReplayWarning`) and `dialogs.jsonl` as behavioral (`UnsupportedReplayFeature`).
- `browser_manager.py` already attaches CDP sessions (`Network.enable`, `Page.enable`) in `_attach_cdp_session()`, so `Page.javascriptDialogOpening` and `Page.javascriptDialogClosed` require zero extra CDP domain enables.
- Phase 7 (`DOM-04`) already captures `files` metadata (`name`, `size`, `type`, `last_modified`) on `<input type="file">` `change` events.

### Integration Points
- `browser_manager.py`:
  - `on_page(page)`: resolve `page.opener()` (mapping to opener's `_page_id`), attach `console`, `pageerror`, `crash`, and (in headless/non-CDP-observe dialog policies) `dialog` listeners.
  - `_attach_cdp_session(page, page_id)`: attach `Page.javascriptDialogOpening` / `Page.javascriptDialogClosed` when `dialog_policy` resolves to `observe_cdp` (correlating pending opening dialog info per `page_id` so the close event emits the complete record with user `accepted`/`user_input`).
  - `apply_capabilities(storage)`: report truthful `console` and `dialogs` capability values.
- `storage.py`: persist `pages` metadata map (with `opener_page_id`) inside `write_session_info()`.
- `models.py`: add optional `opener_page_id: Optional[str] = None` to `NavigationRecord`.
- `config.py`: add `enable_console_capture`, `enable_dialog_capture`, and `dialog_policy`.

</code_context>

<specifics>
## Specific Ideas

- Never hold locks or perform slow blocking RPCs inside Playwright callbacks; if `arg.json_value()` runs for `console.*`, guard with `try/except` and only execute while `self.running and self.recorder.can_admit_new()`.
- In `observe_cdp` mode, if a dialog is still open when the page closes or recording seals, flush the pending opening record with `action: "unknown_open_at_close"` so it isn't silently lost.
- Note on Playwright `page.opener()`: call it safely inside `try/except` inside `on_page(page)` before the page navigates/closes; also check if the opener page already has `_page_id` (otherwise `None`).

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within Phase 8 scope.

</deferred>

---

*Phase: 08-Console, Errors, Dialogs & Browser Events*
*Context gathered: 2026-12-24*
