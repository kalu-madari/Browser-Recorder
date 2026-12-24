# Phase 7: DOM & Interaction Completeness - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Close all DOM, mutation, and interaction capture gaps in default Playwright + CDP modes (`isolated` and `main_chrome`): idle/unload/SPA mutation flushing (`DOM-01`), bounded rich `childList`/`attributes`/`characterData` mutation payloads (`DOM-02`), expanded interaction events with throttling (`DOM-03`), keyboard modifiers / clipboard / `contenteditable` / file input metadata (`DOM-04`), closed Shadow DOM snapshot serialization via `WeakMap` (`DOM-05`), and SPA/unload DOM snapshots (`DOM-06`).

</domain>

<decisions>
## Implementation Decisions

### High-Frequency Event Throttling & Mutation Payload Bounds (`DOM-02`, `DOM-03`)
- **D-01:** Throttle high-frequency interaction events (`pointermove`, `touchmove`, `wheel`, `dragover`, `scroll`, `resize`, `selectionchange`) at **100 ms** per event type (leading/trailing so start and latest state are preserved). Keep discrete events (`click`, `dblclick`, `mousedown`, `mouseup`, `pointerdown`, `pointerup`, `pointercancel`, `touchstart`, `touchend`, `touchcancel`, `dragstart`, `dragend`, `drop`, `contextmenu`, `keydown`, `keyup`, `input`, `change`, `submit`, `focus`, `blur`, `copy`, `cut`, `paste`, `visibilitychange`, `mouseenter`, `mouseleave`) unthrottled (with `mouseenter`/`mouseleave` optionally throttled only if excessive, keeping hover capture accurate).
- **D-02:** Capture bounded rich mutation details in `mutations.jsonl`:
  - `childList`: serialized added/removed node HTML previews capped at **4 KB per node / 16 KB per mutation**, plus `truncated` flag when capped.
  - `attributes`: enable `attributeOldValue: true` on `MutationObserver` and include `old_val` capped at **2 KB** (plus `val` capped at **2 KB**).
  - `characterData`: enable `characterDataOldValue: true` on `MutationObserver` and include `old_text` capped at **2 KB** (plus `text` capped at **2 KB**).

### Interaction Details (`DOM-04`)
- **D-03:** Enrich `InteractionRecord` (`models.py`) with optional backward-compatible fields (default `None` / `{}` / `[]`):
  - `modifiers`: `{"ctrl": bool, "shift": bool, "alt": bool, "meta": bool}` plus `key_code: Optional[str]` and `repeat: Optional[bool]` for keyboard events.
  - `clipboard_data`: `Optional[str]` (unredacted per data policy, bounded by `max_request_body_size` / 64 KB preview cap) for `copy`, `cut`, `paste`.
  - `files`: `Optional[List[Dict[str, Any]]]` (file `name`, `size`, `type`, `last_modified`) for `<input type="file">`.
  - Support `contenteditable` element text values in `target_value` (`value_recorded = True`).
  - Keep `InteractionRecord` fields backward-compatible with v1/v2/v3 replay loader.

### Idle Mutation Flush & SPA DOM Snapshots (`DOM-01`, `DOM-06`)
- **D-04:** Flush `pendingMutations` on a **250 ms idle timer** (re-armed on new mutations), on `pagehide`, `beforeunload`, `visibilitychange` (when hidden), and immediately before SPA route transitions (`pushState`, `replaceState`, `popstate`, `hashchange`) so the final `<= 50` JS-driven mutations are never silently dropped.
- **D-05:** Trigger `capture_dom` snapshots (debounced **200 ms** to coalesce rapid redirects) on SPA route changes (`pushState`, `replaceState`, `popstate`, `hashchange`) and best-effort on `pagehide`/`beforeunload` (in addition to `page.on("load")`). Keep strict `RECORDING` state gating (`can_admit_new()`).

### Closed Shadow DOM Tracking (`DOM-05`)
- **D-06:** Track newly created `closed` shadow roots in a `WeakMap` inside the `Element.prototype.attachShadow` init-script hook (using a non-enumerable accessor or shared closure property consulted by `DOM_SERIALIZER_JS`), emitting `<template shadowrootmode="closed">...</template>` during serialization without mutating the live DOM or altering the return value of `attachShadow`.
- **D-07:** Update `session.json["capabilities"]["shadow_dom"]` in Playwright modes to `"open_and_new_closed"` (keeping `"disabled_pure_cdp"` untouched in `main_chrome_cdp`). Pre-existing closed roots created before init script injection remain honestly documented as unavailable.

### Agent's Discretion
- Exact helper/binding names for SPA navigation notification (`window.__recorder_spa_event` or reusing `expose_binding`).
- Clean JS truncation helper formatting for `childList` HTML previews and `clipboard_data` cap (64 KB default).
- Exact `max_mutation_batch_size` safety guard if a page generates massive bursts.

</decisions>

<canonical_refs>
## Canonical References

- `.planning/PROJECT.md` — v2.0 goals, unredacted data policy, repo boundaries
- `.planning/REQUIREMENTS.md` — `DOM-01`..`DOM-06`
- `.planning/ROADMAP.md` — Phase 7 scope and success criteria
- `browser_manager.py` — `DOM_SERIALIZER_JS`, init script (`attachShadow`, `MutationObserver`, `flushMutations`, `eventsToCapture`, `interactionHandler`), `capture_frame_dom()`, `on_page()`
- `models.py` — `InteractionRecord`, `MutationRecord`, `DOMSnapshotRecord`
- `network_recorder.py` — `handle_interaction()` / `handle_mutation()` (or `record_interaction` / `record_mutation`)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `browser_manager.py`: `Element.prototype.attachShadow` is already hooked (line 681) to call `observeMutations(shadowRoot)` — extending it with a `WeakMap` registry is minimal and non-invasive.
- `browser_manager.py`: `DOM_SERIALIZER_JS` is invoked directly by `capture_frame_dom()` (resistant to page tampering of `window.__recorder_serializeDOM`).
- `models.InteractionRecord`: dataclass with `to_dict()` returning `asdict(self)`; adding defaulted optional fields stays 100% backward-compatible with existing tests and `storage.py`.

### Integration Points
- `browser_manager.py` `expose_binding` callbacks for `record_mutation`, `record_interaction`, and new `notify_spa_nav` / `flush_dom_unload`.
- `browser_manager.py` `apply_capabilities()` updates `"shadow_dom": "open_and_new_closed"` when `self.cfg.enable_dom_snapshots` is True (non-pure-CDP modes).
- `browser_manager.py` `page.on("load")` stays intact alongside debounced SPA snapshot requests routed through `self._enqueue_command({"action": "capture_dom", ...}, critical=False)`.

</code_context>

<specifics>
## Specific Ideas

- Never mutate the live DOM or break page-visible behavior of `attachShadow`, `history.pushState`, `history.replaceState`, or event listeners (keep listeners `{ capture: true, passive: true }`).
- For `clipboard_data`, note that `paste` reads `event.clipboardData?.getData('text/plain')`, while `copy`/`cut` reads `event.clipboardData?.getData('text/plain') || window.getSelection()?.toString() || ''` (since browsers often leave `clipboardData` empty on `copy`/`cut` read).

</specifics>

<deferred>
## Deferred Ideas

None — discussion stayed within Phase 7 scope.

</deferred>

---

*Phase: 07-DOM & Interaction Completeness*
*Context gathered: 2026-12-24*
