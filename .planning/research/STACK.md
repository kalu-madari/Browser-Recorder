# Technology Stack: Browser Recorder & Replay Hardening

**Project:** Browser Recorder (Remediation Milestone: R1–R14, S1–S11, P1–P7, T1, D1–D4)
**Researched:** 2026-12-22
**Mode:** Stack (Prescriptive)
**Overall Confidence:** HIGH (runtime APIs verified locally against Python `3.12.10` / Playwright `1.65.2`; legal/compliance section flagged LOW as non-legal-advice)

> **Scope & Repo Boundary:** This document covers **Browser Recorder & Replay** only (root Python modules, `replay/`, `extensions/cookie-editor/`, requirements/CI files). Unrelated `gcode` / `gemini_code/` files (`pyproject.toml`, `requirements-gcode.txt`, `tests/`, `GCODE.md`, `gcode.py`) are explicitly **out of scope** and must remain untouched.

---

## Executive Recommendation

Keep **Browser Recorder script-run-only** with a minimal, pinned runtime stack (**Playwright `1.65.2` + `greenlet` `3.5.6` + Python 3.10+ stdlib**) and add a strict, timeout-protected **`pytest` + `pytest-timeout` + `websockets`** dev/test dependency group driven by **GitHub Actions** on `windows-latest` (plus optional `ubuntu-latest` unit job). Do **not** introduce databases, third-party JSON/validation libraries, async GUI bridges, or `pyproject.toml` packaging changes for this milestone.

| Layer | Choice | Version / Pin | Scope | Confidence |
|-------|--------|---------------|-------|------------|
| Language / Runtime | CPython | `>=3.10` (tested `3.12.10`) | Runtime | HIGH |
| Browser Automation | `playwright` | Floor `>=1.60.0,<1.66`; Lock `==1.65.2` | Runtime | HIGH |
| Playwright Coroutine Driver | `greenlet` | Lock `==3.5.6` (Playwright req `<4.0.0,>=3.1.1`) | Runtime (transitive) | HIGH |
| GUI | `tkinter` (`ttk`, `clam`) | Python stdlib | Runtime | HIGH |
| Concurrency / Persistence | `threading`, `queue`, `tempfile`, `hashlib`, `json`, `pathlib`, `dataclasses`, `re`, `mimetypes`, `uuid` | Python stdlib | Runtime | HIGH |
| Test Runner | `pytest` | `>=8.4.2,<10` (target `9.2.0`) | Dev/Test | HIGH |
| Test Hang Guard | `pytest-timeout` | `==2.5.0` (`timeout_method = thread`) | Dev/Test | HIGH |
| WebSocket Test Server | `websockets` | `==15.0.1` (already installed locally) | Dev/Test | HIGH |
| CI | GitHub Actions | `windows-latest` (+ optional `ubuntu-latest`) | CI | HIGH |
| Vendored Extension | Cookie-Editor (Moustachauve) | `1.13.0` (GPL-3.0) | Runtime asset | LOW (compliance advice) |

---

## 1. Runtime Stack & Playwright Pinning (S10, R2, R8, P3)

### 1.1 Exact Pinning Strategy

Currently `requirements.txt` specifies `playwright>=1.40.0` with no lockfile. That lower bound is **already broken** against the current working tree:

- `browser_manager.py:161` passes `no_defaults=True` to `chromium.connect_over_cdp(...)`.
- **`no_defaults` was introduced in Playwright `1.60`** (verified via `playwright.dev` release docs and local `1.65.2` docstring). Installing `1.40.x`–`1.59.x` raises `TypeError: BrowserType.connect_over_cdp() got an unexpected keyword argument 'no_defaults'`.
- `replay/` isolation (P3) relies on `route_web_socket()` (introduced in Playwright `1.48`) and `service_workers="block"`.
- PyPI latest is `1.66.1` (Dec 2026), which introduces behavior changes (`locator.wait_for_function()` promise waiting, aria snapshot `[required]` tags, JS-strict regex rules). **Do not float to `1.66.x`** during a defect-remediation milestone.

**Recommended manifest split (keeps `pyproject.toml` untouched for D4):**

- `requirements.txt` — human-maintained compatible range:
  ```text
  playwright>=1.60.0,<1.66
  ```
