# Phase 7: DOM & Interaction Completeness - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-24
**Phase:** 07-dom-interaction-completeness
**Areas discussed:** High-frequency throttling & mutation bounds, Idle flush & SPA DOM snapshot cadence, Closed Shadow DOM representation

---

## High-Frequency Event Throttling & Mutation Payload Bounds

| Option | Description | Selected |
|--------|-------------|----------|
| Throttle 100ms + byte caps | Throttle continuous events at ~100ms; cap childList HTML at 4KB/node (16KB/mutation) and oldValue/oldText at 2KB | ✓ |
| Unthrottled + byte caps | Capture every high-frequency event unthrottled with the same caps | |
| Skip continuous moves | Skip pointermove/touchmove/dragover and capture discrete events only | |

**User's choice:** Throttle 100ms + byte caps (recommended)

---

## Idle Mutation Flush & SPA DOM Snapshots

| Option | Description | Selected |
|--------|-------------|----------|
| 250ms idle flush + 200ms debounced SPA snapshots | Flush mutations every 250ms + pagehide/beforeunload/SPA nav; debounce SPA DOM snapshots 200ms | ✓ |
| 100ms flush + immediate SPA snapshots | Faster flush and un-debounced snapshots on every pushState/replaceState | |
| 500ms flush + popstate/hashchange only | Slower flush and skip pushState/replaceState snapshots | |

**User's choice:** 250ms idle flush + 200ms debounced SPA snapshots (recommended)

---

## Closed Shadow DOM Representation

| Option | Description | Selected |
|--------|-------------|----------|
| Track via WeakMap + `"open_and_new_closed"` | Emit `<template shadowrootmode="closed">` for newly attached closed roots; capability `"open_and_new_closed"` | ✓ |
| Attempt pre-existing closed roots | Impossible in standard DOM JS | |

**User's choice:** Track via WeakMap + `"open_and_new_closed"` (recommended)

---

## Agent's Discretion

- Exact SPA navigation binding name and JS truncation helper structure.

## Deferred Ideas

None.
