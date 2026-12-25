# Phase 22: CLI Parity, HAR Polish, Docs Sync & Regression Suite - Research

**Researched:** 2026-12-25
**Domain:** Python CLI argument parity (`argparse`), HAR 1.2 export schema, Markdown documentation sync, LF/CRLF repository contract gates, and Windows regression testing
**Confidence:** HIGH

*(Note: No `CONTEXT.md` exists in `.planning/phases/22-cli-parity-har-polish-docs-sync-regression-suite/`. All constraints below come from `GEMINI.md`, `REQUIREMENTS.md`, `ROADMAP.md`, `STATE.md`, and locked in-repo contract tests.)*

## Project Constraints (from GEMINI.md)

- **Compatibility:** Windows path and filename safety required (`resource_classifier.py`, `storage.py`, `replay/loader.py`); keep cross-platform Chrome detection working.
- **Data Policy:** Preserve full unredacted capture of every tab, password, token, cookie, and input value — applies equally to CLI, HAR export, and docs.
- **Repo Boundary:** Do not edit or delete unrelated `gcode` / `gemini_code/` files (`GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`).
- **Dependencies:** Keep runtime dependencies minimal and pinned (zero new runtime dependencies; Playwright `1.65.2` + stdlib only).
- **Safety:** Do not run browser/runtime tests against real user profiles or overwrite existing `captures/` / `user_data/`.
- **Testing Rule:** Always invoke `pytest -c pytest-recorder.ini` — never run bare `pytest` from repository root (`tests/` belongs to unrelated `gcode`).

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| CLI-04 | Expose new v4.0 config toggles/caps (worker CDP capture, Cache Storage bodies, IDB binary/mutations, Web Vitals) in `record_cli.py`, and update `config.py` docstring (removing stale claims like "HAR export and screenshot capture are not implemented"). | Audited all 51 `AppConfig` fields against `record_cli.py`: `--no-workers` and `--no-timing` (which gates Web Vitals) already exist; 6 Phase 20 fields are missing (`enable_indexeddb_mutations`, `max_idb_binary_bytes`, `max_idb_mutations`, `enable_cache_storage_bodies`, `max_cache_storage_body_size`, `max_cache_storage_bytes`). Audited `AppConfig.__doc__` and all locked assertions in `recorder_tests/test_config_honesty.py`. |
| DOC-06 | Sync `README.md` and `SKILL.md` (preserving LF line endings & repo-gate tokens) for v3.0 + v4.0 flags, `export_screencast_cli.py`, new manifests/fields, and Web UI / `--tk` launch commands. | Audited `README.md`, `SKILL.md`, `replay_cli.py`, `export_screencast_cli.py`, `main.py`, `storage.py`, `browser_manager.py`, Phase 18–21 summaries, and every token/regex/LF assertion in `recorder_tests/test_phase5_repo_gates.py` and `recorder_tests/test_stop_snapshots_and_cli.py`. Found critical regex collision: `cache_storage_bodies/` trips `(?<!request_)bodies/` at `test_phase5_repo_gates.py:208`. |
| DOC-07 | Optional additive `har_exporter.py` provenance mapping (`serverIPAddress`, `connection`, `cache`, `_protocol` / `_fromServiceWorker`) and full test-contract updates (`test_config_honesty.py`, `test_deduplication.py`, `test_phase5_repo_gates.py`, `test_pure_cdp_mode.py`) green on Windows. | Verified exact `snake_case` keys inside `TransactionState.response_provenance` (`network_recorder.py:86-111`), HAR 1.2 spec rules (`serverIPAddress`, `connection` as `string`, `cache` custom `_`-prefixed keys), backward compatibility for v1/v2/v3 captures without provenance, and baseline test status (67/67 contract tests green; 19/20 Tk tests green with 1 `init.tcl` skip; 675 total tests collected). |
</phase_requirements>

## Summary

Phase 22 is a tightly bounded alignment and verification phase spanning five existing tracked files (`config.py`, `record_cli.py`, `har_exporter.py`, `README.md`, `SKILL.md`) plus targeted test updates (`recorder_tests/test_phase5_repo_gates.py`, `recorder_tests/test_har_exporter.py`, `recorder_tests/test_stop_snapshots_and_cli.py`, and optionally `recorder_tests/test_config_honesty.py` if docstring checks are extended). All underlying v4.0 features (Phases 18–21) are already shipped, tracked in git, and passing baseline checks (`67 passed in 6.77s` across the 8 core contract suites).

Three non-obvious repository traps discovered during research will break a naive plan if missed:
1. **`cache_storage_bodies/` breaks `test_phase5_repo_gates.py:208`:** The regex `r"(?<!request_)bodies/"` rejects `cache_storage_bodies/` in both `README.md` and `SKILL.md`. It must be tightened to `r"(?<!request_)(?<!cache_storage_)bodies/"`.
2. **`response_provenance` uses `snake_case`, not CDP camelCase:** `REQUIREMENTS.md` names `remoteIPAddress` / `connectionId` / `fromServiceWorker`, whereas `network_recorder.py:88-99` actually persists `remote_ip`, `remote_port`, `protocol`, `from_disk_cache`, `from_service_worker`, `from_prefetch_cache`, `connection_reused`, `connection_id`, `encoded_data_length`, and `security_state` inside `txn["response_provenance"]`.
3. **Locked 51-field and config-only contracts:** `test_config_honesty.py:141`, `test_web_ui_api.py:130`, `web_ui/server.py`, and `web_ui/static/views.js` lock `AppConfig` at **51 exact fields** (do **not** add a 52nd `enable_web_vitals` field — `enable_timing_capture` already gates Web Vitals), and `test_deduplication.py:396-401` strictly forbids `--no-dedup` or `enable_dedup` in `record_cli.py` and `gui.py`.

**Primary recommendation:** Keep `AppConfig` at exactly 51 fields, expose the 6 missing Phase 20 IDB/Cache Storage flags in `record_cli.py` (while updating `--no-workers` and `--no-timing` help text and keeping `enable_dedup` out of `record_cli.py`), fix the stale sentence in `AppConfig.__doc__` while preserving every token asserted by `test_config_honesty.py`, map `txn["response_provenance"]` `snake_case` keys backward-compatibly in `har_exporter.py` (strictly HAR 1.2 compliant, unredacted), update `test_phase5_repo_gates.py:208` before adding `cache_storage_bodies/` to `README.md` and `SKILL.md` (LF-ended, preserving `Exit codes:` section ordering and `no_defaults=True`), and finish with the full `pytest -c pytest-recorder.ini -q` regression gate on Windows.

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| `AppConfig` schema & docstring (`config.py`) | Shared Config / Data Contract | CLI (`record_cli.py`), Web UI (`web_ui/server.py`) | Single source of truth for all 51 capture options and unredacted/`L-02` policy documentation. |
| Headless recording CLI (`record_cli.py`) | CLI / Automation Interface | `BrowserManager`, `NetworkRecorder`, `StorageManager` | Translates validated argv flags into an isolated `AppConfig` instance without mutating global `config.config`. |
| HAR 1.2 export (`har_exporter.py`) | Offline Exporter / Serialization | `RecordingLoader`, `export_har_cli.py`, `record_cli.py --export-har`, `web_ui/server.py /api/session/export-har` | Read-only transformation over `manifest.jsonl` + `resources/` producing atomic HAR 1.2 JSON without mutating source captures. |
| Operator & agent docs (`README.md`, `SKILL.md`) | Documentation Contract | `test_phase5_repo_gates.py`, `test_stop_snapshots_and_cli.py` | Authoritative CLI/manifest/launch reference guarded by automated contract tests. |
| Contract & regression suite (`recorder_tests/`) | Quality Gate / CI Verification | GitHub Actions (`ci.yml`) | Enforces honesty, repo hygiene, LF endings, isolation, and v1–v4 compatibility on Windows. |

