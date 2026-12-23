# Phase 01: Capture Contract, Lifecycle & Test Bootstrap - Pattern Map

**Mapped:** 2026-12-22
**Files analyzed:** 16 (8 modified tracked + 8 new files; optional `lifecycle.py` helper noted under `network_recorder.py`)
**Analogs found:** 14 / 16 (2 new config manifests have no direct tracked analog)
**Tracked-source gate:** All analog paths verified tracked via `git ls-files` (zero gitignored mirror or `gcode` paths referenced).

## File Classification

| New/Modified File | Status | Line Endings | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|--------|--------------|------|-----------|----------------|---------------|
| `models.py` | Modified (tracked) | **CRLF** (`183/0`) | model / schema | transform | `models.py` (self) + `replay/errors.py` | exact |
| `resource_classifier.py` | Modified (tracked) | LF (`0/70`) | utility | transform | `resource_classifier.py` (self) + `replay/matcher.py` (`_normalise_url`, pure helper style) | exact |
| `storage.py` | Modified (tracked) | **CRLF** (`480/0`) | service (persistence) | file-I/O | `storage.py` (self) + `replay/loader.py` (validation/context pattern) | exact |
| `network_recorder.py` | Modified (tracked, WIP) | **CRLF** (`1137/0`) | service (state machine) | event-driven | `network_recorder.py` (self) + `replay/matcher.py` (exact identity matching & forbidden-FIFO docstring) | exact |
| `browser_manager.py` | Modified (tracked, WIP) | **CRLF** (`1018/0`) | service (browser thread) | event-driven | `browser_manager.py` (self) | exact |
| `record_cli.py` | Modified (tracked, WIP) | LF (`0/130`) | controller (CLI) | request-response | `replay_cli.py` (exit codes, `main(argv=None)`, stderr errors) | exact |
| `gui.py` | Modified (tracked, WIP) | LF (`0/355`) | component (Tkinter UI) | event-driven | `gui.py` (self) | exact |
| `test_recorder_unit.py` | Modified (tracked) | LF (`0/241`) | test (unit) | transform | `test_recorder_unit.py` (self) | exact |
| `requirements-dev.txt` | New | LF | config (deps) | — | `requirements.txt` | role-match (minimal) |
| `pytest-recorder.ini` | New | LF | config (test runner) | — | None (no `pytest.ini` exists in repo) | no-analog |
| `recorder_tests/conftest.py` | New | LF | test (fixtures) | transform | `test_recorder_unit.py` lines 14–68 (`_Fake*` doubles) | exact |
| `recorder_tests/test_capture_lifecycle.py` | New | LF | test (unit) | event-driven | `test_recorder_unit.py` lines 70–155 | exact |
| `recorder_tests/test_correlation_integrity.py` | New | LF | test (unit) | event-driven | `test_recorder_unit.py` lines 70–155 + `test_replay_foundation.py` lines 53–120 | exact |
| `recorder_tests/test_storage_contract.py` | New | LF | test (unit) | file-I/O | `test_replay_foundation.py` lines 53–120 | exact |
| `recorder_tests/test_resource_classifier.py` | New | LF | test (unit) | transform | `test_recorder_unit.py` lines 14–125 | role-match |
| `recorder_tests/test_record_cli_contract.py` | New | LF | test (unit) | request-response | `replay_cli.py` + `test_recorder_unit.py` | role-match |

> **WIP & off-limits note:** `config.py` (`M`, LF, `+93/-0`) and `README.md` (`M`, LF, `+3/-1`) are modified in the working tree and **not** edited in Phase 01. Untracked `gcode` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`), gitignored `network_recorder_old.py`, and runtime dirs (`captures/`, `user_data/`) are **strictly off-limits**.

---

## Pattern Assignments

### `models.py` (model / schema, transform) — **CRLF**

**Analog:** `models.py` (self, lines 1–183) + `replay/errors.py` (lines 1–55, structured metadata/context style)
**WIP boundary:** Clean in `git status` (no uncommitted edits). Preserve CRLF line endings.

**Imports & dataclass pattern** (`models.py:1-16`):
```python
from dataclasses import dataclass, field, asdict
from typing import Dict, Any, Optional, List

