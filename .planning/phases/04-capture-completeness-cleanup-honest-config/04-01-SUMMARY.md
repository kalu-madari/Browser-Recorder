---
phase: 04-capture-completeness-cleanup-honest-config
plan: 01
subsystem: recorder
tags: [shadow-dom, dom-serialization, frame-registry, memory-leak, devtools-active-port, rec-07, rec-09, rec-10]
requires:
  - phase: 03-async-persistence-resource-bounds-non-blocking-ux
    provides: PersistenceWorker off-lock DOM snapshot writes and bounded control/command queues
provides:
  - Shared DOM_SERIALIZER_JS (window.__recorder_serializeDOM) with HTML escaping, raw-text exemption, void elements, <!DOCTYPE>, <template>.content, live unredacted form state, and open shadow root serialization
  - Leak-free FrameRegistry.remove_frame() and handle_page_close() via _frame_to_page WeakKeyDictionary
  - Removal of dead write-only BrowserManager.recent_navs and deterministic purging of frame_urls, latest_nav_id, and latest_dom_id on framedetached and _on_page_close
  - Strict DevToolsActivePort port (1..65535) and /devtools/ WebSocket path validation
affects: [04-02, 04-03]
tech-stack:
  added: []
  patterns: [shared-init-script-with-inline-fallback, weak-key-reverse-map, strict-boundary-validation]
key-files:
  created:
    - recorder_tests/test_dom_and_cleanup.py
  modified:
    - browser_manager.py
    - network_recorder.py
key-decisions:
  - "Preserve FrameRegistry.get_cdp_frame_id() returning 'unknown' for unmapped truthy frames so network_recorder.py:741,1793,2009,2032 retain string frame_id semantics."
  - "Keep closed shadow roots unexposed (node.shadowRoot === null) and explicitly documented in DOM_SERIALIZER_JS without monkey-patching attachShadow for closed-root capture."
  - "Mirror test_resource_bounds.py global config.config save/restore inside test_shadow_dom_serialization_no_interactions so pre-04-03 runs never touch repo user_data/."
status: complete
commits: 3
plan_head_before: 6cda1bc20330425503e60eb6ca5d94ba0b62f1c7
plan_head_after: 996c75afc8640f33fd6d71fc2fd8c8b792069b5f
actuals:
  tokens: 10266
  tasks: 3
  commits: 3
metrics:
  duration: "~5 min"
  completed: "2026-12-23"
---

# Phase 04 Plan 01: Shadow DOM Serialization, Frame/Nav Cleanup & DevToolsActivePort Validation Summary

Extracted shared `DOM_SERIALIZER_JS` (`window.__recorder_serializeDOM`) gated on `enable_dom_snapshots` with inline pre-existing-tab fallback in `capture_frame_dom()`, closed `FrameRegistry.remove_frame()` and nav/DOM frame-map memory leaks, removed dead `recent_navs`, and strictly validated Chrome's `DevToolsActivePort` file.

## Tasks Completed

