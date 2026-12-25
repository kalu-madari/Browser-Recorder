---
phase: 19-worker-service-worker-cdp-capture
plan: 02
subsystem: worker-cdp
tags: [cdp, browser-manager, worker, service-worker, integration-tests]
requires:
  - "Plan 19-01 WorkerCDPRouter in worker_cdp.py"
  - "BrowserManager lifecycle hooks (_attach_cdp_session, _on_page_close, _collect_final_state_now, run shutdown)"
provides:
  - "BrowserManager integration with isolated WorkerCDPRouter across isolated (launch + launch_persistent_context), main_chrome, and main_chrome_cdp (excluded)"
  - "Live isolated headless Chromium integration tests (WRK-03) and BrowserManager wiring unit tests"
affects:
  - "browser_manager.py"
  - "recorder_tests/test_worker_cdp.py"
  - "workers.jsonl (runtime provenance and lifecycle events)"
key-files:
  created: []
  modified:
    - browser_manager.py
    - recorder_tests/test_worker_cdp.py
key-decisions:
  - "Keep runtime lifecycle_only degradation sticky across subsequent apply_capabilities() calls while returning 'supported' pre-run and 'not_implemented' in main_chrome_cdp."
  - "Resolve persistent-context browser handle via self.browser or getattr(self.context, 'browser', None) so Service/Shared Worker discovery works when self.browser is None."
  - "Preserve legacy BrowserManager._on_cdp_target_attached() / _on_cdp_target_detached() direct-call compatibility (adding worker_id provenance) for test_sse_and_workers.py."
  - "Assert manifest.jsonl has zero /sw-api rows and allows Playwright's native page/context request listener to emit dedicated worker /worker-api and /worker-xhr strictly as PLAYWRIGHT_ONLY with response_provenance=None (zero WorkerCDPRouter/pending_cdp leakage)."
metrics:
  completed: "2026-12-25"
  tasks_completed: 2
  tasks_total: 2
actuals:
  tasks: 2
  commits: 2
plan_head_before: b73bbd4
plan_head_after: e096b28
commits:
  - 0349444
  - e096b28
status: complete
---

# Phase 19 Plan 02: BrowserManager Wiring & Live Chromium Integration Summary

Wired `WorkerCDPRouter` into `browser_manager.py` across `isolated` (`launch` and `launch_persistent_context`), `main_chrome`, `main_chrome_cdp` (strictly excluded), Stop/Start-again, page close, and browser shutdown — and verified dedicated Worker + Service Worker capture, `ctx.browser` persistent fallback, clean Stop/teardown detachment, and zero `pending_cdp` leakage against real isolated headless Chromium (`WRK-03`).

## What Was Built

### Task 1: `BrowserManager` wiring & unit tests (`0349444`)
- Modified `browser_manager.py` (+80 / -24, CRLF preserved: `lf=4395 cr=4395 crlf=4395 lf_only=0`):
  - Instantiated `self._worker_cdp = WorkerCDPRouter(...)` with `self._emit_worker_event`, `get_browser=lambda: self.browser or getattr(self.context, "browser", None)`, `browser_mode=self.browser_mode`, `enabled=bool(getattr(self.cfg, "enable_worker_capture", True)) and self.browser_mode != "main_chrome_cdp"`, `can_emit=lambda: self.recorder.can_admit_new()`, and `on_degrade=self._on_worker_cdp_degraded`.
  - Added `_on_worker_cdp_degraded()` updating active storage `capabilities["workers"] = "lifecycle_only"`.
  - Updated `apply_capabilities()` to preserve runtime `"lifecycle_only"` downgrades across subsequent calls (never overwriting back to `"supported"`), keep `"not_implemented"` in `main_chrome_cdp` and `"disabled"` when `enable_worker_capture=False`, and enqueue `{"action": "enable_worker_cdp", "storage": storage}` off-thread for Start-after-Stop re-attach.
  - Replaced inline `flatten: True` `Target.setAutoAttach` in `_attach_cdp_session()` with `self._worker_cdp.attach_page(page_id, cdp)` (which calls `ensure_browser_discovery()` idempotently).
  - Hooked `self._worker_cdp.detach_page(page_id)` in `_on_page_close()`, `self._worker_cdp.detach_all(emit_events=True)` in `_collect_final_state_now()`, `self._worker_cdp.close()` in `run()` shutdown, and `enable_worker_cdp` dispatch in the command loop.
  - Kept `self._browser_cdp_session`, `NetworkRecorder.pending_cdp`, and legacy direct `_on_cdp_target_attached()` / `_on_cdp_target_detached()` (adding `worker_id`) intact.
