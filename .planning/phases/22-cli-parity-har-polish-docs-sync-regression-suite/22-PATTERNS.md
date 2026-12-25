# Phase 22: CLI Parity, HAR Polish, Docs Sync & Regression Suite - Pattern Map

**Mapped:** 2026-12-25
**Files analyzed:** 9
**Analogs found:** 9 / 9

*(All 9 Phase 22 target files and all referenced sibling analog files are verified git-tracked via `git ls-files`.)*

## File Classification

| New/Modified File | Role | Data Flow | Closest Analog | Match Quality |
|-------------------|------|-----------|----------------|---------------|
| `config.py` | config | static-schema / transform | `config.py` (`AppConfig`, lines 139–219) | exact (in-file) |
| `record_cli.py` | controller (CLI entrypoint) | request-response / batch | `record_cli.py` (`_parse_args`, `_validate_args`, `_build_config`, lines 45–170) | exact (in-file) |
| `har_exporter.py` | service (offline exporter) | file-I/O / transform | `har_exporter.py` (`_build_entry`, lines 143–221) + `network_recorder.py` (`_extract_response_provenance`, lines 86–111) | exact (in-file + producer) |
| `README.md` | config / documentation | static-spec | `README.md` (lines 1–174) + `main.py` / `export_screencast_cli.py` / `replay_cli.py` | exact (in-file + CLI sources) |
| `SKILL.md` | config / documentation | static-spec | `SKILL.md` (lines 1–188) + `README.md` | exact (in-file + sibling doc) |
| `recorder_tests/test_phase5_repo_gates.py` | test (contract gate) | file-I/O / validation | `recorder_tests/test_phase5_repo_gates.py` (lines 152–231) | exact (in-file) |
| `recorder_tests/test_har_exporter.py` | test (unit / CLI) | file-I/O / transform | `recorder_tests/test_har_exporter.py` (`_write_sample_capture` + `test_har_exporter_v1_v2_v3_and_zero_mutation`, lines 21–159) | exact (in-file) |
| `recorder_tests/test_stop_snapshots_and_cli.py` | test (unit / integration) | request-response / file-I/O | `recorder_tests/test_stop_snapshots_and_cli.py` (lines 79–142) | exact (in-file) |
| `recorder_tests/test_config_honesty.py` | test (contract / AST) | transform / static-analysis | `recorder_tests/test_config_honesty.py` (lines 134–156) | exact (in-file) |

---

## Pattern Assignments

### `config.py` (config, static-schema / transform)

**Analog:** `config.py` (lines 139–219), constrained by `recorder_tests/test_config_honesty.py` (lines 21–32, 134–156) and `recorder_tests/test_web_ui_api.py` (lines 128–131).

**Line ending on disk:** LF. Keep LF.

**Imports pattern** (lines 1–3):
```python
import os
import sys
from dataclasses import dataclass, field
```

**Core docstring pattern to refresh while preserving locked tokens** (lines 139–163):
```python
@dataclass
class AppConfig:
    """Runtime configuration for Browser Recorder.

    Security & capture policy:
        Browser Recorder performs **full unredacted capture** of all tabs,
        passwords, auth tokens, cookies, headers, request/response bodies, and
        form/text input values by design. No filtering or redaction flags exist.

    Always-on / unimplemented behavior:
        - Response/request headers, CDP initiators (when ``enable_cdp=True``),
          and all response resource types (images, fonts, media, etc. when
          ``save_response_bodies=True``) are always captured.
        - HAR export and screenshot capture are not implemented.
        - When ``save_request_bodies=False``, request body text/files are not
          persisted, though ``post_data_sha256`` is still computed (bounded by
          ``max_request_body_size``) for strict replay request matching (L-02).
...
    Removed dead/misleading flags (had no effect in older configs):
        ``save_headers``, ``save_initiators``, ``save_images``, ``save_fonts``,
        ``save_media``, ``enable_har``, ``enable_screenshots``,
        ``record_text_input_values``.
    """
```
*Edit target:* Replace line 148 (`- HAR export and screenshot capture are not implemented.`) with truthful statements covering `har_exporter.py` / `export_har_cli.py` / `--export-har`, `screenshot_mode`, `enable_screencast` + `export_screencast_cli.py`, `enable_timing_capture` gating Web Vitals, and `main_chrome_cdp` exclusions. Do **not** remove any locked token (`unredacted`, `passwords`, `tokens`, `cookies`, `post_data_sha256`, `save_request_bodies=False`, `L-02`, or any of the 8 dead-flag names).

