# Phase 01: Capture Contract, Lifecycle & Test Bootstrap - Research

**Researched:** 2026-12-22
**Domain:** Python 3.10+ / Playwright Sync API session recorder lifecycle, correlation/body/failure integrity, `schema_version=2` on-disk contract, Windows-safe storage & extension sanitization, and isolated `pytest` bootstrap
**Confidence:** HIGH (with 1 critical PyPI version discrepancy caught: `pytest-timeout==2.4.0` vs `2.5.0`)

## Summary

Phase 01 locks down the truthful capture contract and recording lifecycle before Phase 02 rebuilds replay against it and Phase 03 introduces async persistence and queue bounds. Live inspection of the repository confirms every targeted defect in `network_recorder.py`, `browser_manager.py`, `storage.py`, `models.py`, `resource_classifier.py`, `record_cli.py`, and `gui.py` — plus **three concrete traps** that would have broken execution if not caught now:

1. **`pytest-timeout==2.5.0` does not exist on PyPI.** `pip index versions pytest-timeout` confirms the latest release is **`2.4.0`** (`2.4.0, 2.3.1, 2.2.0, ...`). Both `REQUIREMENTS.md` and `.planning/research/SUMMARY.md` mention `2.5.0`; `requirements-dev.txt` must pin `pytest-timeout==2.4.0` (with `timeout_method = thread` for Windows). Neither `pytest` nor `pytest-timeout` is currently installed in the local Python `3.12.10` environment.
2. **Existing unit tests assert old buggy invariants that Phase 01 intentionally changes.** In `test_recorder_unit.py`, `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw` (lines 97–124) asserts `self.assertEqual(self.recorder.frame_registry.get_cdp_frame_id(frame), "unknown")` after `stop_recording()` (contradicting `REC-12`), and `test_handle_page_close_cleans_pending_pw_and_preserves_other_pages` (lines 79–95) asserts string `_guid` keys (`"pw-guid-1"`, `"pw-guid-2"`) exist in `self.recorder.pending_pw`. Additionally, `test_registry_stress.py:52-75` directly inspects `recorder.frame_registry._mapping`.
3. **Six tracked files carry uncommitted `main_chrome` / `recorded_hosts` WIP edits (`+514 / -106` lines) with mixed CRLF/LF endings.** Every Phase 01 edit must preserve those hunks and each file's existing line-ending convention (`browser_manager.py`, `network_recorder.py`, `storage.py`, `models.py` are CRLF; `config.py`, `gui.py`, `record_cli.py`, `resource_classifier.py`, `README.md`, `test_recorder_unit.py`, `test_replay_foundation.py` are LF).

**Primary recommendation:** Implement Phase 01 incrementally inside a dedicated `capture_lifecycle.py` (or cohesive helper) + minimal targeted edits to `models.py`, `resource_classifier.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `record_cli.py`, and `gui.py` (only finalizer/signature compatibility — keep async GUI Stop for Phase 03), land all `schema_version=2` fields (`body_status`, `failure_group_id`, `post_data_sha256`) together, and bootstrap `requirements-dev.txt`, `pytest-recorder.ini`, and `recorder_tests/` using `pytest-timeout==2.4.0`.

## Project Constraints (from GEMINI.md)

Extracted from `GEMINI.md` (and `REQUIREMENTS.md` / `ROADMAP.md`):

- **Core Value:** Recording and replay must be **truthful and strictly bounded** — records exist only inside the Start/Stop interval with accurate correlation and failure reporting, disk/memory/path boundaries are enforced, and replay `PASS` (exit `0`) means isolated complete replay with zero false passes.
- **Full unredacted capture (intentional):** Preserve full unredacted capture of every tab, password, token, cookie, and input value. Do NOT introduce redaction/masking.
- **Windows compatibility:** Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); preserve cross-platform Chrome detection in `config.py`.
- **Repo boundary (hard rule):** Do NOT edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`). Do NOT touch gitignored `network_recorder_old.py`.
- **No root `pytest.ini`:** Never add a root `pytest.ini` that could interfere with `gcode`'s `tests/`; isolate Browser Recorder tests in `recorder_tests/` configured via `pytest-recorder.ini`.
- **Dependencies:** Keep runtime dependencies minimal (`playwright` only); declare dev/test deps (`pytest`, `pytest-timeout`, `websockets`) in `requirements-dev.txt`.
- **Safety:** Do NOT run browser/runtime tests against real `user_data/` or overwrite existing `captures/`.
- **WIP baseline:** Preserve the uncommitted 6-file `main_chrome` / `recorded_hosts` edits and each file's existing CRLF/LF line endings.
- **No CONTEXT.md exists** for Phase 01; locked scope comes from `ROADMAP.md`, `REQUIREMENTS.md`, `STATE.md`, and `.planning/research/SUMMARY.md`.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REC-01 | Enforce `IDLE -> RECORDING -> DRAINING -> SEALED` state machine across all browser, DOM, interaction, navigation, mutation, download, and network entry points; during `DRAINING` accept only already-tracked in-flight completions and reject new initiations. | Section "Architecture Patterns → 1. CaptureState Machine & Entry-Point Gating Matrix"; exact un-gated entry points audited in `network_recorder.py` and `browser_manager.py`. |
| REC-02 | Eliminate blind `pop(0)` correlation on fingerprint collisions; require `(url, method, page_id)` identity match and mark unresolvable collisions `AMBIGUOUS_COLLISION` without cross-wiring. | All 3 `cdp_timing_fps[fp].pop(0)` sites verified at `network_recorder.py:577, 686, 856`. |
| REC-03 | Route every completed transaction with a response and no saved resource through one shared response-body finalization routine so Path-2 (and Path-1/Path-3) preserve bodies. | Root cause verified at `network_recorder.py:802` (`if txn.correlation_state == "PLAYWRIGHT_ONLY"` skips Path-2 `CDP_CORRELATED`). |
| REC-04 | Track `body_status` separately from body length so valid empty `200`, `HEAD`, `204`, and `304` responses record explicitly as `EMPTY` / `NOT_APPLICABLE` rather than `Body unavailable`. | Root cause verified at `network_recorder.py:637, 807, 822-827` (`if body:` treats `b""` as falsy; `HEAD` omitted from exclusion tuple). |
| REC-05 | Assign deterministic `failure_group_id` / ambiguity links connecting uncorrelatable duplicate CDP + Playwright failures within `(page_id, method, normalised_url, failure_time_window)` without collapsing distinct retries. | Verified `attach_cdp_loading_finished` (`network_recorder.py:436-463`) and `handle_request_failed` (`network_recorder.py:831-987`) emit separate `CDP_ONLY_FAILED` / `PLAYWRIGHT_ONLY_FAILED` rows. |
| REC-12 | Reset `loader_to_seq` and `recorded_hosts` at session start/end while preserving live `FrameRegistry` across GUI Stop/Start; replace private `_impl_obj._guid` (and unsafe `id()` fallback) with `weakref.WeakKeyDictionary` + CDP `frameId`. | Verified `Frame` and `Request` in Playwright `1.65.2` both have `__weakref__: True`, `object.__eq__`, `object.__hash__`. Verified `self.frame_registry = FrameRegistry()` at `network_recorder.py:360` and all 5 `_impl_obj._guid` sites (`network_recorder.py:121-122, 500-501, 566-567, 668-669, 838-839`). |
| REC-14 | Emit and validate `SCHEMA_VERSION = 2` in `session.json` and manifests (missing = legacy `v1` compat + warning; future/invalid rejected), landing `body_status`, `failure_group_id`, and `post_data_sha256` together before replay consumes them. | Verified `models.py:48-81` (`TransactionState`) lacks all three fields and `storage.py:342-358` (`write_session_info`) lacks `schema_version`; `replay/matcher.py:282-292` explicitly documents missing `post_data_sha256`. |
| SAF-01 | Generate collision-proof session directory IDs using microseconds + UUID with `exist_ok=False`, refusing to reinitialize or truncate an existing capture directory. | Verified `storage.py:14, 20` uses `%Y-%m-%d_%H-%M-%S` + `os.makedirs(self.capture_dir, exist_ok=True)` and `storage.py:62-85` opens manifests with `"w"`. |
| SAF-05 | Return structured `StorageWriteResult` / `SessionFinalizeResult` from `StorageManager`, maintain sticky session error state, fail finalize on required write failures, and exit `record_cli.py` with code `3` (`1` browser/startup failure, `2` bad args). | Verified all write methods in `storage.py` swallow exceptions and return `None`/`False`/`bool` with no sticky error tracking. |
| SAF-07 | Fix CLI startup failure cleanup, validate `--duration` (`isfinite` and `>= 0`), wrap execution in `try/finally`, fix `duration.total_seconds()` 24h wrap, remove `print("DEBUG: ...")` stdout leaks in `browser_manager.py`, and route Stop/CLI through a single idempotent `finalize_capture_session()` owner. | Verified `browser_manager.py:169, 468, 470` `print("DEBUG: ...")`, `storage.py:451` `divmod(duration.seconds, 3600)`, `record_cli.py:119-122` double finalize (`stop_recording()` + `storage.finalize()`), and missing `--duration` validation / `try/finally`. |
| SAF-09 | Restrict `determine_extension` to strict `^\.[a-z0-9]{1,9}$` allowlist on both URL suffix and MIME-guessed extensions with `.bin` fallback and Windows reserved-name safety. | Verified `resource_classifier.py:47-60` trusts raw `mimetypes.guess_extension(mime)` and only splits `?`/`#` on URL suffix. |
| *TST-01 (bootstrap)* | Incremental test harness bootstrap: `requirements-dev.txt`, `pytest-recorder.ini`, and `recorder_tests/` without colliding with `gcode`'s `tests/`. *(Mapped solely to Phase 5 in Traceability for 1:1 coverage.)* | Verified `pytest` and `pytest-timeout` not installed locally; `pytest-timeout` latest on PyPI is `2.4.0` (NOT `2.5.0`). |
</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| `CaptureState` machine, correlation, body-status classification, `failure_group_id`, `WeakKeyDictionary` identity | `network_recorder.py` (`NetworkRecorder`, `FrameRegistry`) | `models.py` (enums/dataclasses) | Single source of truth for transaction lifecycle and CDP/PW correlation invariants; short-held `RLock`, zero Playwright I/O under lock. |
| Playwright event interception, `frameId` mapping, `main_chrome` CDP attach, `command_queue` | `browser_manager.py` (`BrowserManager`) | `network_recorder.py` (state gate queries) | Owns `sync_playwright()` greenlet thread; gates DOM/nav/interaction/mutation/download events against `CaptureState`. |
| Single idempotent teardown orchestration (`begin_drain` → wait → stop/join → seal → `storage.finalize`) | Shared helper (`finalize_capture_session`) | `record_cli.py`, `gui.py` | Eliminates double-finalize bug (`record_cli.py:119-122`) and ensures cookies are collected before `session.json` is written. |
| Collision-proof session dir, `schema_version=2`, manifest/resource writes, sticky error tracking, `duration.total_seconds()` | `storage.py` (`StorageManager`) | `resource_classifier.py` (safe ext), `models.py` (result dataclasses) | Owns all filesystem writes and guarantees required write errors cannot be silently swallowed. |
| Safe URL/MIME extension allowlist & Windows reserved-name guard | `resource_classifier.py` | `storage.py` (filename/ID sanitization) | Pure deterministic classifier reusable by resource and download persistence. |
| CLI arg validation (`--duration`), `try/finally`, exit codes `0`/`1`/`2`/`3`, clean stdout | `record_cli.py` | `finalize_capture_session` | Headless operator/agent entry point contract. |
| Minimal caller compatibility (`finalize_capture_session` / `AppConfig` DI / non-crashing Stop) | `gui.py` | — | Phase 1 keeps GUI changes minimal; async non-blocking Tkinter Stop/New Session is Phase 3 (`SAF-08`). |
| Isolated test harness & Phase 1 regressions | `recorder_tests/` + `pytest-recorder.ini` + `requirements-dev.txt` | `test_recorder_unit.py` (updated expectations) | Isolates Browser Recorder test suite from `gcode`'s `tests/` and runs safely on Windows via `timeout_method = thread`. |

