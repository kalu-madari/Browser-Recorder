---
phase: "22"
slug: "cli-parity-har-polish-docs-sync-regression-suite"
status: verified
threats_open: 0
asvs_level: 1
created: "2026-12-25"
---

# Phase 22 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| CLI argv -> `record_cli.py` -> `AppConfig` | Untrusted numeric and boolean flags parsed from command-line arguments enter session configuration and filesystem allocation. | Capture caps, boolean stream toggles, output directory path |
| `record_cli.py` -> `config.config` global singleton | Shared module singleton must remain isolated from per-invocation CLI flags during concurrent or repeated calls. | `AppConfig` state |
| Capture directory on disk -> `har_exporter.py` -> output `.har` file | Potentially tampered capture paths and JSONL metadata cross read/write filesystem boundaries during export. | Manifest JSONL, binary resources, response provenance, HAR JSON |
| Exported `.har` file -> Data Integrity Policy | Sensitive auth headers, cookies, tokens, and bodies pass through serialization where accidental redaction would violate the unredacted capture contract. | Unredacted `Authorization`, cookies, tokens, `postData`, bodies |
| Documentation (`README.md`, `SKILL.md`) -> operators & AI agents | CLI flags, exit codes, redaction warnings, and launch commands guide automated and human operators. | Security policy wording, CLI contracts, license paths |
| Phase 22 edits & test runner -> shared repository workspace | Test runs and edits share a workspace with unrelated `gcode`/`gemini_code/` code and sensitive local `captures/`/`user_data/` profiles. | Source files, manifests, test artifacts |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-22-01 | Denial of Service / Tampering | `record_cli._validate_args()` (`--max-idb-binary-bytes`, `--max-idb-mutations`, `--max-cache-storage-body-size`, `--max-cache-storage-bytes`) | high | mitigate | ASVS V5 input validation rejects `< 0` with exit code `2` and empty stdout before `StorageManager` creates dirs (`record_cli.py:142-149`); `argparse` `type=int` rejects non-integers. Verified by `test_record_cli_flags_validation_and_pure_cdp`. | closed |
| T-22-02 | Tampering / Information Disclosure | `record_cli._build_config()` and `config.AppConfig` | medium | mitigate | Returns fresh isolated `AppConfig` per call (zero `config.config.` writes; AST-checked in `test_config_honesty.py`); `enable_dedup`/`--no-dedup` absent from `record_cli.py` (`test_enable_dedup_is_config_only_no_cli_or_gui_surface`); `enable_indexeddb_mutations=False if is_pure` and `enable_cache_storage_bodies=False if is_pure`. | closed |
| T-22-03 | Tampering | `har_exporter.export_capture_to_har()` & `RecordingLoader` | high | mitigate | Preserves read-only `RecordingLoader` (`SAF-06` path containment & SHA-256 verification) and atomic `.tmp` + `os.replace()` write with `except` cleanup; zero source mutation verified via `_snapshot_tree` SHA-256 and `.tmp` cleanup tests in `test_har_exporter.py`. | closed |
| T-22-04 | Tampering / Information Integrity | `har_exporter._build_entry()` | medium | mitigate | Preserves full unredacted `request_headers`, `response_headers`, `request_cookies`, `postData`, and response bodies verbatim alongside additive `snake_case` `response_provenance` mapping (`remote_ip`, `connection_id`, `from_disk_cache`, `from_prefetch_cache`, `protocol`, `from_service_worker`). Verified by `test_har_exporter_provenance_edge_cases_and_unredacted`. | closed |
| T-22-05 | Tampering | Repo boundary & dependency manifests | high | mitigate | Explicit `pytest -c pytest-recorder.ini` used throughout; `requirements.txt`, `requirements.lock`, `requirements-dev.txt` verified untouched by `test_phase5_repo_gates.py`; `git diff 0e4bd9c HEAD --name-only` + `git ls-files --others --exclude-standard` confirmed zero edits under `GCODE.md`, `gcode.py`, `gcode.cmd`, `gemini_code/`, `tests/`, `pyproject.toml`, `requirements-gcode.txt`, `captures/`, or `user_data/`. | closed |
| T-22-06 | Information Disclosure / Integrity | `README.md`, `SKILL.md`, and regression runtime | medium | mitigate | Both docs retain `"full unredacted capture"`, exact `Exit codes:` split `[1]`/`[2]`, `no_defaults=True` download caveat, and all 5 Cookie-Editor GPL-3.0 references; regression suite uses isolated `tmp_path` dirs (`test_phase5_repo_gates.py`, `test_docs_synced_to_schema_v3`). | closed |
| T-22-SC | Tampering | npm/pip/cargo installs | high | mitigate | Zero package installs in Phase 22; `requirements.txt`, `requirements.lock`, and `requirements-dev.txt` remain unmodified and verified by `test_phase5_repo_gates.py`. | closed |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above workflow.security_block_on (`high`) count toward `threats_open`*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Accepted Risks Log

No accepted risks.

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-25 | 7 | 7 | 0 | secure-phase L1 verification (all plan-time `<threat_model>` mitigations directly verified on disk + `22-VERIFICATION.md`) |

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log (none)
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-25