**Phase 20 fields to expose in `record_cli.py` (exact names/types/defaults, DO NOT change dataclass field count)** (lines 182–194):
```python
    enable_web_storage_capture: bool = True
    enable_indexeddb_capture: bool = True
    enable_indexeddb_mutations: bool = True
    enable_cache_storage_capture: bool = True
    enable_cache_storage_bodies: bool = True
    enable_live_cookies: bool = True
    max_indexeddb_size: int = 25 * 1024 * 1024  # 25 MB
    max_idb_binary_bytes: int = 2 * 1024 * 1024  # 2 MB
    max_idb_mutations: int = 1000
    max_cache_storage_body_size: int = 2 * 1024 * 1024  # 2 MB
    max_cache_storage_bytes: int = 25 * 1024 * 1024  # 25 MB
```
*Invariant:* `AppConfig` must stay at **exactly 51 fields** (`test_config_honesty.py:141` and `test_web_ui_api.py:130`). Do not add `enable_web_vitals`.

---

### `record_cli.py` (controller / CLI entrypoint, request-response / batch)

**Analog:** `record_cli.py` (lines 1–27, 45–170, 189–217, 343–358).

**Line ending on disk:** Currently **CRLF** (while `.gitattributes` sets `*.py text eol=lf`). Normalize to LF when editing so working tree matches `.gitattributes`.

**Imports pattern** (lines 29–42):
```python
import argparse
import math
import os
import queue
import sys
import time

# ---------------------------------------------------------------------------
# Import config module for AppConfig construction (injected explicitly; global
# singleton is never mutated).
# ---------------------------------------------------------------------------
import config  # noqa: E402
```

**Module docstring pattern** (lines 1–27): Keep the `Exit codes:` contract (`0`, `1`, `2`, `3`) intact; summarize new v3/v4 flags concisely. **Never** write `--no-dedup` or `enable_dedup` anywhere in `record_cli.py` (including docstrings/comments — `test_deduplication.py:396–401` checks raw substring absence).

**Argparse style pattern** (lines 60–68, 90–103):
```python
    p.add_argument("--no-workers", action="store_true", help="Disable Web/Service/Shared Worker tracking")
    p.add_argument("--no-messaging", action="store_true", help="Disable postMessage/BroadcastChannel capture")
    p.add_argument("--no-webrtc", action="store_true", help="Disable WebRTC signaling capture")
    p.add_argument("--no-timing", action="store_true", help="Disable Navigation/Resource Timing capture")
    ...
    p.add_argument("--max-screencast-frames", type=int, default=500, help="Maximum screencast frames per session (default: 500)")
    p.add_argument("--max-screencast-bytes", type=int, default=100 * 1024 * 1024, help="Maximum logical decoded screencast bytes per session")
    ...
    p.add_argument("--max-indexeddb-size", type=int, default=25 * 1024 * 1024, help="Maximum cumulative IndexedDB snapshot bytes per session")
    p.add_argument("--export-har", default=None, help="Export finalized capture to a HAR 1.2 file path (logs summary to stderr)")
    return p.parse_args(argv)
```
*Follow for the 6 missing Phase 20 flags:* `--no-indexeddb-mutations`, `--no-cache-storage-bodies` (`action="store_true"`), and `--max-idb-binary-bytes` (`2 * 1024 * 1024`), `--max-idb-mutations` (`1000`), `--max-cache-storage-body-size` (`2 * 1024 * 1024`), `--max-cache-storage-bytes` (`25 * 1024 * 1024`) (`type=int`), plus clarify `--no-workers` (CDP capture) and `--no-timing` (Web Vitals) help text.

**Validation pattern (return `str | None`, exit code `2` before creating dirs)** (lines 107–126):
```python
def _validate_args(args: argparse.Namespace) -> str | None:
    if not math.isfinite(args.duration) or args.duration < 0:
        return f"--duration must be a finite non-negative number (got {args.duration!r})"
    ...
    if args.max_screencast_bytes < 0:
        return f"--max-screencast-bytes must be >= 0 (got {args.max_screencast_bytes!r})"
    if args.max_indexeddb_size < 0:
        return f"--max-indexeddb-size must be >= 0 (got {args.max_indexeddb_size!r})"
    return None
```
*Replicate identically* for `max_idb_binary_bytes`, `max_idb_mutations`, `max_cache_storage_body_size`, `max_cache_storage_bytes` (`< 0` → formatted error string).