- `requirements.lock` — exact tested runtime closure used by CI and reproducible installs:
  ```text
  playwright==1.65.2
  greenlet==3.5.6
  ```
  *(Note: local inspection of `metadata.distribution('playwright').requires` on `1.65.2` confirms `greenlet<4.0.0,>=3.1.1` is its sole runtime dependency.)*
- Optional `playwright-stealth>=1.0.6` stays commented out / unbundled — do **not** make it a runtime dependency.

### 1.2 Version-Safe Playwright APIs (Replacing Fragile Internals)

| Current Pattern | Risk | Version-Safe Replacement | Confidence |
|-----------------|------|--------------------------|------------|
| `getattr(obj, "_impl_obj", obj)._guid` (`network_recorder.py:121-122, 500-501, 566-567, 668-669, 838-839`; faked in `test_recorder_unit.py`) | Private Playwright internals; no stability contract across minor releases. Verified locally that public `Frame` exposes **no** `id`/`guid` method. | Use `weakref.WeakKeyDictionary` mapping public `Frame`/`Request` object instances to recorder-assigned monotonic IDs, plus CDP `frameId` from `Page.frameNavigated` / `Page.getFrameTree` (for frames) and explicit correlation keys (for requests). Never depend on `_impl_obj` or `_guid`. | HIGH |
| `connect_over_cdp(endpoint, no_defaults=True)` (`browser_manager.py:161`) | Leaves `accept_downloads`, font families, focus emulation, and media emulation at the user browser's native settings. Changes download behavior vs `isolated` mode. | Keep `no_defaults=True` for `main_chrome` mode (protects user's daily-driver Chrome). Explicitly branch download handling by mode: `isolated` mode sets `accept_downloads=True` + `downloads_path` on `launch_persistent_context()`; `main_chrome` / remote CDP mode must handle `download.path()` / `save_as()` failures explicitly instead of fabricating `success=True`. | HIGH |
| `download.path()` skipped with fake `success=True` (`browser_manager.py:877-885`) | Produces false capture records (`UNSAVED_METADATA_ONLY`). In Playwright Sync API, `download.path()` blocks the greenlet loop until finished and **throws when connected remotely**. | Check `download.failure()` first; use `download.save_as(target)` inside `isolated` mode to copy out of Playwright's auto-deleted temp dir before context close, compute SHA-256 while streaming the saved file, and record real status/error. Because Sync API forbids calling Playwright objects from another thread, never offload `download.path()`/`save_as()` to a worker thread; keep Playwright calls on the Playwright thread (or record failure/unsupported honestly when remote CDP or timeout applies). | HIGH |
| `new_context(ignore_https_errors=True)` (`replay/session.py:147`) | Allows Service Workers to bypass `context.route()` and lets WebSockets escape offline Strict Mock Mode. | Pass `service_workers="block"` to `new_context()` (and `launch_persistent_context()` if ever used in replay), verified present on both signatures in Playwright `1.65.2`. Install `context.route("**/*", ...)` **and** `context.route_web_socket("**/*", ...)` **before** any page creation; close/abort WebSockets in strict replay mode. Explicitly document or gate `ignore_https_errors` policy per P3. | HIGH |
| `Network.getResponseBody` only | Fails with `Request content was evicted from inspector cache`, cannot read live streams, and hits Chromium's hard DevTools WebSocket/IPC ceiling (~256 MB). | Configure `Network.enable` with explicit `maxResourceBufferSize` and `maxTotalBufferSize` capped to policy. For large or streaming bodies (S2), use `Network.streamResourceContent` (early hook emitting base64 `Network.dataReceived` chunks) **or** `Fetch.takeResponseBodyAsStream` + `IO.read` / `IO.close` (when using `Fetch` interception) to stream chunks straight to bounded temp files/disk. | MEDIUM |