@dataclass
class WebSocketFrame:
    sequence: int
    websocket_id: str
    ...
    def to_dict(self) -> dict:
        return asdict(self)
```

**Core record pattern to extend** (`models.py:48-81`):
```python
@dataclass
class TransactionState:
    ...
    resource: Optional[ResourceRecord] = None
    error: Optional[str] = None
    completed: bool = False
    completion_time: Optional[str] = None

    # State machine fields
    finalized: bool = False          # Guards against duplicate manifest writes
    correlation_state: str = "UNKNOWN"  # PENDING_CDP | PENDING_PW | CDP_CORRELATED | PLAYWRIGHT_ONLY | FINALIZED

    def to_dict(self) -> dict:
        d = asdict(self)
        return d
```

**What to copy / add:**
- Add `from enum import Enum` and `from typing import Tuple`.
- Define `SCHEMA_VERSION: int = 2` and `validate_schema_version(session_data: dict) -> Tuple[int, Optional[str]]` (rejecting `isinstance(raw, bool)`).
- Define `CaptureState(str, Enum)` (`IDLE`, `RECORDING`, `DRAINING`, `SEALED`) and `BodyStatus(str, Enum)` (`PENDING`, `SAVED`, `EMPTY`, `NOT_APPLICABLE`, `SKIPPED_DISABLED`, `SKIPPED_TOO_LARGE`, `UNAVAILABLE`, `FAILED_WRITE`) — subclassing `str` ensures `asdict()` / `json.dumps()` emit plain JSON strings with no custom encoder.
- Append defaulted fields on `TransactionState`: `schema_version: int = SCHEMA_VERSION`, `body_status: str = BodyStatus.PENDING.value`, `failure_group_id: Optional[str] = None`, `failure_ambiguity: bool = False`, `post_data_sha256: Optional[str] = None`, `collision_candidates: Optional[List[int]] = None`.
- Add `StorageWriteResult` and `SessionFinalizeResult` dataclasses using `field(default_factory=list)` (matching `models.py:24,25,28`).

---

### `resource_classifier.py` (utility, transform) — LF

**Analog:** `resource_classifier.py` (self, lines 1–70) + `replay/matcher.py` (lines 55–70, pure stdlib helpers)
**WIP boundary:** Clean in `git status`. Preserve LF line endings.

**Existing extension lookup to harden** (`resource_classifier.py:47-60`):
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

**Pure helper style analog** (`replay/matcher.py:57-70`):
```python
def _normalise_url(url: str) -> str:
    """Return a normalised URL for comparison.
    ...
    """
    if "#" in url:
        url = url.split("#", 1)[0]
    return url
```

**What to copy / add:**
- Module-level compiled constant `_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,9}$")` and `_WIN_RESERVED_NAMES` frozenset (`UPPER_SNAKE_CASE` convention).
- Pure helper `_sanitize_extension(ext: Optional[str]) -> Optional[str]` applied to **both** `mimetypes.guess_extension(mime)` (keeping `.jpe` → `.jpg`) and URL path `os.path.splitext(path)[1]`.
- Pure helper `sanitize_filename_component(value: str, fallback: str = "item", max_len: int = 80) -> str` neutralizing separators, NTFS ADS `:`, trailing dots/spaces, `.`/`..`, and Windows reserved names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`).
- Keep final fallback `'.bin'` (`resource_classifier.py:70`).

---

### `storage.py` (service / persistence, file-I/O) — **CRLF**

**Analog:** `storage.py` (self, lines 1–480) + `replay/loader.py` (lines 285–325, integrity/SHA-256 verification pattern)
**WIP boundary:** Clean in `git status`. Preserve CRLF line endings.

**Existing constructor & session dir creation** (`storage.py:12-27`):
```python
class StorageManager:
    def __init__(self, base_dir: str):
        self.session_id = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.capture_dir = os.path.join(base_dir, self.session_id)
        ...
        os.makedirs(self.capture_dir, exist_ok=True)