**Isolated config construction & `--pure-cdp` guard pattern** (lines 129–170):
```python
def _build_config(args: argparse.Namespace) -> config.AppConfig:
    selected_mode = (
        "main_chrome_cdp"
        if args.pure_cdp
        else ("main_chrome" if args.main_chrome else "isolated")
    )
    is_pure = bool(args.pure_cdp)
    return config.AppConfig(
        ...
        enable_indexeddb_capture=False if is_pure else (not args.no_indexeddb),
        enable_cache_storage_capture=False if is_pure else (not args.no_cache_storage),
        enable_live_cookies=False if is_pure else (not args.no_live_cookies),
        max_indexeddb_size=args.max_indexeddb_size,
        ...
        enable_screencast=False if is_pure else args.screencast,
        ...
        enable_timing_capture=False if is_pure else (not args.no_timing),
        enable_env_metadata=False if is_pure else (not args.no_env_metadata),
        extension_path="",  # not needed for headless CLI
        user_data_dir=os.path.join(args.output_dir, "_user_data"),
    )
```
*Pattern:* Boolean JS/CDP-probe toggles use `False if is_pure else (not args.<flag>)`; numeric caps pass straight through (`max_<name>=args.max_<name>`). **Never** assign to `config.config.<attr>` (AST-checked in `test_config_honesty.py:180–200`).

**Error handling & stdout purity pattern** (lines 192–195, 343–358):
- Validation errors write `f"ERROR: {err}"` to `sys.stderr` and return `2`.
- Storage/HAR export errors write `f"ERROR: ..."` to `sys.stderr` and return `3`.
- Only `print(storage.capture_dir)` writes to `sys.stdout` on exit `0`.

**Note on line 217:** `startup_timeout = 120 if args.main_chrome else 30` (optional open question from research if `--pure-cdp` should share 120s timeout).

---

### `har_exporter.py` (service / offline exporter, file-I/O / transform)

**Analogs:** `har_exporter.py` (lines 1–17, 143–221, 259–297) and producer `network_recorder.py` (`_extract_response_provenance`, lines 86–111; `_merge_redirect_hops`, lines 172–182).

**Line ending on disk:** LF. Keep LF.

**Imports pattern** (lines 8–16):
```python
from __future__ import annotations

import base64
import json
import os
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlsplit

from replay.loader import RecordingLoader
```

**Producer schema (authoritative `snake_case` keys in `txn["response_provenance"]`, `network_recorder.py:86–111`):**
```python
def _extract_response_provenance(resp: dict) -> Optional[Dict[str, Any]]:
    """Extract additive response provenance metadata from CDP Network.responseReceived.response."""
    if not isinstance(resp, dict) or not resp:
        return None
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
    out: Dict[str, Any] = {}
    for src_key, dst_key in field_map:
        val = resp.get(src_key)
        if val is not None:
            out[dst_key] = val
    compact_timing = _extract_compact_cdp_timing(resp.get("timing"))
    if compact_timing is not None:
        out["timing"] = compact_timing
    return out or None
```
*(Optional key `"redirect_hops"` may also appear via `_merge_redirect_hops`, `network_recorder.py:172–182`.)*

**Core `_build_entry` additive-field pattern** (lines 206–221):
```python
    entry: Dict[str, Any] = {
        "pageref": str(txn.get("page_id") or "page-001"),
        "startedDateTime": _iso_utc(txn.get("request_time")),
        "time": 0,
        "request": req_obj,
        "response": resp_obj,
        "cache": {},
        "timings": {
            "send": 0,
            "wait": 0,
            "receive": 0,
        },
    }
    if txn.get("sequence") is not None:
        entry["_sequence"] = txn.get("sequence")
    if txn.get("tls_security_details"):
        entry["_tlsSecurityDetails"] = txn.get("tls_security_details")
    return entry
```
*Replicate directly below `entry["_tlsSecurityDetails"]`:*
- Guard `prov = txn.get("response_provenance"); if isinstance(prov, dict):`.
- Omit optional fields cleanly when absent so v1/v2/legacy-v3 output stays byte-identical (`entry["cache"] == {}`).
- Type-guard `remote_ip` (`isinstance(..., str) and remote_ip`) → `entry["serverIPAddress"]`.
- Type-guard `connection_id` (`is not None and not isinstance(..., bool)`) → `entry["connection"] = str(conn_id)` (HAR 1.2 requires `string`).
- Only put `_`-prefixed keys inside `entry["cache"]` (`_fromDiskCache`, `_fromPrefetchCache`) and on `entry` (`_protocol`, `_fromServiceWorker`). Never fabricate `beforeRequest`/`afterRequest` objects.
- Keep `request`/`response` headers, cookies, `postData`, and bodies unredacted.

