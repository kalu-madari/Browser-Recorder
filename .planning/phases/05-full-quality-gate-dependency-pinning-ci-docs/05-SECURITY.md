---
phase: "05"
slug: "full-quality-gate-dependency-pinning-ci-docs"
status: verified
# threats_open = count of OPEN threats at or above workflow.security_block_on severity (the blocking gate)
threats_open: 0
asvs_level: 1
created: "2026-12-23"
---

# Phase 05 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| Test harness → local filesystem & global config | Ported/live tests interact with temp capture dirs, profiles, and `AppConfig` instances. | Temp artifacts, loopback HTTP/WS traffic, `AppConfig` fields |
| CI workflow → GitHub repository & `GITHUB_TOKEN` | `.github/workflows/ci.yml` executes on push/PR/dispatch on `windows-latest` runners. | Repo checkout, pip cache, scoped `GITHUB_TOKEN`, test exit codes |
| Dependency manifests → PyPI package installs | `requirements.txt`, `requirements.lock`, and `requirements-dev.txt` resolve packages locally and in CI. | Package names, version bounds, wheels |
| Vendored third-party extension → license/provenance docs | `extensions/cookie-editor/` (`1.13.0` by `Moustachauve`) carries separate GPL-3.0-only terms from root MIT `LICENSE`. | Verbatim GPL-3.0 license text, upstream tag/SHA metadata |
| Documentation (`README.md`, `SKILL.md`) → operators & AI agents | Human/agent operators follow documented CLI flags, exit codes, disk layout, and unredacted capture policy. | CLI invocations, security/privacy expectations |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-05-01 | Tampering | `recorder_tests/test_recorder_unit_ported.py`, `recorder_tests/test_replay_foundation_ported.py`, `recorder_tests/conftest.py` | medium | mitigate | Uses pytest `tmp_path` and local `AppConfig(...)` passed via `cfg=`, closes handles via `storage.close_handles()` (verified `-W error::ResourceWarning` 6/6), and autouse `_cleanup_persistence_workers` drains/stops leaked daemon threads (`HIGH-02`, verified `alive_persistence_threads: []`). | closed |
| T-05-02 | Denial of Service | `recorder_tests/test_replay_foundation_ported.py`, `recorder_tests/test_websocket_lifecycle_live.py` | medium | mitigate | Binds all HTTP/WS test servers to `("127.0.0.1", 0)`, enforces `timeout_method = thread` (60s), tracks `saw_ws` registration and asserts `dropped_ws_frames == 0` (`MEDIUM-03`), asserts strict `result.verdict == "PASS"` (`MEDIUM-02`), and mirrors `record_cli.py` teardown ordering (`begin_drain` → `bm.stop/join` → `seal_and_flush` → `finalize` → `close_handles`) in nested `try/finally` (`MEDIUM-01`). | closed |
| T-05-03 | Repudiation | `run_all.bat`, `test_reliability_*.py` | high | mitigate | Retired deceptive `run_all.bat` and the 4 broken zero-assert `test_reliability_*.py` scripts via `git rm` (`a69347f`); absence enforced by `test_legacy_run_all_and_reliability_scripts_retired`. | closed |
| T-05-04 | Elevation of Privilege | `.github/workflows/ci.yml` | high | mitigate | Sets top-level `permissions: contents: read`, adds `concurrency` cancellation group (`MEDIUM-04`), pins `actions/checkout` and `actions/setup-python` to full 40-hex commit SHAs (`v7.0.1`, `v7.1.0`), specifies `shell: pwsh` on all `run:` steps, omits `--with-deps`, and forbids `github.event.*` shell interpolation; enforced by `test_ci_workflow_schema_and_safety` (`MEDIUM-05`). | closed |
| T-05-05 | Tampering | `requirements.txt`, `requirements.lock`, `requirements-dev.txt`, `.gitattributes` | high | mitigate | Caps `requirements.txt` at `playwright>=1.60.0,<1.66`, locks only `playwright==1.65.2` and `greenlet==3.5.6` in `requirements.lock`, keeps `pytest-timeout==2.4.0` (latest on PyPI) + `websockets==15.0.1` + `PyYAML>=6.0.2,<7` in `requirements-dev.txt`, enforces exact non-comment line equality (`MEDIUM-05`), and adds `.gitattributes` `eol=lf` (`HIGH-01`) so Windows CI checkouts preserve LF. | closed |
| T-05-06 | Tampering | `recorder_tests/test_phase5_repo_gates.py` | low | mitigate | Parses `.github/workflows/ci.yml` strictly with `yaml.safe_load()` (never `yaml.load()`). | closed |
| T-05-07 | Tampering | `extensions/cookie-editor/LICENSE`, `NOTICE`, `PROVENANCE.md` | high | mitigate | Bundled verbatim canonical FSF GNU GPL-3.0 (`35,149` B, 674 lines, LF), verified by exact SHA-256 `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986` (`MEDIUM-05`), cross-checked against `manifest.json` (`1.13.0`, `Moustachauve`) and verified upstream `v1.13.0` commit `0d88685ac6fac0768205772023191136cf295caf`; 0 edits to the 67 original tracked files. | closed |
| T-05-08 | Information Disclosure | `README.md`, `SKILL.md` | medium | mitigate | Explicitly documents full unredacted capture policy (tabs, passwords, tokens, cookies, inputs) and `--non-strict` isolation weakening (`FAIL`/`PARTIAL` exit `1`, never `0`). Enforced by `test_docs_replay_flags_and_exit_codes` and `test_docs_script_run_only_and_policy`. | closed |
| T-05-09 | Repudiation | `README.md`, `SKILL.md`, `extensions/cookie-editor/PROVENANCE.md` | medium | mitigate | Documents all 17 `storage.py` artifact names, section-scoped CLI exit codes (`0/1/2/3` record, `0/1/2` replay; `MEDIUM-05`), script-run-only separation from `gcode`'s `pyproject.toml`, and Cookie-Editor GPL-3.0-only boundary in both docs. | closed |
| T-05-SC | Tampering | Supply chain (npm/pip/cargo installs) | high | mitigate | Zero new runtime dependencies added. Minimal runtime lockfile contains only `playwright==1.65.2` and `greenlet==3.5.6`. Dev-only `PyYAML>=6.0.2,<7` (MIT, zero deps, already installed locally at `6.0.4`) declared solely in `requirements-dev.txt` for CI YAML gate parsing. | closed |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above workflow.security_block_on count toward threats_open*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Accepted Risks Log

No accepted risks.

*Note on Phase 05 code-review disposition:* Both HIGH (`HIGH-01`, `HIGH-02`) and all 5 MEDIUM (`MEDIUM-01`–`MEDIUM-05`) findings from `05-REVIEW.md` were fixed in commit `f70ca3e`; 8 low/info items (`LOW-01`–`LOW-04`, `INFO-01`–`INFO-04`) remain open non-blocking items in `05-REVIEW-DISPOSITION.md`.

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-12-23 | 10 | 10 | 0 | /gsd-secure-phase 05 (L1 artifact + code/test verification) |

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter

**Approval:** verified 2026-12-23