## Standard Stack

### Core (Existing — Unchanged in Phase 01)
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| Python (CPython) | `3.12.10` observed (`>=3.10` required) | Runtime | `[VERIFIED: python --version]` |
| `playwright` | `1.65.2` installed (`>=1.60.0,<1.66` pin deferred to Phase 5 `SAF-10`) | Browser automation + CDP attach (`no_defaults=True`) | `[VERIFIED: pip show playwright]` |
| `greenlet` | `3.5.6` installed | Transitive dep of `playwright` | `[VERIFIED: pip show greenlet]` |
| Python stdlib | `enum`, `dataclasses`, `weakref`, `uuid`, `re`, `hashlib`, `math`, `json`, `os`, `pathlib`, `threading`, `queue`, `collections`, `datetime` | State machine, identity tracking, UUID dirs, strict regex allowlist, hashing, validation | Zero added runtime dependencies |

### Dev / Test (New in Phase 01 `requirements-dev.txt`)
| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `pytest` | `>=8.4.2,<10` (PyPI latest `9.2.0`) | Test runner for `recorder_tests/` | `[VERIFIED: pip index versions pytest]` — not yet installed locally |
| `pytest-timeout` | `==2.4.0` *(CRITICAL: NOT `2.5.0`!)* | Per-test timeout protection with `timeout_method = thread` on Windows (no `SIGALRM`) | `[VERIFIED: pip index versions pytest-timeout]` — `2.5.0` does not exist on PyPI; latest is `2.4.0` |
| `websockets` | `==15.0.1` | Already installed (`15.0.1`, PyPI latest `17.4`); used by `test_reliability_websockets.py` and Phase 2 WS isolation tests | `[VERIFIED: pip show websockets]` |

**Installation (after Phase 01 creates `requirements-dev.txt`):**
```powershell
pip install -r requirements-dev.txt
```

**Note on `pytest-timeout` version discrepancy:** `REQUIREMENTS.md` and `.planning/research/SUMMARY.md` both state `pytest-timeout==2.5.0`. Live PyPI lookup via `pip index versions pytest-timeout` returned:
> `pytest-timeout (2.4.0)`
> `Available versions: 2.4.0, 2.3.1, 2.2.0, 2.1.0, 2.0.2, 2.0.1, 1.4.2, ...`

Pin **`pytest-timeout==2.4.0`** (or `>=2.3.1,<3`) in `requirements-dev.txt` so `pip install -r requirements-dev.txt` succeeds. Do NOT edit `REQUIREMENTS.md` inside this phase unless requested; flag it in the plan/PR summary.

## Package Legitimacy Audit

> `gsd-tools.cjs` was not present at `%USERPROFILE%\.gemini\antigravity\gsd-core\bin\gsd-tools.cjs`; legitimacy checks below reflect live `pip index versions` / `pip show` probes performed in this session. No new **runtime** packages are added in Phase 01.

| Package | Registry | Installed Locally | Latest on PyPI | Source / Status | Verdict | Disposition |
|---------|----------|-------------------|----------------|-----------------|---------|-------------|
| `pytest` | PyPI | No | `9.2.0` (`8.4.2` present) | Official pytest ecosystem (`pytest-dev/pytest` — `[ASSUMED]` repo URL) | Registry confirmed | Approved for `requirements-dev.txt` (`pytest>=8.4.2,<10`) |
| `pytest-timeout` | PyPI | No | **`2.4.0`** (`2.5.0` absent!) | Official pytest plugin (`pytest-dev/pytest-timeout` — `[ASSUMED]` repo URL) | Version correction required | Approved as **`pytest-timeout==2.4.0`** (NOT `2.5.0`) |
| `websockets` | PyPI | Yes (`15.0.1`) | `17.4` | `https://github.com/python-websockets/websockets` (from `pip show`) | Confirmed | Approved for `requirements-dev.txt` (`websockets==15.0.1`) |

**Packages removed due to `[SLOP]` verdict:** none (note `pytest-timeout==2.5.0` must NOT be used because that version does not exist on PyPI).
**Packages flagged as suspicious `[SUS]`:** none.

## Uncommitted WIP Baseline (6 Modified Tracked Files)

Verified via `git status --short`, `git diff --stat`, and raw byte line-ending scan. **Phase 01 MUST preserve these edits verbatim unless explicitly superseded by a Phase 01 requirement.**

| File | Tracked? | Git Status | Line Endings (disk) | Uncommitted WIP to Preserve |
|------|----------|------------|---------------------|-----------------------------|
| `README.md` | Yes | `M` (`+3/-1`) | LF (`0` CRLF, `96` LF) | Main Chrome / Isolated launch instructions (`chrome://inspect/#remote-debugging`, App-Bound Encryption `v20`). Do not edit `README.md` in Phase 01 (docs alignment is Phase 5). |
| `config.py` | Yes | `M` (`+93/-0`) | LF (`0` CRLF, `135` LF) | `_default_browser_mode()`, `_default_chrome_channel()`, `chrome_user_data_dir()`, `find_chrome_executable()` (incl. Windows `winreg` lookup), `AppConfig.browser_mode`, `AppConfig.chrome_channel`. |
| `browser_manager.py` | Yes | `M` (`+368/-?`) | **CRLF** (`1018` CRLF, `0` LF) | `_read_devtools_active_port()`, `_is_devtools_port_reachable()`, `_is_browser_process_running()`, `_cookie_matches_hosts()`, `browser_mode` arg on `BrowserManager.__init__`, `_launch_main_chrome_if_needed()`, `_connect_to_main_chrome()` (`connect_over_cdp(..., no_defaults=True)`), `_cdp_attached`, `_opened_own_page`, `recorded_hosts` cookie scoping in `finally:` (`browser_manager.py:515-522`). |
| `gui.py` | Yes | `M` (`+117/-?`) | LF (`0` CRLF, `355` LF) | Browser mode combobox (`Main Chrome` / `Isolated`), collapsible `debug_banner` (`WAITING_FOR_CHROME_DEBUG` / `CONNECTING_CHROME`), `_copy_debug_url()`, `_cancel_launch()`, `_last_error` handling, `browser_mode=selected_mode` passed to `BrowserManager`. |
| `network_recorder.py` | Yes | `M` (`+8/-0`) | **CRLF** (`1137` CRLF, `0` LF) | `self.recorded_hosts: set = set()` (`network_recorder.py:202`) and hostname recording in `_finalize_txn` (`network_recorder.py:1013-1016`). **Note:** `REC-12` resets `recorded_hosts` at session start/end while keeping this tracking intact *during* `RECORDING` and *before* `BrowserManager` reads it for cookie scoping! |
| `record_cli.py` | Yes | `M` (`+30/-?`) | LF (`0` CRLF, `130` LF) | `--main-chrome` flag, `config.config.browser_mode`, `browser_mode=...` arg on `BrowserManager`, `startup_timeout = 120 if args.main_chrome else 30`, `WAITING_FOR_CHROME_DEBUG` / `CONNECTING_CHROME` / `ERROR` stderr messages. |

**CRITICAL sequencing note (`recorded_hosts` vs `main_chrome` cookie export):**
In `browser_manager.py:515-522`:
```python
recorded_hosts = set(getattr(self.recorder, "recorded_hosts", set()))
if getattr(config, "save_cookies", True) and recorded_hosts:
    all_cookies = self.context.cookies()
    self.recorder.storage.final_cookies = [
        c for c in all_cookies
        if _cookie_matches_hosts(c.get("domain", ""), recorded_hosts)
    ]
```
Therefore, `finalize_capture_session()` **MUST** stop & join `BrowserManager` (or snapshot cookies via `command_queue`) **BEFORE** `recorder.seal_and_flush()` clears `self.recorded_hosts` (`REC-12`). Otherwise `main_chrome` cookie export silently sees an empty `recorded_hosts` set and saves `context_cookies: []`!

## Tracked vs New Files

Verified via `git ls-files` and `git status --short`:

- **Tracked Phase 01 targets (preserve line endings!):**
  - `models.py` — **CRLF** (`183` CRLF, `0` LF)
  - `resource_classifier.py` — LF (`0` CRLF, `70` LF)
  - `storage.py` — **CRLF** (`480` CRLF, `0` LF)
  - `network_recorder.py` — **CRLF** (`1137` CRLF, `0` LF)
  - `browser_manager.py` — **CRLF** (`1018` CRLF, `0` LF)
  - `record_cli.py` — LF (`0` CRLF, `130` LF)
  - `gui.py` — LF (`0` CRLF, `355` LF)
  - `test_recorder_unit.py` — LF (`0` CRLF, `241` LF)
- **New files created in Phase 01:**
  - `requirements-dev.txt` (new)
  - `pytest-recorder.ini` (new)
  - `recorder_tests/` (new directory: `conftest.py` + Phase 01 regression test modules)
  - Optional focused module: `lifecycle.py` (or `finalize_capture_session` placed in `network_recorder.py` — either keeps the DAG acyclic; a small helper function in `network_recorder.py` or a ~60-line `capture_session.py` avoids circular imports with `browser_manager.py` and `storage.py`).
- **Strictly off-limits (DO NOT TOUCH):**
  - Untracked `gcode` files: `GCODE.md`, `gcode.cmd`, `gcode.py`, `gemini_code/`, `pyproject.toml`, `requirements-gcode.txt`, `tests/`
  - Gitignored legacy file: `network_recorder_old.py`
  - Runtime dirs: `captures/`, `user_data/`

## Detailed Live Source Audit

### 1. `models.py` (`183` lines, CRLF)