## Standard Stack

Phase 22 introduces **zero new dependencies**. All edits use Python stdlib and existing repo modules.

### Core
| Library / Runtime | Version | Purpose | Why Standard |
|-------------------|---------|---------|--------------|
| Python (CPython) | `3.12.10` (`requires-python >=3.10`) `[VERIFIED: runtime probe]` | Recorder, CLI, HAR exporter, tests | Repo runtime; matches `windows-latest` CI matrix (`["3.10", "3.12"]`) `[VERIFIED: recorder_tests/test_phase5_repo_gates.py:118]` |
| `argparse` / `math` / `json` / `os` / `dataclasses` / `re` | Python stdlib | CLI parsing, validation, HAR serialization, contract tests | Zero runtime dependency policy (`GEMINI.md`, `REQUIREMENTS.md`) |
| `playwright` | `1.65.2` (pin `requirements.lock`: `playwright==1.65.2`, `greenlet==3.5.6`) `[VERIFIED: runtime probe, recorder_tests/test_phase5_repo_gates.py:72]` | Integration tests in full regression suite | Existing locked dependency |

### Supporting (Dev/Test Only)
| Library / Tool | Version | Purpose | When to Use |
|----------------|---------|---------|-------------|
| `pytest` | `9.2.0` (`pytest>=8.4.2,<10` in `requirements-dev.txt`) `[VERIFIED: runtime probe]` | Test runner with `pytest-recorder.ini` | All unit & integration verification |
| `pytest-timeout` | `2.4.0` (`timeout = 60`, `timeout_method = thread`) `[VERIFIED: pytest-recorder.ini:7-8]` | Prevent hanging browser/socket tests | Active automatically via `pytest -c pytest-recorder.ini` |
| `PyYAML` | `>=6.0.2,<7` (`requirements-dev.txt`) | CI workflow validation inside `test_phase5_repo_gates.py` | Existing dev dep |
| `websockets` | `15.0.1` (`requirements-dev.txt`) | Pure-CDP mock server in `test_pure_cdp_mode.py` | Existing dev dep |
| `ffmpeg` (external, optional) | `9.1-essentials_build-www.gyan.dev` `[VERIFIED: runtime probe]` | Used by `export_screencast_cli.py` / `screencast_exporter.py` | Optional operator tool on `PATH`; not a Python dep |

### Alternatives Considered
| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Updating existing `record_cli.py` `argparse` flags | Adding a 52nd `enable_web_vitals` config field | Breaks 4 locked contracts (`test_config_honesty.py:141`, `test_web_ui_api.py:130`, `web_ui/server.py`, `web_ui/static/views.js`). Keep 51 fields and document that `--no-timing` gates Web Vitals. |
| Custom underscore keys in HAR 1.2 `cache` / entry | Populating `cache.beforeRequest` with fabricated fields | Fabricating `lastAccess`/`eTag`/`hitCount` violates the repo's truthfulness core value. Only emit real observed data. |

**Installation:** None required (zero new packages).

## Package Legitimacy Audit

> **N/A — zero external packages are added or installed in Phase 22.** `requirements.txt`, `requirements.lock`, and `requirements-dev.txt` must remain untouched; `recorder_tests/test_phase5_repo_gates.py:57-91` asserts their exact contents verbatim.

## Architecture Patterns

### System Architecture Diagram

```text
  [CLI argv] ──> record_cli.py (_parse_args -> _validate_args -> _build_config)
                      │                                              │
                      ▼ (isolated AppConfig, 51 fields)              │ (mutated? NEVER)
  [Web UI / Tk] ─> config.AppConfig ─────────────────────────────────┘
                      │
                      ▼
       BrowserManager / WorkerCDPRouter / storage_probes / timing_probes
                      │ (pure-CDP excludes JS probes, workers, screencast, IDB mut, CS bodies)
                      ▼
       NetworkRecorder -> PersistenceWorker -> StorageManager (SCHEMA_VERSION = 3)
                      │
                      ├──> captures/<session>/manifest.jsonl  (tls_security_details, response_provenance, extra_*)
                      ├──> captures/<session>/workers.jsonl, indexeddb.jsonl (+ indexeddb/),
                      │    cache_storage.jsonl (+ cache_storage_bodies/), timing.jsonl, screencast.jsonl (+ screencast/)
                      ▼
       RecordingLoader (read-only, SAF-06 containment)
                      ├──> har_exporter.py (build_har_dict -> atomic os.replace) ──> HAR 1.2 JSON
                      │       ▲ (called by export_har_cli.py, record_cli.py --export-har, Web UI /api/session/export-har)
                      ├──> screencast_exporter.py (export_screencast_cli.py) ──> .mp4 / .webm (ffmpeg)
                      └──> replay_cli.py (--seed-storage, --replay-sse, --replay-dialogs) ──> PASS / PARTIAL / FAIL

  [README.md, SKILL.md] ◄── verified by ── test_phase5_repo_gates.py + test_stop_snapshots_and_cli.py
  [config.py, record_cli.py] ◄── verified by ── test_config_honesty.py + test_deduplication.py + test_pure_cdp_mode.py
```

### Tracked File Inventory (Git-Verified)
All Phase 22 target and test files are tracked in git `[VERIFIED: git ls-files]`:
- Production: `config.py` (LF), `record_cli.py` (CRLF on disk; `.gitattributes` `eol: lf`), `har_exporter.py` (LF), `export_har_cli.py` (LF), `export_screencast_cli.py` (LF), `main.py` (LF), `replay_cli.py` (LF), `README.md` (LF), `SKILL.md` (LF).
- Tests: `recorder_tests/test_config_honesty.py` (LF), `recorder_tests/test_phase5_repo_gates.py` (LF), `recorder_tests/test_deduplication.py` (LF), `recorder_tests/test_pure_cdp_mode.py` (LF), `recorder_tests/test_har_exporter.py` (LF), `recorder_tests/test_record_cli_contract.py` (CRLF on disk), `recorder_tests/test_stop_snapshots_and_cli.py` (LF), `recorder_tests/test_main_entrypoint.py` (LF), `recorder_tests/test_web_ui_api.py` (LF), `recorder_tests/test_gui_v3_controls.py` (LF), `recorder_tests/test_gui_async_ux.py` (LF).
- `.gitattributes` `[VERIFIED: .gitattributes:1-12]` sets `*.py text eol=lf`, `*.md text eol=lf`, `*.txt text eol=lf`, `*.ini text eol=lf`.

### Pattern 1: `record_cli.py` v4.0 Flag Parity (`CLI-04`)

**Exact diff of all 51 `AppConfig` fields vs `record_cli.py` `[VERIFIED: python dataclass inspection + record_cli.py:45-169]`:**

