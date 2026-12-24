# Phase 2: Replay Truthfulness, Strict Isolation & Path Safety - Research

**Researched:** 2026-12-23
**Domain:** Offline Playwright Strict Mock Mode replay engine, Windows path containment, streaming JSONL parsing, deterministic request matching & sequence coordination
**Confidence:** HIGH (all in-repo findings read verbatim this session; Playwright `1.65.2` signatures inspected directly via Python)

## Summary

Phase 2 hardens the offline replay engine (`replay/*.py` and `replay_cli.py`) to close all 8 assigned requirements (`RPL-01..07`, `SAF-06`). Every file in `replay/` was read line-by-line this session alongside Phase 1's finalized `schema_version=2` contract in `models.py` (`SCHEMA_VERSION = 2`, `validate_schema_version`, `BodyStatus`, `failure_group_id`, `failure_ambiguity`, `post_data_sha256`, `collision_candidates`).

The current replay engine has concrete, high-impact truthfulness and safety gaps:
- **`replay/loader.py`**: `resolve_path()` does a bare `os.path.join(self.capture_dir, relative_path)` with zero traversal/Windows rejection (`SAF-06`). `_stream_jsonl()` silently swallows malformed final lines with only a `logger.warning` (`RPL-06`) and `_parse_line()` returns `None` for blank lines (`RPL-06`). `session_info()` never calls `validate_schema_version()`. `load_request_body()` passes no `expected_sha256`.
- **`replay/matcher.py`**: `_recorded_body_sha256()` ignores Phase 1's `post_data_sha256` and returns `None` for binary bodies (`RPL-04`). `_candidates_interchangeable()` ignores response headers (`RPL-04`). `load_transactions()` mixes failure transactions into the same `_pool` list and consumes them blindly via `failures[0]` without `failure_group_id` deduplication.
- **`replay/network.py`**: `handle_route()` consumes transactions *before* `route.fulfill`/`route.abort` succeeds (no two-phase `peek -> dispatch -> commit`, `RPL-05`). `_fulfill_route()` coerces missing/zero status to `200` (`txn.get("status") or 200`), does not validate `int` in `100..599`, passes `body=b""` on `204`/`304`, and swallows `route.fulfill`/`route.abort` exceptions as warnings (`RPL-05`). `SequenceCoordinator.notify()` is never called (`RPL-02`).
- **`replay/session.py`**: `_launch_browser()` uses `ignore_https_errors=True` with no `service_workers="block"` (`RPL-03`). `_install_network_interceptor()` never installs `context.route_web_socket(...)` (`RPL-03`). `_load_recording()` reads `manifest.jsonl` three times (once for `sequences`, once for `matcher`, once in `discover_page_ids`) (`RPL-07`). `ReplayResult.success` only checks `len(self.fatal_mismatches) == 0`, completely ignoring pending transactions, warnings, unsupported features, zero-nav sessions, and truncated JSONL tails (`RPL-01`).