Current `TransactionState` fields (`models.py:48-81`):
```python
    post_data: Optional[str] = None
    post_data_file: Optional[str] = None
    request_cookies: List[Dict[str, Any]] = field(default_factory=list)
    initiator: Optional[Dict[str, Any]] = None
    response_time: Optional[str] = None
    status: Optional[int] = None
    status_text: Optional[str] = None
    response_headers: Dict[str, str] = field(default_factory=dict)
    content_type: str = ""
    resource: Optional[ResourceRecord] = None
    error: Optional[str] = None
    completed: bool = False
    completion_time: Optional[str] = None
    finalized: bool = False          # Guards against duplicate manifest writes
    correlation_state: str = "UNKNOWN"  # PENDING_CDP | PENDING_PW | CDP_CORRELATED | PLAYWRIGHT_ONLY | FINALIZED
```
*(Verbatim from `models.py:59-77`.)*

**Required Phase 01 additions in `models.py`:**
- `SCHEMA_VERSION: int = 2` (constant exported from `models.py` and re-used in `storage.py`)
- `class CaptureState(str, Enum)`: `IDLE = "IDLE"`, `RECORDING = "RECORDING"`, `DRAINING = "DRAINING"`, `SEALED = "SEALED"`
- `class BodyStatus(str, Enum)` (or documented string literals): `PENDING`, `SAVED`, `EMPTY`, `NOT_APPLICABLE`, `SKIPPED_DISABLED`, `SKIPPED_TOO_LARGE`, `UNAVAILABLE`, `FAILED_WRITE` *(keep `str` subclass so `asdict()` / `json.dumps()` serializes directly to plain strings without custom encoders!)*
- New `TransactionState` fields (all defaulted for backward compatibility):
  - `schema_version: int = SCHEMA_VERSION`
  - `body_status: str = "PENDING"`
  - `failure_group_id: Optional[str] = None`
  - `failure_ambiguity: bool = False`
  - `post_data_sha256: Optional[str] = None`
  - `collision_candidates: Optional[List[int]] = None` (optional list of competing CDP `sequence` numbers when `correlation_state == "AMBIGUOUS_COLLISION"`)
- Result dataclasses (`SAF-05`):
  - `StorageWriteResult(ok: bool, path: str = "", error: Optional[str] = None, required: bool = True, bytes_written: int = 0, sha256: Optional[str] = None)`
  - `SessionFinalizeResult(ok: bool, capture_dir: str, session_status: str, storage_errors: List[str] = field(default_factory=list), required_failures: int = 0, already_finalized: bool = False)`

### 2. `resource_classifier.py` (`70` lines, LF)

Current bugs (`resource_classifier.py:47-60`):
```python
        ext = mimetypes.guess_extension(mime)
        if ext:
            if ext == '.jpe':
                return '.jpg'
            return ext
            
    parsed = urlparse(url)
    path = parsed.path
    ext = os.path.splitext(path)[1].lower()
    
    if ext and 1 < len(ext) <= 10 and ext.startswith("."):
        clean_ext = ext.split('?')[0].split('#')[0]
        if clean_ext:
            return clean_ext
```
*(Verbatim from `resource_classifier.py:47-60`.)*

- **Pitfall verified on Windows Python `3.12.10`:** `mimetypes.guess_extension()` reads the Windows Registry (`HKCR`) and can return uppercase/unusual/non-allowlisted values, and `os.path.splitext(path)[1]` allows `\`, `/`, `:`, `;`, `*`, `<`, `>`, `|`, whitespace, and trailing dots.
- **Fix (`SAF-09`):**
  - Define `_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,9}$")`
  - Helper `_sanitize_extension(ext: Optional[str]) -> Optional[str]`: strip whitespace, lowercase, match `_SAFE_EXT_RE` (`re.fullmatch`), return `ext` or `None`.
  - Apply `_sanitize_extension()` to **both** `mimetypes.guess_extension(mime)` output (keeping `.jpe` -> `.jpg` normalization) **and** URL path suffix `os.path.splitext(path)[1]`!
  - Also export a pure `sanitize_filename_component(value: str, fallback: str = "item") -> str` helper (or in `storage.py`) that strips/replaces anything outside `[A-Za-z0-9._-]`, strips trailing dots/spaces, rejects empty/`.`/`..`, and prefixes Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`, checked case-insensitively on `stem = name.split(".")[0]`) so `save_request_body(req_id, ...)` (`storage.py:104-114`), `save_websocket_frame(ws_id, ...)` (`storage.py:360-372`), and `save_dom_snapshot` (`storage.py:139-141`) are all Windows-safe!
  - Fall back to `.bin` whenever neither MIME map, sanitized `guess_extension`, sanitized URL ext, nor `resource_type` map yields a valid allowlisted extension.

### 3. `storage.py` (`480` lines, CRLF)

Verified defect lines:
- `storage.py:13`: `def __init__(self, base_dir: str):` — add optional `cfg: Optional[AppConfig] = None` (defaulting to global `config`).
- `storage.py:14`: `self.session_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")` — 1-second resolution collides when two sessions start in the same second! Replace with microsecond + UUID:
  `f"{datetime.now().strftime('%Y-%m-%d_%H-%M-%S_%f')}_{uuid.uuid4().hex[:8]}"`
- `storage.py:20`: `os.makedirs(self.capture_dir, exist_ok=True)` — silently reuses/truncates existing dir! Change to `os.makedirs(self.capture_dir, exist_ok=False)` (and for `resources_dir`, `request_bodies_dir`, `websocket_dir`, `dom_dir`, safe inside the brand-new exclusive `capture_dir`).
- `storage.py:62-85`: `init_files()` uses `"w"` on `network_log.txt`, `manifest.jsonl`, `dom.jsonl`, `navigation.jsonl`, `navigation_log.txt`, `interaction.jsonl`, `interaction_log.txt`. Guard with `"x"` (exclusive create) so even if a directory somehow already held files, `StorageManager` refuses to truncate an existing manifest!
- `storage.py:87-102`: `save_resource(seq, body, ext)` checks `len(body) > config.max_resource_size`, writes directly without atomic `.tmp` or `StorageWriteResult`, swallows exception returning `None`. Note: use `self.cfg.max_resource_size` and sanitize `ext` via `_sanitize_extension` (defense in depth), record sticky error via `_record_write_result()`.
- `storage.py:104-114`: `save_request_body(req_id, body)` interpolates `req_id` directly (`f"{req_id}_request.bin"`). Sanitize `req_id`! Also note: `save_request_body` will receive WeakKey-generated IDs (e.g. `pw-000001`), never raw `id()` or untrusted strings.
- `storage.py:124-165`, `167-196`, `198-205`, `207-214`, `216-247`, `274-340`, `360-442`: Every write method catches `Exception`, logs, and returns `None`/`False` with **no sticky failure tracking**. Introduce:
  - `self.storage_errors: List[str] = []`
  - `self.has_required_write_failure: bool = False`
  - `self._finalized: bool = False`
  - `self._finalize_result: Optional[SessionFinalizeResult] = None`
  - Required vs non-required classification:
    - **Required (`required=True`):** `manifest.jsonl`, `session.json`, `resources/*`, `request_bodies/*`, `dom.jsonl`, `dom/*`, `navigation.jsonl`, `interaction.jsonl`, `mutations.jsonl`, `downloads.jsonl`, `websocket.jsonl`, `websocket/*`
    - **Non-required (`required=False`):** `network_log.txt`, `navigation_log.txt`, `interaction_log.txt`, `websocket_log.txt` (human-readable mirrors — still logged & appended to `storage_errors`, but do not fail required finalize unless you choose to).
  - Return `StorageWriteResult` (or expose `last_write_result` / helper while deciding compatibility — check callers: only `network_recorder.py` and `browser_manager.py` call `storage.save_*`, and `test_recorder_unit.py:191` ignores the return value of `finalize_transaction`).
- `storage.py:342-358`: `write_session_info()` has NO `"schema_version"` and swallows write errors. Add:
  - `"schema_version": SCHEMA_VERSION` (integer `2`)
  - `"session_status": status` (`"OK"` | `"FAILED_STORAGE"` | `"INCOMPLETE"` | `"FAILED_STARTUP"`)
  - `"storage_errors": list(self.storage_errors)`
  - `"has_required_write_failure": self.has_required_write_failure`
  - Keep `"session_id"`, `"start_time"`, `"end_time"`, `"browser"`, `"playwright"`, `"stats"`, `"context_cookies"` intact.
  - Ensure `write_session_info()` propagates failure (`StorageWriteResult(ok=False, required=True, ...)`).
- `storage.py:444-454`:
  ```python
    def finalize(self):
        with self.lock:
            self.write_session_info()
            self._write_session_summary()

    def _write_session_summary(self):
        duration = datetime.now() - self.session_start
        hours, remainder = divmod(duration.seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        dur_str = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
  ```
  *(Verbatim from `storage.py:444-454`.)*
  - Make `finalize()` **idempotent**: if `self._finalized`, return `self._finalize_result` immediately without writing a second `SESSION SUMMARY`.
  - Fix 24h wrap: `total_seconds = max(0, int(duration.total_seconds()))` → `hours, remainder = divmod(total_seconds, 3600)`.
  - Return `SessionFinalizeResult` with `ok = not self.has_required_write_failure and session_info_res.ok`.
- Also add optional `validate_schema_version(session_data: dict) -> Tuple[int, Optional[str]]` helper (or keep reader validation in Phase 2 `replay/loader.py` — `REC-14` mentions "Emit and validate `SCHEMA_VERSION = 2`"; putting a small pure `validate_schema_version(obj)` helper in `models.py` lets Phase 1 unit-test v1-missing-warn, v2-ok, v3-reject, and non-int-reject right now AND lets Phase 2 `replay/loader.py` reuse it directly with zero duplication!). Note: in Python, `isinstance(True, int)` is `True` — explicitly reject `isinstance(v, bool)`!
- **Schema version placement across manifests:** Emit `"schema_version": 2` in `session.json` **and** on every `TransactionState` record in `manifest.jsonl` (via `TransactionState.schema_version = SCHEMA_VERSION`). Keep optional manifests (`navigation.jsonl`, `dom.jsonl`, `interaction.jsonl`, `mutations.jsonl`, `downloads.jsonl`, `websocket.jsonl`) backward compatible without adding breaking header rows (no comment/metadata line 1, since `replay/loader.py` expects every JSONL line to be a record with `sequence`!).

### 4. `network_recorder.py` (`1137` lines, CRLF)

Verified defect lines & exact Phase 01 changes:

- **Constructor DI (`REC-13` prep):** `def __init__(self, storage: StorageManager, gui_queue: queue.Queue, cfg: Optional[AppConfig] = None, drain_timeout: float = 5.0):` (store `self.cfg = cfg or config`, `self.drain_timeout = drain_timeout`).
- **`CaptureState` machine (`REC-01`):**
  - Replace bare `self.recording = False` (`network_recorder.py:166`) with `self._state: CaptureState = CaptureState.IDLE` plus:
    - `@property def state(self) -> CaptureState`
    - `@property def recording(self) -> bool: return self._state == CaptureState.RECORDING` (keeps existing callers like `gui.py:209, 220, 261` and `browser_manager.py:506` working!)
    - `@recording.setter` (avoid silent bypass — or remove setter and require `start_recording()` / `begin_drain()` / `seal_and_flush()`).
  - Helper `def can_admit_new(self) -> bool` (`self._state == CaptureState.RECORDING`) for `browser_manager.py` and network initiation handlers.
  - Helper `def _is_tracked_cdp(self, request_id: str) -> bool` and `def _is_tracked_pw(self, pw_id: str) -> bool` for `DRAINING` gating.
  - Exact entry-point gating table:
    - `attach_cdp_request` (line 379): `if self._state != CaptureState.RECORDING: return` (currently `if not self.recording: return`).
    - `handle_request` (line 490): `if self._state != CaptureState.RECORDING: return` (currently `if not self.recording: return`).
    - `attach_cdp_loading_finished` (line 436): **CURRENTLY UNGATED.** Gate: allow if `RECORDING` or (`DRAINING` and `request_id in self.pending_cdp`); drop otherwise.
    - `attach_cdp_response` (line 465): **CURRENTLY UNGATED.** Gate: allow if `RECORDING` or (`DRAINING` and `request_id in self.pending_cdp`); drop otherwise.
    - `handle_response` (line 551): **CURRENTLY UNGATED.** Gate: allow if `RECORDING` or (`DRAINING` and `(pw_id in self.pending_pw or pw_id in self.pw_to_active)`); drop otherwise.
    - `handle_request_finished` (line 655): **CURRENTLY UNGATED.** Gate: allow if `RECORDING` or (`DRAINING` and `(pw_id in self.pending_pw or pw_id in self.pw_to_active)`); drop otherwise.
    - `handle_request_failed` (line 831): **CURRENTLY UNGATED.** Gate: allow if `RECORDING` or (`DRAINING` and `(pw_id in self.pending_pw or pw_id in self.pw_to_active)`); drop otherwise. Note: check `test_handle_request_failed_navigation_with_none_frame_does_not_crash` (`test_recorder_unit.py:145`) — `setUp()` calls `start_recording()` so `state == RECORDING`, and Path 3 admits it cleanly!
    - `attach_cdp_websocket` (line 1027): `if self._state != CaptureState.RECORDING: return`.
    - `attach_cdp_websocket_handshake` (line 1039), `attach_cdp_websocket_close` (line 1061), `attach_cdp_websocket_frame` (line 1078): gate to `RECORDING` (or `DRAINING` only for `close` on already-active WS; drop new frames during `DRAINING`/`SEALED`).