```

**Existing atomic write pattern to keep and strengthen** (`storage.py:342-358`):
```python
    def write_session_info(self):
        try:
            temp_path = self.session_path + ".tmp"
            data = {
                "session_id": self.session_id,
                "start_time": self.session_start.isoformat(),
                "end_time": datetime.now().isoformat(),
                "browser": "Chromium",
                "playwright": True,
                "stats": self.stats,
                "context_cookies": self.final_cookies
            }
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(temp_path, self.session_path)
        except Exception as e:
            logger.error(f"Session info write error: {e}")
```

**Existing finalize & 24h wrap bug** (`storage.py:444-454`):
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

**Existing `save_resource` / `save_request_body` / `save_websocket_frame` sites needing sanitization & sticky results:**
- `storage.py:87-102` (`save_resource`) — check `self.cfg.max_resource_size`, sanitize `ext`, return `StorageWriteResult` (or keep dict metadata + sticky recording; align caller `network_recorder.py`).
- `storage.py:104-114` (`save_request_body`) — sanitize `req_id` via `sanitize_filename_component`.
- `storage.py:139-141` (`save_dom_snapshot`) — sanitize `record.page_id` and `record.frame_id`.
- `storage.py:360-372` (`save_websocket_frame`) — sanitize `ws_id`.
- `storage.py:62-85` (`init_files`) — switch `"w"` → `"x"` (exclusive create) so existing manifests are never truncated.
- `storage.py:12,20` — accept optional `cfg: Optional[AppConfig] = None` (default `config`), generate microsecond+UUID `session_id`, use `os.makedirs(self.capture_dir, exist_ok=False)`.
- `storage.py:342-358` (`write_session_info`) — add `"schema_version": SCHEMA_VERSION`, `"session_status"`, `"storage_errors"`, `"has_required_write_failure"`; return `StorageWriteResult`.
- `storage.py:444-454` (`finalize`) — guard with `self._finalized` / `self._finalize_result` for idempotency; accept `session_status_override: Optional[str] = None`; replace `duration.seconds` with `max(0, int(duration.total_seconds()))`.
- Keep `self.lock = threading.RLock()` (`storage.py:43`) around all state/manifest mutations.

---

### `network_recorder.py` (service / state machine, event-driven) — **CRLF**

**Analog:** `network_recorder.py` (self, lines 1–1137) + `replay/matcher.py` (lines 1–35 & 210–255, explicit anti-FIFO contract & safe candidate checking)
**WIP boundary (MUST PRESERVE):**
- `network_recorder.py:201-202`: `self.recorded_hosts: set = set()`
- `network_recorder.py:1013-1016`: hostname extraction into `self.recorded_hosts` inside `_finalize_txn`
  *(Reset `recorded_hosts` at `start_recording()` and at the end of `seal_and_flush()` — **never** inside `begin_drain()`, because `browser_manager.py:515-522` reads it during shutdown!)*
- Preserve CRLF line endings.

**Existing `FrameRegistry` to migrate from `_guid`/`id()` to `WeakKeyDictionary`** (`network_recorder.py:114-159`):
```python
class FrameRegistry:
    def __init__(self):
        import threading
        self.lock = threading.RLock()
        self._mapping = {} # guid -> cdp_frame_id
        self._page_frames = {} # page_id -> set of guids

    def _get_key(self, pw_frame) -> str:
        impl = getattr(pw_frame, '_impl_obj', pw_frame)
        guid = getattr(impl, '_guid', None)
        if guid: return guid
        return str(id(pw_frame))
