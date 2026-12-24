# Phase 17: `main_chrome` Download Capture via CDP - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-25
**Phase:** 17-`main_chrome` Download Capture via CDP
**Areas discussed:** Browser-level CDP session & downloadPath lifecycle, In-flight cancellation & size caps, Capability truth & Playwright download event deduplication, Safe test strategy

---

## Browser-level CDP session & downloadPath lifecycle

### Q1: Where should `Browser.setDownloadBehavior` write in-flight downloads, and should Stop restore Chrome's default download behavior?
- **Selected:** Stage into `<capture_dir>/downloads/.cdp_staging/`, finalize atomically to `downloads/dl-NNNNNN.ext`, reset `Browser.setDownloadBehavior(behavior="default")` and clean up staging dir on Stop.

---

## In-flight cancellation & size caps

### Q1: How should `max_resource_size` and Stop-time unfinished downloads be handled in CDP download mode?
- **Selected:** Cancel in-flight via `Browser.cancelDownload(guid)` if `totalBytes`/`receivedBytes` exceeds `max_resource_size`, remove temp file, record `SKIPPED_TOO_LARGE` (`truncated=True`); on Stop cancel unfinished GUIDs and record `CANCELLED`.

---

## Capability truth & Playwright download event deduplication

### Q1: How should `capabilities["downloads"]` and Playwright's `page.on("download")` handler behave in `main_chrome` mode?
- **Selected:** When `Browser.setDownloadBehavior` succeeds, set `capabilities["downloads"]="supported_cdp_behavior"` and skip Playwright's `UNSUPPORTED_CDP_MODE` row; otherwise keep `"unsupported_main_chrome_no_defaults"` and existing fallback.

---

## Safe test strategy

### Q1: How should Phase 17 verify real CDP download capture safely without touching any real user profile?
- **Selected:** Unit tests (mocked CDP session) + isolated temp Chromium (`--user-data-dir=<tmp>`, `--remote-debugging-port=0`) attached via `connect_over_cdp()` downloading from localhost `HTTPServer`.

---

## Deferred Ideas

None.
