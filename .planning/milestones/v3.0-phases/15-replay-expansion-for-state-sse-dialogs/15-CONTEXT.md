# Phase 15: Replay Expansion for State, SSE & Dialogs - Context

**Gathered:** 2026-12-24
**Status:** Ready for planning

<domain>
## Phase Boundary

Add three opt-in Strict Mock Mode replay flags on `replay_cli.py` and `ReplaySession` — `--seed-storage` (`RPL-08`), `--replay-sse` (`RPL-09`), and `--replay-dialogs` (`RPL-10`) — executing strictly offline (`tcp_connections == 0`), while preserving honest `UnsupportedReplayFeature` reporting so only genuinely replayed features clear their unsupported entries (`RPL-11`).

</domain>

<decisions>
## Implementation Decisions

### CLI & Session Opt-In API (`RPL-08`, `RPL-09`, `RPL-10`)
- **D-01:** Add opt-in keyword-only flags `seed_storage: bool = False`, `replay_sse: bool = False`, and `replay_dialogs: bool = False` on `ReplaySession.__init__()`, and matching CLI flags `--seed-storage`, `--replay-sse`, and `--replay-dialogs` on `replay_cli.py` (all default `False` so existing strict replay behavior is 100% preserved).

### Storage Seeding Semantics (`--seed-storage`, `RPL-08`)
- **D-02:** When `seed_storage=True`, select the **earliest** `kind == "snapshot"` record per origin from `web_storage.jsonl` (initial state before user interactions mutated it).
- **D-03:** Inject per-origin `localStorage` and `sessionStorage` via `context.add_init_script()` guarded once-per-origin so reloads and subsequent same-origin navigations do not overwrite runtime mutations written by the application.
- **D-04:** Seed cookies from `session.json["context_cookies"]`, normalized for Playwright `context.add_cookies()` while preserving full unredacted cookie values. Do not reconstruct cookies from `cookies.jsonl`.
- **D-05:** If an individual cookie fails Playwright validation, skip only that cookie and emit a `ReplayWarning` (do not crash replay). Emit a `ReplayWarning` if any seeded `web_storage.jsonl` snapshot has `truncated: true`.

### SSE Synthesis & Matching (`--replay-sse`, `RPL-09`)
- **D-06:** Match recorded `sse.jsonl` events strictly by `transaction_sequence` (`txn["sequence"]`) inside `NetworkInterceptor` — never guess by URL or `Accept` header for uncorrelated rows.
- **D-07:** Synthesize standard W3C SSE wire framing (`id:` when present, `event:` only when non-empty and not `"message"`, multi-line `data:` split per line, `\n\n` terminator) with `Content-Type: text/event-stream; charset=utf-8` and `Cache-Control: no-cache`, using recorded HTTP status if valid 2xx else `200`.
- **D-08:** When `replay_sse=True` and a matched transaction has correlated `sse.jsonl` events, synthesize from `sse.jsonl` (taking precedence over any saved `resource` body on that transaction). Emit a `ReplayWarning` for any `truncated: true` SSE event fulfilled.
- **D-09:** Leave uncorrelated (`transaction_sequence is None`) `sse.jsonl` rows honestly reported as `UnsupportedReplayFeature`.

### Dialog Matching & Exhaustion (`--replay-dialogs`, `RPL-10`)
- **D-10:** Match live `page.on("dialog")` events to recorded `dialogs.jsonl` entries by `(type, message)` first, FIFO among identical keys (resilient to minor order shifts across unrelated dialogs).
- **D-11:** For matched `"accepted"` / `"dismissed"` rows, invoke `dialog.accept(prompt_text=...)` (passing `user_input` for `prompt`) or `dialog.dismiss()`. For recorded `"error"` or `"unknown_open_at_close"` rows, dismiss the dialog and record `ReplayWarning` plus `UnsupportedReplayFeature` / strict `ReplayFatal` so unresolved recorded dialogs never silently pass.
- **D-12:** For unexpected extra live dialogs with no matching recorded entry, always dismiss (preventing browser hang) and emit `ReplayFatal` in strict mode or `ReplayWarning` in non-strict mode.
- **D-13:** At shutdown, if any recorded `dialogs.jsonl` entries remain unconsumed, record `UnsupportedReplayFeature` reporting the unconsumed count.

### Replay Honesty & Verdict Policy (`RPL-11`)
- **D-14:** Clear `"web storage"` `UnsupportedReplayFeature` only when `seed_storage=True` AND at least one `kind == "snapshot"` record existed and was seeded. If `web_storage.jsonl` contains only mutation events (zero snapshots), keep `"web storage"` reported as `UnsupportedReplayFeature`. Keep `"live cookie changes"` honestly reported as `UnsupportedReplayFeature` even when `seed_storage=True` (seeding final `context_cookies` does not replay mid-session diffs).
- **D-15:** Clear `"SSE events"` `UnsupportedReplayFeature` only when `replay_sse=True` AND zero uncorrelated (`transaction_sequence is None`) and zero unconsumed SSE sequences remain at shutdown; otherwise report the exact remaining count as `UnsupportedReplayFeature`.
- **D-16:** Clear `"dialogs"` `UnsupportedReplayFeature` only when `replay_dialogs=True` AND zero unconsumed and zero `"error"` / `"unknown_open_at_close"` dialog entries remain at shutdown; otherwise report them as `UnsupportedReplayFeature`.
- **D-17:** Keep all other un-replayed streams (`webrtc`, `indexeddb`, `cache_storage`, `workers`, `messaging`, `websocket`, `interactions`, `mutations`, `downloads`) strictly reported as `UnsupportedReplayFeature`.