Already exposed in `record_cli.py`:
- Core/mode: `--url`, `--output-dir`, `--duration`, `--headed`, `--main-chrome`, `--pure-cdp`, `--no-cdp`, `--no-dom`, `--no-interactions`
- v2.0/v4.0 streams: `--no-console`, `--no-dialogs`, `--no-web-storage`, `--no-indexeddb`, `--no-cache-storage`, `--no-live-cookies`, `--no-sse`, `--no-workers` (**gates `enable_worker_capture` — update help text to mention CDP capture**), `--no-messaging`, `--no-webrtc`, `--no-timing` (**gates `enable_timing_capture`, which gates both Navigation/Resource Timing AND Phase 20 Web Vitals `WEB_VITALS_OBSERVER_JS` at `browser_manager.py:1493, 3475, 3498` — update help text to mention Web Vitals**), `--no-env-metadata`
- Screenshots/dialogs/IDB/HAR: `--screenshot-mode`, `--screenshot-format`, `--screenshot-interval-ms`, `--max-screenshots`, `--max-screenshot-bytes`, `--dialog-policy`, `--max-indexeddb-size`, `--export-har`
- Screencast (v3.0): `--screencast`, `--screencast-format`, `--screencast-quality`, `--screencast-every-nth-frame`, `--max-screencast-frames`, `--max-screencast-bytes`

**The 6 missing Phase 20 v4.0 fields to expose in `record_cli.py` (exact names, types, defaults verified from `config.py:182-194`):**

| `AppConfig` Field | Type & Default (verbatim from `config.py:182-194`) | CLI Flag | Validation | `--pure-cdp` behavior |
|---|---|---|---|---|
| `enable_indexeddb_mutations` | `bool = True` | `--no-indexeddb-mutations` (`action="store_true"`) | boolean flag | `False if is_pure else (not args.no_indexeddb_mutations)` |
| `enable_cache_storage_bodies` | `bool = True` | `--no-cache-storage-bodies` (`action="store_true"`) | boolean flag | `False if is_pure else (not args.no_cache_storage_bodies)` |
| `max_idb_binary_bytes` | `int = 2 * 1024 * 1024` (`2097152`) | `--max-idb-binary-bytes` (`type=int`) | `< 0` → exit 2 | passed through (inert when `enable_indexeddb_capture=False`) |
| `max_idb_mutations` | `int = 1000` | `--max-idb-mutations` (`type=int`) | `< 0` → exit 2 | passed through (inert when `enable_indexeddb_mutations=False`) |
| `max_cache_storage_body_size` | `int = 2 * 1024 * 1024` (`2097152`) | `--max-cache-storage-body-size` (`type=int`) | `< 0` → exit 2 | passed through (inert when `enable_cache_storage_bodies=False`) |
| `max_cache_storage_bytes` | `int = 25 * 1024 * 1024` (`26214400`) | `--max-cache-storage-bytes` (`type=int`) | `< 0` → exit 2 | passed through (inert when `enable_cache_storage_bodies=False`) |

**Intentionally NOT exposed in `record_cli.py`:**
- `enable_dedup` / `--no-dedup` — **FORBIDDEN** by `recorder_tests/test_deduplication.py:396-401`:
  > `assert "--no-dedup" not in record_cli_src`
  > `assert "enable_dedup" not in record_cli_src`
  > `assert "enable_dedup" not in gui_src`
- Remaining lower-level v1 fields not mentioned by `CLI-04`: `max_resource_size`, `max_dom_snapshot_size`, `max_request_body_size`, `max_ws_frame_size`, `max_persist_queue_items`, `max_persist_queue_bytes`, `save_response_bodies`, `save_request_bodies`, `save_cookies`, `enable_stealth_mode`, `chrome_channel`. Leave untouched unless explicitly requested (all 51 remain editable in the Web UI Settings view).

**Also check:** Update `record_cli.py` module docstring (lines 1-27) to summarize the v2/v3/v4 flags concisely without altering the `Exit codes:` contract (`0`, `1`, `2`, `3`). Keep `_build_config()` building an isolated `config.AppConfig(...)` — never mutate `config.config.<attr>` (enforced by `test_config_honesty.py:180-200`).

### Pattern 2: `config.py` `AppConfig.__doc__` Honesty Sync (`CLI-04`)

Verbatim stale line to remove/replace in `config.py:148`:
> `- HAR export and screenshot capture are not implemented.`

Verbatim assertions locked by `recorder_tests/test_config_honesty.py:145-156` (MUST remain present in `AppConfig.__doc__`):
> `assert "unredacted" in low`
> `assert "passwords" in low`
> `assert "tokens" in low`
> `assert "cookies" in low`
> `assert "post_data_sha256" in doc`
> `assert "save_request_bodies=False" in doc`
> `assert "L-02" in doc`
> `for dead_flag in _DEAD_FLAGS:` (`"save_headers"`, `"save_initiators"`, `"save_images"`, `"save_fonts"`, `"save_media"`, `"enable_har"`, `"enable_screenshots"`, `"record_text_input_values"`)

Verbatim field-count lock in `recorder_tests/test_config_honesty.py:135-141` and `recorder_tests/test_web_ui_api.py:129-131`:
> `assert len(field_names) in (49, 51)`
> `assert len(expected) == 51`
> `assert ALL_SETTINGS_FIELDS == expected`

**What to say in the refreshed `AppConfig.__doc__`:**
- Remove the claim that HAR export and screenshot capture are unimplemented.
- Document truthfully: HAR 1.2 export is implemented via `har_exporter.py` / `export_har_cli.py` / `record_cli.py --export-har` / Web UI `/api/session/export-har`; viewport screenshots via `screenshot_mode` (`"off" | "navigation" | "interaction" | "interval"`); continuous screencast via `enable_screencast` + `export_screencast_cli.py`.
- Clarify that `enable_timing_capture` also gates buffered `PerformanceObserver` Web Vitals (`paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`).
- Clarify that `enable_worker_capture`, `enable_indexeddb_mutations`, `enable_cache_storage_bodies`, `enable_timing_capture`, and `enable_screencast` are excluded in `main_chrome_cdp` pure-CDP mode (`Runtime.enable` strictly disabled).
- Note that `enable_har` and `enable_screenshots` appear strictly in the removed dead-flags note as historical boolean names replaced by `export_har_cli.py` / `--export-har` and `screenshot_mode`.
- Keep all 51 dataclass fields and their names/defaults unchanged.

### Pattern 3: `har_exporter.py` Additive HAR 1.2 Provenance Mapping (`DOC-07`)

**CRITICAL — verbatim `response_provenance` keys written by `network_recorder.py:86-111` and `172-182`:**
```python
    field_map = (
        ("remoteIPAddress", "remote_ip"),
        ("remotePort", "remote_port"),
        ("protocol", "protocol"),
        ("fromDiskCache", "from_disk_cache"),
        ("fromServiceWorker", "from_service_worker"),
        ("fromPrefetchCache", "from_prefetch_cache"),
        ("connectionReused", "connection_reused"),
        ("connectionId", "connection_id"),
        ("encodedDataLength", "encoded_data_length"),
        ("securityState", "security_state"),
    )
```
Optional nested keys in `response_provenance`: `"timing"` (`network_recorder.py:109`) and `"redirect_hops"` (`network_recorder.py:181`). `tls_security_details` lives directly on `txn` and is already mapped to `entry["_tlsSecurityDetails"]` at `har_exporter.py:219-220`.

**HAR 1.2 Specification Rules `[CITED: softwareishard.com/blog/har-12-spec/, github.com/ahmadnassri/har-spec]`:**
- `entry.serverIPAddress`: optional `string` (IPv4 or IPv6 address of connected server). Omit if absent/empty.
- `entry.connection`: optional `string` (unique ID of parent TCP/IP connection — **must be `str`**, e.g. `"42"`, not `int`). Omit if absent.
- `entry.cache`: required `object`; standard child objects are `beforeRequest` and `afterRequest` (each requiring `lastAccess`, `eTag`, `hitCount` when non-null). Do **not** invent those fields or add un-prefixed custom properties inside `cache`.
- Custom extension fields anywhere in HAR 1.2 **must** begin with `_` (underscore); parsers ignore unknown `_`-prefixed fields.