```
*(Keep attribute name `self._mapping` — `test_registry_stress.py:53,66,73` calls `len(recorder.frame_registry._mapping)`. Switch `self._mapping` to `weakref.WeakKeyDictionary()` and `self._page_frames[page_id]` to `weakref.WeakSet()` so detached frames can be GC'd!)*

**All 5 `_impl_obj._guid` sites to replace:**
- `network_recorder.py:120-124` (`FrameRegistry._get_key`)
- `network_recorder.py:500-501` (`handle_request`)
- `network_recorder.py:566-567` (`handle_response`)
- `network_recorder.py:668-669` (`handle_request_finished`)
- `network_recorder.py:838-839` (`handle_request_failed`)
*(Also update `PendingPWRecord.pw_id: str` at line 49 and `self.pw_to_active: Dict[str, str]` at line 193.)*

**All 3 blind `pop(0)` sites to replace with `_match_cdp_by_fingerprint`** (compare `replay/matcher.py:29-35` "Explicitly forbidden"):
- `network_recorder.py:577` (`handle_response`)
- `network_recorder.py:686` (`handle_request_finished`)
- `network_recorder.py:856` (`handle_request_failed`)

**Existing body-read & `Body unavailable` bugs** (`network_recorder.py:634-651`, `802-827`):
```python
        # Read response body for PLAYWRIGHT_ONLY (not already done by handle_response)
        if txn.correlation_state == "PLAYWRIGHT_ONLY" and config.save_response_bodies and txn.status:
            ...
                if body:
                    ...
        if (
            not txn.error
            and not txn.resource
            and config.save_response_bodies
            and txn.status not in (None, 204, 301, 302, 303, 304, 307, 308)
        ):
            txn.error = "Body unavailable"
```
*(Route Path 1, Path 2, and Path 3 through one shared `_finalize_response_body(txn, response_obj)` helper called **outside** `self.lock`; classify `b""` as `EMPTY`, `HEAD`/`1xx`/`204`/`205`/`304`/`3xx` as `NOT_APPLICABLE`, and only set `txn.error = "Body unavailable"` when `body_status == "UNAVAILABLE"`.)*

**Existing `stop_recording()` bug clearing `FrameRegistry`** (`network_recorder.py:358-360`):
```python
            # Clear timing fingerprints dictionary and frame registry after flushing
            self.cdp_timing_fps.clear()
            self.frame_registry = FrameRegistry()