- Added 5 `@pytest.mark.unit` `BrowserManager` integration tests in `recorder_tests/test_worker_cdp.py`.

### Task 2: Live isolated headless Chromium integration tests & regression gate (`e096b28`)
- Added 2 `@pytest.mark.integration` tests in `recorder_tests/test_worker_cdp.py` (+446 lines, LF preserved: `lf=1833 cr=0 crlf=0`):
  - `test_live_dedicated_and_service_worker_cdp_capture`: ephemeral `127.0.0.1:0` server + `tmp_path` dirs; verifies dedicated Worker (`fetch` with unredacted `X-Worker-Auth`, `XMLHttpRequest`, `console`, `exception`) and Service Worker (`fetch` with unredacted `X-SW-Auth`, `console`, `exception`), explicit `worker_id`/`target_type`/`session_id`/`source` provenance, zero duplicate `target_id` attaches, clean Stop/teardown `detached` emission for both worker and service_worker, `bm._browser_cdp_session is None`, empty `recorder.pending_cdp` (read under `recorder.lock`), and zero CDP leakage into `manifest.jsonl`.
  - `test_live_persistent_context_browser_cdp_fallback`: verifies `ctx.browser.new_browser_cdp_session()` works when `self.browser = None` under `launch_persistent_context()`.

## Verification

- `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py -v` -> **`16 passed in 10.26s`** (14 unit + 2 live Chromium integration).
- Full 7-module Phase 19 regression gate:
  `python -m pytest -c pytest-recorder.ini recorder_tests/test_worker_cdp.py recorder_tests/test_sse_and_workers.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_main_chrome_cdp_downloads.py recorder_tests/test_config_honesty.py recorder_tests/test_phase5_repo_gates.py recorder_tests/test_schema_v3_foundation.py -q`
  -> **`69 passed in 24.07s`** (exit 0).
- Line endings verified:
  - `worker_cdp.py`: `bytes=45845 lf=1177 cr=0 crlf=0 lf_only=1177`
  - `recorder_tests/test_worker_cdp.py`: `bytes=66996 lf=1833 cr=0 crlf=0 lf_only=1833`
  - `browser_manager.py`: `bytes=186884 lf=4395 cr=4395 crlf=4395 lf_only=0`

## Deviations from Plan

### Empirical Test Assertion Refinement (Dedicated Worker `manifest.jsonl`)
- **Finding:** Under real Chromium + Playwright `1.65.2`, Playwright's own page/context `request` listener may emit dedicated worker `/worker-api` and `/worker-xhr` requests into `manifest.jsonl` as `PLAYWRIGHT_ONLY` (`response_provenance=None`), while `/sw-api` is completely absent from `manifest.jsonl`.
- **Action:** `test_live_dedicated_and_service_worker_cdp_capture` asserts `/sw-api` is strictly absent from `manifest.jsonl`, any dedicated worker `/worker-api`/`/worker-xhr` row in `manifest.jsonl` is strictly `correlation_state == "PLAYWRIGHT_ONLY"` with `response_provenance is None`, and `recorder.pending_cdp` never held any worker URL before or after finalize.

## Known Stubs

None.

## Self-Check: PASSED

- `browser_manager.py`: FOUND (CRLF preserved, scoped changes only)
- `recorder_tests/test_worker_cdp.py`: FOUND (LF preserved, 16/16 passing)
- Commit `0349444`: FOUND (`feat(19-02): wire WorkerCDPRouter into BrowserManager and add unit tests`)
- Commit `e096b28`: FOUND (`test(19-02): add live Chromium WRK-03 integration tests`)
- Out-of-scope files (`config.py`, `models.py`, `network_recorder.py`, `pure_cdp_client.py`, `storage.py`, `requirements*.txt/lock`, `gcode`/`gemini_code/`) untouched.