### Agent's Discretion
- Non-polluting once-per-origin guard mechanism inside `add_init_script()` (e.g., avoid adding enumerable keys to `localStorage` that could change `localStorage.length` / `Object.keys(localStorage)`).
- Whether to organize helper logic into cohesive module(s) inside `replay/` (e.g. `replay/state.py` or focused helpers in `replay/session.py` / `replay/network.py`) without duplicating matching/framing code.
- Exact test layout covering `RPL-08`..`RPL-11`, offline `tcp_connections == 0`, strict vs non-strict verdicts, and default-off backwards compatibility.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & Roadmap
- `.planning/REQUIREMENTS.md` — `RPL-08`, `RPL-09`, `RPL-10`, `RPL-11`
- `.planning/ROADMAP.md` — Phase 15 goal and success criteria

### Replay Engine & CLI
- `replay_cli.py` — CLI entry point and exit codes (`0` PASS, `1` FAIL/PARTIAL, `2` arg/dir error)
- `replay/session.py` — `ReplaySession`, `_OBSERVATIONAL_V2_STREAMS`, `_BEHAVIORAL_V2_STREAMS`, `_launch_browser()`, `_install_network_interceptor()`, `_replay_navigations()`
- `replay/network.py` — `NetworkInterceptor._fulfill_route()`, `_STRIP_RESPONSE_HEADERS`
- `replay/loader.py` — `RecordingLoader.session_info()`, `iter_optional_jsonl()`
- `replay/errors.py` — `ReplayFatal`, `ReplayWarning`, `UnsupportedReplayFeature`

### Producer Schemas (Read-Only Reference)
- `browser_manager.py` — `cookies.jsonl` (~line 701), `web_storage.jsonl` (~line 2295, 2325), `dialogs.jsonl` (~line 2787, 2817, 2827), `sse.jsonl` (~line 3011)

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `ReplaySession._launch_browser()` already isolates Chromium with `--proxy-server=http://127.0.0.1:1`, `--proxy-bypass-list=<-loopback>`, and `service_workers="block"`.
- `RecordingLoader.iter_optional_jsonl(filename, label=...)` already streams optional v2.0 JSONL manifests with path containment and EOF truncation tracking.
- `NetworkInterceptor._fulfill_route()` already strips hop-by-hop headers, checks status validity, and commits/notifies `SequenceCoordinator` strictly after confirmed `route.fulfill()`.

### Established Patterns
- All `replay/` code is single-threaded and uses structured exceptions from `replay/errors.py`.
- `ReplaySession._load_recording()` checks `_BEHAVIORAL_V2_STREAMS` and emits `UnsupportedReplayFeature` when count > 0; with opt-in flags, deferral of those entries until post-navigation/shutdown lets us report exact unconsumed/uncorrelated counts honestly (`D-14`..`D-16`).
- `browser_manager.py` / `storage_probes.py` emits `web_storage.jsonl` snapshots with `kind == "snapshot"`, `origin`, `storages: {"localStorage": {...}, "sessionStorage": {...}}`, `truncated` (either storage key may be omitted when empty).
- `browser_manager.py` emits `dialogs.jsonl` rows with `type`, `message`, `default_prompt`, `action` (`"accepted"` / `"dismissed"` / `"error"` / `"unknown_open_at_close"`), `user_input`.
- `browser_manager.py` emits `sse.jsonl` rows with `transaction_sequence` (nullable int), `event_name`, `sse_event_id`, `data`, `truncated`.

### Integration Points
- `replay_cli.py`: add `--seed-storage`, `--replay-sse`, `--replay-dialogs`.
- `replay/session.py`: add constructor kwargs, cookie/storage seeding before navigation, `page.on("dialog", ...)` handler before navigation, post-navigation/shutdown honesty checks for unconsumed SSE/dialog entries.
- `replay/network.py`: accept optional SSE lookup/synthesis callback or dict keyed by `transaction_sequence`, mark sequences consumed strictly after confirmed `route.fulfill()`.

</code_context>

<specifics>
## Specific Ideas

- Never modify `gcode` / `gemini_code/` / `pyproject.toml`.
- Keep full unredacted cookies, `localStorage`, `sessionStorage`, SSE data, and dialog `user_input` intact.
- Existing `test_replay_*` and `test_phase5_repo_gates.py` tests must continue passing with zero behavior change when all 3 flags are `False`.
- Note on `replay/network.py`: when synthesizing SSE via `route.fulfill()`, strip `content-encoding` / `content-length` and set `Content-Type: text/event-stream; charset=utf-8` + `Cache-Control: no-cache` so `EventSource` parses it cleanly with zero TCP traffic.

</specifics>

<deferred>
## Deferred Ideas

- Replaying `cookies.jsonl` mid-session diffs chronologically.
- Replaying `indexeddb.jsonl`, `cache_storage.jsonl`, `workers.jsonl`, `messaging.jsonl`, or `webrtc.jsonl`.
- Replaying `web_storage.jsonl` mutation events chronologically after initial snapshot seeding.

</deferred>

---

*Phase: 15-Replay Expansion for State, SSE & Dialogs*
*Context gathered: 2026-12-24*