*(Confidence note on CDP streaming: `Network.streamResourceContent` / `Fetch.takeResponseBodyAsStream` availability and exact Chromium IPC buffer caps vary slightly by Chrome build; verify against Playwright's bundled Chromium `1.65.2` during the S2 implementation phase.)*

### 1.3 Verified Playwright `1.65.2` Local API Surface

Verified directly against the installed package:
- `BrowserType.connect_over_cdp(endpoint_url, *, artifacts_dir, headers, is_local, no_defaults, slow_mo, timeout)`
- `Browser.new_context(..., service_workers='allow'|'block', ...)` — supported
- `BrowserType.launch_persistent_context(..., accept_downloads, downloads_path, service_workers='allow'|'block', ...)` — supported
- `BrowserContext.route_web_socket(url, handler)` and `Page.route_web_socket(url, handler)` — supported
- `WebSocketRoute`: `url`, `protocols`, `send`, `close`, `connect_to_server`, `on_message`, `on_close`
- `Download`: `path() -> pathlib.Path`, `save_as(path) -> None`, `failure() -> Optional[str]`
- `Request`: `post_data_buffer`, `sizes`, `redirected_from`, `redirected_to`, `service_worker`, `timing`, `failure`
- `Response`: `body()`, `finished()`, `from_service_worker`, `status`, `headers_array()`, `security_details()`

---

## 2. Persistence, Schema Versioning & Windows Path Safety (R6, R14, S1–S6, S8, S9, P6, P7)

Use **Python stdlib exclusively** for storage, bounded concurrency, schema validation, and path security. This satisfies the project constraint to keep runtime dependencies minimal and avoids C-extension wheel fragility on Windows.

| Requirement | Recommended Stdlib Primitives | Key Implementation Pattern |
|-------------|------------------------------|----------------------------|
| **S1** Collision-proof session dirs | `datetime.now(timezone.utc)`, `uuid.uuid4().hex[:8]`, `pathlib.Path.mkdir(parents=True, exist_ok=False)` | Format `<YYYY-MM-DD_HH-MM-SS_ffffff>_<short_uuid>`; refuse to reuse/truncate an existing directory. |
| **S2** Bounded body reads | `tempfile.SpooledTemporaryFile(max_size=...)`, incremental `hashlib.sha256()`, hard byte cap check before accumulation | Stream chunks directly to spool/file; abort & mark truncated/oversized once `bytes_written > limit` instead of buffering `bytes` in RAM. Enforce request-body cap symmetrically. |
| **S3** Incremental WebSocket frames | Append-only JSONL file handle + bounded write queue | Write each frame record as one JSONL line on the persistence worker and release frame payload references immediately instead of holding frame lists in `models.py` / RAM. |
| **S4** Headless queue isolation | Two separate `queue.Queue` instances | Dedicated unbounded/small `control_queue` for lifecycle/browser commands + bounded `ui_event_queue = queue.Queue(maxsize=N)` using `put_nowait` drop-oldest/drop-newest with counter in CLI mode. |
| **S5** Write-error propagation | Frozen `@dataclass` result objects (`StorageWriteResult`) + session error flag / `threading.Event` | Return structured status (`ok`, `error`, `bytes_written`, `path`). Never swallow `OSError` in storage; mark session degraded/failed and exit nonzero from `record_cli.py`. |
| **R6** Off-lock persistence worker | `threading.Thread` + bounded `queue.Queue(maxsize=...)` + sentinel shutdown | Event callbacks enqueue immutable payloads only; worker thread handles disk writes, hashing, and JSONL flushing outside `recorder.lock`. Flush/`fsync` on finalize (not per line — per-line `fsync` severely degrades Windows NTFS throughput). |
| **R14** JSONL schema versioning | Integer `schema_version` field (no external validator) | Add `"schema_version": 2` to `session.json` and manifest metadata record. Treat missing `schema_version` in `replay/loader.py` as legacy `v1` with explicit migration/compatibility branch; reject unknown future versions with a typed load error. |
| **P6** Malformed JSONL detection | `json.loads()` per line with explicit trailing-line / `JSONDecodeError` tracking | Do not silently `continue` on corrupt final lines; surface structured warning/fatal per strictness policy. |
| **P7** Single-pass / bounded replay index | Generator streaming (`iter`) + compact key-to-byte-offset or lightweight header index dict | Build matcher index in one streaming pass over `manifest.jsonl`; read binary request/response bodies lazily from disk (checking SHA-256) rather than loading all payloads into memory. |
| **S6** Path traversal containment | `pathlib.Path.resolve(strict=False)` + `target.is_relative_to(base)` (or `os.path.commonpath` with `os.path.normcase`) | Verify `base = capture_root.resolve()`, reject NUL bytes, drive-letter/UNC prefixes in relative manifest paths, and NTFS Alternate Data Streams (`:` in non-drive segment). On Python 3.10+ on Windows, `Path.resolve()` resolves both **symlinks** and unprivileged **NTFS directory junctions** (`mklink /j`). **Important gotcha:** `Path.is_relative_to()` returns `bool` (never raises `ValueError`); if using `os.path.commonpath`, catch `ValueError` for cross-drive Windows paths (`C:` vs `D:`). |
| **S8** Non-blocking Tkinter Stop | `threading.Event` + `root.after(50, ...)` polling loop | Initiate `DRAINING -> SEALED` transition off the Tk main thread; poll completion state via `root.after` so the GUI never freezes during flush. Do not merge `asyncio` into Tkinter. |
| **S9** Windows-safe extensions | `re.fullmatch(r"[a-z0-9]{1,9}", ext)` + `mimetypes.guess_extension()` | Lowercase and strip leading dot; reject anything failing strict ASCII alnum regex; fall back to MIME mapping then `.bin`. Prefixing with `{seq:06d}` also prevents bare Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`). |

---

## 3. Test Harness & CI Stack (T1, S11, D4)

### 3.1 Runner Choice: `pytest` (with `pytest-timeout`) over Bare `unittest`

Existing tracked unit suites (`test_recorder_unit.py` and `test_replay_foundation.py`) already inherit from `unittest.TestCase`. **`pytest` executes `unittest.TestCase` classes natively with zero rewrites**, while solving the exact gaps that broke `run_all.bat`:

- **Per-test hang protection:** `pytest-timeout==2.5.0` enforces hard per-test deadlines. On Windows, **must use `timeout_method = thread`** (POSIX `SIGALRM` does not exist on Windows).
- **Marker isolation:** Separate fast headless tests (`unit`, `replay`) from live browser tests (`browser`, `integration`) so CI and local devs get rapid feedback and can gate browser runs cleanly.
- **Fail-fast nonzero exit:** Replaces `run_all.bat` (which echoed `ALL TESTS PASSED!` before running four `test_reliability_*.py` scripts and ignored their exit codes).
- **Ephemeral ports:**
  - HTTP servers: `ThreadingHTTPServer(("127.0.0.1", 0), handler)` reading `server.server_address[1]`.
  - WebSocket servers: `websockets.serve(handler, "127.0.0.1", 0)` reading `server.sockets[0].getsockname()[1]`.
  - Never hardcode ports (e.g., `PORT = 8204` in `test_reliability_websockets.py`).

**Critical repo-boundary safeguard (D4):** Because unrelated `gcode` tests live in `tests/`, `pytest.ini` **must** explicitly restrict discovery (e.g., `testpaths` or explicit `python_files` patterns such as `test_recorder_*.py test_replay_*.py` or a dedicated `recorder_tests/` directory) so running `pytest` never collects `tests/test_agent_loop.py` etc.

### 3.2 Dev/Test Requirements (`requirements-dev.txt`)

```text
-r requirements.txt
pytest>=8.4.2,<10
pytest-timeout==2.5.0
websockets==15.0.1
```

*(Note: `websockets==15.0.1` is already installed in the local Python environment but undeclared in any manifest; declaring it here fixes reproducibility for WebSocket lifecycle/isolation tests. `pytest` and `pytest-timeout` are not yet installed locally.)*

Suggested `pytest.ini`:

```ini
[pytest]
# Keep scoped away from unrelated gcode tests/ directory
testpaths = .
python_files = test_recorder_unit.py test_replay_foundation.py test_regression_*.py
norecursedirs = tests gemini_code captures user_data extensions .git .planning
timeout = 60
timeout_method = thread
addopts = --strict-markers -ra
markers =
    unit: fast tests with no live browser
    replay: offline replay engine tests
    browser: requires Playwright Chromium binary
    slow: stress or extended reliability tests
```

*(If T1 moves regression tests into a new `recorder_tests/` folder, update `testpaths = recorder_tests` and keep the two existing root unit files explicitly listed until moved.)*

### 3.3 GitHub Actions CI (`.github/workflows/ci.yml`)

- **Primary runner:** `windows-latest` (matches production OS, Windows path/junction/filename rules, and `timeout_method = thread`).
- **Secondary optional runner:** `ubuntu-latest` for cross-platform `unit` + `replay` checks.
- **Python matrix:** `3.10` (declared minimum) and `3.12` (verified local environment), using `actions/checkout@v4` and `actions/setup-python@v5` with `cache: "pip"`.
- **Browser install gotcha (Windows):** Run **`playwright install chromium`** (WITHOUT `--with-deps`) on `windows-latest`; `--with-deps` targets Linux system libraries and is only appropriate on `ubuntu-latest` (`playwright install --with-deps chromium`).
- **Install from lockfile:** `pip install -r requirements.lock -r requirements-dev.txt` (or split `requirements-dev.lock` if fully locked).
- **Job-level safety net:** Set `timeout-minutes: 20` on the job in addition to `pytest-timeout = 60` so deadlocked Chromium processes cannot hang CI runners indefinitely.
- **Failure artifacts:** Upload test logs / temp failure artifacts with `if: failure()` and short retention (`retention-days: 7`). Never run against real user profiles or touch `captures/` / `user_data/`.

---

## 4. Vendored Extension Licensing Compliance (D3)

**Observed repo state (verified locally):**
- Root repo `LICENSE`: **MIT License** (`Copyright (c) 2026 Naveen Jajra`).
- Runtime dep `playwright`: **Apache-2.0**.
- `extensions/cookie-editor/` vendors **Cookie-Editor `1.13.0`** by `Moustachauve` (`manifest.json`), currently with **no `LICENSE`**, **no `NOTICE`**, and **no copyright/license header** in `cookie-editor.js`.
- Upstream source repository: `https://github.com/Moustachauve/cookie-editor` (**GPL-3.0**).

**Compliance actions for D3** *(engineering compliance guidance, not legal advice)*:
1. Add `extensions/cookie-editor/LICENSE` containing the verbatim **GPL-3.0** license text.
2. Add `extensions/cookie-editor/PROVENANCE.md` (or `NOTICE`) documenting:
   - Upstream repository URL (`https://github.com/Moustachauve/cookie-editor`)
   - Exact vendored version (`1.13.0`) and upstream release tag/commit hash (once matched against upstream release)
   - Original author attribution (`Moustachauve`) and GPL-3.0 license notice
   - Explicit modification statement (unmodified upstream build vs. list of modified files + dates per GPL-3.0 Section 5a)
   - Corresponding Source availability note (link to the exact upstream release source tag, or include unmodified source archive if any local patches exist)
3. Keep Cookie-Editor clearly bounded as a **separate Chrome MV3 extension** loaded into Chromium's extension runtime — do not bundle/minify it into Python code or mislabel it as MIT in `README.md`.
4. **Alternative if maintainers want zero GPL-3.0 redistribution footprint:** Stop vendoring `extensions/cookie-editor/` in git/releases and document optional user installation from the Chrome Web Store / upstream GitHub release via `BROWSER_RECORDER_EXTENSION_PATH`.

*(Note: Unrelated `gemini-webapi` in `requirements-gcode.txt` is AGPL-3.0; out of scope for this milestone, documented here only so it is not conflated with Browser Recorder's MIT/Apache-2.0/GPL-3.0 boundaries.)*

---

## 5. What NOT to Add or Use

| Avoid | Why | Use Instead |
|-------|-----|-------------|
| `playwright>=1.40.0` (unbounded floor) | Breaks `connect_over_cdp(..., no_defaults=True)` on `<1.60` and allows unverified `1.66.x` breaking changes. | `playwright>=1.60.0,<1.66` in `requirements.txt`, `==1.65.2` in `requirements.lock`. |
| Private `_impl_obj` / `_guid` access | Undocumented Playwright internals; can break silently in any release. | `WeakKeyDictionary` + CDP `frameId` + explicit correlation IDs. |
| `sqlite3` / `duckdb` / ORMs / `redis` | Unnecessary operational & schema overhead for append-only session capture; violates minimal-deps constraint. | Streaming JSONL + bounded worker queue + lightweight in-memory/offset replay index. |
| `pydantic`, `orjson`, `jsonschema`, `aiofiles` in runtime deps | Adds external runtime dependencies/C extensions for a problem cleanly solved by stdlib `dataclasses`, `json`, and a dedicated persistence thread. | Python stdlib (`dataclasses`, `json`, `tempfile`, `threading`). |
| `playwright-stealth` as required dep | Optional evasion tool; unmaintained/fragile compatibility surface. | Keep commented out as optional. |
| Migrating `browser_manager.py` / `gui.py` to `playwright.async_api` | Large rewrite that mixes `asyncio` with Tkinter's main loop; high regression risk outside milestone scope. | Keep Sync API in its dedicated daemon thread + `root.after()` polling + bounded worker queues. |
| Editing `pyproject.toml` or `requirements-gcode.txt` | Belongs to unrelated `gcode` / `gemini_code/` tool (D4 / Repo Boundary). | Separate `requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `pytest.ini`. |
| `os.path.commonprefix()` or `str.startswith()` for path checks | Vulnerable to sibling-directory prefix bypass (`/cap` vs `/cap2`) and Windows junctions/case differences. | `Path.resolve()` + `Path.is_relative_to()` (or `os.path.commonpath` with `os.path.normcase`). |
| `run_all.bat` or bare `unittest` in CI | Swallows exit codes (`ALL TESTS PASSED!` printed mid-run) and lacks Windows per-test timeout protection. | `pytest` + `pytest-timeout` (`timeout_method = thread`). |
| `playwright install --with-deps` on Windows | `--with-deps` targets Linux system libraries; redundant/error-prone on `windows-latest`. | `playwright install chromium` on Windows; `--with-deps chromium` only on Ubuntu. |
| Unscoped `pytest` execution | Would sweep unrelated `tests/` belonging to `gcode`. | Explicit `python_files` / `norecursedirs` in `pytest.ini`. |
| Hardcoded test ports (e.g., `8204`) | Flaky collisions in parallel local/CI runs. | Ephemeral port `0` binding (`127.0.0.1:0`). |
| `ruff` / `mypy` as blocking CI gates in Phase 1 | Good future tooling, but premature churn across 37 functional/safety fixes unless scoped separately. | Keep CI focused on test gate first (T1/S11); optionally add `ruff` later as a non-blocking lint step. |

---

## 6. Installation Commands (Prescriptive Reference)

```bash
# Runtime (pinned reproducible install)
pip install -r requirements.lock
playwright install chromium

# Dev / Test (Windows & Linux)
pip install -r requirements.lock -r requirements-dev.txt
playwright install chromium

# Linux CI only (system shared libs)
playwright install --with-deps chromium

# Run unit + offline replay suite (no browser required)
pytest -m "not browser and not slow"

# Run full test suite (including Chromium)
pytest
```

---

## 7. Sources

- **Local Environment Verification (HIGH):** Python `3.12.10` (`win32`), `playwright` `1.65.2`, `greenlet` `3.5.6`, `websockets` `15.0.1`, `pytest` not installed; inspected signatures & docstrings for `BrowserType.connect_over_cdp`, `Browser.new_context`, `BrowserType.launch_persistent_context`, `BrowserContext.route_web_socket`, `Download.path`/`save_as`/`failure`, `Frame`, and `pathlib.Path.is_relative_to`.
- **Repository Inspection (HIGH):** `requirements.txt`, `run_all.bat`, `LICENSE`, `extensions/cookie-editor/manifest.json`, `extensions/cookie-editor/cookie-editor.js`, `browser_manager.py:161,877`, `network_recorder.py:121-122,500-839`, `replay/session.py:147`, `test_recorder_unit.py`, `test_replay_foundation.py`, `test_reliability_websockets.py`.
- **Playwright Docs (HIGH):** `connect_over_cdp` `no_defaults` (v1.60), `route_web_socket` (v1.48), `service_workers="block"`, `Download.path()` / `save_as()`, `playwright install chromium` on Windows.
- **Chrome DevTools Protocol Docs (MEDIUM):** `Network.getResponseBody` buffer/IPC limits (`maxResourceBufferSize`, `maxTotalBufferSize`, ~256 MB IPC cap), `Network.streamResourceContent`, `Fetch.takeResponseBodyAsStream` + `IO.read`/`IO.close`.
- **PyPI (HIGH):** `playwright` `1.66.1` latest notes, `pytest` `9.2.0` (`8.4.2` final 8.x), `pytest-timeout` `2.5.0` (Python 3.10+, pytest 8.0+).
- **Python Stdlib Docs (HIGH):** `pathlib.Path.resolve()` (Windows symlink/junction resolution), `Path.is_relative_to()` bool return, `os.path.commonpath()` cross-drive `ValueError`.
- **Upstream Licensing (HIGH for license identity / LOW for legal interpretation):** `https://github.com/Moustachauve/cookie-editor` (GPL-3.0), SPDX GPL-3.0 Section 5a & Section 6 Corresponding Source obligations.