**Primary recommendation:** Implement Phase 2 in 3 cohesive wave-ordered plans: (1) `02-01` Loader containment, `schema_version` validation, EOF/blank-line corruption handling & single-pass streaming (`SAF-06`, `RPL-06`, `RPL-07`); (2) `02-02` Matcher binary body & header identity, failure grouping, two-phase `NetworkInterceptor` dispatch & `SequenceCoordinator.notify()` (`RPL-02`, `RPL-04`, `RPL-05`); (3) `02-03` Strict offline isolation (`service_workers="block"`, `route_web_socket`, `ignore_https_errors=False`), honest `PASS`/`PARTIAL` verdicts, `replay_cli.py` flags/exit codes & live local HTTP+WS integration tests (`RPL-01`, `RPL-03`).

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| SAF-06 | Enforce capture-root containment in `replay/loader.py` `resolve_path` via pre-join Windows syntactic rejection + `Path.resolve(strict=False).is_relative_to(base_real)` | Section 5 specifies exact pre-join rules and `RecordingCorruption` raising |
| RPL-01 | Strict `PASS` requires 0 fatal mismatches, 0 pending required txns, 0 required unsupported features, 0 truncated JSONL tails; explicit `--non-strict` `PARTIAL` policy | Section 1 maps `ReplayResult.success` and `ReplaySession` gaps |
| RPL-02 | Wire `SequenceCoordinator.notify()` after confirmed fulfill/abort dispatch (no double-notify) | Section 1 shows `SequenceCoordinator` is instantiated but `notify()` is never called |
| RPL-03 | Strict offline isolation: `service_workers="block"`, `route_web_socket(re.compile(r"^wss?://", re.IGNORECASE))`, `ignore_https_errors=False` default | Section 2 verifies Playwright `1.65.2` signatures verbatim |
| RPL-04 | Exact binary `post_data_sha256` equality and full response identity (status, headers per policy, body hash, error) | Section 3 defines exact header normalization policy for `_candidates_interchangeable()` |
| RPL-05 | Two-phase `peek -> dispatch -> commit`; fatal on `route.fulfill`/`route.abort` failures; validate int status `100..599`; handle `204`/`304` with no body | Section 1 pinpoints lines in `replay/network.py` |
| RPL-06 | Surface malformed final JSONL lines as corruption warning/fatal per policy; fix blank-line `None` yields | Section 4 defines exact `_stream_jsonl` EOF and blank-line contract |
| RPL-07 | Single-pass streaming load populating compact matcher index, `<10 MB` `tracemalloc` on 100k lines | Section 4 maps all 3 current passes in `replay/session.py` to 1 pass |
</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Path containment (`resolve_path`) | `replay/loader.py` | `replay/errors.py` | Single gate for all disk reads relative to `capture_dir` |
| Single-pass JSONL streaming & EOF/blank-line policy | `replay/loader.py` | `replay/session.py` | Loader owns file I/O and truncation reporting |
| Schema version validation (`v1` compat, `v2` native) | `replay/loader.py` | `models.py` | Reuse Phase 1 `validate_schema_version()` verbatim |
| Deterministic request/body/header matching & failure groups | `replay/matcher.py` | — | Pure in-memory index; no Playwright or filesystem coupling |
| Two-phase route dispatch & status/body validation | `replay/network.py` | `replay/coordinator.py` | Owns Playwright route lifecycle and confirmed dispatch |
| Offline browser isolation & `PASS`/`PARTIAL` verdict | `replay/session.py` | `replay_cli.py` | Orchestrates context launch, WS route blocking, and final report |

## 1. Exact Line-Level Findings in `replay/*.py` and `replay_cli.py`

### `replay/loader.py` (`SAF-06`, `RPL-06`, `RPL-07`)
- **Lines 241–243 (`resolve_path`)** `[VERIFIED: replay/loader.py:241-243]`:
  ```python
  def resolve_path(self, relative_path: str) -> str:
      """Return the absolute path for a recording-relative file reference."""
      return os.path.join(self.capture_dir, relative_path)
  ```
  Gap (`SAF-06`): No pre-join rejection of `""`, `\x00`, absolute, drive-relative, UNC, leading slashes, or `..`, and no post-join `Path.resolve(strict=False).is_relative_to(base_real)` containment check.
- **Lines 70–91 (`_stream_jsonl` final line)** `[VERIFIED: replay/loader.py:70-91]`:
  Swallows `json.JSONDecodeError` on the last line with only `logging.getLogger(__name__).warning("Truncated/malformed final JSONL record in %s (line %d) — skipped", ...)`. Callers (`ReplaySession`, `ReplayResult`) have no way to know a tail was truncated (`RPL-06`, `RPL-01`).
- **Lines 94–99 (`_parse_line` blank lines)** `[VERIFIED: replay/loader.py:94-99]`:
  Returns `None` on blank lines (`# Blank lines are silently skipped; return None  # caller must filter None`), requiring every caller to filter `None` (`RPL-06`).
- **Lines 151–167 (`session_info`)** `[VERIFIED: replay/loader.py:151-167]`:
  Loads `session.json` but never calls `models.validate_schema_version()` (`REC-14` / `RPL-01`).
- **Lines 318–323 (`load_request_body`)** `[VERIFIED: replay/loader.py:318-323]`:
  Calls `self.load_body(post_data_file)` without passing `expected_sha256=txn.get("post_data_sha256")`.

### `replay/matcher.py` (`RPL-04`, `RPL-05`)
- **Lines 282–292 (`_recorded_body_sha256`)** `[VERIFIED: replay/matcher.py:282-292]`:
  Only hashes inline `txn.get("post_data")` (UTF-8 encoded with `errors="replace"`). Ignores Phase 1's `post_data_sha256` field (`[VERIFIED: models.py:143]`: `post_data_sha256: Optional[str] = None`), leaving binary `post_data_file` bodies unverified (`RPL-04`).
- **Lines 295–311 (`_candidates_interchangeable`)** `[VERIFIED: replay/matcher.py:295-311]`:
  Checks only `status`, `(resource or {}).get("sha256")`, and `error`. Completely ignores `response_headers` (`RPL-04`).
