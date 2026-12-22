---
last_mapped_commit: 90a22c5bbd0a37099c741f6c406c71be4bbaeb1c
last_mapped_at: 2026-12-22
---
﻿# Codebase Structure

**Analysis Date:** 2026-12-22

## Directory Layout

```text
browser_recorder/
â”œâ”€â”€ main.py                         # Desktop GUI entry point (Tkinter + Playwright check)
â”œâ”€â”€ gui.py                          # Tkinter AppGUI (controls, mode picker, stats, Treeview)
â”œâ”€â”€ record_cli.py                   # Headless / Main-Chrome recorder CLI
â”œâ”€â”€ replay_cli.py                   # Strict Mock Mode replay CLI
â”œâ”€â”€ browser_manager.py              # BrowserManager thread, CDP attach, init scripts, DOM/interaction capture
â”œâ”€â”€ network_recorder.py             # NetworkRecorder state machine, timing-fingerprint correlation, FrameRegistry, WS
â”œâ”€â”€ storage.py                      # StorageManager thread-safe JSONL + binary artifact persistence
â”œâ”€â”€ models.py                       # Dataclasses for all recorded entities & GUIEvent
â”œâ”€â”€ config.py                       # AppConfig singleton, env overrides, Chrome executable/profile discovery
â”œâ”€â”€ resource_classifier.py          # MIME / URL / resource_type -> file extension mapper
â”œâ”€â”€ replay/                         # Deterministic offline replay engine package (Phase 1)
â”‚   â”œâ”€â”€ __init__.py                 # Package docstring & Phase 1 scope
â”‚   â”œâ”€â”€ session.py                  # ReplaySession orchestrator & ReplayResult
â”‚   â”œâ”€â”€ loader.py                   # Streaming RecordingLoader (JSONL + SHA-256 body checks)
â”‚   â”œâ”€â”€ matcher.py                  # RequestMatcher (URL + method + page_id + body SHA-256)
â”‚   â”œâ”€â”€ network.py                  # NetworkInterceptor (**/* route handler, strict mock mode)
â”‚   â”œâ”€â”€ pages.py                    # PageManager (page_id <-> live Page mapping)
â”‚   â”œâ”€â”€ coordinator.py              # SequenceCoordinator (sequence tracking & Phase 2+ hooks)
â”‚   â””â”€â”€ errors.py                   # ReplayFatal / ReplayWarning exception hierarchy
â”œâ”€â”€ gemini_code/                    # Untracked sub-package: gcode CLI coding agent (Gemini web backend)
â”‚   â”œâ”€â”€ __init__.py                 # Package version & main() export
â”‚   â”œâ”€â”€ __main__.py                 # `python -m gemini_code` entry
â”‚   â”œâ”€â”€ cli.py                      # Argparse CLI, subcommands (auth/models/sessions), REPL
â”‚   â”œâ”€â”€ agent.py                    # Async Agent loop (streaming, tool execution, compaction)
â”‚   â”œâ”€â”€ llm.py                      # GeminiWebLLM async wrapper over gemini-webapi
â”‚   â”œâ”€â”€ protocol.py                 # Lenient <tool_call> XML / JSON parser & stripper
â”‚   â”œâ”€â”€ tools.py                    # ToolBox (9 local tools, approval gates, safety blocklist)
â”‚   â”œâ”€â”€ auth.py                     # Cookie loader/saver, interactive login, CDP/profile import
â”‚   â”œâ”€â”€ session.py                  # JSON session transcript persistence (~/.gemini_code/sessions/)
â”‚   â”œâ”€â”€ prompts.py                  # System prompt, git/repo snapshot, AGENTS.md discovery
â”‚   â”œâ”€â”€ ui.py                       # Terminal ANSI UI & StreamFilter
â”‚   â””â”€â”€ config.py                   # Settings dataclass, ~/.gemini_code/ paths, env overrides
â”œâ”€â”€ gcode.py                        # Standalone Python launcher for gemini_code
â”œâ”€â”€ gcode.cmd                       # Windows batch wrapper for `python -m gemini_code`
â”œâ”€â”€ pyproject.toml                  # Packaging config for `gcode` (`gemini_code` package only)
â”œâ”€â”€ requirements.txt                # Core recorder dependency (playwright>=1.40.0)
â”œâ”€â”€ requirements-gcode.txt          # gcode agent dependencies (gemini-webapi, playwright)
â”œâ”€â”€ run_all.bat                     # Windows batch runner for recorder integration & reliability tests
â”œâ”€â”€ extensions/
â”‚   â””â”€â”€ cookie-editor/              # Vendored Cookie-Editor v1.13.0 MV3 extension (67 files)
â”‚       â”œâ”€â”€ manifest.json
â”‚       â”œâ”€â”€ cookie-editor.js
â”‚       â”œâ”€â”€ icons/
â”‚       â””â”€â”€ interface/              # devtools/, lib/, options/, popup/, popup-mobile/, sidepanel/, sprites/, theme/
â”œâ”€â”€ tests/                          # Unit tests for gemini_code/ ONLY (4 files, unittest)
â”‚   â”œâ”€â”€ test_agent_loop.py
â”‚   â”œâ”€â”€ test_protocol.py
â”‚   â”œâ”€â”€ test_stream.py
â”‚   â””â”€â”€ test_tools.py
â”œâ”€â”€ test_*.py                       # 42 root-level recorder & replay test/verification scripts
â”œâ”€â”€ *.md                            # Docs (README.md, GCODE.md, SKILL.md, handoff.md) + 23 audit/report docs
â”œâ”€â”€ .planning/                      # GSD planning directory (contains codebase/ maps)
â”œâ”€â”€ .gitignore                      # Ignores captures, scratch outputs, patch/fix/debug scripts, logs
â”œâ”€â”€ LICENSE                         # MIT license
â””â”€â”€ [generated / ignored artifacts] # See "Special Directories" below
```