**Recommended backward-compatible additive mapping in `har_exporter.py:_build_entry()`:**

| Source in `txn["response_provenance"]` | Target in HAR 1.2 `entry` | Condition | Legacy v1/v2/v3 (no `response_provenance`) |
|---|---|---|---|
| `remote_ip` | `entry["serverIPAddress"] = remote_ip` | `isinstance(remote_ip, str) and remote_ip` | Omitted |
| `connection_id` | `entry["connection"] = str(connection_id)` | `connection_id is not None and not isinstance(connection_id, bool)` | Omitted |
| `from_disk_cache` | `entry["cache"]["_fromDiskCache"] = from_disk_cache` | `isinstance(from_disk_cache, bool)` (optional: or only when `True`) | `entry["cache"] == {}` unchanged |
| `from_prefetch_cache` | `entry["cache"]["_fromPrefetchCache"] = from_prefetch_cache` | `isinstance(from_prefetch_cache, bool)` (optional: or only when `True`) | `entry["cache"] == {}` unchanged |
| `protocol` | `entry["_protocol"] = protocol` | `isinstance(protocol, str) and protocol` | Omitted |
| `from_service_worker` | `entry["_fromServiceWorker"] = from_service_worker` | `isinstance(from_service_worker, bool)` | Omitted |

*(Note: Keep `entry["cache"] = {}` as the baseline when `response_provenance` is absent or lacks cache booleans. Also keep `entry["_sequence"]` and `entry["_tlsSecurityDetails"]` untouched, keep unredacted headers/cookies/postData/bodies verbatim, and keep `httpVersion` mapping conservative — see Open Questions for optional `h2`/`h3` mapping and whether to emit `_fromDiskCache`/`_fromPrefetchCache` only when `True` vs any `bool`, plus optional `_remotePort` / `_connectionReused`.)*

**Side benefit check:** Both `export_har_cli.py`, `record_cli.py --export-har`, and Web UI `POST /api/session/export-har` (`web_ui/server.py:669-692`) call `har_exporter.export_capture_to_har()`, so all three automatically inherit the additive provenance mapping without changes to `web_ui/`.

### Pattern 4: `README.md` & `SKILL.md` Docs Sync + Locked Repo-Gate Compliance (`DOC-06`)

**Every locked assertion in `recorder_tests/test_phase5_repo_gates.py:152-277` and `recorder_tests/test_stop_snapshots_and_cli.py:134-142` (BOTH `README.md` AND `SKILL.md`):**

1. **Line endings (`test_phase5_repo_gates.py:34-38`):** Strict LF (`assert b"\r" not in raw`).
2. **Required `STORAGE_ARTIFACTS` (`test_phase5_repo_gates.py:152-170`):**
   `"manifest.jsonl"`, `"network_log.txt"`, `"session.json"`, `"resources/"`, `"request_bodies/"`, `"dom.jsonl"`, `"dom/"`, `"navigation.jsonl"`, `"navigation_log.txt"`, `"interaction.jsonl"`, `"interaction_log.txt"`, `"mutations.jsonl"`, `"websocket.jsonl"`, `"websocket_log.txt"`, `"websocket/"`, `"downloads.jsonl"`, `"downloads/"`.
3. **Required replay/CLI tokens (`test_phase5_repo_gates.py:180-189`):**
   `"--non-strict"`, `"--log-level"`, `"--main-chrome"`, `"PARTIAL"`, `"PASS"`, `"FAIL"`.
4. **Required `Exit codes:` section structure (`test_phase5_repo_gates.py:190-198`):**
   - `text.split("Exit codes:")` MUST have `len >= 3`.
   - `exit_sections[1]` (before `\n\n`) = **record** CLI exit codes — MUST contain `` `0` ``, `` `1` ``, `` `2` ``, `` `3` ``.
   - `exit_sections[2]` (before `\n\n`) = **replay** CLI exit codes — MUST contain `` `0` ``, `` `1` ``, `` `2` `` and **MUST NOT** contain `` `3` ``.
   - Do **NOT** insert a new `"Exit codes:"` heading before record or replay (e.g., place `export_screencast_cli.py` after replay or label `"Screencast export exit codes:"` as `README.md` already does `"HAR exit codes:"`).
5. **Forbidden strings (`test_phase5_repo_gates.py:176, 207-211`):**
   - `"--no-strict"` (must NOT appear)
   - `r"\bmanifest\.json\b"` (must NOT appear)
   - `r"(?<!request_)bodies/"` (**BUG FOR v4.0:** trips on `cache_storage_bodies/`! Update line 208 to `r"(?<!request_)(?<!cache_storage_)bodies/"`)
   - `"dom_snapshots/"` (must NOT appear)
   - `"interactions.jsonl"` (must NOT appear)
   - `"replay launcher"` (case-insensitive, must NOT appear)
6. **Required policy/boundary tokens (`test_phase5_repo_gates.py:219-230`, case-insensitive):**
   `"script-run-only"`, `"pyproject.toml"`, `"gcode"`, `"requirements.lock"`, `"requirements-dev.txt"`, `"pytest -c pytest-recorder.ini"`, `"open"`, `"closed"`, `"no_defaults=True"`, `"full unredacted capture"`.
7. **Required Cookie-Editor GPL-3.0 tokens (`test_phase5_repo_gates.py:268-277`):**
   `"Cookie-Editor"`, `"GPL-3.0-only"`, `"extensions/cookie-editor/LICENSE"`, `"extensions/cookie-editor/NOTICE"`, `"extensions/cookie-editor/PROVENANCE.md"`.
8. **Required v3 tokens (`test_stop_snapshots_and_cli.py:135-142`):**
   `"schema_version: 3"`, `"export_har_cli.py"`, `"console.jsonl"`, `"screenshots.jsonl"`, `"--export-har"`, `"open_and_new_closed"`.