**Atomic write & error-cleanup pattern** (lines 259–297): Keep `RecordingLoader` read-only + `tmp_path = out_abs + ".tmp"` + `os.replace(tmp_path, out_abs)` with `try/except` cleanup untouched. Note: `export_har_cli.py`, `record_cli.py --export-har`, and Web UI `/api/session/export-har` all reuse `export_capture_to_har()`.

---

### `README.md` (config / documentation, static-spec)

**Analogs:** `README.md` (lines 1–174) plus authoritative CLI sources `main.py` (lines 1–35, 86–104), `export_screencast_cli.py` (lines 1–76), `replay_cli.py` (lines 12–23, 55–82).

**Line ending on disk:** LF (strictly asserted by `test_phase5_repo_gates.py:34–38`).

**Existing CLI section & `Exit codes:` ordering pattern** (lines 68–96):
```markdown
### Export a Capture to HAR 1.2 (CLI)

```bash
python export_har_cli.py captures/<session_folder> -o session.har
```

Options: `-o`/`--output <path>` (required), `--no-bodies` (omit inline response bodies), `--max-body-bytes <bytes>` (default: `5242880`). HAR exit codes: `0` success, `1` write/export error, `2` invalid or missing capture directory.

Exit codes:
- `0` — Success (only the capture directory path is printed to stdout).
- `1` — Browser or startup failure (finalized with `FAILED_STARTUP` or `FAILED_RUNTIME`).
- `2` — Bad CLI arguments (including negative or non-finite `--duration`).
- `3` — Storage or finalization failure.

### Replay a Recorded Session (CLI)
...
Exit codes:
- `0` — Replay verdict is `PASS` (zero fatals, pending, unsupported, or truncated files).
- `1` — Replay verdict is `FAIL` or `PARTIAL`.
- `2` — Command-line argument or capture directory error.
```
*Critical pattern:* Copy the `"HAR exit codes:"` inline label style when adding `export_screencast_cli.py` (`Screencast export exit codes: \`0\` success, \`1\` ffmpeg/write/unexpected error, \`2\` invalid/missing capture directory, unsupported extension, or empty screencast.`). **Do NOT** introduce a third `"Exit codes:"` heading before record or replay — `test_phase5_repo_gates.py:190–198` splits on literal `"Exit codes:"` and asserts index `[1]` = record (`0,1,2,3`) and index `[2]` = replay (`0,1,2` and NOT `3`).

**Authoritative CLI option sources to mirror verbatim:**
- `main.py` (lines 18–35): `--tk`, `--no-open`, `--port <N>` (default `0`, auto), plus env `BROWSER_RECORDER_UI=tk` (line 84) and auto-port `OSError` fallback to Tkinter (lines 93–101).
- `export_screencast_cli.py` (lines 4, 27–47): `python export_screencast_cli.py <capture_dir> -o <output.webm|output.mp4> [--page-id ID] [--fps N]`.
- `replay_cli.py` (lines 58–81): `--seed-storage`, `--replay-sse`, `--replay-dialogs`.

**Directory Structure bullet style** (lines 106–140): One bullet per artifact: ``- `<filename>` — concise description (lazy / opt-in if applicable).`` Update existing `indexeddb.jsonl` / `workers.jsonl` / `timing.jsonl` / `dom.jsonl` / `manifest.jsonl` / `session.json` bullets and add `cache_storage_bodies/` and `screencast.jsonl` & `screencast/`.

**Important Limitations bullet pattern** (lines 153–160):
```markdown
- **Shadow DOM:** Captures **open** shadow roots and newly attached **closed** shadow roots tracked via `WeakMap` inside the `attachShadow` hook (`capabilities.shadow_dom: "open_and_new_closed"`); pre-existing closed roots created before init script injection remain unavailable.
- **Downloads:** Downloads are saved in `isolated` mode (`downloads/<dl_id><safe_ext>`) and are unsupported in `main_chrome` mode with `no_defaults=True`.
```
*Edit constraint:* Update the Downloads bullet to reflect Phase 17 CDP download capture (`supported_cdp_behavior` / `unsupported_pure_cdp`), while **preserving the literal substring `no_defaults=True`** required by `test_phase5_repo_gates.py:228`.