- **Lines 139–266 (`match`, `match_failure`, `_consume`)** `[VERIFIED: replay/matcher.py:139-266]`:
  Mutates `_pool` immediately on match with no `peek` / `commit` split (`RPL-05`). `match_failure()` pops `failures[0]` without accounting for `failure_group_id` (`[VERIFIED: models.py:141]`: `failure_group_id: Optional[str] = None`).

### `replay/network.py` (`RPL-02`, `RPL-05`)
- **Lines 141–179 (`handle_route`)** `[VERIFIED: replay/network.py:141-179]`:
  Calls `self.matcher.match(...)` or `self._try_match_failure(...)` which immediately removes the transaction from `_pool` before `route.fulfill()` / `route.abort()` runs (`RPL-05`).
- **Lines 185–238 (`_fulfill_route`)** `[VERIFIED: replay/network.py:185-238]`:
  - Line 187: `status = txn.get("status") or 200` — silently coerces missing/`None`/`0` status to `200` (`RPL-05`).
  - No `isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599` check (`RPL-05`).
  - For `204`/`304`, passes `body=body if body else b""` instead of omitting `body` (`RPL-05`).
  - Line 237–238: `except Exception as exc: logger.warning("route.fulfill failed ...")` — swallows dispatch failure instead of invoking `self.on_mismatch(ReplayFatal(...))` (`RPL-05`).
  - Never calls `coordinator.notify(seq)` (`RPL-02`).
- **Lines 248–272 (`_abort_route`)** `[VERIFIED: replay/network.py:248-272]`:
  - Line 271–272: swallows `route.abort` exceptions as `logger.warning` instead of calling `self.on_mismatch(ReplayFatal(...))` (`RPL-05`).
  - Never calls `coordinator.notify(seq)` (`RPL-02`).

### `replay/pages.py` (`RPL-07`)
- **Lines 110–126 (`discover_page_ids`)** `[VERIFIED: replay/pages.py:110-126]`:
  Calls `loader.iter_transactions()` a third time purely to collect unique `page_id` values. Should be fed from the single streaming pass in `ReplaySession._load_recording()` (`RPL-07`).

### `replay/coordinator.py` (`RPL-02`)
- **Lines 61–73 (`notify`)** `[VERIFIED: replay/coordinator.py:61-73]`:
  Already guards against duplicate notification (`if sequence in self._completed: raise ReplaySequenceMismatch(...)`), but is never invoked anywhere in `replay/network.py` or `replay/session.py`.

### `replay/session.py` (`RPL-01`, `RPL-03`, `RPL-07`)
- **Lines 122–135 (`_load_recording`)** `[VERIFIED: replay/session.py:122-135]`:
  Iterates `self.loader.iter_transactions()` **three times**:
  1. `for txn in self.loader.iter_transactions(): sequences.append(txn["sequence"])`
  2. `self.matcher.load_transactions(self.loader.iter_transactions())`
  3. `self.page_manager.discover_page_ids(self.loader)`
- **Lines 141–148 (`_launch_browser`)** `[VERIFIED: replay/session.py:141-148]`:
  Line 147: `self._context = self._browser.new_context(ignore_https_errors=True)` — missing `service_workers="block"` and defaults to `ignore_https_errors=True` (`RPL-03`).
- **Lines 150–167 (`_install_network_interceptor`)** `[VERIFIED: replay/session.py:150-167]`:
  Installs `self._context.route("**/*", ...)` but never installs `self._context.route_web_socket(...)` (`RPL-03`).
- **Lines 169–182 (`_replay_navigations`)** `[VERIFIED: replay/session.py:169-182]`:
  If `nav_records` is empty or `recorded_page_ids` is empty, logs a warning and returns cleanly — allowing a zero-nav session to report `PASS` (`RPL-01`).
- **Lines 276–305 (`ReplayResult`)** `[VERIFIED: replay/session.py:276-305]`:
  Line 291: `return len(self.fatal_mismatches) == 0` — ignores `pending_transactions`, `warnings` (unsupported features, popups, nav errors), zero-nav, and truncated JSONL tails (`RPL-01`).

### `replay_cli.py` (`RPL-01`)
- **Lines 70–83 (`main`)** `[VERIFIED: replay_cli.py:70-83]`:
  Already uses `--non-strict`. Prints `result` and returns `0 if result.success else 1`. Should remain compatible with `ReplayResult.verdict` (`PASS` / `PARTIAL` / `FAIL`).