## Directory Purposes

**Root (`.`):**
- Purpose: Houses the core `browser_recorder` application modules, CLI entry points, recorder/replay test scripts, packaging/dependency manifests, and project documentation/audit reports.
- Contains: 10 core Python modules, `gcode.py` / `gcode.cmd`, `run_all.bat`, 42 `test_*.py` scripts, 27 `.md` files (4 primary docs + 23 audit/implementation reports), plus gitignored one-off patch/debug/fix scripts (`patch_*.py`, `fix_*.py`, `debug_*.py`, `network_recorder_old.py`, etc.).
- Key files: `main.py`, `gui.py`, `record_cli.py`, `replay_cli.py`, `browser_manager.py`, `network_recorder.py`, `storage.py`, `models.py`, `config.py`, `resource_classifier.py`.

**`replay/`:**
- Purpose: Standalone deterministic offline replay engine package consuming capture directories produced by `storage.py`.
- Contains: 8 Python modules (`__init__.py`, `session.py`, `loader.py`, `matcher.py`, `network.py`, `pages.py`, `coordinator.py`, `errors.py`).
- Key files: `replay/session.py`, `replay/network.py`, `replay/matcher.py`, `replay/loader.py`, `replay/errors.py`.

**`gemini_code/`:**
- Purpose: Self-contained terminal coding agent (`gcode`) built on `gemini-webapi` (no imports from the recorder or `replay/`). Currently untracked in git.
- Contains: 12 Python modules covering CLI/REPL, async agent loop, LLM streaming wrapper, tool protocol parser, 9 local tools, auth/cookie helpers, session persistence, prompts, UI, and config.
- Key files: `gemini_code/cli.py`, `gemini_code/agent.py`, `gemini_code/llm.py`, `gemini_code/tools.py`, `gemini_code/protocol.py`, `gemini_code/auth.py`.

**`extensions/cookie-editor/`:**
- Purpose: Vendored third-party Chrome MV3 extension (Cookie-Editor v1.13.0 by Moustachauve), optionally loaded into isolated persistent Chromium profiles by `config.py:_default_extension_path()`.
- Contains: 67 files (`manifest.json`, `cookie-editor.js`, PNG/SVG icons, HTML/CSS/JS UI surfaces for popup, mobile popup, sidepanel, devtools, options, and shared `interface/lib/` helpers).
- Key files: `extensions/cookie-editor/manifest.json`, `extensions/cookie-editor/cookie-editor.js`.

