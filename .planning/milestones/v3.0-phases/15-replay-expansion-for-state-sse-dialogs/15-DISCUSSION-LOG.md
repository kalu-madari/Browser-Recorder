# Phase 15: Replay Expansion for State, SSE & Dialogs - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-12-24
**Phase:** 15-Replay Expansion for State, SSE & Dialogs
**Areas discussed:** Storage seeding semantics (`--seed-storage`), SSE synthesis & matching (`--replay-sse`), Dialog matching & exhaustion (`--replay-dialogs`), Replay honesty & verdict rules (`RPL-11`)

---

## Storage seeding semantics (`--seed-storage`)

### Q1: Which snapshot per origin should `--seed-storage` seed?

| Option | Description | Selected |
|--------|-------------|----------|
| Earliest `kind=="snapshot"` per origin | Seeds initial state before user interactions mutated it | ✓ |
| Latest `kind=="snapshot"` per origin | Seeds final captured state | |
| You decide | Agent discretion | |

**User's choice:** Earliest `kind=="snapshot"` per origin (recommended).

### Q2: How should `--seed-storage` inject `localStorage` and `sessionStorage`?

| Option | Description | Selected |
|--------|-------------|----------|
| `context.add_init_script()` guarded once-per-origin | Seeds only once per origin so reloads don't overwrite app mutations | ✓ |
| Seed unconditionally on every load | Overwrites app mutations on reload | |
| You decide | Agent discretion | |

**User's choice:** `context.add_init_script()` guarded once-per-origin (recommended).

### Q3: Which cookie source should `--seed-storage` load?

| Option | Description | Selected |
|--------|-------------|----------|
| `session.json["context_cookies"]` normalized for Playwright `add_cookies` | Preserves full unredacted values, skips cleanly if empty | ✓ |
| Reconstruct initial cookies from `cookies.jsonl` | Diff-based reconstruction | |
| You decide | Agent discretion | |

**User's choice:** `session.json["context_cookies"]` normalized for Playwright `add_cookies` (recommended).

### Q4: How should invalid cookies or truncated snapshots be handled?

| Option | Description | Selected |
|--------|-------------|----------|
| Skip only the invalid cookie / warn via `ReplayWarning` | Also warn if seeded snapshot has `truncated=True` | ✓ |
| Fail replay immediately (`ReplayFatal`) | Abort on any invalid cookie or truncated snapshot | |
| You decide | Agent discretion | |

**User's choice:** Skip invalid cookie / warn via `ReplayWarning` (recommended).

---

## SSE synthesis & matching (`--replay-sse`)

### Q1: How should `--replay-sse` match incoming HTTP requests to recorded `sse.jsonl` events?

| Option | Description | Selected |
|--------|-------------|----------|
| Strict `transaction_sequence` match | Synthesize `text/event-stream` when matched transaction has correlated SSE events | ✓ |
| Fallback to URL / `Accept` header | Guess matching for null-seq rows | |
| You decide | Agent discretion | |

**User's choice:** Strict `transaction_sequence` match (recommended).

### Q2: What SSE wire format should `--replay-sse` emit?

| Option | Description | Selected |
|--------|-------------|----------|
| Standard SSE framing omitting default `"message"` `event:` line | `id:`, optional `event:`, multi-line `data:`, `\n\n`, `Content-Type: text/event-stream; charset=utf-8`, `Cache-Control: no-cache` | ✓ |
| Always emit `event:` line | Includes `event: message` explicitly | |
| You decide | Agent discretion | |

**User's choice:** Standard SSE framing omitting default `"message"` `event:` line (recommended).

### Q3: How should `truncated=True` or uncorrelated (`transaction_sequence=None`) `sse.jsonl` rows be handled?

| Option | Description | Selected |
|--------|-------------|----------|
| Fulfill + warn for `truncated=True`; leave uncorrelated as `UnsupportedReplayFeature` | Honest reporting with no silent loss | ✓ |
| Drop truncated or uncorrelated rows silently | Silent omission | |
| Fail replay immediately (`ReplayFatal`) | Immediate abort | |

**User's choice:** Fulfill + warn for `truncated=True`; leave uncorrelated as `UnsupportedReplayFeature` (recommended).

### Q4: When both a saved resource body and correlated `sse.jsonl` events exist, which wins?

| Option | Description | Selected |
|--------|-------------|----------|
| Synthesize from `sse.jsonl` | Streaming SSE responses often lack a saved final body | ✓ |
| Only synthesize when no saved resource body exists | Resource body takes precedence | |
| You decide | Agent discretion | |

**User's choice:** Synthesize from `sse.jsonl` (recommended).

---

## Dialog matching & exhaustion (`--replay-dialogs`)

### Q1: How should `--replay-dialogs` match live `page.on("dialog")` events to `dialogs.jsonl`?