### Existing Tests Affected
- `test_replay_foundation.py:173` (`test_truncated_final_line_tolerated`): currently asserts that a truncated final JSONL line is silently skipped. Must be updated in the `RPL-06` plan to assert the new truncation-reporting contract.
- `test_replay_foundation.py:341` (`test_candidates_interchangeable_helper`): currently tests only body SHA and status. Must be updated/extended in the `RPL-04` plan to also verify header comparison under the documented policy.

## 2. Playwright `1.65.2` Isolation Details (`RPL-03`)

Verified directly via Python `inspect.signature` this session `[VERIFIED: python inspect.signature]`:
- `Browser.new_context(...)` accepts:
  - `ignore_https_errors: Optional[bool] = None` — set default to **`False`** in `ReplaySession` (configurable via `ignore_https_errors: bool = False` keyword argument if a caller explicitly needs it).
  - `service_workers: Optional[Literal['allow', 'block']] = None` — set **`service_workers="block"`** unconditionally in strict replay mode so Service Workers cannot bypass context-level route interception.
- `BrowserContext.route_web_socket(self, url: Union[str, Pattern[str], Callable[[str], bool]], handler: Callable[[WebSocketRoute], Any]) -> None`
  - Install **`context.route_web_socket(re.compile(r"^wss?://", re.IGNORECASE), _block_ws)`** before creating any page.
  - `WebSocketRoute.close(self, *, code: Optional[int] = None, reason: Optional[str] = None) -> None` — call `ws.close(code=1008, reason="Blocked by strict offline replay")` without ever calling `ws.connect_to_server()`.
  - Record an `UnsupportedReplayFeature` / fatal mismatch (per strict vs non-strict policy) whenever a WebSocket connection is blocked.

## 3. Response Header Normalization Policy for `_candidates_interchangeable()` (`RPL-04`)

Two recorded transactions sharing `(normalised_url, METHOD, page_id)` with no request-body discriminator are interchangeable **only if** all of the following match:
1. `status` (exact `int`)
2. `(resource or {}).get("sha256")` (exact string or `None`)
3. `error` (exact string or `None`)
4. **Normalized `response_headers`**:
   - Lowercase all header names.
   - Strip hop-by-hop / transport-only headers already stripped by `NetworkInterceptor._fulfill_route`:
     `{"transfer-encoding", "connection", "keep-alive", "upgrade", "content-encoding", "content-length"}`.
   - Strip volatile per-request date/timing headers that do not change response semantics: `{"date"}`.
   - Compare the resulting `{lower_name: value}` dicts for exact equality.

All semantic headers (`content-type`, `cache-control`, `set-cookie`, `location`, `etag`, `vary`, `x-*`, CORS headers) **are preserved** in the comparison so two responses differing in any meaningful header are **not** considered interchangeable.

## 4. Single-Pass Streaming (`RPL-07`) & EOF / Blank-Line Policy (`RPL-06`)

### `_stream_jsonl()` (`RPL-06`)
- Skip blank/whitespace-only lines **inside** `_stream_jsonl()` itself — never `yield None` to callers.
- Track truncated/malformed final lines via an explicit `on_truncation` callback or a `loader.truncated_files: List[dict]` attribute (e.g. `{"label": label, "path": path, "lineno": lineno, "detail": str(exc)}`).
- In strict mode, any recorded truncation triggers a `RecordingCorruption` fatal mismatch (failing `PASS`). In non-strict mode, it records a warning and yields `PARTIAL`.
- Non-final malformed JSON lines continue to raise `RecordingCorruption` immediately in all modes.

### Single-Pass `ReplaySession._load_recording()` (`RPL-07`)
Replace the 3 separate passes over `manifest.jsonl` with **one** streaming pass:
```python
sequences: List[int] = []
seen_pages: List[str] = []
seen_pages_set: set[str] = set()
def _ingest(txn_iter):
    for txn in txn_iter:
        sequences.append(txn["sequence"])
        pid = txn.get("page_id")
        if pid and pid not in seen_pages_set:
            seen_pages_set.add(pid)
            seen_pages.append(pid)
        yield txn

self.matcher.load_transactions(_ingest(self.loader.iter_transactions()))
self.coordinator.load_sequences(sequences)
self.page_manager.set_discovered_page_ids(seen_pages, self.loader.iter_navigations())
```
Memory budget: `tracemalloc` peak `< 10 MB` on 100k manifest lines (verify in `recorder_tests/`). Note: avoid keeping unused heavy dicts (e.g., `request_headers`, `initiator`, `request_cookies`) inside `RequestMatcher` entries — store only the fields needed for matching and fulfillment (`sequence`, `url`, `method`, `page_id`, `status`, `response_headers`, `content_type`, `resource`, `error`, `post_data`, `post_data_sha256`, `post_data_file`, `correlation_state`, `failure_group_id`, `body_status`).

