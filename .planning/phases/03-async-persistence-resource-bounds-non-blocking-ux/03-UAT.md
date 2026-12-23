---
status: testing
phase: 03-async-persistence-resource-bounds-non-blocking-ux
source: [03-VERIFICATION.md]
started: 2026-12-23T09:45:00Z
updated: 2026-12-23T10:10:00Z
---

## Current Test

number: 1
name: Visual Tk window responsiveness during live heavy capture Stop and New Session (SAF-08)
expected: |
  The window stays smoothly draggable throughout Stop/Flush and New Session with zero "Not Responding" freeze; buttons disable during flush, status reads "Browser: Stopping & Flushing..." / "Browser: Closing & Draining...", and controls transition cleanly once background threads exit.
awaiting: user re-test after shutdown drain / capture_frame_dom stall fix

## Tests

### 1. Visual Tk window responsiveness during live heavy capture Stop and New Session (SAF-08)
expected: Launch `python main.py`, start recording on a busy page generating continuous network and DOM activity, click **Stop Recording**, wait for completion, then click **New Session** while actively dragging the Tkinter window across the desktop. The window stays smoothly draggable throughout Stop/Flush and New Session with zero "Not Responding" freeze; buttons disable during flush, status reads "Browser: Stopping & Flushing..." / "Browser: Closing & Draining...", and controls transition cleanly once background threads exit.
result: [issue]
reported: |
  First try passed cleanly. On next try, New Session showed: "Previous browser did not exit in time; close it and retry."
  Root cause confirmed in application.log (2026-12-23 15:29:58 -> 15:31:16): snapshot_cookies() timed out after 3.0s while Playwright thread was stuck inside capture_frame_dom / frame.evaluate(sync_js) on page-002 for ~78s (until tab/browser closed), and _drain_commands() continued draining queued commands after stop().
  Fixed in browser_manager.py: stop draining command_queue when not self.running, skip capture_all_frames/capture_frame_dom on stopped/closed/detached pages/frames, close browser immediately if connect_over_cdp finishes after stop(), drain _priority_commands(exiting=True) in finally:, and log warnings for slow DOM captures (>= 2.0s). Note: a single frozen/modal JS tab already inside frame.evaluate() cannot be interrupted cross-thread by Playwright Sync API; slow-capture warning now identifies the offending tab/URL in application.log.

## Summary

total: 1
passed: 0
issues: 1
pending: 0
skipped: 0
blocked: 0

## Gaps
- Manual re-test pending after `browser_manager.py` shutdown drain fix + `H-01`–`H-04` / `M-01`–`M-07` fixes.