- **`WeakKeyDictionary` identity (`REC-12`):**
  - Verified directly against installed Playwright `1.65.2`: both `Frame` and `Request` have `__slots__: None`, `__weakref__: True`, `Frame.__eq__ is object.__eq__`, `Frame.__hash__ is object.__hash__`, `Request.__eq__ is object.__eq__`, `Request.__hash__ is object.__hash__`.
  - **5 `_impl_obj._guid` sites to replace:**
    1. `FrameRegistry._get_key` (`network_recorder.py:120-124`)
    2. `NetworkRecorder.handle_request` (`network_recorder.py:500-501`)
    3. `NetworkRecorder.handle_response` (`network_recorder.py:566-567`)
    4. `NetworkRecorder.handle_request_finished` (`network_recorder.py:668-669`)
    5. `NetworkRecorder.handle_request_failed` (`network_recorder.py:838-839`)
  - Design for `FrameRegistry`:
    - `self._mapping: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()` *(wait: verify `test_registry_stress.py:52-75` does `len(recorder.frame_registry._mapping)` — `WeakKeyDictionary` supports `len()`!)*
    - `self._page_frames: Dict[str, "weakref.WeakSet[Any]"] = {}` *(Wait: storing strong refs to frames in a regular `set` would defeat `WeakKeyDictionary` GC! Using `weakref.WeakSet` per page prevents leaking detached frames even before Phase 4's `REC-09`! And still check `handle_page_close(page_id)` pops cleanly.)*
    - Note for `get_cdp_frame_id(pw_frame)`: wrap lookup in `try/except TypeError` (only if an un-weakreferenceable test double ever shows up? No, Python classes without `__slots__` are weakrefable, and we should fail clearly rather than silently reverting to `id()`!).
  - Design for `Request` identity (`pw_id: str` — fix `PendingPWRecord.pw_id: int` annotation at `network_recorder.py:49` and `pw_to_active: Dict[int, str]` at `network_recorder.py:193` to `str`!):
    - `self._pw_req_ids: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()`
    - `self._pw_id_counter: int = 0`
    - `def get_pw_request_id(self, request) -> str:` (under `self.lock`): return existing token from `self._pw_req_ids.get(request)`, or assign `f"pw-{self._pw_id_counter:06d}"` and store in `self._pw_req_ids[request]`.
    - **Collision-free, GC-safe, zero `_impl_obj._guid`, zero `id()` reuse, valid safe Windows filename for `save_request_body(pw_id, buf)`!**
- **Wait for `DRAINING` & preserve `FrameRegistry` (`REC-01`, `REC-12`, `SAF-07`):**
  - `network_recorder.py:360` currently does `self.frame_registry = FrameRegistry()` inside `stop_recording()`. **REMOVE that line** during `seal_and_flush()` / `stop_recording()` so live `FrameRegistry` mappings survive GUI Stop/Start! Only clear `frame_registry` on explicit `reset_for_new_session()` / browser shutdown (`handle_page_close` handles closed tabs).
  - Add `self.loader_to_seq.clear()` and `self.recorded_hosts.clear()` in both `start_recording()` and the end of `seal_and_flush()`.
  - Split `stop_recording(drain_timeout: Optional[float] = None)` into:
    - `begin_drain() -> bool` (`RECORDING -> DRAINING`, idempotent if already `DRAINING`/`SEALED`)
    - `wait_for_inflight(timeout: float) -> bool` (polls off-lock until `active_transactions`, `pending_cdp`, `pending_pw` empty or deadline expires)
    - `seal_and_flush() -> None` (`DRAINING -> SEALED` under lock; flushes remaining orphans, clears `cdp_timing_fps`, `loader_to_seq`, `recorded_hosts`, finalizes open websockets, emits `COMPLETED` on `gui_queue`)
    - Keep `stop_recording(drain_timeout: Optional[float] = None)` as a compatibility wrapper calling `begin_drain()` → `wait_for_inflight(timeout)` → `seal_and_flush()` → **NOTE:** decide cleanly whether `stop_recording()` calls `storage.finalize()`.
      - **Recommended:** Because `record_cli.py` and `finalize_capture_session()` are the single finalize owner (`SAF-07`), `stop_recording()` should call `storage.finalize()` only if invoked standalone (`finalize_storage: bool = True` default for backward compatibility with direct callers/tests), while `finalize_capture_session()` calls `recorder.stop_recording(finalize_storage=False)` (or calls `begin_drain()` / `wait_for_inflight()` / `bm.stop()+join()` / `seal_and_flush()` / `storage.finalize()` directly!). That way **both** existing standalone tests calling `recorder.stop_recording()` and `record_cli.py` / `gui.py` calling `finalize_capture_session()` get single-owner idempotent finalization with zero double `SESSION SUMMARY`!
- **Eliminate blind `pop(0)` (`REC-02`):**
  - Replace all three `cdp_id = self.cdp_timing_fps[fp].pop(0)` sites (`network_recorder.py:577, 686, 856`) with one helper `_match_cdp_by_fingerprint(self, fp, url, method, page_id)`:
    - Look up candidate `cdp_id`s in `self.cdp_timing_fps.get(fp, [])` without mutating the list first.
    - Keep only `cdp_id`s where `cdp_rec = self.pending_cdp.get(cdp_id)` matches `cdp_rec.url == url`, `cdp_rec.method.upper() == method.upper()`, and `cdp_rec.page_id == page_id`.
    - If `len(matches) == 0`: return `("NONE", None, [])` — leave bucket untouched!
    - If `len(matches) == 1`: remove **only** that `cdp_id` from `self.cdp_timing_fps[fp]` (delete key if empty), return `("MATCH", matches[0], [])`.
    - If `len(matches) > 1`: increment `self.counters["fingerprint_collisions"]`, do **NOT** pop any candidate blindly! Return `("AMBIGUOUS", None, [self.pending_cdp[cid].sequence for cid in matches])`. In `handle_request_finished` / `handle_request_failed`, build the PW transaction with `correlation_state = "AMBIGUOUS_COLLISION"` and `collision_candidates = seqs` (still capturing its own response body via the shared helper!).
    - Note: on `handle_response`, if `"AMBIGUOUS"`, stash response metadata on `pw_rec` (do not cross-wire into `active_transactions`) so `handle_request_finished` emits the honest `AMBIGUOUS_COLLISION` record with its own body.
    - *(Edge case check: what if `url` differs only by `#fragment`? CDP strips or keeps fragments consistently in practice; comparing exact `url` or stripping `#fragment` matches `replay/matcher.py` `_normalise_url` — use exact `url` + uppercased `method` + `page_id`.)*
- **Shared response-body finalization helper (`REC-03`, `REC-04`):**
  - Extract `_should_expect_body(method: str, status: Optional[int]) -> bool`:
    - Return `False` for `method.upper() == "HEAD"` and `status in (None, 204, 205, 304, 301, 302, 303, 307, 308)` or `(100 <= status < 200)`.
    - Return `True` otherwise (including `200`, `201`, `4xx`, `5xx`).
  - Extract `_finalize_response_body(self, txn: TransactionState, response_obj)`:
    - If `not self.cfg.save_response_bodies`: set `txn.body_status = "SKIPPED_DISABLED"`, return.
    - If `not _should_expect_body(txn.method, txn.status)`: set `txn.body_status = "NOT_APPLICABLE"`, return.
    - If `txn.resource is not None` or `txn.body_status in ("SAVED", "EMPTY", "SKIPPED_TOO_LARGE", "FAILED_WRITE")`: return (idempotent — don't double-read!).
    - If `response_obj is None`: set `txn.body_status = "UNAVAILABLE"`, return.
    - Call `body = response_obj.body()` **outside `self.lock`**:
      - If `body == b""`: set `txn.body_status = "EMPTY"` (do **NOT** set `txn.error = "Body unavailable"`!).
      - If `len(body) > self.cfg.max_resource_size`: set `txn.body_status = "SKIPPED_TOO_LARGE"`, return.
      - Else call `res = self.storage.save_resource(txn.sequence, body, ext)`:
        - If succeeded (`res` valid): attach `txn.resource = ResourceRecord(...)`, `txn.body_status = "SAVED"`.
        - If failed (write error): `txn.body_status = "FAILED_WRITE"`.
      - If `response_obj.body()` raises: set `txn.body_status = "UNAVAILABLE"`.
  - In `handle_request_finished`:
    - Call `_finalize_response_body(txn, response_obj)` for **ANY** completed transaction with `txn.status is not None and txn.resource is None` — covering **Path 1** (if `handle_response` failed or missed body), **Path 2** (`CDP_CORRELATED` built in `handle_request_finished` — fixes `REC-03`!), and **Path 3** (`PLAYWRIGHT_ONLY`).
    - Replace `network_recorder.py:822-827`: only set `txn.error = "Body unavailable"` when `not txn.error and txn.body_status == "UNAVAILABLE"`! Never when `body_status` is `"EMPTY"`, `"NOT_APPLICABLE"`, `"SKIPPED_DISABLED"`, `"SKIPPED_TOO_LARGE"`, or `"SAVED"`.
    - *(Also handle `handle_response` calling `_finalize_response_body` for Path 1 outside the lock; if `body == b""`, mark `txn.body_status = "EMPTY"` right there so `handle_request_finished` won't re-read it.)*
- **`post_data_sha256` (`REC-14` for Phase 2 `RPL-04`):**
  - In `handle_request` (`network_recorder.py:505-521`) and Path 3 fallback (`network_recorder.py:766-771`), compute `post_data_sha256 = hashlib.sha256(raw_bytes).hexdigest()` from `request.post_data_buffer` (preferred exact raw bytes) or `post_data.encode("utf-8")` if buffer is `None` and `post_data` is non-empty! Store `post_data_sha256` on `PendingPWRecord` and copy onto `TransactionState` in Path 1, Path 2, Path 3, `handle_request_failed`, and orphan flush.
  - Note: compute `post_data_sha256` even when `post_data` is inline (not just binary `post_data_file`). Leave `None` when request has no body (`None` or `b""` — document `None` = no body, or check consistently with `replay/matcher.py:67-70` where `if not body: return None`).
- **Deterministic `failure_group_id` (`REC-05`):**
  - Maintain a bounded ring buffer on `NetworkRecorder`: `self._recent_failures: deque` (`maxlen=256`) storing `(monotonic_ts, page_id, method_upper, norm_url, failure_group_id, source_kind, txn_ref_or_id)`.
  - `_normalise_url_for_group(url: str) -> str`: strip `#fragment` (matching `replay/matcher.py:57-63`).
  - Window: `self.failure_group_window_sec = 2.0` (configurable on `__init__`).
  - When finalizing a `CDP_ONLY_FAILED` or `PLAYWRIGHT_ONLY_FAILED` transaction:
    - Look for an entry from the **opposite** source (`CDP` vs `PW`) within `failure_group_window_sec` matching `(page_id, method.upper(), norm_url)` that is not already paired (`paired` flag).
    - If **exactly 1** unpaired opposite-source match exists: link both to the earlier entry's `failure_group_id` (e.g., `f"fg-{first_seq:06d}"`), mark paired (so a *second* distinct retry gets its **own** `failure_group_id` and is never collapsed!).
    - If **>1** unpaired opposite-source matches exist: still assign the group id (or mark `failure_ambiguity = True`) so strict replay knows the pair is ambiguous rather than silently dropping a retry.
    - Note: because `CDP_ONLY_FAILED` is written immediately on `attach_cdp_loading_finished` (before `PLAYWRIGHT_ONLY_FAILED` arrives milliseconds later), **two options** exist:
      - *(Option A — deterministic key without retroactive JSONL rewrite):* Wait until the failure pair window finishes? No, risky if crash happens. Better: **Option B — deterministic content-bucket `failure_group_id` only when linking**: if `attach_cdp_loading_finished` writes immediately with `failure_group_id = f"fg-{cdp_rec.sequence:06d}"`, then when `handle_request_failed` arrives later within 2s and matches that **single** unpaired CDP failure, Playwright writes **the same `failure_group_id = f"fg-{cdp_rec.sequence:06d}"`** (and marks it paired so a second retry won't reuse it)! Zero retroactive manifest rewrite, works cleanly in append-only JSONL, and strictly 1:1 pairs CDP + PW!
      - What if `PLAYWRIGHT_ONLY_FAILED` fires *before* `CDP_ONLY_FAILED`? Same symmetric rule: `PLAYWRIGHT_ONLY_FAILED` assigns `f"fg-{pw_txn.sequence:06d}"`, and the arriving `CDP_ONLY_FAILED` reuses it!
      - **Clean invariant:** Every `CDP_ONLY_FAILED` and `PLAYWRIGHT_ONLY_FAILED` gets a unique `fg-<seq>` unless it pairs 1:1 with exactly one unpaired opposite-source sibling in `(page_id, method, norm_url, 2.0s)`. Two distinct retries produce **two distinct `failure_group_id`s**! That handles **both** arrival orders with zero retroactive file edits and works identically once Phase 3 adds `PersistenceWorker`!
      - *(Edge case: what about `failure_ambiguity = True` when >1 unpaired opposite-source matches exist? Set `failure_ambiguity = True` on the second record and link cleanly without claiming certainty.)*

### 5. `browser_manager.py` (`1018` lines, CRLF)

Verified defect lines:
- `browser_manager.py:82`: `def __init__(self, recorder: NetworkRecorder, gui_msg_queue: queue.Queue, start_url: str = None, browser_mode: str = None, cfg: Optional[AppConfig] = None):` — accept optional `cfg: Optional[AppConfig] = None` (default `config`).
- `browser_manager.py:169, 468, 470`: Remove the **3 `print("DEBUG: ...")` stdout leaks** and replace with `logger.debug(...)`!
  - Line 169: `print("DEBUG: BROWSER MANAGER RUN THREAD STARTED")`
  - Line 468: `print("DEBUG: Navigating to", self.start_url)`
  - Line 470: `print("DEBUG: Navigated successfully")`
- **Recording-state gating (`REC-01`):** Gate all non-network capture entry points via `if not self.recorder.can_admit_new(): return`:
  - `_handle_navigation_event` (`browser_manager.py:688`): **NOTE** — still run `frame_registry.map_frame(target_page.main_frame, frame_id)` **even when `IDLE`** so frames opened before clicking Start Recording already have CDP `frameId` mappings! Gate **only** `storage.save_navigation_record(record)` and `capture_dom` enqueueing on `self.recorder.can_admit_new()`! (Huge subtlety — gating `map_frame` would break `frame_id` resolution on the first request after Start!)
  - `capture_frame_dom` (`browser_manager.py:763`) & `capture_all_frames` (`browser_manager.py:822`): return early if `not self.recorder.can_admit_new()`.
  - `finally:` shutdown DOM snapshot (`browser_manager.py:506`): currently `if config.enable_dom_snapshots and (not self._cdp_attached or self.recorder.recording):`. Change to `if self.cfg.enable_dom_snapshots and self.recorder.can_admit_new():` so `IDLE`/`DRAINING`/`SEALED` never emit a post-Stop DOM snapshot!
  - `_handle_download` (`browser_manager.py:854`): return early if `not self.recorder.can_admit_new()`.
  - `_handle_mutation` (`browser_manager.py:900`): return early if `not self.recorder.can_admit_new()`.
  - `_handle_interaction` (`browser_manager.py:970`): return early if `not self.recorder.can_admit_new()`.
  - `_on_download` (`846`), `_on_mutation` (`886`), `_on_interaction` (`893`): optionally also skip enqueueing if `not self.recorder.can_admit_new()` (double check at handler time too, because `DRAINING` can start while queued).
- **`main_chrome` cookies (`browser_manager.py:515-522`):** Keep intact! Because `finalize_capture_session()` stops & joins `BrowserManager` **before** `recorder.seal_and_flush()` clears `self.recorded_hosts`, `recorded_hosts` is still populated when `finally:` executes.
- **Check `browser_manager.py:528-530`:** In `isolated` mode, `self.context.cookies()` also runs in `finally:` — save into `self.recorder.storage.final_cookies` before `CLOSED`. Note `self.browser.close()` runs after. If `context.cookies()` fails during abnormal crash, log at `debug`/`warning` rather than silently swallowing everything.
- **Preserve `main_chrome` `connect_over_cdp(..., no_defaults=True, timeout=60000)`** (`browser_manager.py:161`).
- **FrameRegistry hook check:** Check `test_navigation_maps_correct_tab_main_frame` (`test_recorder_unit.py:206-237`): it calls `bm._handle_navigation_event(...)` when `recorder` is `IDLE` (never calls `start_recording()`). Keeping `map_frame(...)` **before** the `can_admit_new()` gate preserves that test AND makes GUI pre-Start navigation mapping truthful!

### 6. `record_cli.py` (`130` lines, LF)

Verified defect lines & exact Phase 01 changes:
- **Arg validation (`SAF-07`, exit code `2`):** Validate `args.duration` immediately after `_parse_args()` (before creating `StorageManager`, directories, or threads):
  ```python
  if not math.isfinite(args.duration) or args.duration < 0:
      print(f"ERROR: --duration must be a finite number >= 0 (got {args.duration!r})", file=sys.stderr)
      return 2
  ```
- **Distinct exit codes (`SAF-05`, `SAF-07`):**
  - `0`: success (stdout prints ONLY `capture_dir`)
  - `1`: browser / startup failure (or browser crashed/errored during recording)
  - `2`: bad CLI arguments (including negative / `nan` / `inf` `--duration`)
  - `3`: storage or finalize failure (`not finalize_result.ok`)
- **Explicit `AppConfig`:** Build an explicit `AppConfig` instance (still updating `config.config`? Or pass `cfg=cfg` directly into `StorageManager(args.output_dir, cfg=cfg)`, `NetworkRecorder(storage, gui_msg_queue, cfg=cfg)`, `BrowserManager(..., cfg=cfg)` — passing explicit `cfg` removes late-import ordering fragility!).
- **Single `try/finally` + single finalize owner (`SAF-07`):**
  - Currently lines 105–125:
    - On startup failure (lines 105–109): stops & joins `bm` and returns `1` **without** finalizing `storage` (leaves half-initialized `session.json` with no `FAILED_STARTUP` status or `SESSION SUMMARY`).
    - On normal exit (lines 119–122): calls **both** `recorder.stop_recording()` AND `storage.finalize()` (double finalize!).
    - No `try/finally` wrapping recording wait loop!
  - Target flow:
    ```python
    finalize_result = None
    browser_failed = False
    try:
        recorder.start_recording()
        bm.start()
        # Wait for READY (check control/gui_msg_queue AND not bm.is_alive())
        ...
        if not ready:
            browser_failed = True
            return 1
        # Poll until duration elapses (instead of blind time.sleep), checking bm.is_alive() & ERROR/CLOSED
        end_at = time.monotonic() + args.duration
        while time.monotonic() < end_at:
            ...
    except KeyboardInterrupt:
        print("Interrupted — finalising capture …", file=sys.stderr)
    finally:
        finalize_result = finalize_capture_session(
            recorder, bm, storage,
            stop_browser=True,
            startup_failed=browser_failed,
        )
    if browser_failed:
        return 1
    if finalize_result is None or not finalize_result.ok:
        print(f"ERROR: Capture finalization failed: {finalize_result.storage_errors if finalize_result else 'unknown'}", file=sys.stderr)
        return 3
    print(storage.capture_dir)  # stdout strictly capture_dir on exit 0
    return 0
    ```
  - **Edge case:** In Python, `finally:` runs even on `return 1` inside `try:`! Make sure `finalize_capture_session()` handles `startup_failed=True` (sets `session_status = "FAILED_STARTUP"`) and does NOT print anything to `stdout`.

### 7. `gui.py` (`355` lines, LF) — Minimal Phase 01 Impact

Keep async non-blocking Tkinter Stop/New Session for **Phase 03 (`SAF-08`)**. In Phase 01, check only caller compatibility:
- `gui.py:197-199`: `StorageManager(base_dir)`, `NetworkRecorder(self.storage, self.gui_queue)`, `BrowserManager(self.recorder, self.gui_msg_queue, browser_mode=selected_mode)` — optional `cfg=None` keeps all calls valid!
- `gui.py:208-213` (`stop_recording`): calls `self.recorder.stop_recording()`. With `REC-12` preserving `FrameRegistry`, stopping and starting a second time in the same open browser now preserves CDP `frameId`s! If `stop_recording()` returns `SessionFinalizeResult` and `not result.ok`, show a status message in `self.lbl_stats` / `self._last_error` (minimal 3-line guard so Phase 1 doesn't swallow `SAF-05` errors in GUI either).
- `gui.py:221`: `new_session()` calls `self.recorder.stop_recording()` then `self.browser_manager.stop()` + `join(timeout=3)`. Full async fix is Phase 03 (`SAF-08`).
- `gui.py:261`: reads `self.recorder.recording` — preserved via `@property def recording(self) -> bool`.

### 8. Existing Tracked Tests Impacted by Phase 01

| Test File & Lines | Current Code / Assertion | Impact in Phase 01 | Required Action |
|-------------------|--------------------------|--------------------|-----------------|
| `test_recorder_unit.py:14-47` | `_FakeImpl(guid)`, `_FakeFrame` (`self._impl_obj = _FakeImpl(guid)`), `_FakeRequest` (`self._impl_obj = _FakeImpl(guid)`) | `_impl_obj._guid` is no longer read after `REC-12` switches to `weakref.WeakKeyDictionary`. Classes are still weakref-able! | Works as-is for weakref, or clean up fakes; `assertNotIn("pw-guid-1", ...)` below MUST update. |
| `test_recorder_unit.py:79-95` | `self.assertNotIn("pw-guid-1", self.recorder.pending_pw)` and `self.assertIn("pw-guid-2", self.recorder.pending_pw)` | Keys in `pending_pw` are now WeakKey-assigned tokens (`pw-000001`, `pw-000002`), NOT `"pw-guid-1"` / `"pw-guid-2"`. | Update test to capture keys via `req1_id = self.recorder.get_pw_request_id(req1)` / `req2_id = ...` (or assert `len(pending_pw) == 1` and `page_id` of remaining record). |
| `test_recorder_unit.py:97-124` | `test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw`: constructs `PendingPWRecord(pw_id="pw-guid-99", ...)`, waits **5 seconds** in `stop_recording()`, and line 124 asserts `self.assertEqual(self.recorder.frame_registry.get_cdp_frame_id(frame), "unknown")` | **Two conflicts:** (1) `REC-12` explicitly preserves live `FrameRegistry` across `stop_recording()` (so expected value is `"CDP-FRAME-42"`, NOT `"unknown"`!). (2) Pass `drain_timeout=0.05` so unit test doesn't stall 5s. | Update assertion in the same plan as `REC-12` and pass fast `drain_timeout`. |
| `test_recorder_unit.py:126-143` | `test_handle_response_path1_maps_frame_registry` | Timing dicts match 1 CDP record with matching `(url, method, page_id)` → passes cleanly with `REC-02`! | Keep; also verify `body_status` if extended. |
| `test_recorder_unit.py:145-153` | `test_handle_request_failed_navigation_with_none_frame_does_not_crash` | Runs in `RECORDING` state; Path 3 emits `PLAYWRIGHT_ONLY_FAILED` with `error="net::ERR_FAILED"` and `failure_group_id` → passes cleanly! | Keep. |
| `test_recorder_unit.py:206-237` | `test_navigation_maps_correct_tab_main_frame`: calls `bm._handle_navigation_event(...)` while recorder is `IDLE` | **Trap!** If `_handle_navigation_event` returned *before* `frame_registry.map_frame(...)`, this test would fail! | Execute `map_frame(...)` *before* the `can_admit_new()` gate (only gate record persistence & `capture_dom` queueing). |
| `test_registry_stress.py:52-75` | Directly checks `len(recorder.frame_registry._mapping)` | `WeakKeyDictionary` supports `len()`! | Keep attribute name `self._mapping` on `FrameRegistry` so existing script stays compatible until Phase 5. |

## Architecture Patterns

### System Architecture Diagram (Phase 01 Scope)

```mermaid
flowchart TB
    CLI["record_cli.py<br/>validate --duration (exit 2)<br/>try/finally + exit 0/1/3"]
    GUI["gui.py<br/>(minimal compat; async in Ph 3)"]

    subgraph Lifecycle["Single Finalize Owner (finalize_capture_session)"]
        FIN["1. recorder.begin_drain()<br/>2. wait_for_inflight(drain_timeout)<br/>3. bm.stop() + bm.join() [exports cookies while recorded_hosts intact]<br/>4. recorder.seal_and_flush() [clears loader_to_seq & recorded_hosts; keeps FrameRegistry]<br/>5. storage.finalize() [idempotent; total_seconds(); schema_version=2]"]
    end

    BM["browser_manager.py<br/>(PW greenlet thread)<br/>map_frame always; gate records<br/>on recorder.can_admit_new();<br/>no DEBUG prints"]
    NR["network_recorder.py<br/>CaptureState: IDLE->RECORDING->DRAINING->SEALED<br/>WeakKeyDictionary IDs<br/>(url,method,page_id) match / AMBIGUOUS_COLLISION<br/>shared _finalize_response_body (body_status)<br/>1:1 failure_group_id + post_data_sha256"]
    RC["resource_classifier.py<br/>strict ^[a-z0-9]{1,9}$ + .bin<br/>sanitize_filename_component (Win reserved)"]
    ST["storage.py<br/>microsec+UUID dir (exist_ok=False)<br/>exclusive manifest create<br/>StorageWriteResult / SessionFinalizeResult<br/>sticky has_required_write_failure"]

    CLI --> FIN
    GUI --> NR
    BM -->|"events"| NR
    NR -->|"ext/sanitize"| RC
    NR -->|"writes + sticky results"| ST
    FIN --> BM
    FIN --> NR
    FIN --> ST
```

### Pattern 1: Exact `CaptureState` Transitions & `DRAINING` Gate
```python
class CaptureState(str, Enum):
    IDLE = "IDLE"
    RECORDING = "RECORDING"
    DRAINING = "DRAINING"
    SEALED = "SEALED"
```
- `IDLE -> RECORDING` (`start_recording()`): clears `loader_to_seq` and `recorded_hosts`; rejects if `SEALED` (must pass a fresh `StorageManager` / explicit reset for a new session).
- `RECORDING -> DRAINING` (`begin_drain()`): stops admitting new requests, WS creates, DOM snapshots, navigations, interactions, mutations, downloads. Only completions for already-tracked IDs in `pending_cdp` / `pending_pw` / `pw_to_active` are processed.
- `DRAINING -> SEALED` (`seal_and_flush()`): flushes remaining orphans, clears `cdp_timing_fps`, `loader_to_seq`, `recorded_hosts`, finalizes open WS states, **preserves `frame_registry`**, emits `{"type": "COMPLETED"}` on `gui_queue`.
- `IDLE -> SEALED` (startup failure path): allows `finalize_capture_session(..., startup_failed=True)` to finalize cleanly without ever entering `RECORDING`.

### Pattern 2: `finalize_capture_session()` Ordering (Preserves `main_chrome` Cookie Scoping!)
```python
def finalize_capture_session(
    recorder: NetworkRecorder,
    browser_manager=None,
    storage: Optional[StorageManager] = None,
    *,
    stop_browser: bool = True,
    drain_timeout: Optional[float] = None,
    join_timeout: float = 10.0,
    startup_failed: bool = False,
) -> SessionFinalizeResult:
    # 1. Stop admitting new records (if RECORDING, transitions to DRAINING)
    recorder.begin_drain()
    # 2. Wait for in-flight requests (only when not startup_failed)
    if not startup_failed and recorder.state == CaptureState.DRAINING:
        recorder.wait_for_inflight(drain_timeout)
    # 3. Stop & join browser BEFORE clearing recorded_hosts so main_chrome cookie scoping works
    if stop_browser and browser_manager is not None:
        browser_manager.stop()
        if browser_manager.is_alive():
            browser_manager.join(timeout=join_timeout)
    # 4. Seal recorder, flush orphans, clear loader_to_seq & recorded_hosts (keep FrameRegistry)
    recorder.seal_and_flush()
    # 5. Single idempotent storage.finalize()
    target_storage = storage or recorder.storage
    if target_storage is None:
        return SessionFinalizeResult(ok=False, capture_dir="", session_status="FAILED_STORAGE", storage_errors=["No storage attached"])
    return target_storage.finalize(session_status_override="FAILED_STARTUP" if startup_failed else None)
```

### Anti-Patterns to Avoid
- **Clearing `recorded_hosts` inside `begin_drain()`:** Breaks `main_chrome` cookie export in `browser_manager.py:515-522`. Clear it in `seal_and_flush()` *after* `bm.join()`.
- **Replacing `self.frame_registry = FrameRegistry()` in `seal_and_flush()`:** Breaks GUI Stop→Start recording (`REC-12`).
- **Calling `response.body()` under `self.lock`:** Blocks CDP callbacks and risks deadlock. Snapshot under lock, release, read body outside lock.
- **Blindly calling `storage.finalize()` from both `recorder.stop_recording()` and `record_cli.py`:** Produces duplicate `SESSION SUMMARY` blocks (`SAF-07`).
- **Using `str(id(obj))` as a fallback key:** Python reuses `id()` immediately after GC.
- **Using `bool` as `schema_version`:** In Python `isinstance(True, int)` is `True`; reject `isinstance(ver, bool)`.
- **Writing a header metadata line into `manifest.jsonl` / `navigation.jsonl`:** Breaks `replay/loader.py`'s line-by-line record schema. Put `schema_version: 2` in `session.json` and on each `TransactionState` record.
- **Putting a `pytest.ini` at repo root:** Collides with `gcode`'s `tests/`. Always use `pytest-recorder.ini` + `recorder_tests/`.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Unique directory IDs | Custom counters or 1s timestamps | `datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f") + "_" + uuid.uuid4().hex[:8]` + `os.makedirs(..., exist_ok=False)` | Atomic OS-level uniqueness even across concurrent processes |
| Weak identity maps | Manual `id()` dicts + GC callbacks | `weakref.WeakKeyDictionary` & `weakref.WeakSet` | Verified supported by Playwright `1.65.2` `Frame` and `Request`; immune to `id()` reuse |
| Test timeouts on Windows | Custom watchdog threads or `signal.SIGALRM` | `pytest-timeout==2.4.0` with `timeout_method = thread` | `SIGALRM` does not exist on Windows |
| Extension validation | Manual `split('?')` / char blacklists | `re.fullmatch(r"\.[a-z0-9]{1,9}", ext)` + Windows reserved-name set | Rejects NTFS ADS (`:`), slashes, control chars, trailing dots, and registry quirks |
| Duration formatting | `divmod(duration.seconds, 3600)` | `divmod(max(0, int(duration.total_seconds())), 3600)` | `timedelta.seconds` wraps mod 86400s (24h)! |

## Common Pitfalls

### Pitfall 1: `pytest-timeout==2.5.0` Does Not Exist on PyPI
**What goes wrong:** `pip install -r requirements-dev.txt` fails immediately.
**Why it happens:** Prior planning docs (`REQUIREMENTS.md`, `SUMMARY.md`) cited `2.5.0`; PyPI's latest release is `2.4.0`.
**How to avoid:** Pin `pytest-timeout==2.4.0` in `requirements-dev.txt`.
**Warning signs:** `ERROR: Could not find a version that satisfies the requirement pytest-timeout==2.5.0`.

### Pitfall 2: `WeakSet` vs `set` Inside `FrameRegistry._page_frames`
**What goes wrong:** Switching `_mapping` to `WeakKeyDictionary` while leaving `_page_frames[page_id]` as a plain `set` of frame objects keeps strong references alive forever and defeats weak-reference GC.
**How to avoid:** Use `weakref.WeakSet` in `_page_frames[page_id]` (or store `frame_key` strings).

### Pitfall 3: Gating `map_frame` Inside `_handle_navigation_event`
**What goes wrong:** If `_handle_navigation_event` returns immediately when `IDLE`, pre-Start navigations never map `main_frame -> cdp_frame_id`, breaking `test_navigation_maps_correct_tab_main_frame` and producing `frame_id="unknown"` on requests right after clicking Start.
**How to avoid:** Always execute `frame_registry.map_frame(...)` first; gate **only** `save_navigation_record` and `capture_dom` queueing on `self.recorder.can_admit_new()`.

### Pitfall 4: `body == b""` Falsy Check & Missing `HEAD`
**What goes wrong:** `if body:` skips empty `200 OK` responses, and `txn.status not in (None, 204, 301, 302, 303, 304, 307, 308)` stamps empty `200` and `HEAD` responses with `error="Body unavailable"`.
**How to avoid:** Explicitly check `if body == b"": txn.body_status = "EMPTY"` and exclude `method.upper() == "HEAD"` (plus `1xx`, `204`, `205`, `304`, `301/302/303/307/308`) via `_should_expect_body`.

### Pitfall 5: `record_cli.py` `finally:` Clearing `recorded_hosts` Too Early or Leaking to `stdout`
**What goes wrong:** (a) Clearing `recorded_hosts` before `bm.join()` empties `main_chrome` cookies; (b) `print("DEBUG: ...")` pollutes `stdout`, breaking automated agents capturing `capture_dir`.
**How to avoid:** Follow the exact 5-step `finalize_capture_session()` order and convert `browser_manager.py:169, 468, 470` to `logger.debug`.

### Pitfall 6: Windows Line Endings Churn
**What goes wrong:** Rewriting CRLF files as LF creates massive noisy diffs in `browser_manager.py`, `network_recorder.py`, `storage.py`, and `models.py`.
**How to avoid:** Preserve existing line endings per file (see Uncommitted WIP Baseline table above).

### Pitfall 7: `record_cli.py` Double Finalize & Unhandled Startup Failure
**What goes wrong:** Calling both `recorder.stop_recording()` and `storage.finalize()` writes `SESSION SUMMARY` twice; returning `1` on startup failure leaves an unfinalized `session.json`.
**How to avoid:** Single `try/finally` calling `finalize_capture_session(..., stop_browser=True, startup_failed=...)`.

## Code Examples

### `pytest-recorder.ini` (Isolated Windows-safe Config)
```ini
[pytest]
testpaths = recorder_tests
python_files = test_*.py
python_classes = Test*
python_functions = test_*
timeout = 60
timeout_method = thread
addopts = -ra --strict-markers
markers =
    unit: fast unit tests with no live browser
    integration: tests using Playwright Chromium and ephemeral 127.0.0.1:0 servers
```
Run command:
```powershell
pytest -c pytest-recorder.ini
```
*(Because `testpaths = recorder_tests`, `pytest` will never collect `gcode`'s `tests/` directory, and omitting a root `pytest.ini` guarantees `gcode`'s own test discovery is unaffected.)*

### `requirements-dev.txt`
```text
-r requirements.txt
pytest>=8.4.2,<10
pytest-timeout==2.4.0
websockets==15.0.1
```

### Strict Extension Allowlist (`resource_classifier.py`)
```python
import re

_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,9}$")
_WIN_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

def _sanitize_extension(ext: str | None) -> str | None:
    if not ext or not isinstance(ext, str):
        return None
    cleaned = ext.strip().lower()
    if _SAFE_EXT_RE.fullmatch(cleaned):
        return cleaned
    return None

def sanitize_filename_component(value: str, fallback: str = "item", max_len: int = 80) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", str(value or ""))
    cleaned = cleaned.strip(" .")
    if not cleaned or cleaned in (".", ".."):
        cleaned = fallback
    stem = cleaned.split(".", 1)[0].upper()
    if stem in _WIN_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:max_len]
```

### `schema_version` Validation Helper (`models.py`)
```python
SCHEMA_VERSION = 2

def validate_schema_version(session_data: dict) -> tuple[int, str | None]:
    """Validate session.json schema_version.

    Returns (resolved_version, warning_message_or_none).
    Raises ValueError on future/unsupported/non-integer versions.
    """
    raw = session_data.get("schema_version")
    if raw is None:
        return 1, "Legacy unversioned recording (treated as schema_version=1); compatibility defaults apply."
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError(f"Invalid schema_version type: {raw!r} (expected int)")
    if raw < 1 or raw > SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version: {raw} (supported: 1..{SCHEMA_VERSION})")
    return raw, None
```

### Safe Fingerprint Match Without Blind `pop(0)` (`network_recorder.py`)
```python
def _match_cdp_by_fingerprint(self, fp: str, url: str, method: str, page_id: str):
    """Caller must hold self.lock. Never pops unrelated entries."""
    bucket = self.cdp_timing_fps.get(fp)
    if not bucket:
        return "NONE", None, []
    method_u = (method or "").upper()
    matches = []
    for cid in bucket:
        rec = self.pending_cdp.get(cid)
        if rec and rec.url == url and (rec.method or "").upper() == method_u and rec.page_id == page_id:
            matches.append(cid)
    if len(matches) == 0:
        return "NONE", None, []
    if len(matches) > 1:
        self.counters["fingerprint_collisions"] += 1
        return "AMBIGUOUS", None, [self.pending_cdp[cid].sequence for cid in matches]
    chosen = matches[0]
    bucket.remove(chosen)
    if not bucket:
        del self.cdp_timing_fps[fp]
    return "MATCH", chosen, []
```

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | `pytest-dev/pytest` and `pytest-dev/pytest-timeout` are the official upstream repos for PyPI packages `pytest` and `pytest-timeout` | Package Legitimacy Audit | Minimal — both are widely-known standard PyPI packages; verified on PyPI via `pip index versions` |
| A2 | `CDP_ONLY_FAILED` and `PLAYWRIGHT_ONLY_FAILED` URLs for the same physical request match after stripping `#fragment` within a `2.0s` window | Detailed Live Source Audit (`REC-05`) | If a redirect or URL normalization differs slightly between CDP and PW, pair linking falls back conservatively to two separate `failure_group_id`s (no false collapse) |
| A3 | Keeping `test_recorder_unit.py` at repo root and including Phase 01 tests in `recorder_tests/` (until full migration in Phase 05) satisfies both Phase 01 bootstrap and `test_recorder_unit.py` regression checks | Validation Architecture | Low — `pytest -c pytest-recorder.ini` runs `recorder_tests/`, and `python -m unittest test_recorder_unit.py` continues to run root unit tests |

## Open Questions

1. **Should `REQUIREMENTS.md` / `.planning/research/SUMMARY.md` be updated to note `pytest-timeout==2.4.0` instead of `2.5.0`?**
   - *Recommendation:* Phase 01 creates `requirements-dev.txt` with `pytest-timeout==2.4.0` (verified on PyPI) and records the correction in the plan summary without modifying unrelated planning docs unless user requests it.
2. **Exact `failure_group_id` ambiguity policy when >2 opposite-source failures share `(page_id, method, norm_url)` within `2.0s`:**
   - *What we know:* Two distinct retries must NOT collapse into one physical failure.
   - *Recommendation:* Pair 1:1 FIFO only when an unpaired opposite-source sibling exists within `2.0s`, setting `failure_ambiguity = True` whenever `>1` unpaired opposite-source candidates existed at link time so Phase 2 replay can inspect the flag honestly.
3. **Should `recorder_tests/` also run `test_recorder_unit.py` automatically in Phase 01?**
   - *Recommendation:* Add a tiny `recorder_tests/test_legacy_unit_shim.py` OR explicitly run both `pytest -c pytest-recorder.ini` and `python -m unittest test_recorder_unit.py -v` in Phase 01 verification (cleaner than moving `test_recorder_unit.py` early, which is scheduled in Phase 05).

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python (CPython) | All Phase 01 modules & tests | ✓ | `3.12.10` (`win32`) | — |
| `playwright` | `browser_manager.py`, `WeakKeyDictionary` probe | ✓ | `1.65.2` | — |
| `greenlet` | Playwright Sync API | ✓ | `3.5.6` | — |
| `websockets` | `requirements-dev.txt` | ✓ | `15.0.1` | — |
| `tkinter` | `gui.py` & `TestGUIFixes` | ✓ | stdlib | — |
| `pytest` | `pytest -c pytest-recorder.ini` | ✗ | Latest PyPI `9.2.0` | Install via `pip install -r requirements-dev.txt` in Wave 0 |
| `pytest-timeout` | `timeout_method = thread` on Windows | ✗ | Latest PyPI `2.4.0` *(NOT `2.5.0`)* | Install via `pip install -r requirements-dev.txt` in Wave 0 |
| `git` | Baseline diff checks | ✓ | present | — |

**Missing dependencies with no fallback:** None blocking — `pytest` and `pytest-timeout==2.4.0` are pure-Python PyPI packages installable via `requirements-dev.txt` in Wave 0 of Phase 01.

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest` (`>=8.4.2,<10`) + `pytest-timeout==2.4.0` (`timeout_method = thread`) |
| Config file | `pytest-recorder.ini` (Wave 0 — do NOT create root `pytest.ini`) |
| Dev manifest | `requirements-dev.txt` (Wave 0) |
| Quick run command | `pytest -c pytest-recorder.ini -m unit` |
| Full Phase 01 command | `pytest -c pytest-recorder.ini && python -m unittest test_recorder_unit.py -v` |
| Legacy `gcode` isolation check | `pytest -c pytest-recorder.ini --collect-only -q` (must list zero files under `tests/`) |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REC-01 | `IDLE -> RECORDING -> DRAINING -> SEALED` transitions; events dropped in `IDLE`/`SEALED`; `DRAINING` rejects new initiations & accepts only tracked in-flight completions across network, WS, nav, DOM, interaction, mutation, download | unit | `pytest -c pytest-recorder.ini recorder_tests/test_capture_lifecycle.py -x` | ❌ Wave 0 |
| REC-02 | Concurrent identical/different requests with identical timing fingerprint never cross-wire via `pop(0)`; unmatched lookups leave bucket intact; >1 `(url, method, page_id)` match emits `AMBIGUOUS_COLLISION` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py -x` | ❌ Wave 0 |
| REC-03 | Path-1, Path-2 (CDP arrives between PW `response` and `requestfinished`), and Path-3 all preserve response bodies via shared `_finalize_response_body` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py -x` | ❌ Wave 0 |
| REC-04 | Valid empty `200` emits `body_status="EMPTY"` (no error); `HEAD`/`204`/`304`/redirects emit `NOT_APPLICABLE` (no error); thrown `body()` emits `UNAVAILABLE` with `error="Body unavailable"` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py -x` | ❌ Wave 0 |
| REC-05 | Duplicate `CDP_ONLY_FAILED` + `PLAYWRIGHT_ONLY_FAILED` in either order share one `failure_group_id` within `(page_id, method, norm_url, 2.0s)`; distinct retries get distinct `failure_group_id`s | unit | `pytest -c pytest-recorder.ini recorder_tests/test_correlation_integrity.py -x` | ❌ Wave 0 |
| REC-12 | `loader_to_seq` & `recorded_hosts` reset on start/end (preserving `recorded_hosts` until after browser stop/join!); `FrameRegistry` survives Stop/Start; `WeakKeyDictionary` replaces `_impl_obj._guid` and `id()` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_capture_lifecycle.py -x` | ❌ Wave 0 |
| REC-14 | `session.json` & `manifest.jsonl` emit `schema_version=2`, `body_status`, `failure_group_id`, `post_data_sha256` (exact raw bytes); `validate_schema_version` warns on missing (`v1`), rejects `>2`, `0`, `bool`, `str` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_storage_contract.py -x` | ❌ Wave 0 |
| SAF-01 | Microsecond+UUID `session_id`; `exist_ok=False` refuses collision; exclusive `"x"` manifest creation refuses overwriting existing files | unit | `pytest -c pytest-recorder.ini recorder_tests/test_storage_contract.py -x` | ❌ Wave 0 |
| SAF-05 | Required write failure sets sticky `has_required_write_failure=True`, fails `finalize()` (`SessionFinalizeResult.ok=False`), and exits `record_cli.py` with code `3`; non-required `*_log.txt` failure warns without failing required flag | unit | `pytest -c pytest-recorder.ini recorder_tests/test_storage_contract.py recorder_tests/test_record_cli_contract.py -x` | ❌ Wave 0 |
| SAF-07 | `--duration` rejects `-1`, `nan`, `inf` with exit `2` (zero dir created); startup failure finalizes & exits `1`; single `SESSION SUMMARY` (idempotent finalize); `duration.total_seconds()` handles `>24h`; zero `print("DEBUG:` in `browser_manager.py` | unit | `pytest -c pytest-recorder.ini recorder_tests/test_record_cli_contract.py recorder_tests/test_storage_contract.py -x` | ❌ Wave 0 |
| SAF-09 | `determine_extension` enforces `^\.[a-z0-9]{1,9}$` on both URL suffix and mocked `mimetypes.guess_extension` quirks, falls back to `.bin`; `sanitize_filename_component` neutralizes Windows reserved names (`CON`/`PRN`/`AUX`/`NUL`/`COM1-9`/`LPT1-9`), ADS `:`, trailing dots/spaces | unit | `pytest -c pytest-recorder.ini recorder_tests/test_resource_classifier.py -x` | ❌ Wave 0 |
| *TST-01 bootstrap* | `pytest -c pytest-recorder.ini` collects `recorder_tests/` and collects zero files from `tests/`; `requirements-dev.txt` installs cleanly with `pytest-timeout==2.4.0` | smoke | `pytest -c pytest-recorder.ini --collect-only -q` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** `pytest -c pytest-recorder.ini -m unit`
- **Per wave merge:** `pytest -c pytest-recorder.ini && python -m unittest test_recorder_unit.py -v`
- **Phase gate:** Full Phase 01 suite green + `git diff` confirms zero edits to `gcode` files, `network_recorder_old.py`, `captures/`, or `user_data/`.

### Wave 0 Gaps
- [ ] `requirements-dev.txt` (`pytest>=8.4.2,<10`, `pytest-timeout==2.4.0`, `websockets==15.0.1`)
- [ ] `pytest-recorder.ini` (`testpaths = recorder_tests`, `timeout_method = thread`)
- [ ] Install dev dependencies: `pip install -r requirements-dev.txt`
- [ ] `recorder_tests/conftest.py` (isolated `tmp_path` fixtures, fake Playwright objects supporting weakrefs)
- [ ] `recorder_tests/test_capture_lifecycle.py` (REC-01, REC-12, `finalize_capture_session` cookie ordering)
- [ ] `recorder_tests/test_correlation_integrity.py` (REC-02, REC-03, REC-04, REC-05, `post_data_sha256`)
- [ ] `recorder_tests/test_storage_contract.py` (REC-14, SAF-01, SAF-05, `duration.total_seconds()`, idempotent finalize)
- [ ] `recorder_tests/test_resource_classifier.py` (SAF-09, Windows reserved names)
- [ ] `recorder_tests/test_record_cli_contract.py` (SAF-05 exit `3`, SAF-07 exit `2`/`1`/stdout purity/no DEBUG prints)
- [ ] Update `test_recorder_unit.py` lines 93–95 (`pending_pw` WeakKey IDs) and line 124 (`FrameRegistry` preserved `"CDP-FRAME-42"` + fast `drain_timeout`)

## Security Domain

`security_enforcement: true` in `.planning/config.json` (ASVS Level 1).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | No | Local desktop/CLI recorder; full unredacted session capture is intentional product behavior. |
| V3 Session Management | No | Recorder captures browser sessions without implementing app auth. |
| V4 Access Control | No | Single-user local tool. |
| V5 Input Validation | **Yes** | Strict `^\.[a-z0-9]{1,9}$` extension allowlist (`SAF-09`), `sanitize_filename_component` blocking path separators / NTFS ADS / reserved device names (`storage.py`), finite non-negative `--duration` (`SAF-07`), strict integer (non-bool) `schema_version` validation (`REC-14`). |
| V6 Cryptography | Yes (integrity) | Stdlib `hashlib.sha256` for response bodies and `post_data_sha256` (no custom hashing). |
| V12 File & Resources | **Yes** | Exclusive session directory creation `exist_ok=False` (`SAF-01`) + exclusive manifest open `"x"` prevents symlink/dir truncation attacks on existing captures. |

### Known Threat Patterns for Phase 01 Stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Malicious server `Content-Type` / URL suffix or Windows registry MIME quirk writing illegal/dangerous filename | Tampering / DoS | `_sanitize_extension` (`^\.[a-z0-9]{1,9}$`) + `.bin` fallback (`SAF-09`) |
| Path separator or Windows reserved name (`CON`, `NUL`, `COM1`, `:ADS`) in `req_id` / `ws_id` / `page_id` / `frame_id` | Tampering / DoS | `sanitize_filename_component()` before `os.path.join()` in `storage.py` |
| Existing capture directory overwritten or truncated on same-second restart | Tampering / Repudiation | Microsecond+UUID `session_id` + `os.makedirs(..., exist_ok=False)` + `"x"` manifest open (`SAF-01`) |
| Silent write error producing fake-clean `session.json` and CLI exit `0` | Repudiation | Sticky `has_required_write_failure` + `SessionFinalizeResult` + CLI exit `3` (`SAF-05`) |
| `print("DEBUG: ...")` corrupting machine-parsed CLI stdout | Information / Integrity | Replace with `logger.debug()` (`SAF-07`) |

## Sources

### Primary (HIGH confidence — verified this session)
- Local repo files read verbatim: `models.py`, `resource_classifier.py`, `config.py`, `record_cli.py`, `gui.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `test_recorder_unit.py`, `requirements.txt`, `run_all.bat`, `replay/loader.py`, `replay/matcher.py`, `replay/session.py`, `.planning/REQUIREMENTS.md`, `.planning/STATE.md`, `.planning/ROADMAP.md`, `.planning/research/SUMMARY.md`, `.planning/research/ARCHITECTURE.md`, `.planning/research/PITFALLS.md`, `.planning/config.json`
- Git state verified: `git status --short`, `git diff --stat`, `git diff`, `git ls-files`
- Local Python runtime & Playwright `1.65.2` probes: `python --version`, `pip show playwright websockets greenlet pytest pytest-timeout`, `Frame`/`Request` `__weakref__`/`__eq__`/`__hash__` check, `Request.post_data_buffer` docstring, Windows `mimetypes.guess_extension()` check
- PyPI registry probes: `pip index versions pytest` (`9.2.0`), `pip index versions pytest-timeout` (**`2.4.0`** — `2.5.0` absent), `pip index versions websockets` (`17.4`, installed `15.0.1`)

### Secondary / Tertiary
- None needed beyond `[ASSUMED]` upstream repo URLs noted in Assumptions Log (A1).

## Metadata

**Confidence breakdown:**
- Standard stack & PyPI versions: **HIGH** (live `pip index versions` caught `pytest-timeout==2.5.0` absence)
- Architecture & live source line citations: **HIGH** (every target file read verbatim in session)
- Pitfalls & existing test impacts: **HIGH** (verified `test_recorder_unit.py:93-95, 124`, `test_registry_stress.py:52-75`, `browser_manager.py:515-522` cookie scoping, CRLF/LF split)

**Research date:** 2026-12-22
**Valid until:** 2027-01-21 (30 days; PyPI/Playwright pins stable)