---

### `SKILL.md` (config / documentation, static-spec)

**Analogs:** `SKILL.md` (lines 1–188) and sibling `README.md`.

**Line ending on disk:** LF (strictly asserted by `test_phase5_repo_gates.py:34–38`).

**Options table pattern** (lines 53–81):
```markdown
| Flag | Default | Description |
|------|---------|-------------|
| `--url` | *(required)* | URL to open |
...
| `--pure-cdp` | off | ... |
| `--export-har` | off | Export finalized capture to HAR 1.2 (logs to stderr; stdout stays capture dir only) |
```
*Mirror:* Add `--pure-cdp`, v3.0 `--screencast*` flags, and the 6 v4.0 IDB/Cache Storage flags into the Record table, and `--seed-storage`, `--replay-sse`, `--replay-dialogs` into the Replay table (lines 95–102), keeping `Exit codes:` (lines 83–88 = record `0,1,2,3`; lines 104–108 = replay `0,1,2`, no `3`) as exact indices `[1]` and `[2]`.

**Exporter CLI section pattern** (lines 116–123):
```markdown
## Export to HAR 1.2

```bash
python export_har_cli.py captures/<session_folder> -o session.har [--no-bodies] [--max-body-bytes N]
```

Exit codes: `0` success, `1` write/export error, `2` invalid or missing capture directory. Source capture directories are never mutated.
```
*Replicate* as `## Export Screencast to MP4 / WebM` directly after `## Export to HAR 1.2` (use `Screencast export exit codes:` to stay unambiguous even though index `[2]` is already replay).

**Artifacts table pattern** (lines 125–150):
```markdown
| Artifact | File(s) |
|----------|---------|
| Network transactions (with `tls_security_details`) | `manifest.jsonl`, `network_log.txt` |
...
| Viewport screenshots (lazy, opt-in) | `screenshots.jsonl`, `screenshots/` |
| Navigation & Resource Timing waterfalls (lazy) | `timing.jsonl` |
```
Keep every `STORAGE_ARTIFACTS` token verbatim, add `cache_storage_bodies/` and `screencast.jsonl`, `screencast/`, and refresh row descriptions for `response_provenance` / `extra_*`, `workers.jsonl`, `indexeddb.jsonl`, `timing.jsonl`, and `dom.jsonl`.

**Fidelity Limits & GUI section pattern** (lines 152–156, 171–177): Keep `open_and_new_closed`, `no_defaults=True`, and `Full Unredacted Capture` wording; update `## GUI (interactive use)` to describe default local Web UI + `--no-open` / `--port <N>` / `--tk` / `BROWSER_RECORDER_UI=tk` (never write `"replay launcher"`).

---

### `recorder_tests/test_phase5_repo_gates.py` (test / contract gate, file-I/O / validation)

**Analog:** `recorder_tests/test_phase5_repo_gates.py` (lines 34–38, 152–231).

**Line ending on disk:** LF. Keep LF.

**`_read_lf_text` helper pattern** (lines 34–38):
```python
def _read_lf_text(path: Path) -> str:
    """Read UTF-8 file text and assert strict LF line endings (no CR bytes)."""
    raw = path.read_bytes()
    assert b"\r" not in raw, f"{path.relative_to(REPO_ROOT)} must use LF line endings"
    return raw.decode("utf-8")
```

**Exact regex fix location** (lines 201–212):
```python
@pytest.mark.unit
def test_docs_storage_artifacts_and_gui_honesty() -> None:
    """Confirm docs list exact storage.py filenames and drop false GUI claims (DOC-02)."""
    for name in ("README.md", "SKILL.md"):
        text = _read_lf_text(REPO_ROOT / name)
        for artifact in STORAGE_ARTIFACTS:
            assert artifact in text, f"{name} missing storage artifact {artifact!r}"
        assert not re.search(r"\bmanifest\.json\b", text), f"{name} must not reference manifest.json"
        assert not re.search(r"(?<!request_)bodies/", text), f"{name} must not reference bare bodies/"
        assert "dom_snapshots/" not in text, f"{name} must not reference dom_snapshots/"
        assert "interactions.jsonl" not in text, f"{name} must not reference interactions.jsonl"
        assert "replay launcher" not in text.lower(), f"{name} must not claim a GUI replay launcher"
```
*Change line 208 to:*
```python
        assert not re.search(r"(?<!request_)(?<!cache_storage_)bodies/", text), f"{name} must not reference bare bodies/"
```
*(Optional: add `"cache_storage_bodies/"`, `"screencast.jsonl"`, `"screencast/"` to `STORAGE_ARTIFACTS` at lines 152–170.)*