**Exact documentation gaps in current `README.md` and `SKILL.md` to sync:**
- **Desktop launch commands (`main.py:1-38, 86-105`):** Default `python main.py` now opens the hardened local Web UI (Light Hybrid / VS Code Dark Modern, Chrome/Edge `--app=` window with Playwright/browser fallbacks, 51-field Settings including `enable_dedup`, live Inspector with full unredacted headers/tokens/bodies). Document `--no-open`, `--port <N>`, `--tk`, `BROWSER_RECORDER_UI=tk`, and auto-port (`--port 0`) `OSError` fallback to Tkinter (`gui.py`).
- **`record_cli.py` flags:** Add `--pure-cdp` to `SKILL.md` (already in `README.md`); add v3.0 screencast flags (`--screencast`, `--screencast-format`, `--screencast-quality`, `--screencast-every-nth-frame`, `--max-screencast-frames`, `--max-screencast-bytes`) and the 6 new v4.0 flags (`--no-indexeddb-mutations`, `--max-idb-binary-bytes`, `--max-idb-mutations`, `--no-cache-storage-bodies`, `--max-cache-storage-body-size`, `--max-cache-storage-bytes`) to **both**; clarify `--no-workers` covers worker CDP capture and `--no-timing` covers Web Vitals.
- **`export_screencast_cli.py` (`export_screencast_cli.py:1-79`, `screencast_exporter.py:24-33`):** Document `python export_screencast_cli.py <capture_dir> -o <output.webm|output.mp4> [--page-id ID] [--fps N]`, optional `ffmpeg` on `PATH` requirement, and exit codes (`0` ok, `1` ffmpeg/write error, `2` invalid dir/extension/empty screencast).
- **`replay_cli.py` v3.0 flags (`replay_cli.py:5-85`):** Add opt-in `--seed-storage`, `--replay-sse`, `--replay-dialogs` to **both** `README.md` and `SKILL.md`.
- **New/updated artifacts & fields:**
  - `screencast.jsonl` & `screencast/` (v3.0 Phase 16, lazy, opt-in via `--screencast`).
  - `cache_storage_bodies/` & `cache_storage.jsonl` `kind: "body"` / `body_path` (v4.0 Phase 20, non-opaque bounded bodies, skipping opaque `no-cors`).
  - `indexeddb.jsonl` & `indexeddb/` (v4.0 Phase 20: binary records `kind: "binary_artifact"` saved as `*_bin_*.bin` + live mutations `kind: "mutation"`, `event_id: "idbm-..."`).
  - `workers.jsonl` (v4.0 Phase 19: dedicated/Service/Shared Worker CDP `fetch`/XHR, console, exceptions with `worker_id`, `target_type`, `session_id`, `source: "cdp_worker_router"`; `lifecycle_only` fallback; excluded in `main_chrome_cdp`).
  - `timing.jsonl` (v4.0 Phase 20: Navigation/Resource Timing + buffered `PerformanceObserver` Web Vitals: `paint`, `largest-contentful-paint`, `layout-shift`, `longtask`, `mark`, `measure`).
  - `dom.jsonl` & `dom/` (v4.0 Phase 20: read-only `document.adoptedStyleSheets` and runtime CSSOM rules alongside open + new closed shadow roots).
  - `manifest.jsonl` (v4.0 Phase 18: preserved `tls_security_details`, additive `response_provenance` with compact `timing` and `redirect_hops`, and hop-aware unredacted `extra_request_headers`, `extra_response_headers`, `extra_response_status_code`, `extra_response_headers_text`, `extra_request_metadata`, `extra_response_metadata`).
  - `session.json` `runtime_metrics`: `dedup_hits` / `dedup_bytes_saved` (Phase 14 + 18 SHA-256 dedup across `resources/`, `request_bodies/`, kind-isolated `websocket/`, `indexeddb/`, `cache_storage_bodies/`, `screenshots/`, `screencast/`).
  - `har_exporter.py` / `export_har_cli.py`: note additive HAR 1.2 provenance fields (`serverIPAddress`, `connection`, `cache`, `_protocol`, `_fromServiceWorker`) plus `_tlsSecurityDetails`.
  - **Downloads limitation update:** Update the outdated claim that downloads are unsupported in `main_chrome` with `no_defaults=True` (`README.md:158`, `SKILL.md:160`) to reflect Phase 17 CDP download capture (`supported_cdp_behavior` when active; `unsupported_pure_cdp` in `main_chrome_cdp`; **retain exact literal token `no_defaults=True`** so `test_phase5_repo_gates.py:228` stays green, e.g., noting the fallback `unsupported_main_chrome_no_defaults` when `no_defaults=True` and browser-level CDP download capture is unavailable).

### Anti-Patterns to Avoid
- **Exposing `--no-dedup` in `record_cli.py`:** Breaks `test_deduplication.py:396-401`.
- **Adding a 52nd `AppConfig` field (`enable_web_vitals`):** Breaks `test_config_honesty.py:141`, `test_web_ui_api.py:130`, `web_ui/server.py`, and `web_ui/static/views.js`.
- **Reading camelCase `remoteIPAddress` in `har_exporter.py`:** Silently emits nothing because `manifest.jsonl` stores `response_provenance["remote_ip"]`.
- **Leaving `r"(?<!request_)bodies/"` unchanged in `test_phase5_repo_gates.py:208`:** Breaks `DOC-06` the moment `cache_storage_bodies/` is documented.
- **Emitting CRLF in Markdown/Python files:** Fails `_read_lf_text()` in `test_phase5_repo_gates.py`.
- **Running bare `pytest`:** Collects `gcode` `tests/` instead of `recorder_tests/`.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Reading capture directories for HAR export | Custom `open(manifest.jsonl)` loader | Existing `replay.loader.RecordingLoader` (already used in `har_exporter.py:16`) | Enforces `SAF-06` path containment, SHA-256 verification, EOF truncation tracking, and `v1`/`v2`/`v3` schema validation. |
| Atomic HAR file writes | Direct `open(out, "w")` | Existing `.tmp` + `os.replace()` in `har_exporter.py:274-289` | Prevents truncated `.har` files on Windows crash/error. |
| CLI argument validation helpers | Ad-hoc regex / third-party CLI framework | Existing `argparse` + `_validate_args()` returning `str | None` (`record_cli.py:107-126`) | Consistent exit code `2` contract with zero stdout and zero new deps. |
| Updating global config in CLI | `config.config.<attr> = ...` | Existing `_build_config(args) -> config.AppConfig` (`record_cli.py:129-170`) | Enforced by AST check in `test_config_honesty.py:180-200`. |

**Key insight:** Every helper needed for Phase 22 already exists in the repo; this phase is strictly surgical alignment, documentation, and contract verification.

## Common Pitfalls

### Pitfall 1: `cache_storage_bodies/` triggers `test_phase5_repo_gates.py:208`
- **What goes wrong:** `test_docs_storage_artifacts_and_gui_honesty` fails with `README.md must not reference bare bodies/`.
- **Why it happens:** Line 208 asserts `not re.search(r"(?<!request_)bodies/", text)`, written in Phase 5 before `cache_storage_bodies/` existed in Phase 18/20.
- **How to avoid:** Change line 208 to `not re.search(r"(?<!request_)(?<!cache_storage_)bodies/", text)` (both lookbehinds are fixed-width in Python `re`). Confirm bare `bodies/` is still rejected.

### Pitfall 2: `response_provenance` key mismatch (`camelCase` vs `snake_case`)
- **What goes wrong:** `har_exporter.py` silently omits `serverIPAddress`, `connection`, `cache`, and `_fromServiceWorker`.
- **Why it happens:** `REQUIREMENTS.md` (`NET-02`) refers to CDP names (`remoteIPAddress`, `connectionId`, `fromServiceWorker`), while `network_recorder.py:88-99` stores `remote_ip`, `connection_id`, `from_service_worker`, `from_disk_cache`, `from_prefetch_cache`, `protocol`, `remote_port`, `connection_reused`.
- **How to avoid:** Always read from `prov = txn.get("response_provenance")` using the `snake_case` keys quoted from `network_recorder.py:88-99`, and verify with unit tests using real `NetworkRecorder`-shaped dicts.

### Pitfall 3: HAR 1.2 `connection` type and `cache` schema violations
- **What goes wrong:** Strict HAR 1.2 validators reject `connection: 42` (must be `"42"`) or un-prefixed properties inside `entry.cache`.
- **Why it happens:** CDP emits `connectionId` as an integer and cache booleans rather than `beforeRequest`/`afterRequest` metadata.
- **How to avoid:** Cast `connection` via `str(conn_id)` (guarding `isinstance(conn_id, bool)`), keep `cache: {}` when absent, and prefix any custom keys (`_fromDiskCache`, `_fromPrefetchCache`, `_protocol`, `_fromServiceWorker`) with `_`.