## 5. `resolve_path()` Windows Containment Rules (`SAF-06`)

In `RecordingLoader.resolve_path(self, relative_path: str) -> str`:
1. Compute `self._base_real = Path(self.capture_dir).resolve(strict=True)` once in `__init__`.
2. **Pre-join syntactic rejection** (raise `RecordingCorruption` on any violation):
   - Empty or non-string (`not isinstance(relative_path, str) or not relative_path`)
   - Contains null byte (`"\x00" in relative_path`)
   - Leading slash or backslash (`relative_path.startswith(("/", "\\"))`)
   - UNC prefix (`relative_path.startswith(("\\\\", "//"))`)
   - Windows drive letter or drive-relative (`len(relative_path) >= 2 and relative_path[1] == ":"`, e.g., `C:\foo`, `C:foo`)
   - `os.path.isabs(relative_path)` or `PureWindowsPath(relative_path).is_absolute()`
   - Any `".."` path segment after normalizing `\` to `/` (`".." in relative_path.replace("\\", "/").split("/")`)
3. **Post-join canonical containment**:
   - `candidate = (self._base_real / relative_path).resolve(strict=False)`
   - Check `candidate.is_relative_to(self._base_real)` (catching `ValueError` on Windows cross-drive paths). If `False`, raise `RecordingCorruption`.
   - Return `str(candidate)`.

## 6. Recommended Plan Split (3 Wave-Ordered Plans)

| Plan | Wave | Requirements | Files | Summary |
|------|------|--------------|-------|---------|
| `02-01` | 1 | `SAF-06`, `RPL-06`, `RPL-07` | `replay/loader.py`, `replay/pages.py`, `replay/session.py` (load pass only), `test_replay_foundation.py` (`test_truncated_final_line_tolerated`), `recorder_tests/test_replay_loader.py` | Safe `resolve_path` containment, `validate_schema_version` in `session_info()`, blank-line skip & explicit truncation reporting, `load_request_body` SHA check, single-pass streaming load + 100k-line `<10 MB` `tracemalloc` test |
| `02-02` | 2 | `RPL-02`, `RPL-04`, `RPL-05` | `replay/matcher.py`, `replay/network.py`, `test_replay_foundation.py` (`test_candidates_interchangeable_helper`), `recorder_tests/test_replay_matcher_network.py` | Binary `post_data_sha256` matching, header-aware `_candidates_interchangeable()`, `failure_group_id` handling, two-phase `peek -> dispatch -> commit`, strict status `100..599` & `204`/`304` handling, fatal `route.fulfill`/`route.abort` errors, `SequenceCoordinator.notify()` after confirmed dispatch |
| `02-03` | 3 | `RPL-01`, `RPL-03` | `replay/session.py`, `replay_cli.py`, `recorder_tests/test_replay_isolation.py` | `service_workers="block"`, `route_web_socket(re.compile(r"^wss?://", re.IGNORECASE))`, `ignore_https_errors=False` default, honest `PASS`/`PARTIAL`/`FAIL` verdicts (zero-nav, pending, unsupported features, truncation), live local HTTP+WS isolation tests |

## Environment Availability

Step 2.6: Using existing Python `3.12.10` + Playwright `1.65.2` + `pytest-recorder.ini` environment verified in Phase 1. No new external dependencies required for Phase 2.

## Sources

### Primary (HIGH confidence)
- `replay/loader.py`, `replay/matcher.py`, `replay/network.py`, `replay/pages.py`, `replay/coordinator.py`, `replay/errors.py`, `replay/session.py`, `replay_cli.py` — read verbatim this session
- `models.py:1-200` — read verbatim this session
- `test_replay_foundation.py:1-350` — read verbatim this session
- Playwright `1.65.2` `Browser.new_context`, `BrowserContext.route_web_socket`, `WebSocketRoute.close` — verified via `python -c "import inspect, playwright.sync_api ..."`

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — existing Playwright `1.65.2` + stdlib (`pathlib`, `re`, `hashlib`, `tracemalloc`)
- Architecture: HIGH — every module in `replay/` read directly
- Pitfalls: HIGH — conflicting tests (`test_truncated_final_line_tolerated`, `test_candidates_interchangeable_helper`) identified by exact line

**Research date:** 2026-12-23
**Valid until:** 2027-01-22