---

### `recorder_tests/test_har_exporter.py` (test / unit & CLI, file-I/O / transform)

**Analog:** `recorder_tests/test_har_exporter.py` (lines 1–16, 21–175).

**Line ending on disk:** LF. Keep LF.

**Imports pattern** (lines 5–14):
```python
import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

import har_exporter
```

**Fixture builder pattern (`_write_sample_capture` + `_snapshot_tree`)** (lines 21–126):
- Writes minimal `resources/`, `session.json` (parameterized `schema_version`), `navigation.jsonl`, `manifest.jsonl`, and `websocket.jsonl` into `tmp_path`.
- Uses `_snapshot_tree(cap)` SHA-256 dict before/after export to prove zero source mutation.

**Provenance assertion pattern** (lines 129–159):
```python
@pytest.mark.unit
@pytest.mark.parametrize("schema_version", [1, 2, 3])
def test_har_exporter_v1_v2_v3_and_zero_mutation(tmp_path: Path, schema_version: int):
    cap = _write_sample_capture(tmp_path / f"cap_v{schema_version}", schema_version=schema_version)
    before = _snapshot_tree(cap)
    out_har = tmp_path / f"out_v{schema_version}.har"

    summary = har_exporter.export_capture_to_har(str(cap), str(out_har))
    ...
    assert _snapshot_tree(cap) == before, "Source capture must never be mutated"

    har = json.loads(out_har.read_text(encoding="utf-8"))
    ...
    e0, e1 = log["entries"]
    assert e0["_tlsSecurityDetails"]["protocol"] == "TLS 1.3"
```
*Replicate for new `@pytest.mark.unit` provenance tests:*
- Build one capture with real `network_recorder.py:88–99` `snake_case` `response_provenance` (`remote_ip`, `connection_id` as `int`, `protocol`, `from_disk_cache`, `from_prefetch_cache`, `from_service_worker`) on `tx-1`, and no `response_provenance` on `tx-2`.
- Assert `e0["serverIPAddress"] == ...`, `e0["connection"] == str(...)` (and `isinstance(e0["connection"], str)`), `e0["cache"]` `_`-prefixed keys, `e0["_protocol"]`, `e0["_fromServiceWorker"]`, `e0["_tlsSecurityDetails"]`, and unredacted preservation.
- Assert `e1` omits `"serverIPAddress"`, `"connection"`, `"_protocol"`, `"_fromServiceWorker"`, and keeps `e1["cache"] == {}` (backward compatibility for v1/v2/legacy-v3).
- Assert edge case `connection_id=True` (bool) is ignored and not converted to `"True"`.
- Assert `_snapshot_tree(cap) == before`.

---

### `recorder_tests/test_stop_snapshots_and_cli.py` (test / unit & integration, request-response / file-I/O)

**Analog:** `recorder_tests/test_stop_snapshots_and_cli.py` (lines 79–142).

**Line ending on disk:** LF. Keep LF.