```
*(Remove `self.frame_registry = FrameRegistry()` from `seal_and_flush()`. Clear `self.loader_to_seq` and `self.recorded_hosts` instead.)*

**Ungated event entry points to gate with `CaptureState`** (`network_recorder.py`):
- `attach_cdp_loading_finished` (line 436): allow `RECORDING` or (`DRAINING` and `request_id in self.pending_cdp`).
- `attach_cdp_response` (line 465): allow `RECORDING` or (`DRAINING` and `request_id in self.pending_cdp`).
- `handle_response` (line 551): allow `RECORDING` or (`DRAINING` and `(pw_id in self.pending_pw or pw_id in self.pw_to_active)`).
- `handle_request_finished` (line 655): same `DRAINING` check.
- `handle_request_failed` (line 831): same `DRAINING` check.
- `attach_cdp_websocket_handshake` (line 1039), `attach_cdp_websocket_frame` (line 1078): gate to `RECORDING`.
- `attach_cdp_websocket_close` (line 1061): allow `RECORDING` or (`DRAINING` and `request_id in self.active_websockets`).
- `attach_cdp_request` (line 379), `handle_request` (line 490), `attach_cdp_websocket` (line 1027): switch `if not self.recording:` → `if self._state != CaptureState.RECORDING:`.

**Module-level `finalize_capture_session()` helper** (either at bottom of `network_recorder.py` or a focused `capture_lifecycle.py` with zero circular imports):
- Accepts `(recorder, browser_manager=None, storage=None, *, stop_browser=True, drain_timeout=None, join_timeout=10.0, startup_failed=False) -> SessionFinalizeResult`.
- Keyword-only flags match `replay/` convention (`replay/loader.py:45,253`).

---

### `browser_manager.py` (service / browser thread, event-driven) — **CRLF**

**Analog:** `browser_manager.py` (self, lines 1–1018)
**WIP boundary (MUST PRESERVE — `+368` lines uncommitted):**
- Lines 20–78: `_read_devtools_active_port()`, `_is_devtools_port_reachable()`, `_is_browser_process_running()`, `_cookie_matches_hosts()`
- Lines 82–165: `browser_mode` arg, `_cdp_attached`, `_opened_own_page`, `_launch_main_chrome_if_needed()`, `_connect_to_main_chrome()` (`connect_over_cdp(endpoint, no_defaults=True, timeout=60000)`)
- Lines 515–522: `main_chrome` `recorded_hosts` cookie filtering inside `finally:`
- Preserve CRLF line endings.

**Exact lines to edit:**
- `browser_manager.py:82`: add optional `cfg: Optional[AppConfig] = None` (default `config`).
- `browser_manager.py:169, 468, 470`: replace the 3 `print("DEBUG: ...")` calls with `logger.debug(...)`:
  ```python
  print("DEBUG: BROWSER MANAGER RUN THREAD STARTED")  # line 169
  print("DEBUG: Navigating to", self.start_url)        # line 468
  print("DEBUG: Navigated successfully")               # line 470
  ```
- `browser_manager.py:506` (`finally:` shutdown snapshot):
  ```python
  if config.enable_dom_snapshots and (not self._cdp_attached or self.recorder.recording):
  ```
  → gate with `self.cfg.enable_dom_snapshots and self.recorder.can_admit_new()`.
- `browser_manager.py:688-747` (`_handle_navigation_event`):
  ```python
        # Proactively map main frame for the navigating page
        target_page = self.pages_by_id.get(page_id) or self.primary_page
        if is_main and target_page and not target_page.is_closed():
            self.recorder.frame_registry.map_frame(target_page.main_frame, frame_id)
  ```
  **CRITICAL:** Keep `map_frame(...)` **before** `if not self.recorder.can_admit_new(): return` (preserves pre-Start frame mapping and `test_navigation_maps_correct_tab_main_frame`).
- Gate on `if not self.recorder.can_admit_new(): return`:
  - `capture_frame_dom` (line 763) & `capture_all_frames` (line 822)
  - `_handle_download` (line 854)
  - `_handle_mutation` (line 900)
  - `_handle_interaction` (line 970)
  - Optional early check in `_on_download` (846), `_on_mutation` (886), `_on_interaction` (893).

---

### `record_cli.py` (controller / CLI, request-response) — LF

**Analog:** `replay_cli.py` (lines 1–87)
**WIP boundary (MUST PRESERVE — `+30` lines uncommitted):**
- `--main-chrome` flag (`record_cli.py:42`)
- `config.config.browser_mode` and `browser_mode=...` arg (`record_cli.py:55,74`)
- `startup_timeout = 120 if args.main_chrome else 30` (`record_cli.py:80`)
- `WAITING_FOR_CHROME_DEBUG` / `CONNECTING_CHROME` / `ERROR` stderr messages (`record_cli.py:87-101`)
- Preserve LF line endings.

**Exit-code & argument validation analog** (`replay_cli.py:16-20, 69-72, 83`):
```python
Exit codes:
    0  Replay completed with no fatal mismatches.
    1  One or more fatal mismatches occurred.
    2  Command-line argument error.
...
    if not os.path.isdir(args.capture_dir):
        print(f"ERROR: capture directory not found: {args.capture_dir}", file=sys.stderr)
        return 2
```

**Existing double-finalize & missing-`try/finally` lines to fix** (`record_cli.py:105-126`):
```python
    if not ready:
        print(f"ERROR: Browser did not reach READY state within {startup_timeout} s", file=sys.stderr)
        bm.stop()
        bm.join(timeout=8)
        return 1
    ...
    recorder.stop_recording()
    bm.stop()
    bm.join(timeout=8)
    storage.finalize()