**`tests/`:**
- Purpose: Standard `unittest` suite exclusively covering `gemini_code/` (no Google account or network required). Currently untracked in git.
- Contains: `tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`.

**`.planning/`:**
- Purpose: GSD workflow metadata and codebase mapping documentation (`.planning/codebase/ARCHITECTURE.md`, `.planning/codebase/STRUCTURE.md`, etc.).

## Key File Locations

**Entry Points:**
- `main.py`: Desktop GUI launcher (Tkinter + Playwright import check + `application.log` setup).
- `record_cli.py`: Headless / `--main-chrome` recorder CLI; prints capture path to stdout.
- `replay_cli.py`: Offline Strict Mock Mode replay CLI.
- `gemini_code/__main__.py` / `gcode.py` / `gcode.cmd`: Launchers for `gcode` coding agent (`pyproject.toml` exposes console script `gcode = "gemini_code.cli:main"`).
- `run_all.bat`: Batch runner for core recorder integration and reliability scripts.

**Configuration:**
- `config.py`: Recorder `AppConfig` singleton (`output_dir`, size limits, feature flags, `browser_mode`, `chrome_channel`, `extension_path`, `user_data_dir`) and env vars (`BROWSER_RECORDER_MODE`, `BROWSER_RECORDER_EXTENSION_PATH`, `BROWSER_RECORDER_USER_DATA_DIR`, `BROWSER_RECORDER_CHROME_CHANNEL`, `BROWSER_RECORDER_CHROME_USER_DATA_DIR`, `BROWSER_RECORDER_CHROME_EXE`, `BROWSER_RECORDER_DEBUG_WAIT_SECONDS`).
- `gemini_code/config.py`: `Settings` dataclass persisted to `~/.gemini_code/config.json`; env vars (`GEMINI_CODE_HOME`, `GEMINI_CODE_MODEL`, `GEMINI_CODE_APPROVAL`, `GEMINI_CODE_SHOW_THOUGHTS`, `GEMINI_COOKIE_PATH`, `NO_COLOR`).
- `requirements.txt` / `requirements-gcode.txt` / `pyproject.toml`: Dependency and packaging definitions.
- `.gitignore`: Exclusion rules for captures, user profiles, test artifacts, logs, and scratch scripts.

**Core Logic:**
- `browser_manager.py`: Playwright lifecycle, Main Chrome CDP attachment, isolated Chromium launch, stealth mode, injected WeakMap/Shadow DOM/mutation/interaction script, frame chain builder, DOM snapshotting.
- `network_recorder.py`: `FrameRegistry`, timing fingerprint computation, CDP/Playwright correlation state machine, WebSocket frame capture, orphan flush, instrumentation counters.
- `storage.py`: Session directory creation, JSONL manifests, human-readable logs, atomic `session.json`, SHA-256 resource hashing.
- `models.py`: Dataclass schemas for all persisted artifacts and `GUIEvent`.
- `resource_classifier.py`: Deterministic response file extension mapping.
- `replay/`: Complete replay engine package.
- `gemini_code/`: Complete `gcode` agent package.

**Testing:**
- Recorder & replay scripts (root level, git-tracked): `test_recorder_unit.py`, `test_integration.py`, `test_duplicate_concurrent.py`, `test_advanced_features.py`, `test_websocket.py`, `test_dom_snapshots.py`, `test_dom_interaction.py`, `test_navigation_history.py`, `test_interactions.py`, `test_replay_foundation.py`, `test_chardata_child_index.py`, `test_chardata_verify.py`, `test_cross_origin.py`, `test_failed_requests5.py`, `test_frame_chain.py`, `test_registry_stress.py`, `test_reliability_page_close.py`, `test_reliability_post_bodies.py`, `test_reliability_tx_id.py`, `test_reliability_websockets.py`.
- Recorder & replay scripts (root level, untracked): `test_main_chrome_cdp.py`, `test_adversarial_correlation.py`, `test_adversarial_frames.py`, `test_completeness_audit.py`, `test_correlation_state_machine.py`, `test_large_scale_stress.py`, `test_post_body_integrity.py`, `test_transaction_id_uniqueness.py`, `test_dl.py`, `test_failed_requests.py`â€“`test_failed_requests4.py`, `test_frame_id.py`, `test_frame_mapping*.py`, `test_iframe_leak.py`, `test_page_close_isolation2.py`, `test_page_close_isolation_api.py`, `test_page_close_leak.py`, `test_timing_failed.py`.
- `gemini_code` unit tests (untracked): `tests/test_agent_loop.py`, `tests/test_protocol.py`, `tests/test_stream.py`, `tests/test_tools.py`.