**CLI flags, `--pure-cdp`, and exit-code-`2` validation test pattern** (lines 79–131):
```python
@pytest.mark.unit
def test_record_cli_flags_validation_and_pure_cdp():
    # Valid flags propagate cleanly into AppConfig
    args = record_cli._parse_args([
        "--url", "http://example.test",
        ...
        "--no-timing",
        "--export-har", "out.har",
    ])
    assert record_cli._validate_args(args) is None
    cfg = record_cli._build_config(args)
    ...
    assert cfg.enable_timing_capture is False
    assert cfg.enable_sse_capture is True

    # --pure-cdp forces all JS/Playwright v2.0 options off
    pure_args = record_cli._parse_args([
        "--url", "http://example.test",
        "--pure-cdp",
        "--screenshot-mode", "navigation",
    ])
    pure_cfg = record_cli._build_config(pure_args)
    assert pure_cfg.browser_mode == "main_chrome_cdp"
    ...
    # Invalid bounds rejected
    for bad in (
        ["--url", "http://x", "--screenshot-interval-ms", "50"],
        ["--url", "http://x", "--max-screenshots", "-1"],
        ["--url", "http://x", "--max-screenshot-bytes", "-5"],
        ["--url", "http://x", "--max-indexeddb-size", "-10"],
    ):
        assert record_cli.main(bad) == 2
```
*Extend this exact pattern* to cover:
- Passing all 6 new v4.0 flags (`--no-indexeddb-mutations`, `--no-cache-storage-bodies`, `--max-idb-binary-bytes`, `--max-idb-mutations`, `--max-cache-storage-body-size`, `--max-cache-storage-bytes`) and asserting propagated `AppConfig` values.
- Asserting `--pure-cdp` forces `enable_indexeddb_mutations is False` and `enable_cache_storage_bodies is False`.
- Adding negative-bound cases (`-1`) for all 4 new `--max-*` flags asserting `record_cli.main(bad) == 2`.

**Doc sync test pattern** (lines 134–142):
```python
@pytest.mark.unit
def test_docs_synced_to_schema_v3():
    for fname in ("README.md", "SKILL.md"):
        text = (_REPO_ROOT / fname).read_text(encoding="utf-8")
        assert "schema_version: 3" in text
        assert "export_har_cli.py" in text
        assert "console.jsonl" in text
        assert "screenshots.jsonl" in text
        assert "--export-har" in text
        assert "open_and_new_closed" in text
```
*Extend* (keeping existing assertions intact) with v3/v4 tokens (`export_screencast_cli.py`, `--screencast`, `--pure-cdp`, `--seed-storage`, `--replay-sse`, `--replay-dialogs`, `--no-indexeddb-mutations`, `--no-cache-storage-bodies`, `cache_storage_bodies/`, `screencast.jsonl`, `BROWSER_RECORDER_UI=tk`, `--tk`, `Web Vitals`, `response_provenance`).

---

### `recorder_tests/test_config_honesty.py` (test / contract & AST, transform / static-analysis)

**Analog:** `recorder_tests/test_config_honesty.py` (lines 134–156, 240–308).

**Line ending on disk:** LF. Keep LF.

**Docstring honesty test pattern** (lines 144–156):
```python
@pytest.mark.unit
def test_appconfig_documents_unredacted_and_l02() -> None:
    doc = config_mod.AppConfig.__doc__ or ""
    low = doc.lower()
    assert "unredacted" in low
    assert "passwords" in low
    assert "tokens" in low
    assert "cookies" in low
    assert "post_data_sha256" in doc
    assert "save_request_bodies=False" in doc
    assert "L-02" in doc
    for dead_flag in _DEAD_FLAGS:
        assert dead_flag in doc, f"Removed flag {dead_flag!r} missing from AppConfig docstring"
```
*Pattern for optional Phase 22 guard:* Add a negative assertion directly inside `test_appconfig_documents_unredacted_and_l02()`:
```python
    assert "har export and screenshot capture are not implemented" not in low
```
*(Leave `_EXPECTED_COMMITTED_FIELDS`, `_DEAD_FLAGS`, `assert len(field_names) in (49, 51)`, and `test_record_cli_does_not_mutate_global_config` unchanged.)*

---

## Shared Patterns

### 1. Strict LF Line Endings & `.gitattributes` Compliance
**Source:** `recorder_tests/test_phase5_repo_gates.py:34–38` and `.gitattributes`
**Apply to:** `README.md`, `SKILL.md`, `config.py`, `har_exporter.py`, `record_cli.py` (currently CRLF on disk — normalize to LF), and all modified `recorder_tests/*.py` files.
```python
raw = path.read_bytes()
assert b"\r" not in raw, f"{path.relative_to(REPO_ROOT)} must use LF line endings"
```

### 2. Full Unredacted Capture Data Policy
**Source:** `config.py:142–145`, `har_exporter.py:3–5, 36–63`, `GEMINI.md`
**Apply to:** `config.py`, `har_exporter.py`, `README.md`, `SKILL.md`.
- Never mask, strip, or filter passwords, tokens, cookies, headers, `postData`, or response bodies.
- Preserve exact phrase `"full unredacted capture"` (case-insensitive) in `README.md`, `SKILL.md`, and `AppConfig.__doc__`.

