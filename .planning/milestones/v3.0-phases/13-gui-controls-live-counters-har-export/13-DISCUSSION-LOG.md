# Phase 13: GUI Controls, Live Counters & HAR Export — Discussion Log

**Date:** 2026-12-24
**Mode:** Interactive discuss-phase

## Questions & Selections

### 1. Capture Settings Layout (`GUI-01`)
- **Options:** Compact row + `Options…` dialog (Recommended) / Inline collapsible panel
- **Selected:** Compact row (`Screenshots`, `Format`, `Dialogs`) + `Options…` modal with all per-stream checkboxes (disabled while recording).

### 2. Live v2.0 Stream Counters (`GUI-02`)
- **Options:** Second compact counter line in Statistics (Recommended) / Compact subset only
- **Selected:** Lock-free `BrowserManager.get_stream_counters()` snapshot showing all 12 stream counts on existing poll tick.

### 3. Export HAR… (`GUI-03`)
- **Options:** Auto-default last capture dir (Recommended) / Always prompt both
- **Selected:** Uses last finalized capture dir (or prompts directory picker if none), runs `export_capture_to_har()` in background thread emitting `HAR_EXPORT_DONE` / `HAR_EXPORT_ERROR` onto `gui_msg_queue`.

## Deferred Ideas
None.
