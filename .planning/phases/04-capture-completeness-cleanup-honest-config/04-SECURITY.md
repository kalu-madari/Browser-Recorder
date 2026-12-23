---
phase: "04"
slug: "capture-completeness-cleanup-honest-config"
status: verified
# threats_open = count of OPEN threats at or above workflow.security_block_on severity (the blocking gate)
threats_open: 0
asvs_level: 1
created: "2026-12-23"
---

# Phase 04 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| Web page DOM → serializer → saved HTML artifact | Untrusted page text, attributes, raw-text tags, form values, and shadow trees serialized into `dom/*.html`. | HTML markup, attributes, form values, open shadow trees |
| Long-running browser pages/iframes → recorder memory | Unbounded iframe creation/detachment and navigation history entering Python dicts. | Frame references, URLs, navigation/DOM IDs |
| Local `DevToolsActivePort` file → CDP WebSocket client URL | File content drives `ws://localhost:{port}{ws_path}` connection target. | TCP port, CDP WebSocket path |
| Remote server `Content-Disposition` / URL → local capture filesystem | Untrusted `suggested_filename` and arbitrarily large or failing downloads cross into `downloads/`. | Download filenames, streamed binary payloads, failure states |
| Remote server background/uncorrelated CDP traffic → `pending_cdp` memory | Slow or high-volume CDP-only records held until grace reconciliation or stop. | Pending CDP headers, status, timing fingerprints |
| Config / CLI / GUI callers → `AppConfig` contract | Misleading dead flags falsely imply redaction/filtering or export behavior that does not exist. | Configuration flags, runtime options |
| Multi-instance / concurrent tests → global `config.config` singleton | Mutating global `config` leaks settings (`headless`, `enable_cdp`, `extension_path`, `user_data_dir`) across sessions. | Shared runtime config fields |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-04-01 | Tampering | `browser_manager.py` `DOM_SERIALIZER_JS` | medium | mitigate | Escapes HTML text (`&`, `<`, `>`) and attributes (`&`, `"`, `<`, `>`), exempts raw-text elements, omits void closing tags, preserves unredacted live form state without mutating the DOM, keeps closed shadow roots unexposed (documented unavailable), defines `window.__recorder_serializeDOM` non-writable/non-configurable via `Object.defineProperty`, and evaluates `DOM_SERIALIZER_JS` directly (`M-06`). Verified by `test_dom_and_cleanup.py`. | closed |
| T-04-02 | Denial of Service | `network_recorder.py` `FrameRegistry` & `browser_manager.py` nav/DOM maps | medium | mitigate | Tracks `_frame_to_page` `WeakKeyDictionary`, discards from `_page_frames` and deletes empty `WeakSet`s on `remove_frame()`, removes dead `recent_navs`, purges `frame_urls`/`latest_nav_id`/`latest_dom_id` on `framedetached` (before `remove_frame`) and `_on_page_close`, and guards queued nav / post-evaluate DOM writes against closed/detached pages (`M-03`). Verified by `test_dom_and_cleanup.py`. | closed |
| T-04-03 | Spoofing / Tampering | `browser_manager.py` `_read_devtools_active_port()` | high | mitigate | Enforces ASCII decimal-only port `[0-9]+` in `1..65535` (rejecting non-ASCII digits like `'١'`), requires `/devtools/` prefix, rejects `..` segments, query/fragment (`?`/`#`), backslash, whitespace, and control chars. Verified by 25 parametrized tests in `test_dom_and_cleanup.py`. | closed |
| T-04-04 | Tampering / Repudiation | `storage.py` `predict_download_path()`, `finalize_download_file()`, `browser_manager.py` `_handle_download()` | high | mitigate | Never writes `suggested_filename` stem to disk (always synthetic `downloads/<safe_dl_id><safe_ext>`), streams SHA-256 in 64 KiB chunks with atomic `os.replace()` on `PersistenceWorker`, enforces `max_resource_size` (`SKIPPED_TOO_LARGE`, documented post-`save_as()` cap `M-05`), cleans `.tmp` on failure/cancel/rejection, routes strictly to originating session worker/storage (`H-01`), preserves `connect_over_cdp(..., no_defaults=True)`, and persists `unsupported_main_chrome_no_defaults` across Session 2+ (`H-02`). Verified by `test_downloads_and_cdp_reconcile.py`. | closed |
| T-04-05 | Denial of Service | `network_recorder.py` `reconcile_cdp_only()` & `browser_manager.py` active downloads | medium | mitigate | Bounds `reconcile_cdp_only()` with `max_batch=256` and `cdp_only_grace_sec=5.0`, defers while matching `PendingPWRecord` exists (`H-03`), cleans `cdp_timing_fps` buckets on overwrite/error/reconcile (`M-04`), cancels active downloads strictly on Playwright thread in `_on_page_close()`, and never calls `download.cancel()` from `stop()`. Verified by `test_downloads_and_cdp_reconcile.py`. | closed |
| T-04-06 | Repudiation / Tampering | `config.py` `AppConfig`, `browser_manager.py`, `gui.py`, `record_cli.py` | medium | mitigate | Removed all 8 dead/misleading flags, documented full unredacted capture, `L-02` `post_data_sha256` hashing, and post-`save_as()` download cap (`M-05`), eliminated global `config.config` runtime reads/mutations via `self.cfg` injection (`I-06`), and hardened `test_config_honesty.py` for clean `HEAD` and WIP tree (`M-07`). Verified by `test_config_honesty.py` and `test_record_cli_contract.py`. | closed |
| T-04-SC | Tampering | Supply chain (npm/pip/cargo installs) | high | mitigate | Verified `git diff 6cda1bc..HEAD -- requirements.txt requirements-dev.txt pyproject.toml requirements-gcode.txt` is empty; zero new third-party dependencies added in Phase 04. | closed |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above workflow.security_block_on count toward threats_open*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Accepted Risks Log

No accepted risks.

*Note on Phase 04 code-review disposition:* All 3 HIGH (`H-01`–`H-03`) and 7 MEDIUM (`M-01`–`M-07`) findings from `04-REVIEW.md` were fixed in commits `7a590be` and `2489ef7`; 11 low/info items (`L-01`–`L-06`, `I-01`–`I-05`) remain open non-blocking items in `04-REVIEW-DISPOSITION.md`.

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-23 | 7 | 7 | 0 | /gsd-secure-phase 04 (L1 artifact + code/test verification) |

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-23