**Documentation & Historical Reports:**
- Primary docs: `README.md`, `GCODE.md`, `SKILL.md`, `handoff.md` (untracked).
- Audit & implementation reports (23 root `.md` files): `dom_interaction_hardening_audit.md`, `dom_interaction_precommit_audit.md`, `dom_snapshot_implementation_report.md`, `dom_snapshot_verification_report.md`, `functional_completeness_audit.md`, `http_correlation_adversarial_verification_report.md`, `http_correlation_final_audit.md`, `http_correlation_finalization_audit.md`, `http_correlation_implementation_report.md`, `http_correlation_state_machine_implementation_report.md`, `navigation_history_implementation_report.md`, `production_hardening_audit.md`, `production_readiness_audit.md`, `production_reliability_audit.md`, `recording_completeness_audit.md`, `recording_completeness_implementation_report.md`, `recording_format_gap_audit.md`, `recording_format_implementation_audit.md`, `replay_engine_architecture_audit.md`, `replay_foundation_adversarial_audit.md`, `replay_foundation_audit.md`, `user_interaction_implementation_report.md`, `websocket_stress_verification_report.md`.

## Naming Conventions

**Files:**
- Python modules: `snake_case.py` (e.g., `browser_manager.py`, `network_recorder.py`, `resource_classifier.py`, `replay/loader.py`, `gemini_code/protocol.py`).
- CLI entry points: `<verb>_cli.py` at root (`record_cli.py`, `replay_cli.py`), `main.py` for GUI, `gcode.py` / `gcode.cmd` for agent launchers.
- Test scripts: `test_<topic>.py` at root (recorder/replay) and in `tests/` (`gemini_code`).
- Documentation & reports: `UPPERCASE.md` for top-level docs (`README.md`, `GCODE.md`, `SKILL.md`), `<topic>_audit.md` / `<topic>_report.md` in `snake_case` for audits/reports.
- Recorded session artifacts (inside `captures/<YYYY-MM-DD_HH-MM-SS>/`):
  - Structured manifests: `<kind>.jsonl` (`manifest.jsonl`, `dom.jsonl`, `navigation.jsonl`, `interaction.jsonl`, `mutations.jsonl`, `downloads.jsonl`, `websocket.jsonl`) and `session.json`.
  - Human-readable logs: `<kind>_log.txt` (`network_log.txt`, `navigation_log.txt`, `interaction_log.txt`, `websocket_log.txt`).
  - Binary/HTML payloads: zero-padded 6-digit sequence filenames (`resources/000001.html`, `request_bodies/<req_id>_request.bin`, `dom/<page_id>/<frame_id>/000001.html`, `websocket/<ws_id>/000001.{txt,bin}`).

**Directories:**
- Packages: lowercase `snake_case` (`replay/`, `gemini_code/`, `tests/`).
- Vendored extensions: `kebab-case` (`extensions/cookie-editor/`).
- Recorder session IDs: `YYYY-MM-DD_HH-MM-SS` (e.g., `captures/2026-08-25_18-52-31/`).
- Test output scratch dirs: `test_captures*`, `test_*_out*`, `test_*_output*`, `test_*_user*`, `debug_*`, `mock_failure_out/`.

## Where to Add New Code

**New Recorder Capture Feature (e.g., new CDP event or artifact type):**
- Schema dataclass: `models.py`
- Config toggle: `config.py` (`AppConfig`)
- Persistence writer & manifest/log paths: `storage.py` (`StorageManager`)
- Event handling / correlation state: `network_recorder.py` (`NetworkRecorder`) or `browser_manager.py` (`BrowserManager` + `_drain_commands`)
- Verification script: root `test_<feature>.py` (following `test_dom_snapshots.py` / `test_interactions.py`)

