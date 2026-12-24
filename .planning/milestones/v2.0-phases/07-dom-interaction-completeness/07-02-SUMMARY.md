---
phase: 07-dom-interaction-completeness
plan: 02
status: complete
requirements: [DOM-05, DOM-06]
completed: 2026-12-24
---

# Summary: Phase 07-02 — Closed Shadow DOM Tracking & Debounced SPA/Unload Snapshots

## Completed Work
- Added idempotent `SHADOW_TRACKER_JS` in `browser_manager.py` (installed whenever `enable_dom_snapshots=True`, independent of `enable_interactions`):
  - Tracks newly attached `closed` shadow roots in a closure `WeakMap` inside `Element.prototype.attachShadow` without mutating the live DOM or altering `attachShadow`'s return value.
  - Exposes non-enumerable, non-writable, non-configurable `window.__recorder_getShadowRoot`.
  - Notifies `window.__recorder_observeShadowRoot(shadowRoot)` when registered by the mutation/interaction script so `attachShadow` is never double-wrapped.
- Updated `DOM_SERIALIZER_JS` to consult `window.__recorder_getShadowRoot` and emit `<template shadowrootmode="closed">...</template>` alongside open shadow roots.
- Updated `BrowserManager.apply_capabilities()` and `StorageManager` default capability `"shadow_dom"` to `"open_and_new_closed"` (leaving `main_chrome_cdp` `"disabled_pure_cdp"` untouched and `"disabled"` when `enable_dom_snapshots=False`).
- Added `SPA_DOM_SNAPSHOT_JS` and `BrowserManager._on_dom_snapshot_trigger()` (`notify_dom_snapshot` binding):
  - Shares `window.__recorder_historyHooks` with the mutation/interaction script so mutations flush before SPA route changes with zero double-wrapping.
  - Debounces `spa_navigation` DOM snapshots by `200 ms` across `pushState`, `replaceState`, `popstate`, and `hashchange`.
  - Fires immediate best-effort snapshots on `beforeunload` / `pagehide` (cancelling any pending debounce timer).
  - Strictly gated by `self.running`, `self.recorder.can_admit_new()`, `self.cfg.enable_dom_snapshots`, and `page_id in self.pages_by_id`.
- Updated `recorder_tests/test_dom_and_cleanup.py` (`test_shadow_dom_serialization_no_interactions`) and `recorder_tests/test_downloads_and_cdp_reconcile.py` for `"open_and_new_closed"` (leaving `test_shadow_dom_fallback_when_init_script_absent` unchanged since init scripts are absent there).
- Added `recorder_tests/test_shadow_dom_and_spa_snapshots.py` (4 unit/live Playwright tests).

## Verification
- Passed in full suite `pytest -c pytest-recorder.ini -q`: `463 passed in 72.46s`.