| Option | Description | Selected |
|--------|-------------|----------|
| Match by `(type, message)` first in recorded FIFO order | Resilient to minor order shifts across unrelated dialogs | ✓ |
| Strict global FIFO order | Fails on any order shift | |
| You decide | Agent discretion | |

**User's choice:** Match by `(type, message)` first in recorded FIFO order (recommended).

### Q2: How should recorded `"error"` or `"unknown_open_at_close"` dialog rows be handled?

| Option | Description | Selected |
|--------|-------------|----------|
| Dismiss + emit `ReplayWarning` (and strict `ReplayFatal` / `UnsupportedReplayFeature`) | Never silently pass unresolved dialogs | ✓ |
| Always dismiss silently | No warning/error | |
| Accept `alert`/`beforeunload`, dismiss `confirm`/`prompt` | Synthetic resolution | |

**User's choice:** Dismiss + emit `ReplayWarning` (and strict `ReplayFatal` / `UnsupportedReplayFeature`) (recommended).

### Q3: What should happen on unexpected extra live dialogs?

| Option | Description | Selected |
|--------|-------------|----------|
| Always dismiss + `ReplayFatal` in strict / `ReplayWarning` in non-strict | Prevents Chromium hang and preserves strictness | ✓ |
| Always dismiss + `ReplayWarning` even in strict mode | Weakens strictness | |
| Accept `alert`/`beforeunload`, dismiss `confirm`/`prompt` | No error | |

**User's choice:** Always dismiss + `ReplayFatal` in strict / `ReplayWarning` in non-strict (recommended).

### Q4: What should happen if recorded `dialogs.jsonl` entries remain unconsumed at shutdown?

| Option | Description | Selected |
|--------|-------------|----------|
| Record `UnsupportedReplayFeature` | Prevents false PASS in strict mode | ✓ |
| Emit informational `ReplayWarning` only | Allows PASS | |
| Ignore completely | Silent drop | |

**User's choice:** Record `UnsupportedReplayFeature` (recommended).

---

## Replay honesty & verdict rules (`RPL-11`)

### Q1: When `--seed-storage` is enabled, how should `"web storage"` and `"live cookie changes"` behave?

| Option | Description | Selected |
|--------|-------------|----------|
| Clear `"web storage"` only when snapshots exist and are seeded; keep `"live cookie changes"` as `UnsupportedReplayFeature` | Seeding final `context_cookies` does not replay mid-session diffs | ✓ |
| Clear both whenever `--seed-storage` is enabled | Overclaims replay fidelity | |
| Clear `"web storage"` and downgrade `"live cookie changes"` to `ReplayWarning` | Softens cookie diff reporting | |

**User's choice:** Clear `"web storage"` only when snapshots exist and are seeded; keep `"live cookie changes"` as `UnsupportedReplayFeature` (recommended).

### Q2: If `web_storage.jsonl` has only mutation events (zero snapshots)?

| Option | Description | Selected |
|--------|-------------|----------|
| Keep `"web storage"` reported as `UnsupportedReplayFeature` | No snapshot was available to seed | ✓ |
| Clear `"web storage"` anyway | Overclaims replay | |
| You decide | Agent discretion | |

**User's choice:** Keep `"web storage"` reported as `UnsupportedReplayFeature` (recommended).

### Q3: When should `--replay-sse` clear `"SSE events"`?

| Option | Description | Selected |
|--------|-------------|----------|
| Only when zero uncorrelated and zero unconsumed SSE sequences remain | Report exact leftover count otherwise | ✓ |
| Clear whenever `--replay-sse` is enabled | Ignores leftovers | |
| You decide | Agent discretion | |

**User's choice:** Only when zero uncorrelated and zero unconsumed SSE sequences remain (recommended).

### Q4: When should `--replay-dialogs` clear `"dialogs"`?

| Option | Description | Selected |
|--------|-------------|----------|
| Only when zero unconsumed and zero `"error"` / `"unknown_open_at_close"` entries remain; keep other streams `UnsupportedReplayFeature` | Strict honesty across all v2.0 streams | ✓ |
| Clear `"dialogs"` whenever `--replay-dialogs` is passed | Warn only for leftovers | |
| You decide | Agent discretion | |

**User's choice:** Only when zero unconsumed and zero `"error"` / `"unknown_open_at_close"` entries remain (recommended).

---

## the agent's Discretion

- Non-polluting once-per-origin guard mechanism inside `add_init_script()`.
- Module decomposition inside `replay/` (`replay/state.py` vs cohesive helpers in `replay/session.py` and `replay/network.py`).
- Test layout covering `RPL-08`..`RPL-11`, `tcp_connections == 0`, strict vs non-strict verdicts, and default-off backwards compatibility.

## Deferred Ideas

- Replaying `cookies.jsonl` mid-session diffs chronologically.
- Replaying `indexeddb.jsonl`, `cache_storage.jsonl`, `workers.jsonl`, `messaging.jsonl`, or `webrtc.jsonl`.
- Replaying `web_storage.jsonl` mutation events chronologically after initial snapshot seeding.