| Task | Name | Commit | Key Changes |
|------|------|--------|-------------|
| 1 | End-to-end Shadow DOM serialization via shared `DOM_SERIALIZER_JS` (`REC-07`) | `bdf5493` | Added `DOM_SERIALIZER_JS` in `browser_manager.py` (escaping `&` first, raw-text exemption, 14 HTML5 void tags, `<!DOCTYPE>`, `<template>.content`, live unredacted form state including `input[type="password"]`, open shadow roots only as `<template shadowrootmode="open">`), injected under `self.cfg.enable_dom_snapshots`, replaced `cloneNode` `sync_js` in `capture_frame_dom()` with fallback calling `window.__recorder_serializeDOM()`. Added Chromium integration tests in `recorder_tests/test_dom_and_cleanup.py`. |
| 2 | Fix `FrameRegistry.remove_frame` leak (`REC-09`) and purge dead/stale nav & DOM frame maps (`REC-10`) | `5efc617` | Added `FrameRegistry._frame_to_page` `WeakKeyDictionary` in `network_recorder.py` and updated `remove_frame()` / `handle_page_close()` to discard from `_page_frames` and delete empty `WeakSet`s even when `pw_frame.page` is `None`. Removed `recent_navs`, added `_page_frame_ids`, `_track_frame_id()`, `_purge_frame_state()`, and `_on_frame_detached()` (reading `cdp_frame_id` before `remove_frame()`), and purged page frame state in `_on_page_close()`. Added 6 TDD unit tests. |
| 3 | Harden `_read_devtools_active_port()` validation (Roadmap SC 3) | `996c75a` | Added `import re` and strict validation in `browser_manager.py`: rejects raw control chars (other than `\r`/`\n`), enforces `re.fullmatch(r"[0-9]+", port_str)` with `1 <= port <= 65535`, requires `/devtools/` prefix without silently prepending `/`, and rejects whitespace, control chars, `\`, `?`, `#`, and `..` segments. Added 25 parametrized/unit TDD tests. |

## Verification

- **Line endings verified (byte scan):**
  - `browser_manager.py`: `crlf=1476 lf_only=0` (CRLF preserved)
  - `network_recorder.py`: `crlf=2486 lf_only=0` (CRLF preserved)
  - `recorder_tests/test_dom_and_cleanup.py`: `crlf=0 lf_only=602` (LF preserved)
- **Dead code check:** Zero `recent_navs` references remain in `browser_manager.py`.
- **Test runs:**
  - `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k shadow -x` -> `2 passed`
  - `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k "frame_registry or nav_cleanup" -x` -> `6 passed`
  - `pytest -c pytest-recorder.ini recorder_tests/test_dom_and_cleanup.py -k devtools_active_port -x` -> `25 passed`
  - `pytest -c pytest-recorder.ini recorder_tests/test_capture_lifecycle.py -x` -> `6 passed`
  - `pytest -c pytest-recorder.ini -x` -> **`329 passed, 0 failed, 0 skipped` in 34.04s**
- **Repo / WIP boundaries:** `config.py`, `README.md`, `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `replay/`, `captures/`, and `user_data/` were not modified.

## Deviations from Plan

1. **[Contract Preservation] `FrameRegistry.get_cdp_frame_id(frame)` after `remove_frame()`**
   - Task 2 `<behavior>` prose mentioned `get_cdp_frame_id(frame)` returning `None`, whereas the existing `FrameRegistry.get_cdp_frame_id()` (`network_recorder.py:380`) intentionally returns `"unknown"` for unmapped truthy frames (relied upon directly by `network_recorder.py:741, 1793, 2009, 2032`).
   - Preserved the existing `"unknown"` sentinel contract and asserted `frame not in registry._mapping` plus `registry.get_cdp_frame_id(frame) == "unknown"` in `test_frame_registry_remove_frame_clears_page_frames_when_page_none`.
2. **[Test Assertion Adjustment] Raw `<script>` text in closed shadow root test**
   - The integration test fixture's own `<script>` element contained the literal string `'CLOSED_SHADOW_SECRET'` (proving raw-text `<script>` content was preserved unescaped), so the test asserts `<template shadowrootmode="closed">` is absent, `<div id="closed-host"></div>` is empty, and `"CLOSED_SHADOW_SECRET"` is absent after stripping `<script>...</script>`.

## Known Stubs

None.

## Self-Check: PASSED

- Created/modified files exist on disk (`browser_manager.py`, `network_recorder.py`, `recorder_tests/test_dom_and_cleanup.py`).
- All 3 commits (`bdf5493`, `5efc617`, `996c75a`) are ancestors of `HEAD` (`996c75afc8640f33fd6d71fc2fd8c8b792069b5f`).
- Full recorder test suite passed (`329 passed`).