**New Replay Feature (e.g., Phase 2 interaction replay, WebSocket replay, multi-page replay):**
- Error types: `replay/errors.py`
- Reader / manifest iterator: `replay/loader.py` (`RecordingLoader`)
- Replay logic module: new file under `replay/` (e.g., `replay/interactions.py`) wired into `replay/session.py` and `replay/coordinator.py`
- CLI flag (if needed): `replay_cli.py`
- Tests: `test_replay_foundation.py` or new root `test_replay_<feature>.py`

**New `gcode` Tool or REPL Command:**
- Tool implementation & `ToolSpec`: `gemini_code/tools.py` (`ToolBox`)
- Protocol/summary formatting: `gemini_code/agent.py` (`_call_summary`) and `gemini_code/prompts.py`
- REPL slash command: `gemini_code/cli.py` (`Repl`)
- Unit tests: `tests/test_tools.py`, `tests/test_agent_loop.py`, `tests/test_protocol.py`, or `tests/test_stream.py`

**Utilities:**
- Recorder helpers: dedicated root module (like `resource_classifier.py`) or module-private helpers inside `browser_manager.py` / `network_recorder.py` / `config.py`.
- Replay helpers: inside the relevant `replay/*.py` module.
- `gemini_code` helpers: inside the relevant `gemini_code/*.py` module.

## Special Directories

**`captures/`:**
- Purpose: Default output directory for live recorded browser sessions (contains 12,605 files across session folders).
- Generated: Yes
- Committed: No (`.gitignore`)

**`user_data/`:**
- Purpose: Default persistent Chromium profile for isolated mode (contains 1,761 files).
- Generated: Yes
- Committed: No (`.gitignore`)

**`test_captures*` (7 dirs):**
- Purpose: Generated capture output from recorder test runs (`test_captures`, `test_captures_adv`, `test_captures_audit`, `test_captures_concurrent`, `test_captures_int`, `test_captures_sm`, `test_captures_stress_run`; 946 files total, largest is `test_captures_sm` with 850 files).
- Generated: Yes
- Committed: No (`.gitignore`)

**`test_*_out*` / `test_*_output*` / `mock_failure_out/` (19 dirs):**
- Purpose: Generated outputs from adversarial, post-body, tx-id, frame-chain, chardata, failed-request, registry, and stress tests (largest: `test_tx_id_output_final` with 11,777 files, `test_post_body_output_final` with 1,248 files, `test_stress_output` with 588 files).
- Generated: Yes
- Committed: No (`.gitignore`)

**`test_*_user*` / `test_registry_stress_data/` / `test_page_close_isolation*` / `test_ws_lifecycle/` / `debug_*` (12 dirs):**
- Purpose: Temporary Playwright Chromium user-data profiles and debug scratch outputs from individual test scripts (e.g., `test_chardata_user`, `test_failed_requests_user_data`, `test_fc_*_user`, `debug_page_close`, `debug_post_output`).
- Generated: Yes
- Committed: No (`.gitignore`)

**`__pycache__/`:**
- Purpose: Python bytecode cache directories (123 files across root and packages).
- Generated: Yes
- Committed: No (`.gitignore`)

**`extensions/cookie-editor/`:**
- Purpose: Vendored third-party browser extension (Cookie-Editor v1.13.0).
- Generated: No (vendored source)
- Committed: Yes (67 tracked files)

**Root scratch files (gitignored):**
- Purpose: Historical one-off debugging/patching scripts and logs (`patch_*.py`, `fix_*.py`, `debug_*.py`, `revert_id.py`, `make_audit.py`, `make_report.py`, `evaluate_test_results.py`, `inspect_failed.py`, `mock_failure.py`, `stress_test_script.py`, `network_recorder_old.py`, `patch.diff`, `application.log`, `stderr.log`).
- Generated: Partially (logs/diffs generated; scripts ad-hoc)
- Committed: No (`.gitignore`)

---

*Structure analysis: 2026-12-22*