```

**What to copy / add:**
- Document exit codes `0` (success), `1` (browser/startup failure), `2` (bad CLI args including non-finite/negative `--duration`), `3` (storage/finalize failure) in module docstring.
- Validate `math.isfinite(args.duration) and args.duration >= 0` **before** creating `StorageManager` or directories.
- Construct explicit `AppConfig` instance (`cfg`) and pass into `StorageManager(..., cfg=cfg)`, `NetworkRecorder(..., cfg=cfg)`, `BrowserManager(..., cfg=cfg)`.
- Wrap recording lifecycle in a single `try/finally` calling `finalize_capture_session(recorder, bm, storage, stop_browser=True, startup_failed=browser_failed)`.
- Print ONLY `storage.capture_dir` to `stdout` on exit `0`; send all status/error messages to `stderr`.

---

### `gui.py` (component / Tkinter UI, event-driven) — LF

**Analog:** `gui.py` (self, lines 1–355)
**WIP boundary (MUST PRESERVE — `+117` lines uncommitted):**
- `_mode_label_to_key` (lines 45–48), `cmb_mode` (lines 79–87), `debug_banner` / `_copy_debug_url` / `_cancel_launch` / `_show_debug_banner` / `_hide_debug_banner` (lines 90–179), `_last_error` handling (lines 44, 187, 257, 263–275), `browser_mode=selected_mode` (line 199).
- Preserve LF line endings.

**Minimal Phase 01 changes only** (async non-blocking Stop/New Session is deferred to Phase 03 `SAF-08`):
- `gui.py:197-199`: call sites remain compatible with optional `cfg=None`.
- `gui.py:208-213` (`stop_recording`): capture returned `SessionFinalizeResult` (if returned) and reflect storage error in `self.lbl_stats` / `self._last_error` instead of silently ignoring failures.
- `gui.py:261`: `self.recorder.recording` remains valid via `@property def recording(self) -> bool`.

---

### `test_recorder_unit.py` (test / unit, transform) — LF

**Analog:** `test_recorder_unit.py` (self, lines 1–241)
**WIP boundary:** Clean in `git status`. Preserve LF line endings.

**Exact impacted assertions to update in lockstep with Phase 01:**
- `test_recorder_unit.py:92-95` (`test_handle_page_close_cleans_pending_pw_and_preserves_other_pages`):
  ```python
  self.assertNotIn("pw-guid-1", self.recorder.pending_pw)
  self.assertIn("pw-guid-2", self.recorder.pending_pw)
  ```
  → capture keys via `req1_id = self.recorder.get_pw_request_id(req1)` / `req2_id = self.recorder.get_pw_request_id(req2)`.
- `test_recorder_unit.py:120-124` (`test_stop_recording_preserves_frame_mapping_while_flushing_pending_pw`):
  ```python
  self.recorder.stop_recording()
  ...
  self.assertEqual(self.recorder.frame_registry.get_cdp_frame_id(frame), "unknown")
  ```
  → pass fast `drain_timeout=0.05` (avoids 5s stall) and assert `"CDP-FRAME-42"` (`REC-12` preserves live `FrameRegistry` across Stop/Start).
- `test_recorder_unit.py:206-237` (`test_navigation_maps_correct_tab_main_frame`): must remain green because `browser_manager.py` runs `map_frame(...)` before the `can_admit_new()` gate.

---

### `requirements-dev.txt` (config / deps) — LF

**Analog:** `requirements.txt` (lines 1–3):
```text
playwright>=1.40.0
# Optional stealth support:
# playwright-stealth>=1.0.6
```
**Pattern:** Include `-r requirements.txt`, then pin dev/test dependencies:
- `pytest>=8.4.2,<10`
- `pytest-timeout==2.4.0` (**CRITICAL:** `2.5.0` does NOT exist on PyPI; verified latest is `2.4.0`)
- `websockets==15.0.1`

---

### `pytest-recorder.ini` (config / test runner) — LF

**Analog:** None (see `## No Analog Found`). **Never** create a root `pytest.ini` (would collide with `gcode`'s `tests/`). Use `testpaths = recorder_tests`, `timeout = 60`, `timeout_method = thread` (Windows lacks `SIGALRM`), `addopts = -ra --strict-markers`, and `unit` / `integration` markers.

---

### `recorder_tests/*.py` (new isolated pytest suite) — LF

All 6 files follow the same fake-double & isolated-dir conventions:

- **`recorder_tests/conftest.py`** — Analog: `test_recorder_unit.py:14-68` (`_FakeImpl`, `_FakePage`, `_FakeFrame`, `_FakeRequest`, `_FakeResponse`). Reuse weakref-able fake classes (no `__slots__`) and pytest's `tmp_path` fixture instead of `tempfile.mkdtemp`/`shutil.rmtree`.
- **`recorder_tests/test_capture_lifecycle.py`** — Analog: `test_recorder_unit.py:70-155` (`TestNetworkRecorderFixes`). Covers `REC-01` (`IDLE -> RECORDING -> DRAINING -> SEALED` across network, WS, nav, DOM, interaction, mutation, download), `REC-12` (`loader_to_seq` & `recorded_hosts` reset, `FrameRegistry` preserved, `WeakKeyDictionary` GC), and `finalize_capture_session()` cookie-scoping order.
- **`recorder_tests/test_correlation_integrity.py`** — Analog: `test_recorder_unit.py:126-153` + `test_replay_foundation.py:81-120` (`_make_txn`). Covers `REC-02` (no blind `pop(0)`, `AMBIGUOUS_COLLISION`), `REC-03` (Path 1/2/3 shared `_finalize_response_body`), `REC-04` (`EMPTY` / `NOT_APPLICABLE` / `UNAVAILABLE` + `HEAD`), `REC-05` (1:1 `failure_group_id` in both arrival orders + distinct retries + `failure_ambiguity`), and `post_data_sha256` raw-byte hashing.
- **`recorder_tests/test_storage_contract.py`** — Analog: `test_replay_foundation.py:53-79` (`_make_capture_dir`, `_write_txn`). Covers `REC-14` (`schema_version=2` emitted + `validate_schema_version` rejecting `bool`/`str`/`0`/`>2`, warning on missing `v1`), `SAF-01` (microsecond+UUID, `exist_ok=False`, `"x"` manifest open), `SAF-05` (sticky `has_required_write_failure` vs non-required `*_log.txt`), and `SAF-07` (`>24h` `total_seconds()`, idempotent single `SESSION SUMMARY`).
- **`recorder_tests/test_resource_classifier.py`** — Analog: `test_recorder_unit.py:14-125` (minimal `unittest`/pytest style). Covers `SAF-09` (`^\.[a-z0-9]{1,9}$`, mocked `mimetypes.guess_extension` quirks, `.bin` fallback) and `sanitize_filename_component` (`CON`/`PRN`/`AUX`/`NUL`/`COM1`–`COM9`/`LPT1`–`LPT9`, ADS `:`, trailing dots/spaces).
- **`recorder_tests/test_record_cli_contract.py`** — Analog: `replay_cli.py:35-84` + `test_recorder_unit.py`. Covers `SAF-05` exit `3`, `SAF-07` exit `2` (`-1`, `nan`, `inf` `--duration` with zero dir created), exit `1` startup failure finalizing `FAILED_STARTUP`, clean `stdout` (`capture_dir` only), and zero `print("DEBUG:` in `browser_manager.py`.

---

## Shared Patterns

### 1. Line-Ending Preservation (CRLF vs LF)
**Verified via raw byte scan across all tracked files:**
- **Preserve CRLF:** `models.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`
- **Preserve LF:** `resource_classifier.py`, `record_cli.py`, `gui.py`, `config.py`, `replay_cli.py`, `requirements.txt`, `test_recorder_unit.py`, `test_replay_foundation.py`, `replay/*.py`
- **Use LF for all new files:** `requirements-dev.txt`, `pytest-recorder.ini`, `recorder_tests/*.py`
- **Apply to:** Every modified and new file in Phase 01.

### 2. Uncommitted WIP Preservation (`main_chrome` / `recorded_hosts`)
**Source:** Working tree diff on `README.md`, `browser_manager.py`, `config.py`, `gui.py`, `network_recorder.py`, `record_cli.py`.
**Apply to:** `browser_manager.py`, `network_recorder.py`, `record_cli.py`, `gui.py`.
- Keep `main_chrome` attach (`connect_over_cdp(..., no_defaults=True, timeout=60000)`), debug banner, `--main-chrome` flag, and `recorded_hosts` cookie filter intact.
- Sequence `finalize_capture_session()` so `bm.stop()` + `bm.join()` completes **before** `recorder.seal_and_flush()` clears `self.recorded_hosts`.

### 3. Concurrency (`RLock` + Off-Lock I/O)
**Source:** `storage.py:43`, `network_recorder.py:117,165,634-651`.
**Apply to:** `storage.py`, `network_recorder.py`, `browser_manager.py`.
- Guard shared dicts/counters with `threading.RLock()`.
- Never call `response.body()`, `page.evaluate()`, or `request.post_data_buffer` while holding `self.lock`.
- Snapshot state under lock, release, run Playwright I/O, re-acquire to commit result if not finalized.