### 3. Repo-Gate Locked Tokens & `Exit codes:` Split Contract
**Source:** `recorder_tests/test_phase5_repo_gates.py:152–277` and `recorder_tests/test_stop_snapshots_and_cli.py:134–142`
**Apply to:** `README.md`, `SKILL.md`.
- Never add `"--no-strict"`, bare `manifest.json`, bare `bodies/` (only `request_bodies/` and `cache_storage_bodies/` after line 208 fix), `dom_snapshots/`, `interactions.jsonl`, or `"replay launcher"`.
- Keep record CLI as `text.split("Exit codes:")[1]` (`0, 1, 2, 3`) and replay CLI as `[2]` (`0, 1, 2` and **no** `` `3` ``). Label exporter exit codes `"HAR exit codes:"` / `"Screencast export exit codes:"`.
- Retain `no_defaults=True`, `open_and_new_closed`, `schema_version: 3`, `script-run-only`, `pyproject.toml`, `gcode`, `requirements.lock`, `requirements-dev.txt`, `pytest -c pytest-recorder.ini`, and all 5 Cookie-Editor GPL-3.0 references verbatim.

### 4. Zero Global `config` Mutation & 51-Field `AppConfig` Lock
**Source:** `recorder_tests/test_config_honesty.py:134–141, 180–200` and `recorder_tests/test_web_ui_api.py:128–131`
**Apply to:** `config.py`, `record_cli.py`, `recorder_tests/test_config_honesty.py`.
```python
@pytest.mark.unit
def test_settings_validator_covers_exact_51_fields() -> None:
    expected = {f.name for f in dataclasses.fields(AppConfig)}
    assert len(expected) == 51
    assert ALL_SETTINGS_FIELDS == expected
```
- `record_cli._build_config()` always returns a new `config.AppConfig(...)`; `record_cli.main()` never assigns `config.config.<attr>`.

### 5. Config-Only `enable_dedup` Guard
**Source:** `recorder_tests/test_deduplication.py:396–401`
**Apply to:** `record_cli.py`.
```python
@pytest.mark.unit
def test_enable_dedup_is_config_only_no_cli_or_gui_surface() -> None:
    record_cli_src = (_REPO_ROOT / "record_cli.py").read_text(encoding="utf-8")
    gui_src = (_REPO_ROOT / "gui.py").read_text(encoding="utf-8")
    assert "--no-dedup" not in record_cli_src
    assert "enable_dedup" not in record_cli_src
    assert "enable_dedup" not in gui_src
```
- Do not write `--no-dedup` or `enable_dedup` anywhere in `record_cli.py`, even inside comments or docstrings.

### 6. Read-Only Loader & Atomic File Write (`SAF-06`)
**Source:** `har_exporter.py:16, 224–297`
**Apply to:** `har_exporter.py`, `recorder_tests/test_har_exporter.py`.
- Always read captures via `RecordingLoader(capture_dir)` (preserves path containment and SHA-256 verification).
- Write output to `out_abs + ".tmp"` and promote via `os.replace(tmp_path, out_abs)`; assert `_snapshot_tree(cap) == before` in tests.

### 7. Test Runner & Repo Boundary
**Source:** `GEMINI.md`, `recorder_tests/test_phase5_repo_gates.py:41–91`
**Apply to:** All Phase 22 verification commands.
- Always run `python -m pytest -c pytest-recorder.ini ...` (never bare `pytest`).
- Do not edit `gcode`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `requirements.txt`, `requirements.lock`, or `requirements-dev.txt`.

---

## No Analog Found

All 9 modified files have exact in-file and/or sibling tracked analogs. No greenfield files are introduced in Phase 22.

| File | Role | Data Flow | Reason |
|------|------|-----------|--------|
| *(none)* | — | — | All Phase 22 edits extend existing tracked modules and tests |

---

## Metadata

**Analog search scope:** Repository root (`config.py`, `record_cli.py`, `har_exporter.py`, `network_recorder.py`, `main.py`, `export_screencast_cli.py`, `replay_cli.py`, `README.md`, `SKILL.md`) and `recorder_tests/` (`test_phase5_repo_gates.py`, `test_har_exporter.py`, `test_stop_snapshots_and_cli.py`, `test_config_honesty.py`, `test_deduplication.py`, `test_pure_cdp_mode.py`, `test_web_ui_api.py`).
**Files scanned:** 16 tracked source/test/doc files + `22-RESEARCH.md`.
**Pattern extraction date:** 2026-12-25.