### Pitfall 4: `test_enable_dedup_is_config_only_no_cli_or_gui_surface`
- **What goes wrong:** Adding `--no-dedup` or even mentioning `enable_dedup` in a comment inside `record_cli.py` breaks `test_deduplication.py:396-401`.
- **Why it happens:** That test runs raw substring checks (`"enable_dedup" not in record_cli_src`).
- **How to avoid:** Do not write the string `enable_dedup` or `--no-dedup` anywhere in `record_cli.py` (not even in docstrings or comments!).

### Pitfall 5: `Exit codes:` section split in `test_phase5_repo_gates.py:190`
- **What goes wrong:** Inserting an `"Exit codes:"` block for `export_screencast_cli.py` or `main.py` before the replay section shifts `exit_sections[2]` and fails DOC-01.
- **Why it happens:** `test_docs_replay_flags_and_exit_codes()` literally runs `text.split("Exit codes:")` and checks index `[1]` (record: `0,1,2,3`) and index `[2]` (replay: `0,1,2` and NOT `3`).
- **How to avoid:** Keep record as the 1st `"Exit codes:"` and replay as the 2nd `"Exit codes:"`; use `"HAR exit codes:"` / `"Screencast export exit codes:"` for exporter CLIs.

### Pitfall 6: `record_cli.py` CRLF on disk vs `.gitattributes` `eol=lf`
- **What goes wrong:** Editing tools may produce mixed line endings (`MIXED(crlf=...,cr=...,lf=...)`).
- **Why it happens:** `record_cli.py` currently has CRLF bytes on disk (362 lines) while `git check-attr eol record_cli.py` reports `eol: lf`.
- **How to avoid:** Write `record_cli.py` cleanly as pure LF (matching `.gitattributes`), and keep `README.md`, `SKILL.md`, `config.py`, `har_exporter.py`, and all touched test files strictly LF (`b"\r" not in raw`).

### Pitfall 7: Removing locked tokens from `AppConfig.__doc__` or Docs
- **What goes wrong:** Cleaning up `config.py` docstring or `README.md`/`SKILL.md` downloads note breaks `test_config_honesty.py:145-156` or `test_phase5_repo_gates.py:228`.
- **Why it happens:** Exact tokens (`unredacted`, `passwords`, `tokens`, `cookies`, `post_data_sha256`, `save_request_bodies=False`, `L-02`, all 8 `_DEAD_FLAGS`, and `no_defaults=True` in docs) are asserted verbatim.
- **How to avoid:** Check every locked token table in this research doc before committing edits.

### Pitfall 8: Single-test Tkinter `init.tcl` flake/skip on Windows
- **What goes wrong:** `recorder_tests/test_gui_async_ux.py:340` skipped once during baseline check with `Tk display unavailable: Can't find a usable init.tcl` while 19 other Tk tests passed.
- **Why it happens:** Windows Python 3.12 Tcl/Tk initialization quirk (not a Phase 22 regression).
- **How to avoid:** Do not "fix" or alter `test_gui_async_ux.py`; report exact `passed`/`skipped` counts truthfully in the Phase 22 summary.

## Code Examples

### 1. `record_cli.py` — Adding the 6 missing Phase 20 arguments, validation, and config mapping
```python
# Source: follows existing record_cli.py:67-169 conventions
# Help-text clarifications (existing flags):
p.add_argument("--no-workers", action="store_true", help="Disable Web/Service/Shared Worker CDP capture")
p.add_argument("--no-timing", action="store_true", help="Disable Navigation/Resource Timing and Web Vitals capture")

# New v4.0 Phase 20 flags (do NOT mention enable_dedup or --no-dedup anywhere in record_cli.py):
p.add_argument("--no-indexeddb-mutations", action="store_true", help="Disable live IndexedDB mutation tracking")
p.add_argument("--max-idb-binary-bytes", type=int, default=2 * 1024 * 1024, help="Maximum bytes per IndexedDB binary artifact (default: 2097152)")
p.add_argument("--max-idb-mutations", type=int, default=1000, help="Maximum live IndexedDB mutation events per session (default: 1000)")
p.add_argument("--no-cache-storage-bodies", action="store_true", help="Disable non-opaque Cache Storage response body capture")
p.add_argument("--max-cache-storage-body-size", type=int, default=2 * 1024 * 1024, help="Maximum bytes per Cache Storage response body (default: 2097152)")
p.add_argument("--max-cache-storage-bytes", type=int, default=25 * 1024 * 1024, help="Maximum cumulative Cache Storage body bytes per session (default: 26214400)")

# Validation in _validate_args(args):
if args.max_idb_binary_bytes < 0:
    return f"--max-idb-binary-bytes must be >= 0 (got {args.max_idb_binary_bytes!r})"
if args.max_idb_mutations < 0:
    return f"--max-idb-mutations must be >= 0 (got {args.max_idb_mutations!r})"
if args.max_cache_storage_body_size < 0:
    return f"--max-cache-storage-body-size must be >= 0 (got {args.max_cache_storage_body_size!r})"
if args.max_cache_storage_bytes < 0:
    return f"--max-cache-storage-bytes must be >= 0 (got {args.max_cache_storage_bytes!r})"

# Mapping in _build_config(args):
enable_indexeddb_mutations=False if is_pure else (not args.no_indexeddb_mutations),
enable_cache_storage_bodies=False if is_pure else (not args.no_cache_storage_bodies),
max_idb_binary_bytes=args.max_idb_binary_bytes,
max_idb_mutations=args.max_idb_mutations,
max_cache_storage_body_size=args.max_cache_storage_body_size,
max_cache_storage_bytes=args.max_cache_storage_bytes,
```

### 2. `har_exporter.py` — Additive HAR 1.2 provenance mapping inside `_build_entry()`
```python
# Source: network_recorder.py:86-111 keys mapped to HAR 1.2 spec fields
    prov = txn.get("response_provenance")
    if isinstance(prov, dict):
        remote_ip = prov.get("remote_ip")
        if isinstance(remote_ip, str) and remote_ip:
            entry["serverIPAddress"] = remote_ip
        conn_id = prov.get("connection_id")
        if conn_id is not None and not isinstance(conn_id, bool):
            entry["connection"] = str(conn_id)
        cache_obj: Dict[str, Any] = {}
        from_disk = prov.get("from_disk_cache")
        if isinstance(from_disk, bool):
            cache_obj["_fromDiskCache"] = from_disk
        from_prefetch = prov.get("from_prefetch_cache")
        if isinstance(from_prefetch, bool):
            cache_obj["_fromPrefetchCache"] = from_prefetch
        if cache_obj:
            entry["cache"] = cache_obj
        proto = prov.get("protocol")
        if isinstance(proto, str) and proto:
            entry["_protocol"] = proto
        from_sw = prov.get("from_service_worker")
        if isinstance(from_sw, bool):
            entry["_fromServiceWorker"] = from_sw
```
*(When `response_provenance` is `None`/absent on v1/v2 or legacy v3 captures, `entry` output is byte-identical to before.)*

### 3. `recorder_tests/test_phase5_repo_gates.py:208` — Allow `cache_storage_bodies/` while still rejecting bare `bodies/`
```python
assert not re.search(r"(?<!request_)(?<!cache_storage_)bodies/", text), (
    f"{name} must not reference bare bodies/"
)
```

## State of the Art