### 4. Structured Validation & Non-Bool Integer Checks
**Source:** `replay/loader.py:331-347` (`_validate_sequence`), `models.py` (`validate_schema_version`).
**Apply to:** `models.py`, `storage.py`, `record_cli.py`.
```python
if isinstance(raw, bool) or not isinstance(raw, int):
    raise ValueError(f"Invalid schema_version type: {raw!r} (expected int)")
```
- Always reject `bool` when validating integer schema fields (`isinstance(True, int)` is `True` in Python).
- Never add a header metadata line to JSONL manifests — `replay/loader.py` requires every line to be a record dict with positive integer `sequence`.

### 5. Logging & CLI Stdout/Stderr Discipline
**Source:** `replay_cli.py:64-72`, `record_cli.py:87-125`, `storage.py:10`, `browser_manager.py:17`.
**Apply to:** All modified modules.
- Use `logger = logging.getLogger(__name__)`; no `print()` calls inside library modules (`browser_manager.py`, `network_recorder.py`, `storage.py`).
- In `record_cli.py`, write progress/errors exclusively to `sys.stderr` and print only `storage.capture_dir` to `sys.stdout` on exit `0`.

### 6. Strict `AppConfig` Dependency Injection
**Source:** `config.py:107-135` (`AppConfig` dataclass).
**Apply to:** `storage.py`, `network_recorder.py`, `browser_manager.py`, `record_cli.py`.
- Accept optional `cfg: Optional[AppConfig] = None` (defaulting to global `config`) so existing callers (`gui.py`, root test scripts) continue working untouched while `record_cli.py` and `recorder_tests/` pass isolated configs.

### 7. Windows Path & Filename Safety
**Source:** `resource_classifier.py`, `storage.py:87-115,139-141,360-372`.
**Apply to:** `resource_classifier.py`, `storage.py`.
- Restrict extensions to `re.fullmatch(r"\.[a-z0-9]{1,9}", ext)` with `.bin` fallback.
- Pass `req_id`, `ws_id`, `page_id`, and `frame_id` through `sanitize_filename_component()` before `os.path.join()`.

### 8. Repo Boundary & Safety Constraints
**Apply to:** All Phase 01 plans and verification commands.
- Do **not** touch `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `network_recorder_old.py`, `captures/`, or `user_data/`.
- Never add a root `pytest.ini`.
- Confirm `pytest -c pytest-recorder.ini --collect-only -q` collects zero files under `tests/`.

---

## No Analog Found

Files with no close existing match in tracked source (use `01-RESEARCH.md` specifications directly):

| File | Role | Data Flow | Reason |
|------|------|-----------|--------|
| `pytest-recorder.ini` | config (test runner) | — | No `pytest.ini` or pytest config exists anywhere in the repo (previous tests used `unittest` or standalone scripts via `run_all.bat`). Use `01-RESEARCH.md` "Code Examples → `pytest-recorder.ini`". |
| `requirements-dev.txt` | config (deps) | — | Only `requirements.txt` exists (3 lines, runtime-only). Pin `pytest>=8.4.2,<10`, `pytest-timeout==2.4.0` (NOT `2.5.0`), and `websockets==15.0.1`. |

*(Note: `test_registry_stress.py` was inspected for `_mapping` compatibility — it has mixed line endings `CRLF=1 LF=82` and is not modified in Phase 01.)*

## Metadata

**Analog search scope:** Repo root recorder modules (`models.py`, `resource_classifier.py`, `storage.py`, `network_recorder.py`, `browser_manager.py`, `record_cli.py`, `gui.py`, `config.py`, `replay_cli.py`, `requirements.txt`), `replay/` (`errors.py`, `loader.py`, `matcher.py`), and tracked root tests (`test_recorder_unit.py`, `test_replay_foundation.py`, `test_registry_stress.py`).
**Files scanned:** 12 source/test files read verbatim or by targeted non-overlapping range; 19 files verified via `git ls-files` and raw byte CRLF/LF scan.
**Pattern extraction date:** 2026-12-22