| Old State (v1.0/v2.0 docs & docstrings) | Current Shipped State (v3.0 + v4.0) | When Changed | Impact on Phase 22 |
|---|---|---|---|
| `config.py`: "HAR export and screenshot capture are not implemented." | HAR 1.2 export (`har_exporter.py`, `export_har_cli.py`, `--export-har`, Web UI) + screenshots + screencast all shipped | Phases 11, 12, 13, 16, 21 | Remove stale sentence; keep dead-flag list |
| `README.md`/`SKILL.md`: `main.py` = Tkinter GUI only | `main.py` defaults to hardened local Web UI; legacy Tkinter behind `--tk` / `BROWSER_RECORDER_UI=tk` | Phase 21 | Update launch & feature sections |
| `README.md`/`SKILL.md`: missing screencast flags & `export_screencast_cli.py` | Shipped `--screencast*` flags, `screencast.jsonl`/`screencast/`, `export_screencast_cli.py` | Phase 16 | Add flags, manifest entry, CLI section |
| `README.md`/`SKILL.md`: missing `replay_cli.py` opt-in flags | Shipped `--seed-storage`, `--replay-sse`, `--replay-dialogs` | Phase 15 | Add to replay options table/list |
| `README.md`/`SKILL.md`: downloads "unsupported in `main_chrome` mode with `no_defaults=True`" | Browser-level CDP download capture in `main_chrome` (`supported_cdp_behavior`); `unsupported_pure_cdp` in `main_chrome_cdp` | Phase 17 | Update limitation note (retain literal token `no_defaults=True`) |
| `har_exporter.py`: no provenance mapping beyond `_tlsSecurityDetails` | `manifest.jsonl` carries `response_provenance` (`remote_ip`, `connection_id`, `protocol`, `from_service_worker`, `from_disk_cache`, `from_prefetch_cache`, etc.) | Phase 18 | Add optional backward-compatible HAR 1.2 fields |

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | External HAR viewers (Chrome DevTools / Charles / Proxyman) safely ignore `_fromDiskCache` and `_fromPrefetchCache` inside `entry["cache"]` and `_protocol` / `_fromServiceWorker` on `entry` per HAR 1.2 spec rule. | Architecture Pattern 3 | Low — custom `_` keys are explicitly required to be ignored by compliant HAR 1.2 parsers `[CITED: github.com/ahmadnassri/har-spec]`. |
| A2 | The single `SKIPPED` result in `test_gui_async_ux.py:340` (`init.tcl`) is an intermittent Windows Tcl/Tk runtime quirk rather than a deterministic test bug. | Common Pitfalls #8 / Environment Availability | Low — 19/20 Tk tests passed in the same session; full suite run during Phase 22 will confirm actual count. |

## Open Questions (RESOLVED)

1. **`record_cli.py:217` `startup_timeout` for `--pure-cdp`:** Currently `startup_timeout = 120 if args.main_chrome else 30`, so `--pure-cdp` only waits 30s for Chrome remote debugging permission prompt instead of 120s.
   - *RESOLVED (`22-01`):* Updated to `120 if (args.main_chrome or args.pure_cdp) else 30` (verified safe — no existing test asserts `30` for `--pure-cdp`), with unit assertion added in `test_stop_snapshots_and_cli.py`.
2. **`har_exporter.py` `creator.version` (`"2.0"` at line 249) and `httpVersion` (`"HTTP/1.1"` at lines 165, 190):**
   - *RESOLVED (`22-02`):* Kept `creator.version` and `httpVersion` minimal/conservative unchanged to avoid breaking any implicit expectations while exposing observed `protocol` via additive `entry["_protocol"]`.
3. **`entry["cache"]` boolean emission:** Emit `_fromDiskCache` / `_fromPrefetchCache` whenever `isinstance(..., bool)` vs only when `True`?
   - *RESOLVED (`22-02`):* Emit `_fromDiskCache` / `_fromPrefetchCache` only when `True` (keeping `cache: {}` clean for normal uncached responses), tested for both `True` and `False` branches.
4. **Extending `STORAGE_ARTIFACTS` in `test_phase5_repo_gates.py`:** Beyond the mandatory regex fix at line 208 (`(?<!request_)(?<!cache_storage_)bodies/`), should `screencast.jsonl`, `screencast/`, `cache_storage_bodies/` be added?
   - *RESOLVED (`22-03`):* Tighten line 208 regex AND extend `STORAGE_ARTIFACTS` with `screencast.jsonl`, `screencast/`, and `cache_storage_bodies/`.
5. **`record_cli.py` line endings on disk:** Currently CRLF despite `.gitattributes` `*.py text eol=lf`.
   - *RESOLVED (`22-01`):* Normalize `record_cli.py` cleanly to LF when editing so working tree and git index match `.gitattributes`.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Python | All code & tests | ✓ | `3.12.10` (`win32` AMD64) | — |
| `pytest` | Contract & regression suite | ✓ | `9.2.0` (`pytest-timeout 2.4.0`) | — |
| Playwright + Chromium | Integration tests in full suite | ✓ | `1.65.2` | — |
| `ffmpeg` | `export_screencast_cli.py` tests | ✓ | `9.1-essentials_build-www.gyan.dev` | Tests already handle absence gracefully via skip/mock |
| `tkinter` (Tcl/Tk) | `test_gui_async_ux.py`, `test_gui_v3_controls.py` | ✓ (1 flaky skip) | stdlib (`init.tcl` skipped 1 of 20 tests at `test_gui_async_ux.py:340`) | Existing `pytest.skip()` in `tk_app` fixture |

**Missing dependencies with no fallback:** None.

**Baseline test counts observed this session:**
- `pytest -c pytest-recorder.ini --collect-only -q` → **675 tests collected in 0.69s**.
- Core 8-module contract subset (`test_config_honesty.py`, `test_phase5_repo_gates.py`, `test_deduplication.py`, `test_pure_cdp_mode.py`, `test_har_exporter.py`, `test_record_cli_contract.py`, `test_main_entrypoint.py`, `test_web_ui_api.py`) → **67 passed in 6.77s**.
- Tk GUI subset (`test_gui_async_ux.py`, `test_gui_v3_controls.py`) → **19 passed, 1 skipped in 3.18s** (`test_gui_async_ux.py:340`).

## Validation Architecture

### Test Framework
| Property | Value |
|----------|-------|
| Framework | `pytest 9.2.0` (`pytest-timeout 2.4.0`, `timeout = 60`, `timeout_method = thread`) |
| Config file | `pytest-recorder.ini` (`testpaths = recorder_tests`, `addopts = -ra --strict-markers`) |
| Quick run command | `python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py recorder_tests/test_phase5_repo_gates.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_har_exporter.py recorder_tests/test_record_cli_contract.py recorder_tests/test_stop_snapshots_and_cli.py -q` |
| Full suite command | `python -m pytest -c pytest-recorder.ini -q` |

### Phase Requirements → Test Map
| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| CLI-04 | New v4.0 CLI flags (`--no-indexeddb-mutations`, `--max-idb-binary-bytes`, `--max-idb-mutations`, `--no-cache-storage-bodies`, `--max-cache-storage-body-size`, `--max-cache-storage-bytes`), validation exit `2`, `--pure-cdp` forcing `False`, no global `config` mutation, `enable_dedup` absent | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_stop_snapshots_and_cli.py recorder_tests/test_config_honesty.py recorder_tests/test_deduplication.py recorder_tests/test_pure_cdp_mode.py recorder_tests/test_record_cli_contract.py -q` | ✅ (extend `test_stop_snapshots_and_cli.py`) |
| CLI-04 | `config.AppConfig.__doc__` drops stale "HAR export and screenshot capture are not implemented" claim while preserving unredacted, `L-02`, `post_data_sha256`, `save_request_bodies=False`, and all 8 `_DEAD_FLAGS` | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_config_honesty.py -q` | ✅ (optionally add negative assertion for stale claim) |
| DOC-06 | `README.md` and `SKILL.md` reflect v3.0 + v4.0 flags, `export_screencast_cli.py`, `replay_cli.py` opt-in flags, `cache_storage_bodies/`, `screencast/`, `workers.jsonl`/Web Vitals/CSSOM/provenance updates, Web UI & `--tk` launch commands, LF line endings, and all locked repo-gate tokens | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_phase5_repo_gates.py recorder_tests/test_stop_snapshots_and_cli.py -q` | ✅ (update `test_phase5_repo_gates.py:208` regex; extend `test_stop_snapshots_and_cli.py::test_docs_synced_to_schema_v3`) |
| DOC-07 | `har_exporter.py` maps optional `response_provenance` (`serverIPAddress`, `connection` as `str`, `cache`, `_protocol`, `_fromServiceWorker`) backward-compatibly with zero source mutation and unredacted preservation | unit | `python -m pytest -c pytest-recorder.ini recorder_tests/test_har_exporter.py recorder_tests/test_deduplication.py -q` | ✅ (extend `test_har_exporter.py`) |
| DOC-07 | Full Browser Recorder regression suite passes on Windows with zero edits to `gcode` / `gemini_code/` / `pyproject.toml` / `tests/` | unit + integration | `python -m pytest -c pytest-recorder.ini -q` | ✅ (675 tests collected) |

### Sampling Rate
- **Per task commit:** Targeted module run (`pytest -c pytest-recorder.ini <touched test files> -q`, < 15s)
- **Per wave merge:** Quick run command (all 7 contract test modules + `test_main_entrypoint.py` + `test_web_ui_api.py`)
- **Phase gate:** Full suite (`python -m pytest -c pytest-recorder.ini -q`) green on Windows + LF byte check on `README.md`, `SKILL.md`, `config.py`, `har_exporter.py`, `record_cli.py` + `git status` / `git diff --name-only` boundary check confirming `gcode` / `gemini_code/` / `pyproject.toml` / `tests/` / `requirements*` untouched.

### Wave 0 Gaps
None — existing test infrastructure covers all Phase 22 requirements. Only incremental test assertions need to be added to existing files (`test_har_exporter.py`, `test_stop_snapshots_and_cli.py`, `test_phase5_repo_gates.py:208`, and optionally `test_config_honesty.py`).

## Security Domain

`security_enforcement: true`, `security_asvs_level: 1`, `security_block_on: high` (from `.planning/config.json`).

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | no | No auth changes in Phase 22 (Web UI auth untouched from Phase 21) |
| V3 Session Management | no | No session/cookie auth changes |
| V4 Access Control | yes (repo/file boundary) | Keep `RecordingLoader.resolve_path()` SAF-06 containment intact in `har_exporter.py`; do not touch `web_ui/security.py` |
| V5 Input Validation | yes | Validate all new numeric `record_cli.py` flags (`< 0` rejected with exit code `2` before creating dirs); `argparse` `type=int` rejects non-integers |
| V6 Cryptography | no | No crypto changes (existing SHA-256 verification inside `RecordingLoader` untouched) |

### Known Threat Patterns for This Phase

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| Negative or invalid CLI caps causing unbounded capture or crash | Denial of Service / Tampering | `_validate_args()` rejects `< 0` ints with exit code `2` before `StorageManager` directory creation (`record_cli.py:107-126, 198-202`). |
| Unintended redaction/masking in HAR export | Data Integrity / Product Policy | Preserve verbatim unredacted headers, cookies, `postData`, and bodies per `GEMINI.md` data policy. |
| Source capture mutation or partial `.har` write | Tampering | Keep `har_exporter.py` strictly read-only over `RecordingLoader` with `.tmp` + `os.replace()` atomic promotion. |
| Secret/profile leakage during regression tests | Information Disclosure | Never run tests against real Chrome profiles or overwrite `captures/` / `user_data/`. |
| Cross-tool workspace contamination | Tampering | Verify `git diff --name-only` shows zero edits to `gcode`, `gemini_code/`, `pyproject.toml`, `requirements-gcode.txt`, `tests/`, `requirements*.txt/lock`. |

## Sources

### Primary (HIGH confidence — read directly this session)
- `config.py:1-221` — All 51 `AppConfig` fields, defaults, and stale docstring line 148
- `record_cli.py:1-362` — All existing CLI flags, validation, `_build_config()`, teardown, `--export-har`, `startup_timeout` line 217
- `har_exporter.py:1-297`, `export_har_cli.py:1-75`, `export_screencast_cli.py:1-80`, `screencast_exporter.py:1-281`, `main.py:1-109`, `replay_cli.py:1-116`
- `network_recorder.py:86-111, 172-182` — Exact `snake_case` keys in `response_provenance` and `redirect_hops`
- `models.py:1-274` — `SCHEMA_VERSION = 3`, `TransactionState` fields
- `storage.py:23-138` — `_DEDUP_STREAM_SUBDIRS`, manifest/dir names
- `browser_manager.py:1340-1510, 2750-3115, 3465-3545` — `apply_capabilities`, pure-CDP exclusion, `enable_indexeddb_mutations`, `enable_cache_storage_bodies`, `enable_timing_capture` gating Web Vitals
- `timing_probes.py:1-372`, `web_ui/inspector.py:1-440`, `web_ui/server.py:1-220, 660-715`, `replay/loader.py:1-482`
- `README.md:1-174`, `SKILL.md:1-188`, `.gitattributes:1-12`, `pytest-recorder.ini:1-12`
- Contract tests: `recorder_tests/test_config_honesty.py`, `test_phase5_repo_gates.py`, `test_deduplication.py`, `test_pure_cdp_mode.py`, `test_har_exporter.py`, `test_record_cli_contract.py`, `test_stop_snapshots_and_cli.py`, `test_main_entrypoint.py`, `test_web_ui_api.py`, `test_gui_v3_controls.py`, `test_gui_async_ux.py`, `test_network_provenance_extrainfo.py`
- Phase 18–21 summaries: `.planning/phases/{18,19,20,21}-*/*-SUMMARY.md`
- Runtime probes: `git ls-files`, `git check-attr eol`, line-ending byte scan, `pytest -c pytest-recorder.ini --collect-only -q` (675 tests), 8-module contract run (67 passed), Tk GUI run (19 passed, 1 skipped)

### Secondary (MEDIUM confidence — web search verified)
- `[CITED: softwareishard.com/blog/har-12-spec/]` — HAR 1.2 specification: `serverIPAddress` (optional `string`), `connection` (optional `string`), `cache` (`beforeRequest`/`afterRequest` optional sub-objects)
- `[CITED: github.com/ahmadnassri/har-spec]` — HAR 1.2 custom extension rule (`_` prefix required; parsers ignore unknown `_` fields)

### Tertiary (LOW confidence)
- None (only A1/A2 minor behavioral notes logged in Assumptions Log).

## Metadata

**Confidence breakdown:**
- Standard stack: HIGH — zero new dependencies; exact runtime versions verified via probes
- Architecture & contracts: HIGH — every target file, field, regex, line number, and EOL verified directly from disk
- Pitfalls: HIGH — all major traps (line 208 regex, `snake_case` provenance keys, `enable_dedup` ban, 51-field lock, `Exit codes:` split) proved verbatim from source/tests

**Research date:** 2026-12-25
**Valid until:** 2027-01-24 (stable codebase contract docs; valid until next milestone modifies `AppConfig` or repo-gate tests)
